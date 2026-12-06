"""Orquestrador da carga do star schema de risco de IVA para MySQL.

Pipeline:

1. ``db.py`` lê o ``.env``, cria a base de dados do ``DB_NAME`` e executa o
   DDL de ``sql/01_schema.sql`` (tabelas recriadas do zero).
2. ``load.py`` lê os CSVs, incluindo a tradução de categorias.
3. ``transform.py`` constrói dimensões e fatos em memória, com ``Decimal``
   exato para os valores monetários.
4. As tabelas são carregadas em lotes; a view é criada por
   ``sql/02_views.sql``.
5. ``verify_load`` valida contagens, somas financeiras e divergências contra
   o Pandas e falha o pipeline se algo não bater certo.

Idempotência: o DDL apaga e recria as tabelas, por isso o processo pode
correr repetidamente sem duplicar dados.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Dict, Optional

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from db import (
    ensure_database,
    execute_sql_file,
    mysql_engine,
    read_env,
    split_sql_statements,
)
from load import load_all, load_raw_csvs
from transform import build_dimensions, build_facts
from validate import reconcile, status_counts

# Raiz do projeto: src/load_mysql.py -> duas pastas acima.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SQL_DIR = PROJECT_ROOT / "sql"
SCHEMA_FILE = SQL_DIR / "01_schema.sql"
VIEW_FILE = SQL_DIR / "02_views.sql"
QUALITY_FILE = SQL_DIR / "03_quality_checks.sql"

# Tamanho do lote: equilibra memória e número de round-trips ao servidor.
CHUNK_SIZE = 5000


def benchmark_write_method(
    engine: Engine,
    database: str,
    frame: pd.DataFrame,
) -> Optional[str]:
    """Compara ``to_sql(method="multi")`` com o método por omissão.

    O benchmark usa uma amostra pequena (até 5000 linhas) numa tabela
    temporária que é apagada no fim. Em testes locais, ``method="multi"``
    costuma ser mais rápido porque envia várias linhas por ``INSERT``, mas o
    resultado é medido em cada execução para não assumir um ambiente fixo.

    Args:
        engine: Engine SQLAlchemy ligado à base de dados.
        database: Nome da base de dados.
        frame: DataFrame de onde se retira a amostra.

    Returns:
        ``"multi"`` ou ``None``, conforme o método mais rápido.
    """
    sample = frame.head(CHUNK_SIZE).copy()
    timings: Dict[str, float] = {}

    for label, method in (("multi", "multi"), ("default", None)):
        table = f"_bench_{label}"
        with engine.begin() as connection:
            connection.exec_driver_sql(
                f"DROP TABLE IF EXISTS `{database}`.`{table}`"
            )

        start = time.perf_counter()
        sample.to_sql(
            table,
            con=engine,
            schema=database,
            if_exists="replace",
            index=False,
            chunksize=CHUNK_SIZE,
            method=method,
        )
        timings[label] = time.perf_counter() - start

        with engine.begin() as connection:
            connection.exec_driver_sql(
                f"DROP TABLE IF EXISTS `{database}`.`{table}`"
            )

    best = min(timings, key=timings.get)
    print(
        "Benchmark to_sql: "
        + ", ".join(f"{label}={seconds:.3f}s" for label, seconds in timings.items())
        + f" -> usar {best!r}"
    )
    return "multi" if best == "multi" else None


def write_table(
    engine: Engine,
    table: str,
    frame: pd.DataFrame,
    database: str,
    method: Optional[str],
) -> None:
    """Escreve um DataFrame numa tabela em lotes, acrescentando linhas.

    A tabela já existe (criada pelo DDL) e está vazia; ``if_exists='append'``
    apenas insere. O schema é qualificado porque o engine pode não ter base de
    dados predefinida.

    Args:
        engine: Engine SQLAlchemy.
        table: Nome da tabela.
        frame: Dados a inserir.
        database: Nome da base de dados.
        method: Método de inserção escolhido pelo benchmark.
    """
    frame.to_sql(
        table,
        con=engine,
        schema=database,
        if_exists="append",
        index=False,
        chunksize=CHUNK_SIZE,
        method=method,
    )


def _expected_from_pandas() -> Dict[str, object]:
    """Calcula os valores esperados com a reconciliação em Pandas.

    É a mesma lógica usada por ``src/load_validate.py``: lê os CSVs de
    validação (valores em ``float`` convertidos para cêntimos) e reconcilia
    itens com pagamentos. Serve de referência independente para os asserts.

    Returns:
        Dicionário com contagens de fatos, totais em cêntimos e contagem por
        status.
    """
    frames = load_all()
    reconciliation = reconcile(
        frames["items"],
        frames["payments"],
        frames["orders"],
    )
    return {
        "items_total_cents": int(reconciliation["items_total_cents"].sum()),
        "payment_total_cents": int(reconciliation["payment_total_cents"].sum()),
        "status_counts": status_counts(reconciliation),
    }


def verify_load(
    engine: Engine,
    database: str,
    expected: Dict[str, object],
) -> None:
    """Valida a carga contra o Pandas e falha o pipeline se divergir.

    Verificações obrigatórias:

    * Contagem de linhas de ``fact_order_item`` e ``fact_payment``.
    * Soma financeira de itens (``price + freight_value``) e pagamentos.
    * Contagem de pedidos por ``status`` na view SQL, incluindo
      ``divergent``.
    * Todas as queries de ``03_quality_checks.sql`` devolvem ``PASS``.

    Args:
        engine: Engine SQLAlchemy.
        database: Nome da base de dados.
        expected: Valores de referência calculados por :func:`_expected_from_pandas`.

    Raises:
        AssertionError: Se qualquer verificação falhar.
    """
    with engine.connect() as connection:
        # 1. Contagens das tabelas de fatos.
        for table in ("fact_order_item", "fact_payment"):
            total = int(
                connection.execute(
                    text(f"SELECT COUNT(*) FROM `{database}`.`{table}`")
                ).scalar_one()
            )
            assert total == expected[table], (
                f"{table}: MySQL tem {total} linhas, "
                f"Pandas esperava {expected[table]}"
            )
            print(f"{table}: {total} linhas (OK)")

        # 2. Somas financeiras exatas, em cêntimos inteiros.
        items_cents = int(
            connection.execute(
                text(
                    f"SELECT COALESCE(SUM(ROUND(price * 100) + "
                    f"ROUND(freight_value * 100)), 0) "
                    f"FROM `{database}`.`fact_order_item`"
                )
            ).scalar_one()
        )
        assert items_cents == expected["items_total_cents"], (
            "Soma de itens: MySQL tem "
            f"{items_cents} cêntimos, Pandas esperava "
            f"{expected['items_total_cents']}"
        )

        payment_cents = int(
            connection.execute(
                text(
                    f"SELECT COALESCE(SUM(ROUND(payment_value * 100)), 0) "
                    f"FROM `{database}`.`fact_payment`"
                )
            ).scalar_one()
        )
        assert payment_cents == expected["payment_total_cents"], (
            "Soma de pagamentos: MySQL tem "
            f"{payment_cents} cêntimos, Pandas esperava "
            f"{expected['payment_total_cents']}"
        )
        print("Somas financeiras em cêntimos: OK")

        # 3. Contagem por status na view, comparada com o Pandas.
        rows = connection.execute(
            text(
                f"SELECT status, COUNT(*) AS total "
                f"FROM `{database}`.`v_order_reconciliation` "
                "GROUP BY status"
            )
        ).all()
        sql_counts = {str(status): int(total) for status, total in rows}
        for status, expected_total in expected["status_counts"].items():
            actual = sql_counts.get(status, 0)
            assert actual == expected_total, (
                f"Status {status}: view SQL tem {actual}, "
                f"Pandas esperava {expected_total}"
            )
        print(f"Status na view: {sql_counts} (OK)")

        # 4. Checks de qualidade: todos têm de devolver PASS.
        quality_sql = QUALITY_FILE.read_text(encoding="utf-8")
        for statement in split_sql_statements(quality_sql):
            check_rows = connection.exec_driver_sql(statement).all()
            for check_name, result, total in check_rows:
                assert result == "PASS", (
                    f"Check de qualidade {check_name} falhou (total={total})"
                )
        print("Checks de qualidade: todos PASS")


def main() -> None:
    """Executa DDL, transformação, carga e verificação final."""
    config = read_env()
    database = config["database"]

    # 1. DDL: cria a base de dados e recria tabelas/vistas.
    with mysql_engine(config, with_database=False) as admin_engine:
        ensure_database(admin_engine, config)
        execute_sql_file(admin_engine, SCHEMA_FILE, database=database)

    # 2. Leitura e transformação em memória.
    raw = load_raw_csvs()
    dimensions = build_dimensions(raw)
    facts = build_facts(raw)

    # 3. Carga: dimensões primeiro para satisfazer as chaves estrangeiras.
    with mysql_engine(config, with_database=True) as engine:
        # Benchmark local desta máquina: method=None (~0.03s) foi mais rápido
        # do que method="multi" (~0.10s) na amostra. A escolha é recalculada em
        # cada execução para não fixar um resultado dependente do ambiente.
        method = benchmark_write_method(engine, database, dimensions["dim_date"])
        for table, frame in {**dimensions, **facts}.items():
            write_table(engine, table, frame, database, method)
            print(f"{table}: {len(frame)} linhas carregadas")

        # 4. View de reconciliação e validação.
        execute_sql_file(engine, VIEW_FILE, database=database)

        expected = _expected_from_pandas()
        expected["fact_order_item"] = len(facts["fact_order_item"])
        expected["fact_payment"] = len(facts["fact_payment"])
        verify_load(engine, database, expected)


if __name__ == "__main__":
    main()
