"""Testes da validação e reconciliação financeira.

Cobrem a comparação em cêntimos, as quatro categorias de ``status``, a soma de
múltiplos pagamentos, subpagamentos, ordenação do Top 10 e as verificações de
integridade (nulos, duplicados e órfãos).
"""

from __future__ import annotations

import pandas as pd
import pytest

from validate import (
    count_duplicate_keys,
    count_nulls,
    count_orphans,
    reconcile,
    top_divergences,
)

# ---------------------------------------------------------------------------
# Helpers: DataFrames mínimos com os mesmos tipos usados em produção.
# ---------------------------------------------------------------------------


def make_items(rows: list[tuple[str, float, float]]) -> pd.DataFrame:
    """Constrói um DataFrame de itens a partir de ``(order_id, price, freight)``."""
    return pd.DataFrame(
        {
            "order_id": pd.Series([r[0] for r in rows], dtype="string"),
            "price": pd.Series([r[1] for r in rows], dtype="float64"),
            "freight_value": pd.Series([r[2] for r in rows], dtype="float64"),
        }
    )


def make_payments(rows: list[tuple[str, float]]) -> pd.DataFrame:
    """Constrói um DataFrame de pagamentos a partir de ``(order_id, value)``."""
    return pd.DataFrame(
        {
            "order_id": pd.Series([r[0] for r in rows], dtype="string"),
            "payment_value": pd.Series([r[1] for r in rows], dtype="float64"),
        }
    )


def status_of(result: pd.DataFrame, order_id: str) -> str:
    """Devolve o ``status`` de um pedido no resultado da reconciliação."""
    row = result.set_index("order_id").loc[order_id]
    return str(row["status"])


# ---------------------------------------------------------------------------
# Reconciliação: tolerância e divergência.
# ---------------------------------------------------------------------------


def test_exact_and_within_tolerance_pass() -> None:
    """Pedidos exatos ou dentro de 1 cêntimo devem ficar ``ok``."""
    items = make_items([("A", 100.00, 10.00), ("B", 50.00, 5.00)])
    payments = make_payments([("A", 110.00), ("B", 55.01)])

    result = reconcile(items, payments)

    assert status_of(result, "A") == "ok"
    assert status_of(result, "B") == "ok"


def test_difference_above_tolerance_is_flagged() -> None:
    """Diferença de 2 cêntimos deve ser ``divergent``."""
    items = make_items([("C", 100.00, 10.00)])
    payments = make_payments([("C", 110.02)])

    result = reconcile(items, payments)

    assert status_of(result, "C") == "divergent"
    assert int(result.loc[0, "difference_cents"]) == 2


def test_float_boundary_100_01_vs_100_00_is_ok() -> None:
    """A fronteira real de float: 100.01 - 100.00 deve ser exatamente 1 cêntimo.

    Em vírgula flutuante a diferença é ~0.010000000000005, que ultrapassaria uma
    tolerância de 0.01. Em cêntimos é 1 e deve passar.
    """
    items = make_items([("D", 100.00, 0.00)])
    payments = make_payments([("D", 100.01)])

    result = reconcile(items, payments)

    assert status_of(result, "D") == "ok"
    assert int(result.loc[0, "difference_cents"]) == 1


# ---------------------------------------------------------------------------
# Reconciliação: ausências não mascaradas.
# ---------------------------------------------------------------------------


def test_missing_payment_is_classified_and_kept_null() -> None:
    """Pedido só com itens -> ``missing_payment`` e total pago nulo."""
    items = make_items([("E", 20.00, 2.00)])
    payments = make_payments([])

    result = reconcile(items, payments)
    row = result.set_index("order_id").loc["E"]

    assert str(row["status"]) == "missing_payment"
    assert pd.isna(row["payment_total_cents"])
    assert int(row["items_total_cents"]) == 2200


def test_missing_items_is_classified_and_kept_null() -> None:
    """Pedido só com pagamentos -> ``missing_items`` e total de itens nulo."""
    items = make_items([])
    payments = make_payments([("F", 30.00)])

    result = reconcile(items, payments)
    row = result.set_index("order_id").loc["F"]

    assert str(row["status"]) == "missing_items"
    assert pd.isna(row["items_total_cents"])
    assert int(row["payment_total_cents"]) == 3000


# ---------------------------------------------------------------------------
# Reconciliação: somas e sinal.
# ---------------------------------------------------------------------------


def test_multiple_payments_are_summed() -> None:
    """Dois pagamentos do mesmo pedido (ex.: cartão + voucher) são somados."""
    items = make_items([("G", 80.00, 10.00), ("G", 10.00, 0.00)])
    payments = make_payments([("G", 50.00), ("G", 50.00)])

    result = reconcile(items, payments)
    row = result.set_index("order_id").loc["G"]

    assert int(row["payment_total_cents"]) == 10000
    assert int(row["items_total_cents"]) == 10000
    assert str(row["status"]) == "ok"


def test_underpayment_has_negative_difference() -> None:
    """Subpagamento deve ser ``divergent`` com diferença negativa."""
    items = make_items([("H", 100.00, 0.00)])
    payments = make_payments([("H", 90.00)])

    result = reconcile(items, payments)
    row = result.set_index("order_id").loc["H"]

    assert str(row["status"]) == "divergent"
    assert int(row["difference_cents"]) == -1000


# ---------------------------------------------------------------------------
# Top 10.
# ---------------------------------------------------------------------------


def test_top_divergences_ordering() -> None:
    """Top deve vir ordenado por diferença absoluta decrescente."""
    items = make_items([("I", 100.00, 0.00), ("J", 100.00, 0.00), ("K", 100.00, 0.00)])
    payments = make_payments([("I", 100.50), ("J", 150.00), ("K", 100.00)])

    result = reconcile(items, payments)
    top = top_divergences(result, n=10)

    assert list(top["order_id"]) == ["J", "I", "K"]
    assert list(top["difference_cents"].astype("Int64")) == [5000, 50, 0]


# ---------------------------------------------------------------------------
# Verificações de integridade.
# ---------------------------------------------------------------------------


def test_count_nulls_counts_per_column() -> None:
    """Conta nulos apenas em colunas existentes."""
    df = pd.DataFrame(
        {
            "order_id": ["1", None, "3"],
            "price": [10.0, 20.0, None],
        }
    )

    result = count_nulls(df, ["order_id", "price", "inexistente"])

    assert result == {"order_id": 1, "price": 1}


def test_count_duplicate_keys_uses_composite_key() -> None:
    """Duplicados são contados pela chave primária composta."""
    df = pd.DataFrame(
        {
            "order_id": ["1", "1", "2"],
            "order_item_id": [1, 1, 1],
        }
    )

    assert count_duplicate_keys(df, ["order_id", "order_item_id"]) == 1


def test_count_orphans_detects_all_three_rules() -> None:
    """Deteta itens/pagamentos sem pedido e pedidos sem cliente."""
    frames = {
        "orders": pd.DataFrame(
            {
                "order_id": pd.Series(["o1", "o2"], dtype="string"),
                "customer_id": pd.Series(["c1", "missing"], dtype="string"),
            }
        ),
        "items": pd.DataFrame(
            {"order_id": pd.Series(["o1", "o3"], dtype="string")}
        ),
        "payments": pd.DataFrame(
            {"order_id": pd.Series(["o2", "o4"], dtype="string")}
        ),
        "customers": pd.DataFrame(
            {"customer_id": pd.Series(["c1"], dtype="string")}
        ),
    }

    result = count_orphans(frames)

    assert result == {
        "itens sem pedido em orders": 1,
        "pagamentos sem pedido em orders": 1,
        "pedidos sem cliente em customers": 1,
    }
