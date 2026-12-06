"""Exporta as tabelas e views de apoio ao Power BI para um único Excel.

Gera ``data/powerbi_export/modelo_vat.xlsx`` com uma aba por objeto, na ordem
usada pelo modelo (dimensões, factos e views).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from sqlalchemy import text

from db import mysql_engine, read_env

TABELAS = [
    "dim_date",
    "dim_customer",
    "dim_product",
    "dim_country",
    "fact_order_item",
    "v_order_reconciliation",
    "v_vat_exceptions",
    "v_detection_matrix",
]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = PROJECT_ROOT / "data" / "powerbi_export" / "modelo_vat.xlsx"


def main() -> None:
    env = read_env()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with mysql_engine(env) as engine, pd.ExcelWriter(OUTPUT, engine="openpyxl") as writer:
        with engine.connect() as conn:
            for nome in TABELAS:
                df = pd.read_sql(text(f"SELECT * FROM `{env['database']}`.`{nome}`"), conn)
                df.to_excel(writer, sheet_name=nome[:31], index=False)
                print(f"{nome}: {len(df)} linhas, {len(df.columns)} colunas")
    print(f"Ficheiro criado: {OUTPUT}")


if __name__ == "__main__":
    main()
