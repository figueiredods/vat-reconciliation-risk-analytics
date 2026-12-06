"""Validação de integridade e reconciliação financeira dos dados Olist.

Regras de negócio implementadas:

* **Nulos**: identificadores e valores financeiros não podem faltar.
* **Duplicados**: a chave primária de cada tabela é:
  ``orders.order_id``, ``items.(order_id, order_item_id)``,
  ``payments.(order_id, payment_sequential)`` e ``customers.customer_id``.
* **Chaves órfãs**: itens e pagamentos têm de apontar para um pedido existente;
  pedidos têm de apontar para um cliente existente.
* **Reconciliação**: o total pago tem de coincidir com o total faturado
  (soma de ``price + freight_value`` por pedido), com tolerância de 1 cêntimo.

Precisão financeira: todos os valores são convertidos para **cêntimos
inteiros** antes de comparar. Comparar ``float`` diretamente é perigoso —
``100.01 - 100.00`` dá ``0.010000000000005115`` em vírgula flutuante e seria
falsamente classificado como divergente. Em cêntimos, a diferença é exatamente
``1`` e cabe na tolerância.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional

import numpy as np
import pandas as pd

# Tolerância máxima aceitável em cêntimos (1 cêntimo = 0.01 €).
TOLERANCE_CENTS = 1

# Colunas financeiras que nunca devem conter nulos.
FINANCIAL_COLUMNS = ["price", "freight_value", "payment_value"]

# Chaves primárias usadas na deteção de duplicados.
PRIMARY_KEYS: Dict[str, List[str]] = {
    "orders": ["order_id"],
    "items": ["order_id", "order_item_id"],
    "payments": ["order_id", "payment_sequential"],
    "customers": ["customer_id"],
}


def to_cents(series: pd.Series) -> pd.Series:
    """Converte uma série monetária (euros) em cêntimos inteiros.

    Usa arredondamento antes da conversão para eliminar o ruído binário do
    ``float``. Valores nulos permanecem nulos (tipo inteiro extensível), para
    que a ausência de dados não seja confundida com zero.

    Args:
        series: Série de valores em euros.

    Returns:
        Série de cêntimos como ``Int64`` (inteiro com suporte a nulos).
    """
    return (series * 100).round().astype("Int64")


def count_nulls(df: pd.DataFrame, columns: Iterable[str]) -> Dict[str, int]:
    """Conta valores ausentes por coluna.

    Args:
        df: Tabela a inspecionar.
        columns: Colunas a verificar (as inexistentes são ignoradas).

    Returns:
        Mapa ``coluna -> número de nulos``.
    """
    return {
        column: int(df[column].isna().sum())
        for column in columns
        if column in df.columns
    }


def count_duplicate_keys(df: pd.DataFrame, keys: List[str]) -> int:
    """Conta linhas duplicadas segundo a chave primária indicada.

    Args:
        df: Tabela a inspecionar.
        keys: Colunas que formam a chave primária.

    Returns:
        Número de linhas duplicadas (mantendo a primeira ocorrência).
    """
    present = [key for key in keys if key in df.columns]
    if not present:
        return 0
    return int(df.duplicated(subset=present).sum())


def count_orphans(frames: Dict[str, pd.DataFrame]) -> Dict[str, int]:
    """Conta registos cuja chave estrangeira não existe na tabela pai.

    Args:
        frames: Dicionário com ``orders``, ``items``, ``payments`` e
            ``customers``.

    Returns:
        Mapa descritivo -> número de registos órfãos.
    """
    orders = frames["orders"]
    valid_orders = set(orders["order_id"])
    valid_customers = set(frames["customers"]["customer_id"])

    return {
        "itens sem pedido em orders": int(
            (~frames["items"]["order_id"].isin(valid_orders)).sum()
        ),
        "pagamentos sem pedido em orders": int(
            (~frames["payments"]["order_id"].isin(valid_orders)).sum()
        ),
        "pedidos sem cliente em customers": int(
            (~orders["customer_id"].isin(valid_customers)).sum()
        ),
    }


def reconcile(
    items: pd.DataFrame,
    payments: pd.DataFrame,
    orders: Optional[pd.DataFrame] = None,
    tolerance_cents: int = TOLERANCE_CENTS,
) -> pd.DataFrame:
    """Reconcilia pagamentos com o total faturado por pedido.

    Regras de classificação da coluna ``status``:

    * ``missing_payment`` — o pedido tem itens mas nenhum pagamento registado.
    * ``missing_items`` — o pedido tem pagamentos mas nenhum item registado.
    * ``divergent`` — ambos existem e |diferença| excede ``tolerance_cents``.
    * ``ok`` — ambos existem e a diferença está dentro da tolerância.

    A classificação é feita **antes** de qualquer preenchimento de zeros: as
    ausências são detetadas por ``isna()`` no resultado do merge, para não
    confundir "não existe" com "vale zero". As colunas financeiras mantêm
    nulos onde não há dados e a coluna ``has_financial_null`` assinala-os.

    Args:
        items: DataFrame com ``order_id``, ``price`` e ``freight_value``.
        payments: DataFrame com ``order_id`` e ``payment_value``.
        orders: Opcional; se fornecido, junta ``order_status`` ao resultado.
        tolerance_cents: Tolerância absoluta em cêntimos (por defeito 1).

    Returns:
        DataFrame com uma linha por ``order_id``, contendo os totais em
        cêntimos, a diferença em euros e cêntimos, o ``status`` e, se houver
        ``orders``, o ``order_status``.
    """
    # Total faturado por pedido em cêntimos. O groupby ignora nulos por
    # omissão, por isso registamos à parte se alguma linha tinha valores nulos.
    items_work = items.assign(
        line_total_cents=to_cents(items["price"])
        + to_cents(items["freight_value"]),
        has_null=items["price"].isna() | items["freight_value"].isna(),
    )
    items_agg = (
        items_work.groupby("order_id", as_index=False)
        .agg(
            items_total_cents=("line_total_cents", "sum"),
            items_has_null=("has_null", "any"),
        )
    )

    # Total pago por pedido em cêntimos. Vários pagamentos por pedido são
    # somados, o que é o comportamento correto para cartões + vouchers.
    payments_work = payments.assign(
        payment_cents=to_cents(payments["payment_value"]),
        has_null=payments["payment_value"].isna(),
    )
    payments_agg = (
        payments_work.groupby("order_id", as_index=False)
        .agg(
            payment_total_cents=("payment_cents", "sum"),
            payments_has_null=("has_null", "any"),
        )
    )

    # Merge externo: preserva pedidos que existam apenas de um dos lados.
    merged = pd.merge(
        payments_agg,
        items_agg,
        on="order_id",
        how="outer",
    )

    # Ausência de um dos lados é detetada antes de qualquer imputação.
    missing_payment = merged["payment_total_cents"].isna()
    missing_items = merged["items_total_cents"].isna()

    # Diferença só faz sentido quando ambos os lados existem.
    merged["difference_cents"] = (
        merged["payment_total_cents"] - merged["items_total_cents"]
    )
    merged["difference"] = merged["difference_cents"].astype("Float64") / 100

    # Classificação por ordem de prioridade: ausências primeiro, divergência
    # depois. Só os casos com ambos os lados são comparados à tolerância.
    # O `Int64` extensível propaga nulos nos booleanos; normalizamos para
    # `bool` puro para o np.select aceitar.
    exceeds_tolerance = (
        (merged["difference_cents"].abs() > tolerance_cents)
        .fillna(False)
        .astype(bool)
    )
    conditions = [
        missing_payment.astype(bool),
        missing_items.astype(bool),
        exceeds_tolerance,
    ]
    choices = ["missing_payment", "missing_items", "divergent"]
    merged["status"] = np.select(conditions, choices, default="ok")
    merged["status"] = pd.Categorical(
        merged["status"],
        categories=["ok", "divergent", "missing_payment", "missing_items"],
    )

    # Assinala pedidos com nulos financeiros em qualquer dos lados. Usamos o
    # tipo booleano extensível para preencher as ausências do merge sem
    # provocar downcast implícito de `object`.
    merged["has_financial_null"] = (
        merged["items_has_null"].astype("boolean").fillna(False)
        | merged["payments_has_null"].astype("boolean").fillna(False)
    ).astype(bool)
    merged = merged.drop(columns=["items_has_null", "payments_has_null"])

    # Enriquece com o estado do pedido, quando disponível.
    if orders is not None and "order_status" in orders.columns:
        merged = merged.merge(
            orders[["order_id", "order_status"]],
            on="order_id",
            how="left",
        )

    return merged.reset_index(drop=True)


def top_divergences(
    reconciliation: pd.DataFrame,
    n: int = 10,
) -> pd.DataFrame:
    """Devolve os ``n`` pedidos com maior diferença absoluta.

    Pedidos sem diferença calculável (lado em falta) ficam de fora porque o
    ``NaN`` não é comparável; o foco é a magnitude da divergência financeira.

    Args:
        reconciliation: Saída de :func:`reconcile`.
        n: Número de linhas a devolver.

    Returns:
        Subconjunto ordenado por ``|difference_cents|`` decrescente.
    """
    work = reconciliation.assign(
        abs_difference_cents=reconciliation["difference_cents"].abs()
    )
    work = work.sort_values(
        "abs_difference_cents",
        ascending=False,
        na_position="last",
    )
    return work.head(n)


def status_counts(reconciliation: pd.DataFrame) -> Dict[str, int]:
    """Conta os pedidos por categoria de ``status``, incluindo zeros.

    Args:
        reconciliation: Saída de :func:`reconcile`.

    Returns:
        Mapa ``status -> contagem`` para as quatro categorias fixas.
    """
    counts = reconciliation["status"].value_counts()
    return {
        status: int(counts.get(status, 0))
        for status in ["ok", "divergent", "missing_payment", "missing_items"]
    }
