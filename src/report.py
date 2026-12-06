"""Geração do relatório de qualidade e risco em Markdown.

O relatório é escrito em ``docs/data_quality.md`` e resume:

1. Contagens de nulos, duplicados e chaves órfãs.
2. Distribuição dos pedidos pelas quatro categorias de ``status``.
3. Cruzamento com ``order_status``, destacando estados de risco como
   ``canceled`` e ``unavailable``.
4. Top 10 pedidos com maior divergência absoluta e respetivos valores.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

import pandas as pd

# Raiz do projeto: src/report.py -> duas pastas acima.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORT_PATH = PROJECT_ROOT / "docs" / "data_quality.md"

# Estados de pedido que representam risco operacional/financeiro.
RISK_STATUSES = ("canceled", "unavailable")


def _format_currency(cents: object) -> str:
    """Formata cêntimos como euros legíveis (ex.: ``12.34``).

    Args:
        cents: Valor em cêntimos (pode ser nulo).

    Returns:
        Texto formatado ou ``"—"`` quando o valor não existe.
    """
    if cents is None or pd.isna(cents):
        return "—"
    return f"{(int(cents) / 100):.2f}"


def build_report(
    nulls: Dict[str, int],
    duplicates: Dict[str, int],
    orphans: Dict[str, int],
    reconciliation: pd.DataFrame,
    status_counts: Dict[str, int],
    top: pd.DataFrame,
) -> str:
    """Constrói o conteúdo Markdown completo do relatório.

    Args:
        nulls: Mapa ``coluna -> nulos``.
        duplicates: Mapa ``tabela -> duplicados``.
        orphans: Mapa ``regra -> registos órfãos``.
        reconciliation: Saída de :func:`validate.reconcile`.
        status_counts: Saída de :func:`validate.status_counts`.
        top: Saída de :func:`validate.top_divergences`.

    Returns:
        Relatório em Markdown.
    """
    lines: List[str] = [
        "# Relatório de Qualidade de Dados",
        "",
        "Gerado automaticamente por `src/load_validate.py`.",
        "",
        "## 1. Valores nulos (colunas-chave)",
        "",
        "| Coluna | Nulos |",
        "| --- | ---: |",
    ]
    for key, value in nulls.items():
        lines.append(f"| {key} | {value} |")

    lines += [
        "",
        "## 2. Duplicados (chaves primárias)",
        "",
        "| Tabela | Duplicados |",
        "| --- | ---: |",
    ]
    for key, value in duplicates.items():
        lines.append(f"| {key} | {value} |")

    lines += [
        "",
        "## 3. Chaves órfãs",
        "",
        "| Regra | Registos |",
        "| --- | ---: |",
    ]
    for key, value in orphans.items():
        lines.append(f"| {key} | {value} |")

    lines += [
        "",
        "## 4. Reconciliação por status",
        "",
        "| Status | Pedidos |",
        "| --- | ---: |",
    ]
    for status, value in status_counts.items():
        lines.append(f"| {status} | {value} |")

    # Cruzamento com o estado do pedido. Destacamos canceled/unavailable.
    lines += [
        "",
        "## 5. Cruzamento com `order_status`",
        "",
    ]
    if "order_status" in reconciliation.columns:
        cross = (
            reconciliation.groupby("order_status", observed=True)
            .size()
            .reset_index(name="pedidos")
            .sort_values("pedidos", ascending=False)
        )
        lines += [
            "| order_status | Pedidos | Nota |",
            "| --- | ---: | --- |",
        ]
        for _, row in cross.iterrows():
            note = "**risco**" if row["order_status"] in RISK_STATUSES else ""
            lines.append(f"| {row['order_status']} | {int(row['pedidos'])} | {note} |")
        lines += ["", "Estados `canceled` e `unavailable` assinalados como risco."]
    else:
        lines.append("`order_status` não disponível nesta execução.")

    # Top 10 por diferença absoluta, apenas onde a diferença é calculável.
    lines += [
        "",
        "## 6. Top 10 pedidos por |diferença|",
        "",
        "| # | order_id | Pagamentos (€) | Itens (€) | Diferença (€) | Status |",
        "| ---: | --- | ---: | ---: | ---: | --- |",
    ]
    ranked = top[top["difference_cents"].notna()]
    if ranked.empty:
        lines.append("| — | Nenhuma divergência calculável | — | — | — | — |")
    else:
        for position, (_, row) in enumerate(ranked.iterrows(), start=1):
            lines.append(
                "| {pos} | `{oid}` | {pay} | {items} | {diff} | {status} |".format(
                    pos=position,
                    oid=row["order_id"],
                    pay=_format_currency(row["payment_total_cents"]),
                    items=_format_currency(row["items_total_cents"]),
                    diff=_format_currency(row["difference_cents"]),
                    status=row["status"],
                )
            )

    lines.append("")
    return "\n".join(lines)


def write_report(content: str, path: Path = REPORT_PATH) -> Path:
    """Grava o relatório, criando a pasta ``docs/`` se necessário.

    Args:
        content: Markdown a gravar.
        path: Caminho de destino.

    Returns:
        Caminho onde o relatório foi escrito.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path
