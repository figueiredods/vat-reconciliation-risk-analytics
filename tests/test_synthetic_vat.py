"""Testes do simulador de IVA da UE.

Cobrem os pontos exigidos pela auditoria:

* determinismo com a mesma seed;
* taxas de erro injetadas próximas dos alvos (±0,5 pp);
* caso matemático exato de 123,00 € a 23 %;
* preservação do número de linhas de ``fact_order_item``.
"""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import pandas as pd

from synthetic_vat import (
    COUNTRIES,
    ERROR_RATE_TARGETS,
    assign_customer_countries,
    load_vat_rates,
    simulate_vat,
    vat_cents,
)


def make_items(n: int) -> pd.DataFrame:
    """Cria ``n`` linhas de item em memória, incluindo uma categoria de livros."""
    return pd.DataFrame(
        {
            "order_id": pd.Series([f"o{i:06d}" for i in range(n)], dtype="string"),
            "order_item_id": pd.Series(np.ones(n, dtype="int64")),
            "gross_cents": pd.Series(np.arange(n, dtype="int64") + 100),
            "reference_country_code": pd.Series(
                [COUNTRIES[i % len(COUNTRIES)] for i in range(n)],
                dtype="string",
            ),
            "category_name": pd.Series(
                ["livros_interesse_geral"] * n, dtype="string"
            ),
            "category_name_english": pd.Series(
                ["books_general_interest"] * n, dtype="string"
            ),
        }
    )


def test_seed_42_is_deterministic() -> None:
    """A mesma seed tem de produzir o mesmo país por cliente e o mesmo output."""
    rates = load_vat_rates()
    items = make_items(500)

    customers_a = assign_customer_countries(
        [f"c{i}" for i in range(100)], seed=42
    )
    customers_b = assign_customer_countries(
        [f"c{i}" for i in range(100)], seed=42
    )
    pd.testing.assert_frame_equal(customers_a, customers_b)

    facts_a, errors_a = simulate_vat(items, rates, seed=42)
    facts_b, errors_b = simulate_vat(items, rates, seed=42)

    pd.testing.assert_frame_equal(facts_a, facts_b)
    pd.testing.assert_frame_equal(errors_a, errors_b)


def test_injected_error_rates_within_half_point() -> None:
    """As proporções de cada erro ficam a menos de 0,5 pp do alvo."""
    rates = load_vat_rates()
    # 20 mil linhas dão estabilidade suficiente para comparar com ±0,5 pp.
    items = make_items(20_000)

    _, errors = simulate_vat(items, rates, seed=42)
    counts = errors["error_type"].value_counts()
    total = len(items)

    for error_type, target in ERROR_RATE_TARGETS.items():
        observed = int(counts.get(error_type, 0)) / total
        assert abs(observed - target) <= 0.005, (
            f"{error_type}: observado {observed:.4%}, alvo {target:.2%}"
        )


def test_exact_vat_math_123_at_23_percent() -> None:
    """123,00 € a 23 % deve dar exatamente 23,00 € de IVA e 100,00 € líquidos."""
    gross_cents = 12300

    vat = vat_cents(gross_cents, Decimal("23"))

    assert vat == 2300
    assert gross_cents - vat == 10000


def test_fact_rows_are_preserved() -> None:
    """A tabela de IVA mantém uma linha por item e só colunas observáveis."""
    rates = load_vat_rates()
    items = make_items(2_000)

    facts, errors = simulate_vat(items, rates, seed=42)

    assert len(facts) == len(items)
    assert facts[["order_id", "order_item_id"]].duplicated().sum() == 0
    assert set(facts.columns) == {
        "order_id",
        "order_item_id",
        "gross_cents",
        "declared_country_code",
        "declared_vat_cents",
        "is_synthetic",
    }
    # A verdade de base fica no log, não na tabela observável.
    assert "expected_vat_cents" not in facts.columns
    assert "injected_error" not in facts.columns
    assert {"true_country_code", "expected_vat_cents"}.issubset(errors.columns)
