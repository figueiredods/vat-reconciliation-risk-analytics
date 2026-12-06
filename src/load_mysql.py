"""Carga do star schema de risco de IVA para MySQL.

Pipeline:
    1. Executa o DDL de ``sql/01_schema.sql`` (recria tabelas e view).
    2. Transforma os CSVs de ``data/raw/`` em dimensões e fatos.
    3. Carrega em lotes de 5000 linhas com SQLAlchemy + PyMySQL.
    4. Cria a view ``v_order_reconciliation`` e verifica contagens.

Idempotência: o DDL apaga tabelas e view antes de as recriar, por isso o
processo pode correr repetidamente sem duplicar dados.

Configuração: variáveis lidas de ``.env`` (ver ``.env.example``):
DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Dict, List
from urllib.parse import quote_plus

import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_ROOT / "data" / "raw"
SQL_DIR = PROJECT_ROOT / "sql"
SCHEMA_FILE = SQL_DIR / "01_schema.sql"
QUALITY_FILE = SQL_DIR / "03_quality_checks.sql"

# Tamanho do lote: equilibra memória e número de round-trips ao servidor.
CHUNK_SIZE = 5000

# Carrega o .env da raiz do projeto sem sobrescrever variáveis já definidas
# no ambiente (útil para CI ou para passar a password de forma segura).
load_dotenv(PROJECT_ROOT / ".env", override=False)


def read_env() -> Dict[str, str]:
    """Lê a configuração da base de dados a partir do ambiente.

    Returns:
        Dicionário com host, port, user, password e database.
    """
    import os

    return {
        "host": os.getenv("DB_HOST", "127.0.0.1"),
        "port": os.getenv("DB_PORT", "3306"),
        "user": os.getenv("DB_USER", "root"),
        "password": os.getenv("DB_PASSWORD", ""),
        "database": os.getenv("DB_NAME", "vat_risk_analytics"),
    }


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


def split_sql_statements(sql: str) -> List[str]:
    """Divide um ficheiro SQL em instruções executáveis.

    Remove comentários de linha (``--``) e separa por ``;``. O DDL deste
    projeto não contém ``;`` dentro de literais, por isso a divisão é segura.

    Args:
        sql: Conteúdo do ficheiro.

    Returns:
        Lista de instruções não vazias.
    """
    without_comments = "\n".join(
        line for line in sql.splitlines() if not line.strip().startswith("--")
    )
    return [stmt.strip() for stmt in without_comments.split(";") if stmt.strip()]


def execute_sql_file(engine: Engine, path: Path) -> None:
    """Executa todas as instruções de um ficheiro SQL.

    Usa uma única ligação para que ``USE vat_risk_analytics`` se mantenha
    válido entre instruções.

    Args:
        engine: Engine SQLAlchemy.
        path: Ficheiro SQL a executar.
    """
    statements = split_sql_statements(path.read_text(encoding="utf-8"))
    with engine.connect() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)
        connection.commit()


def _nullable_int(series: pd.Series) -> pd.Series:
    """Converte uma série para inteiros Python ou ``None``.

    Necessário para colunas INT que podem ser nulas (ex.: ``date_key``):
    ``pandas.NA`` não é aceite pelo driver MySQL, mas ``None`` é.

    Args:
        series: Série numérica possivelmente com nulos.

    Returns:
        Série de objetos com ``int`` ou ``None``.
    """
    return series.map(lambda value: None if pd.isna(value) else int(value))


def _clean_text(df: pd.DataFrame) -> pd.DataFrame:
    """Substitui ``NaN`` por ``None`` em colunas de texto.

    Args:
        df: DataFrame a limpar.

    Returns:
        Cópia com nulos convertidos em ``None``.
    """
    return df.astype(object).where(pd.notna(df), None)


def build_dim_date(orders: pd.DataFrame) -> pd.DataFrame:
    """Constrói a dimensão de calendário a partir das datas de compra.

    Gera uma linha por dia entre a primeira e a última compra, não apenas
    pelos dias existentes, para que o Power BI possa mostrar períodos sem
    vendas sem falhas na relação temporal.

    Args:
        orders: DataFrame com ``order_purchase_timestamp``.

    Returns:
        DataFrame pronto para a tabela ``dim_date``.
    """
    purchases = pd.to_datetime(orders["order_purchase_timestamp"])
    start = purchases.min().normalize()
    end = purchases.max().normalize()
    full_dates = pd.date_range(start=start, end=end, freq="D")

    frame = pd.DataFrame({"full_date": full_dates})
    frame["date_key"] = frame["full_date"].dt.strftime("%Y%m%d").astype(int)
    frame["year_number"] = frame["full_date"].dt.year
    frame["quarter_number"] = frame["full_date"].dt.quarter
    frame["month_number"] = frame["full_date"].dt.month
    frame["month_name"] = frame["full_date"].dt.month_name()
    frame["day_number"] = frame["full_date"].dt.day
    frame["weekday_number"] = frame["full_date"].dt.weekday + 1
    frame["weekday_name"] = frame["full_date"].dt.day_name()
    frame["is_weekend"] = (frame["weekday_number"] >= 6).astype(int)

    return frame[
        [
            "date_key",
            "full_date",
            "year_number",
            "quarter_number",
            "month_number",
            "month_name",
            "day_number",
            "weekday_number",
            "weekday_name",
            "is_weekend",
        ]
    ]


def build_dimensions(
    raw: Dict[str, pd.DataFrame],
) -> Dict[str, pd.DataFrame]:
    """Constrói as dimensões de data, cliente e produto.

    Args:
        raw: Dicionário com os CSVs brutos já lidos.

    Returns:
        Dicionário ``tabela -> DataFrame``.
    """
    customers = pd.DataFrame(
        {
            "customer_id": raw["customers"]["customer_id"],
            "customer_unique_id": raw["customers"]["customer_unique_id"],
            "zip_code_prefix": raw["customers"]["customer_zip_code_prefix"],
            "city": raw["customers"]["customer_city"],
            "state": raw["customers"]["customer_state"],
        }
    )

    # A tradução é lida com utf-8-sig porque o CSV tem BOM no primeiro campo.
    translation = pd.read_csv(
        RAW_DIR / "product_category_name_translation.csv",
        encoding="utf-8-sig",
        dtype={"product_category_name": "string",
               "product_category_name_english": "string"},
    )

    products = raw["products"].merge(
        translation,
        left_on="product_category_name",
        right_on="product_category_name",
        how="left",
    )
    dim_product = pd.DataFrame(
        {
            "product_id": products["product_id"],
            "category_name": products["product_category_name"],
            "category_name_english": products["product_category_name_english"],
            "weight_g": _nullable_int(products["product_weight_g"]),
            "length_cm": _nullable_int(products["product_length_cm"]),
            "height_cm": _nullable_int(products["product_height_cm"]),
            "width_cm": _nullable_int(products["product_width_cm"]),
        }
    )

    return {
        "dim_date": build_dim_date(raw["orders"]),
        "dim_customer": _clean_text(customers),
        "dim_product": _clean_text(dim_product),
    }


def build_facts(
    raw: Dict[str, pd.DataFrame],
) -> Dict[str, pd.DataFrame]:
    """Constrói os fatos de itens e pagamentos ao grão correto.

    O ``customer_id`` e o ``date_key`` não existem nos CSVs de itens e
    pagamentos: vêm de ``orders`` por ``order_id``. Esta junção é 1:1 (orders
    tem uma linha por pedido), por isso não introduz fan-out.

    Args:
        raw: Dicionário com os CSVs brutos já lidos.

    Returns:
        Dicionário ``tabela -> DataFrame``.
    """
    orders = raw["orders"].copy()
    orders["purchase_date"] = pd.to_datetime(orders["order_purchase_timestamp"])
    orders["date_key"] = orders["purchase_date"].dt.strftime("%Y%m%d").astype(int)
    order_lookup = orders[["order_id", "customer_id", "date_key"]]

    # Itens: conserva o grão (order_id, order_item_id).
    items = raw["items"].merge(order_lookup, on="order_id", how="left")
    fact_order_item = pd.DataFrame(
        {
            "order_id": items["order_id"],
            "order_item_id": _nullable_int(items["order_item_id"]),
            "product_id": items["product_id"],
            "customer_id": items["customer_id"],
            "seller_id": items["seller_id"],
            "date_key": _nullable_int(items["date_key"]),
            "price": items["price"],
            "freight_value": items["freight_value"],
        }
    )

    # Pagamentos: conserva o grão (order_id, payment_sequential).
    payments = raw["payments"].merge(order_lookup, on="order_id", how="left")
    fact_payment = pd.DataFrame(
        {
            "order_id": payments["order_id"],
            "payment_sequential": _nullable_int(payments["payment_sequential"]),
            "payment_type": payments["payment_type"],
            "installments": _nullable_int(payments["payment_installments"]),
            "payment_value": payments["payment_value"],
            "date_key": _nullable_int(payments["date_key"]),
        }
    )

    return {
        "fact_order_item": _clean_text(fact_order_item),
        "fact_payment": _clean_text(fact_payment),
    }


def load_raw_csvs() -> Dict[str, pd.DataFrame]:
    """Lê os CSVs necessários ao schema, com tipos explícitos.

    Returns:
        Dicionário ``nome -> DataFrame`` para orders, customers, products,
        items e payments.
    """
    return {
        "orders": pd.read_csv(
            RAW_DIR / "olist_orders_dataset.csv",
            usecols=[
                "order_id",
                "customer_id",
                "order_purchase_timestamp",
            ],
            dtype={
                "order_id": "string",
                "customer_id": "string",
                "order_purchase_timestamp": "string",
            },
        ),
        "customers": pd.read_csv(
            RAW_DIR / "olist_customers_dataset.csv",
            usecols=[
                "customer_id",
                "customer_unique_id",
                "customer_zip_code_prefix",
                "customer_city",
                "customer_state",
            ],
            dtype={
                "customer_id": "string",
                "customer_unique_id": "string",
                "customer_zip_code_prefix": "string",
                "customer_city": "string",
                "customer_state": "string",
            },
        ),
        "products": pd.read_csv(
            RAW_DIR / "olist_products_dataset.csv",
            usecols=[
                "product_id",
                "product_category_name",
                "product_weight_g",
                "product_length_cm",
                "product_height_cm",
                "product_width_cm",
            ],
            dtype={"product_id": "string", "product_category_name": "string"},
        ),
        "items": pd.read_csv(
            RAW_DIR / "olist_order_items_dataset.csv",
            usecols=[
                "order_id",
                "order_item_id",
                "product_id",
                "seller_id",
                "price",
                "freight_value",
            ],
            dtype={
                "order_id": "string",
                "order_item_id": "int64",
                "product_id": "string",
                "seller_id": "string",
                "price": "float64",
                "freight_value": "float64",
            },
        ),
        "payments": pd.read_csv(
            RAW_DIR / "olist_order_payments_dataset.csv",
            usecols=[
                "order_id",
                "payment_sequential",
                "payment_type",
                "payment_installments",
                "payment_value",
            ],
            dtype={
                "order_id": "string",
                "payment_sequential": "int64",
                "payment_type": "string",
                "payment_installments": "int64",
                "payment_value": "float64",
            },
        ),
    }


def write_table(engine: Engine, table: str, df: pd.DataFrame, database: str) -> None:
    """Escreve um DataFrame numa tabela em lotes, acrescentando linhas.

    A tabela já existe (criada pelo DDL) e está vazia; ``if_exists='append'``
    apenas insere. O schema é qualificado porque o engine pode não ter base de
    dados predefinida.

    Args:
        engine: Engine SQLAlchemy.
        table: Nome da tabela.
        df: Dados a inserir.
        database: Nome da base de dados.
    """
    df.to_sql(
        table,
        con=engine,
        schema=database,
        if_exists="append",
        index=False,
        chunksize=CHUNK_SIZE,
        method="multi",
    )


def verify_load(engine: Engine, database: str) -> None:
    """Imprime contagens e a distribuição de status da view.

    Args:
        engine: Engine SQLAlchemy.
        database: Nome da base de dados.
    """
    with engine.connect() as connection:
        connection.exec_driver_sql(f"USE {database}")
        for table in [
            "dim_date",
            "dim_customer",
            "dim_product",
            "fact_order_item",
            "fact_payment",
        ]:
            total = connection.execute(
                text(f"SELECT COUNT(*) FROM {table}")
            ).scalar_one()
            print(f"{table}: {total} linhas")

        print("Status na view v_order_reconciliation:")
        rows = connection.execute(
            text(
                "SELECT status, COUNT(*) AS total "
                "FROM v_order_reconciliation GROUP BY status ORDER BY status"
            )
        )
        for status, total in rows:
            print(f"  {status}: {total}")


def main() -> None:
    """Executa DDL, carga em lotes e verificação final."""
    parser = argparse.ArgumentParser(description="Carrega o star schema para MySQL.")
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="Recria tabelas e view antes da carga (comportamento por defeito).",
    )
    parser.parse_args()

    config = read_env()

    # 1. DDL: recria a base, as tabelas e os índices.
    admin_engine = build_engine(config, with_database=False)
    execute_sql_file(admin_engine, SCHEMA_FILE)

    # 2. Transformação.
    raw = load_raw_csvs()
    dimensions = build_dimensions(raw)
    facts = build_facts(raw)

    # 3. Carga: dimensões primeiro para satisfazer as chaves estrangeiras.
    engine = build_engine(config, with_database=True)
    for table, frame in {**dimensions, **facts}.items():
        write_table(engine, table, frame, config["database"])
        print(f"{table}: {len(frame)} linhas carregadas")

    # 4. View de reconciliação e verificação.
    execute_sql_file(build_engine(config, with_database=False), QUALITY_FILE)
    verify_load(engine, config["database"])


if __name__ == "__main__":
    main()
