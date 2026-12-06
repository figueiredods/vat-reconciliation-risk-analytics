"""Configuração e ligação à base de dados MySQL.

Responsabilidades deste módulo:

* Ler as credenciais do ``.env`` **dentro de** :func:`read_env`, nunca no
  import. Assim, importar este módulo em testes não exige um ``.env``.
* Exigir uma ``DB_PASSWORD`` não vazia. Falhar cedo é melhor do que tentar
  autenticar com uma password em branco.
* Respeitar o ``DB_NAME`` do ``.env`` e citá-lo com backticks, evitando nomes
  fixos no DDL e problemas com palavras reservadas.
* Fechar sempre o engine com ``engine.dispose()`` através do context manager
  :func:`mysql_engine`.
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterator, List
from urllib.parse import quote_plus

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

# Raiz do projeto: src/db.py -> duas pastas acima.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"

# Só aceitamos nomes de base de dados simples. Isto impede injeção de SQL
# através de uma variável de ambiente manipulada.
DB_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]+$")


def read_env(env_path: Path = ENV_PATH) -> Dict[str, str]:
    """Lê a configuração da base de dados e valida os campos obrigatórios.

    O ``load_dotenv`` é chamado aqui, e não no topo do módulo, para que o
    simples facto de importar :mod:`db` não tenha efeitos secundários.

    Args:
        env_path: Caminho do ficheiro ``.env``.

    Returns:
        Dicionário com ``host``, ``port``, ``user``, ``password`` e
        ``database``.

    Raises:
        RuntimeError: Se ``DB_PASSWORD`` estiver vazia.
        ValueError: Se ``DB_NAME`` contiver caracteres não permitidos.
    """
    # override=False: variáveis já definidas no ambiente (CI, execução manual)
    # têm prioridade sobre o .env.
    load_dotenv(env_path, override=False)

    config = {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "port": os.getenv("DB_PORT", "3306"),
        "user": os.getenv("DB_USER", "root"),
        "password": os.getenv("DB_PASSWORD", ""),
        "database": os.getenv("DB_NAME", "vat_risk_analytics"),
    }

    if not config["password"]:
        raise RuntimeError(
            "DB_PASSWORD está vazia. Defina-a no .env ou no ambiente antes "
            "de correr a carga MySQL."
        )

    if not DB_NAME_PATTERN.match(config["database"]):
        raise ValueError(
            f"DB_NAME inválido: {config['database']!r}. "
            "Use apenas letras, números e underscores."
        )

    return config


def qualified_database(config: Dict[str, str]) -> str:
    """Devolve o nome da base de dados entre backticks.

    Args:
        config: Configuração devolvida por :func:`read_env`.

    Returns:
        Nome seguro para interpolar em SQL, por exemplo ```vat_risk_analytics```.
    """
    return f"`{config['database']}`"


def build_engine(config: Dict[str, str], with_database: bool = True) -> Engine:
    """Cria o engine SQLAlchemy para MySQL.

    A password é codificada com ``quote_plus`` para suportar caracteres
    especiais sem partir a URL de ligação.

    Args:
        config: Configuração devolvida por :func:`read_env`.
        with_database: Se verdadeiro, liga já à base de dados do projeto.

    Returns:
        Engine SQLAlchemy configurado para utf8mb4.
    """
    password = quote_plus(config["password"])
    database = f"/{config['database']}" if with_database else "/"
    url = (
        f"mysql+pymysql://{config['user']}:{password}"
        f"@{config['host']}:{config['port']}{database}?charset=utf8mb4"
    )
    return create_engine(url, pool_pre_ping=True)


@contextmanager
def mysql_engine(
    config: Dict[str, str],
    with_database: bool = True,
) -> Iterator[Engine]:
    """Context manager que garante ``engine.dispose()`` no final.

    Args:
        config: Configuração devolvida por :func:`read_env`.
        with_database: Se verdadeiro, liga à base de dados do projeto.

    Yields:
        Engine SQLAlchemy pronto a usar.
    """
    engine = build_engine(config, with_database=with_database)
    try:
        yield engine
    finally:
        engine.dispose()


def ensure_database(engine: Engine, config: Dict[str, str]) -> None:
    """Cria a base de dados do ``.env`` se ainda não existir.

    Args:
        engine: Engine administrativo (sem base de dados selecionada).
        config: Configuração devolvida por :func:`read_env`.
    """
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE DATABASE IF NOT EXISTS "
            f"{qualified_database(config)} "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )


def split_sql_statements(sql: str) -> List[str]:
    """Divide um ficheiro SQL em instruções executáveis.

    Remove comentários de linha (``--``) e separa por ``;``. A divisão é
    sensível ao contexto: um ``;`` dentro de um literal (``'...'`` ou
    ``"..."``) ou de um identificador entre crases (```...```) **não** separa
    instruções. Isto evita partir, por exemplo, um ``COMMENT 'texto; aqui'``.

    Args:
        sql: Conteúdo do ficheiro.

    Returns:
        Lista de instruções não vazias.
    """
    statements: List[str] = []
    current: List[str] = []
    quote: str | None = None
    index = 0
    length = len(sql)

    while index < length:
        char = sql[index]

        # Fora de literais, ``--`` inicia um comentário até ao fim da linha.
        if quote is None and char == "-" and sql.startswith("--", index):
            newline = sql.find("\n", index)
            if newline == -1:
                break
            index = newline + 1
            current.append("\n")
            continue

        if quote is None:
            if char in ("'", '"', "`"):
                quote = char
                current.append(char)
            elif char == ";":
                statement = "".join(current).strip()
                if statement:
                    statements.append(statement)
                current = []
            else:
                current.append(char)
        else:
            current.append(char)
            # Aspas duplicadas dentro do mesmo literal representam um escape.
            if char == quote:
                if index + 1 < length and sql[index + 1] == quote:
                    current.append(sql[index + 1])
                    index += 1
                else:
                    quote = None

        index += 1

    trailing = "".join(current).strip()
    if trailing:
        statements.append(trailing)

    return statements


def execute_sql_file(
    engine: Engine,
    path: Path,
    database: str | None = None,
) -> None:
    """Executa todas as instruções de um ficheiro SQL.

    Usa uma única transação/ligação para que um eventual ``USE`` se mantenha
    válido entre instruções. O nome da base de dados é recebido por parâmetro,
    em vez de estar fixo no ficheiro SQL.

    Args:
        engine: Engine SQLAlchemy.
        path: Ficheiro SQL a executar.
        database: Nome da base de dados a selecionar antes das instruções.
    """
    statements = split_sql_statements(path.read_text(encoding="utf-8"))
    with engine.begin() as connection:
        if database:
            connection.exec_driver_sql(f"USE `{database}`")
        for statement in statements:
            connection.exec_driver_sql(statement)
