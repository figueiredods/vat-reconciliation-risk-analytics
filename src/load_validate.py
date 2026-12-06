"""Orquestrador da validação de dados.

Sequência: carregar -> validar -> reconciliar -> reportar.

Execução:
    python3 src/load_validate.py
"""

from __future__ import annotations

from load import RAW_DIR, load_all
from report import build_report, write_report
from validate import (
    FINANCIAL_COLUMNS,
    PRIMARY_KEYS,
    count_duplicate_keys,
    count_nulls,
    count_orphans,
    reconcile,
    status_counts,
    top_divergences,
)

# Colunas-chave verificadas quanto a nulos.
KEY_COLUMNS = ["order_id", "customer_id", "price", "freight_value", "payment_value"]


def main() -> None:
    """Executa o pipeline completo e grava ``docs/data_quality.md``."""
    # 1. Carga tipada a partir de data/raw/.
    frames = load_all()

    # 2. Verificações de integridade.
    nulls = {
        f"{name}.{column}": value
        for name, df in frames.items()
        for column, value in count_nulls(df, KEY_COLUMNS).items()
    }
    duplicates = {
        name: count_duplicate_keys(df, PRIMARY_KEYS[name])
        for name, df in frames.items()
    }
    orphans = count_orphans(frames)

    # 3. Reconciliação financeira em cêntimos, com estado do pedido.
    reconciliation = reconcile(frames["items"], frames["payments"], frames["orders"])

    # 4. Relatório.
    counts = status_counts(reconciliation)
    top = top_divergences(reconciliation, n=10)
    report = build_report(nulls, duplicates, orphans, reconciliation, counts, top)
    path = write_report(report)

    # Resumo mínimo no terminal, útil em execução manual.
    print(f"Relatório gravado em {path}")
    print(f"Dados lidos de {RAW_DIR}")
    print(f"Status: {counts}")
    print(f"Pedidos com nulos financeiros: {int(reconciliation['has_financial_null'].sum())}")


if __name__ == "__main__":
    main()
