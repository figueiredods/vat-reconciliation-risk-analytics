"""Simulador de IVA da UE sobre as linhas de ``fact_order_item``.

O dataset Olist é real e brasileiro. Este módulo cria uma camada **sintética**
de vendas B2C na UE: atribui um país de destino e uma taxa de IVA oficial a
cada linha de item e injeta erros controlados para testar a deteção.

Regras de negócio:

* O valor bruto (``price + freight_value``) já inclui IVA. O IVA embutido é
  calculado como ``round(gross * r / (1 + r), 2)``, sempre em cêntimos
  inteiros para evitar erros de vírgula flutuante.
* Os países são atribuídos com uma seed fixa: PT 50 %, ES 20 %, FR 15 %,
  DE 15 %. A mesma seed produz sempre a mesma simulação.
* Cada linha recebe no máximo **um** erro, escolhido entre os cinco tipos
  controlados. Assim as taxas marginais de erro ficam próximas dos alvos e a
  matriz de avaliação não tem dupla contagem:
    - taxa de outro país: 2 %
    - IVA omitido: 1 %
    - arredondamento de ±1–2 cêntimos: 3 %
    - declaração duplicada: 0,5 %
    - país de destino errado: 1 %
* Todas as tabelas gravadas têm ``is_synthetic = 1``.

Execução:
    python3 src/synthetic_vat.py --seed 42
"""

from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from db import execute_sql_file, mysql_engine, read_env

# Raiz do projeto: src/synthetic_vat.py -> duas pastas acima.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
SQL_DIR = PROJECT_ROOT / "sql"
VAT_RATES_FILE = DATA_DIR / "vat_rates.csv"
MODEL_SQL = SQL_DIR / "04_vat_model.sql"
EVAL_SQL = SQL_DIR / "05_detection_eval.sql"

# Países e probabilidades da simulação.
COUNTRIES = ("PT", "ES", "FR", "DE")
COUNTRY_PROBS = (0.50, 0.20, 0.15, 0.15)
COUNTRY_NAMES = {
    "PT": "Portugal",
    "ES": "Espanha",
    "FR": "França",
    "DE": "Alemanha",
}

# Tipos de erro e respetivas probabilidades. A categoria ``none`` completa
# 100 % e representa linhas sem erro injetado.
ERROR_PROBS: Dict[str, float] = {
    "none": 0.925,
    "wrong_country_rate": 0.02,
    "vat_omitted": 0.01,
    "rounding": 0.03,
    "duplicate_declaration": 0.005,
    "wrong_destination": 0.01,
}

# Alvos usados nos testes de qualidade da simulação (sem a categoria none).
ERROR_RATE_TARGETS: Dict[str, float] = {
    key: value for key, value in ERROR_PROBS.items() if key != "none"
}

# Códigos das categorias de produto que correspondem a livros. O dataset tem
# três categorias de livros; todas usam a taxa reduzida.
BOOK_CATEGORY_MARKERS = ("livro", "book")


def vat_cents(gross_cents: int, rate_pct: Decimal) -> int:
    """Calcula o IVA embutido num valor bruto, em cêntimos inteiros.

    A fórmula é ``gross * r / (1 + r)``, em que ``r`` é a taxa decimal
    (por exemplo, 0,23 para 23 %). O resultado é arredondado às unidades
    (cêntimos) com ``ROUND_HALF_UP``, que é o arredondamento comercial.

    Args:
        gross_cents: Valor bruto em cêntimos (já inclui IVA).
        rate_pct: Taxa de IVA em percentagem (ex.: ``Decimal("23")``).

    Returns:
        IVA em cêntimos inteiros.
    """
    rate = Decimal(str(rate_pct)) / Decimal(100)
    exact = Decimal(gross_cents) * rate / (Decimal(1) + rate)
    return int(exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def load_vat_rates(path: Path = VAT_RATES_FILE) -> pd.DataFrame:
    """Lê a tabela de taxas oficiais versionada em ``data/vat_rates.csv``.

    A taxa é lida como texto e convertida em ``Decimal`` para não perder
    exatidão (5,5 % não tem representação binária finita).

    Args:
        path: Caminho do CSV de taxas.

    Returns:
        DataFrame com ``country_code``, ``category_group``, ``rate``,
        ``valid_from`` e ``source_url``.

    Raises:
        FileNotFoundError: Se o CSV não existir.
    """
    if not path.exists():
        raise FileNotFoundError(f"Tabela de taxas em falta: {path}")

    rates = pd.read_csv(
        path,
        dtype={
            "country_code": "string",
            "category_group": "string",
            "rate": "string",
            "valid_from": "string",
            "source_url": "string",
        },
    )
    rates["rate"] = rates["rate"].map(Decimal)
    return rates


def _category_group(name: object, english: object) -> str:
    """Classifica um produto como ``reduced`` (livros) ou ``general``.

    Args:
        name: Categoria original em português (pode ser nula).
        english: Categoria traduzida em inglês (pode ser nula).

    Returns:
        ``"reduced"`` para livros, ``"general"`` para os restantes.
    """
    parts = []
    for value in (name, english):
        if value is not None and not pd.isna(value):
            parts.append(str(value).lower())
    combined = " ".join(parts)
    return (
        "reduced"
        if any(marker in combined for marker in BOOK_CATEGORY_MARKERS)
        else "general"
    )


def simulate_vat(
    items: pd.DataFrame,
    vat_rates: pd.DataFrame,
    seed: int = 42,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Gera a declaração sintética de IVA e o registo de erros.

    Esta função é pura: não lê ficheiros nem acede à base de dados. Recebe
    linhas de ``fact_order_item`` em memória e devolve dois DataFrames.

    Args:
        items: DataFrame com ``order_id``, ``order_item_id``,
            ``gross_cents``, ``category_name`` e ``category_name_english``.
        vat_rates: Tabela de taxas (saída de :func:`load_vat_rates`).
        seed: Seed do gerador aleatório. A mesma seed e os mesmos dados
            produzem sempre o mesmo resultado.

    Returns:
        Tuplo ``(fact_vat, synthetic_error_log)``. ``fact_vat`` tem uma linha
        por linha de item; ``synthetic_error_log`` tem uma linha por erro.
    """
    work = items.reset_index(drop=True).copy()
    n = len(work)

    # Mapa (país, grupo) -> taxa Decimal, para cálculos exatos.
    rate_map = {
        (str(row.country_code), str(row.category_group)): Decimal(str(row.rate))
        for row in vat_rates.itertuples(index=False)
    }

    rng = np.random.default_rng(seed)

    # 1. Atribuição de país de destino e tipo de erro.
    countries = rng.choice(COUNTRIES, size=n, p=COUNTRY_PROBS)
    error_types = rng.choice(
        list(ERROR_PROBS),
        size=n,
        p=list(ERROR_PROBS.values()),
    )

    # 2. Grupo de categoria e IVA esperado, com a taxa correta.
    groups = np.array(
        [
            _category_group(name, english)
            for name, english in zip(
                work["category_name"],
                work["category_name_english"],
            )
        ],
        dtype=object,
    )
    gross = work["gross_cents"].astype("int64").to_numpy()
    correct_rates = np.array(
        [rate_map[(country, group)] for country, group in zip(countries, groups)],
        dtype=object,
    )
    expected = np.array(
        [vat_cents(int(value), rate) for value, rate in zip(gross, correct_rates)],
        dtype="int64",
    )

    # 3. Valores declarados por omissão: iguais aos esperados.
    country_out = countries.copy()
    rate_out = correct_rates.copy()
    declared = expected.copy()
    declaration_count = np.ones(n, dtype="int64")
    injected = np.array([None] * n, dtype=object)
    details = np.array([None] * n, dtype=object)

    # 4. Injeção do erro escolhido para cada linha. O loop é intencional:
    # cada erro depende do país correto e alguns precisam de um país alternativo.
    for index in range(n):
        error = error_types[index]
        if error == "none":
            continue

        injected[index] = error
        correct_country = str(countries[index])
        group = groups[index]

        if error == "wrong_country_rate":
            # Mantém o destino correto, mas aplica a taxa de outro país.
            alternatives = [c for c in COUNTRIES if c != correct_country]
            alt_country = alternatives[int(rng.integers(0, len(alternatives)))]
            wrong_rate = rate_map[(alt_country, group)]
            rate_out[index] = wrong_rate
            declared[index] = vat_cents(int(gross[index]), wrong_rate)
            details[index] = (
                f"Taxa de {alt_country} aplicada em vez da taxa de "
                f"{correct_country}"
            )

        elif error == "vat_omitted":
            # Declara zero, apesar de haver valor bruto e IVA esperado.
            declared[index] = 0
            details[index] = "IVA não declarado"

        elif error == "rounding":
            # Erro de arredondamento de 1 ou 2 cêntimos. Se o valor esperado
            # for muito pequeno, usa-se o delta positivo para não ficar negativo.
            delta = int(rng.choice([-2, -1, 1, 2]))
            if int(expected[index]) + delta < 0:
                delta = abs(delta)
            declared[index] = int(expected[index]) + delta
            details[index] = f"Arredondamento de {delta:+d} cêntimo(s)"

        elif error == "duplicate_declaration":
            # O mesmo item é declarado duas vezes. A linha factual continua
            # única; o contador é que duplica o valor declarado.
            declaration_count[index] = 2
            declared[index] = int(expected[index]) * 2
            details[index] = "Declaração contabilizada duas vezes"

        elif error == "wrong_destination":
            # O destino registado é outro país, com a taxa desse país.
            alternatives = [c for c in COUNTRIES if c != correct_country]
            alt_country = alternatives[int(rng.integers(0, len(alternatives)))]
            wrong_rate = rate_map[(alt_country, group)]
            country_out[index] = alt_country
            rate_out[index] = wrong_rate
            declared[index] = vat_cents(int(gross[index]), wrong_rate)
            details[index] = (
                f"Destino registado {alt_country} em vez de {correct_country}"
            )

    # 5. Tabela factual, uma linha por linha de item.
    fact_vat = pd.DataFrame(
        {
            "order_id": work["order_id"].astype("string"),
            "order_item_id": work["order_item_id"].astype("int64"),
            "country_code": country_out,
            "category_group": groups,
            "gross_cents": gross,
            "rate": rate_out,
            "expected_vat_cents": expected,
            "declared_vat_cents": declared,
            "declaration_count": declaration_count,
            "injected_error": injected,
            "is_synthetic": np.ones(n, dtype="int64"),
        }
    )

    # 6. Registo de erros, apenas para as linhas efetivamente injetadas.
    error_mask = injected != None  # noqa: E711 - comparação explícita com None
    error_log = pd.DataFrame(
        {
            "order_id": work.loc[error_mask, "order_id"].astype("string").to_numpy(),
            "order_item_id": work.loc[error_mask, "order_item_id"]
            .astype("int64")
            .to_numpy(),
            "error_type": injected[error_mask],
            "detail": details[error_mask],
            "expected_vat_cents": expected[error_mask],
            "declared_vat_cents": declared[error_mask],
            "is_synthetic": np.ones(int(error_mask.sum()), dtype="int64"),
        }
    )

    return fact_vat, error_log


def build_dim_country(vat_rates: pd.DataFrame) -> pd.DataFrame:
    """Constrói a dimensão de países a partir das taxas.

    Args:
        vat_rates: Tabela de taxas.

    Returns:
        DataFrame pronto para ``dim_country``.
    """
    codes = list(dict.fromkeys(vat_rates["country_code"]))
    return pd.DataFrame(
        {
            "country_code": codes,
            "country_name": [COUNTRY_NAMES[code] for code in codes],
            "is_synthetic": np.ones(len(codes), dtype="int64"),
        }
    )


def build_dim_vat_rate(vat_rates: pd.DataFrame) -> pd.DataFrame:
    """Prepara a dimensão de taxas para carga.

    Args:
        vat_rates: Tabela de taxas lida do CSV.

    Returns:
        DataFrame com a coluna ``is_synthetic`` e a ordem do DDL.
    """
    rates = vat_rates.copy()
    rates["is_synthetic"] = 1
    return rates[
        [
            "country_code",
            "category_group",
            "rate",
            "valid_from",
            "source_url",
            "is_synthetic",
        ]
    ]


def load_items_from_mysql(engine: Engine) -> pd.DataFrame:
    """Lê as linhas de ``fact_order_item`` e a categoria do produto.

    A ordenação por chave primária é essencial para o determinismo: a mesma
    seed tem de encontrar sempre as linhas pela mesma ordem.

    Args:
        engine: Engine SQLAlchemy ligado à base de dados.

    Returns:
        DataFrame com ``order_id``, ``order_item_id``, ``gross_cents``,
        ``category_name`` e ``category_name_english``.
    """
    query = text(
        """
        SELECT
            f.order_id,
            f.order_item_id,
            CAST(ROUND(f.price * 100) + ROUND(f.freight_value * 100) AS SIGNED)
                AS gross_cents,
            p.category_name,
            p.category_name_english
        FROM fact_order_item f
        LEFT JOIN dim_product p ON p.product_id = f.product_id
        ORDER BY f.order_id, f.order_item_id
        """
    )
    return pd.read_sql(query, engine)


def _write_table(
    engine: Engine,
    table: str,
    frame: pd.DataFrame,
    database: str,
) -> None:
    """Insere um DataFrame na tabela já criada pelo DDL.

    Usa ``method=None`` porque o benchmark da carga principal mostrou que o
    método por omissão do Pandas é mais rápido neste ambiente do que
    ``method="multi"``. O lote de 5000 linhas mantém a memória controlada.

    Args:
        engine: Engine SQLAlchemy.
        table: Nome da tabela.
        frame: Dados a inserir.
        database: Nome da base de dados.
    """
    frame.to_sql(
        table,
        con=engine,
        schema=database,
        if_exists="append",
        index=False,
        chunksize=5000,
        method=None,
    )


def _print_summary(engine: Engine, database: str) -> None:
    """Imprime contagens e a matriz de deteção no final da execução.

    Args:
        engine: Engine SQLAlchemy.
        database: Nome da base de dados.
    """
    with engine.connect() as connection:
        for table in ("fact_vat", "synthetic_error_log"):
            total = connection.execute(
                text(f"SELECT COUNT(*) FROM `{database}`.`{table}`")
            ).scalar_one()
            print(f"{table}: {total} linhas")

        print("Erros injetados por tipo:")
        rows = connection.execute(
            text(
                f"SELECT error_type, COUNT(*) AS total "
                f"FROM `{database}`.`synthetic_error_log` "
                "GROUP BY error_type ORDER BY error_type"
            )
        )
        for error_type, total in rows:
            print(f"  {error_type}: {total}")

        print("Matriz erro injetado vs detetado:")
        rows = connection.execute(
            text(
                f"SELECT injected_error, injected_count, detected_count, "
                f"detection_rate_pct FROM `{database}`.`v_detection_matrix` "
                "ORDER BY injected_error"
            )
        )
        for error_type, injected, detected, rate in rows:
            print(
                f"  {error_type}: {detected}/{injected} "
                f"({rate} % detetados)"
            )

        false_positive = connection.execute(
            text(
                f"SELECT clean_rows, false_positives, false_positive_rate_pct "
                f"FROM `{database}`.`v_false_positive_rate`"
            )
        ).one()
        print(
            "Falsos positivos: "
            f"{false_positive[1]}/{false_positive[0]} "
            f"({false_positive[2]} %)"
        )


def main() -> None:
    """Executa a simulação do princípio ao fim."""
    parser = argparse.ArgumentParser(
        description="Simula vendas B2C na UE e IVA com erros controlados."
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Seed do gerador aleatório (por defeito: 42).",
    )
    args = parser.parse_args()

    config = read_env()
    database = config["database"]
    rates = load_vat_rates()

    # 1. DDL das tabelas de IVA e view de exceções.
    with mysql_engine(config, with_database=False) as admin_engine:
        execute_sql_file(admin_engine, MODEL_SQL, database=database)

    # 2. Leitura de fact_order_item, simulação e carga.
    with mysql_engine(config, with_database=True) as engine:
        items = load_items_from_mysql(engine)
        print(f"fact_order_item lido: {len(items)} linhas")

        fact_vat, error_log = simulate_vat(items, rates, seed=args.seed)
        print(
            f"Simulação seed={args.seed}: "
            f"{len(fact_vat)} linhas de IVA, "
            f"{len(error_log)} erros injetados"
        )

        _write_table(engine, "dim_country", build_dim_country(rates), database)
        _write_table(engine, "dim_vat_rate", build_dim_vat_rate(rates), database)
        _write_table(engine, "fact_vat", fact_vat, database)
        _write_table(engine, "synthetic_error_log", error_log, database)

        # 3. View de avaliação e resumo.
        execute_sql_file(engine, EVAL_SQL, database=database)
        _print_summary(engine, database)


if __name__ == "__main__":
    main()
