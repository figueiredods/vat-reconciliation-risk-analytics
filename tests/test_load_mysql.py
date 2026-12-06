"""Testes da camada de carga MySQL.

Cobrem:

* :func:`transform.build_facts` — preservação exata do número de linhas nos
  merges m:1 e conversão monetária em ``Decimal`` exato.
* :func:`load_mysql.split_sql_statements` — divisão de ficheiros SQL com
  remoção de comentários e instruções vazias.
"""

from __future__ import annotations

from decimal import Decimal

import pandas as pd

from load_mysql import split_sql_statements
from transform import build_facts


def make_raw() -> dict[str, pd.DataFrame]:
    """Constrói um conjunto mínimo de CSVs em memória.

    Os valores monetários são texto, tal como ``load_raw_csvs`` os entrega,
    para provar que a conversão para ``Decimal`` é exata.
    """
    orders = pd.DataFrame(
        {
            "order_id": pd.Series(["o1", "o2"], dtype="string"),
            "customer_id": pd.Series(["c1", "c2"], dtype="string"),
            "order_status": pd.Series(["delivered", "canceled"], dtype="string"),
            "order_purchase_timestamp": pd.Series(
                ["2018-01-01 10:00:00", "2018-01-02 11:00:00"],
                dtype="string",
            ),
        }
    )
    items = pd.DataFrame(
        {
            "order_id": pd.Series(["o1", "o1", "o2"], dtype="string"),
            "order_item_id": pd.Series([1, 2, 1], dtype="int64"),
            "product_id": pd.Series(["p1", "p2", "p1"], dtype="string"),
            "seller_id": pd.Series(["s1", "s1", "s2"], dtype="string"),
            "price": pd.Series(["10.10", "0.01", "20.00"], dtype="string"),
            "freight_value": pd.Series(["1.90", "0.00", "2.50"], dtype="string"),
        }
    )
    payments = pd.DataFrame(
        {
            "order_id": pd.Series(["o1", "o1", "o2"], dtype="string"),
            "payment_sequential": pd.Series([1, 2, 1], dtype="int64"),
            "payment_type": pd.Series(
                ["credit_card", "voucher", "credit_card"], dtype="string"
            ),
            "payment_installments": pd.Series([1, 1, 2], dtype="Int64"),
            "payment_value": pd.Series(["6.00", "6.00", "22.50"], dtype="string"),
        }
    )
    return {"orders": orders, "items": items, "payments": payments}


def test_build_facts_preserves_rows_and_exact_decimals() -> None:
    """O merge m:1 não pode alterar a contagem de linhas nem arredondar euros."""
    raw = make_raw()

    facts = build_facts(raw)

    # Preservação exata do grão: 3 itens e 3 pagamentos.
    assert len(facts["fact_order_item"]) == len(raw["items"])
    assert len(facts["fact_payment"]) == len(raw["payments"])

    # Valores exatos, sem passar por float (10.10 tem representação binária
    # infinita e seria o primeiro a mostrar imprecisão).
    item_prices = list(facts["fact_order_item"]["price"])
    assert item_prices[:2] == [Decimal("10.10"), Decimal("0.01")]

    payment_values = list(facts["fact_payment"]["payment_value"])
    assert payment_values[:2] == [Decimal("6.00"), Decimal("6.00")]

    # O lookup de orders traz customer_id e date_key para as duas linhas de o1.
    o1 = facts["fact_order_item"].query("order_id == 'o1'")
    assert set(o1["customer_id"]) == {"c1"}
    assert set(o1["date_key"]) == {20180101}

    # order_item_id e date_key permanecem inteiros.
    assert int(facts["fact_order_item"].iloc[0]["order_item_id"]) == 1
    assert int(facts["fact_order_item"].iloc[0]["date_key"]) == 20180101


def test_split_sql_statements_ignores_comments_and_empties() -> None:
    """Comentários ``--`` não podem chegar ao driver; ``;`` separa instruções."""
    sql = """
-- comentário de topo
CREATE TABLE a (id INT);

SELECT 'PASS' AS result;

-- comentário no meio
SELECT 1;
"""

    statements = split_sql_statements(sql)

    assert len(statements) == 3
    assert statements[0].startswith("CREATE TABLE")
    assert statements[1].startswith("SELECT 'PASS'")
    assert statements[2].startswith("SELECT 1")
    assert all(not statement.startswith("--") for statement in statements)


def test_split_sql_statements_keeps_semicolon_inside_literal() -> None:
    """Um ``;`` dentro de um literal não pode separar instruções."""
    sql = "CREATE TABLE a (id INT COMMENT 'texto; com ponto e vírgula');\nSELECT 1;"

    statements = split_sql_statements(sql)

    assert len(statements) == 2
    assert statements[0].endswith("ponto e vírgula')")
    assert statements[1] == "SELECT 1"
