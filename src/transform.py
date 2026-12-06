"""Transformações puras do star schema de risco e reconciliação de IVA.

Este módulo **não lê ficheiros nem acede à base de dados**: recebe DataFrames
em memória e devolve DataFrames novos. Isso torna cada regra de negócio
testável de forma isolada.

Regras de negócio e prevenção de erros:

* **Precisão monetária** — ``price``, ``freight_value`` e ``payment_value``
  chegam como texto e são convertidos em ``Decimal`` com duas casas. Assim o
  valor gravado em ``DECIMAL(12,2)`` é exatamente o do CSV, sem o ruído do
  ``float64`` (por exemplo, ``0.1 + 0.2``).
* **Sem fan-out** — todas as junções com ``orders`` usam ``validate="m:1"``:
  muitos itens/pagamentos para um único pedido. Se a tabela de pedidos tivesse
  duplicados, o Pandas levantaria erro em vez de multiplicar linhas em silêncio.
* **Tradução com COALESCE** — duas categorias de produto não têm tradução no
  CSV auxiliar. Em vez de ficarem nulas, mantêm o nome original.
* **Inteiros nulos** — usa-se ``.astype("Int64")`` vetorizado (em vez de
  ``.map(lambda)``) para preservar nulos em colunas inteiras.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Dict

import pandas as pd

# Quantização usada para garantir exatamente duas casas decimais.
CENT = Decimal("0.01")

# Colunas financeiras que chegam como texto e são convertidas em Decimal.
MONEY_COLUMNS = ("price", "freight_value", "payment_value")


def to_decimal(series: pd.Series) -> pd.Series:
    """Converte uma série de texto monetário em ``Decimal`` exato.

    O texto é interpretado diretamente por ``Decimal`` (nunca por ``float``),
    pelo que ``"10.10"`` produz exatamente ``Decimal("10.10")``. Valores vazios
    ou nulos permanecem ``None`` para não serem confundidos com zero.

    Args:
        series: Série de texto (por exemplo, ``"123.45"``).

    Returns:
        Série de objetos ``Decimal`` com duas casas ou ``None``.
    """

    def parse(value: object) -> Decimal | None:
        """Converte um valor individual, preservando a ausência de dados."""
        if value is None or pd.isna(value):
            return None
        text = str(value).strip()
        if not text:
            return None
        return Decimal(text).quantize(CENT)

    return series.map(parse).astype("object")


def to_nullable_int(series: pd.Series) -> pd.Series:
    """Converte uma série para inteiro com suporte a nulos (``Int64``).

    Esta operação é vetorizada e substitui o antigo ``.map(lambda)``, que era
    mais lento e podia devolver objetos heterogéneos.

    Args:
        series: Série numérica possivelmente com nulos.

    Returns:
        Série ``Int64`` (inteiro extensível do Pandas).
    """
    return pd.to_numeric(series, errors="coerce").astype("Int64")


def coalesce_category_translation(
    original: pd.Series,
    translated: pd.Series,
) -> pd.Series:
    """Devolve a categoria em inglês, mantendo o original quando não traduzida.

    Duas categorias do dataset não existem no ficheiro de tradução
    (``pc_gamer`` e ``portateis_cozinha_e_preparadores_de_alimentos``). O
    ``COALESCE`` garante que ficam com o nome original em vez de ``NULL``,
    evitando categorias "desaparecidas" nos relatórios.

    Args:
        original: Série com o nome original da categoria.
        translated: Série com a tradução (pode conter nulos).

    Returns:
        Série com a tradução ou, na sua falta, o nome original.
    """
    return translated.fillna(original)


def _clean_for_db(df: pd.DataFrame) -> pd.DataFrame:
    """Converte nulos do Pandas em ``None``, aceites pelo driver MySQL.

    ``pd.NA`` e ``NaN`` não são enviados corretamente para o MySQL. Esta
    conversão final transforma a tabela num ``object`` onde os nulos são
    ``None`` e os restantes valores (``Decimal``, ``int``, texto, datas)
    mantêm o tipo Python original.

    Args:
        df: DataFrame a preparar.

    Returns:
        Cópia pronta a inserir na base de dados.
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


def build_dim_order(orders: pd.DataFrame) -> pd.DataFrame:
    """Constrói a dimensão de pedido, com estado e data.

    A tabela ``dim_order`` é a **tabela pai** usada pelas verificações de
    órfãos: itens e pagamentos têm de apontar para um pedido existente.

    Args:
        orders: DataFrame com ``order_id``, ``order_status`` e
            ``order_purchase_timestamp``.

    Returns:
        DataFrame pronto para a tabela ``dim_order``.
    """
    purchase = pd.to_datetime(orders["order_purchase_timestamp"], errors="coerce")
    frame = pd.DataFrame(
        {
            "order_id": orders["order_id"],
            "order_status": orders["order_status"],
            "order_purchase_timestamp": purchase,
            "date_key": purchase.dt.strftime("%Y%m%d").astype("Int64"),
        }
    )
    return frame


def build_dimensions(raw: Dict[str, pd.DataFrame]) -> Dict[str, pd.DataFrame]:
    """Constrói as dimensões de data, cliente, produto e pedido.

    Args:
        raw: Dicionário com ``orders``, ``customers``, ``products`` e
            ``translation`` já lidos em memória.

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

    # Junção m:1: muitos produtos partilham a mesma categoria, mas cada
    # categoria tem no máximo uma tradução. Se houvesse duplicados no CSV de
    # tradução, o validate levantaria erro em vez de duplicar produtos.
    products = raw["products"].merge(
        raw["translation"],
        left_on="product_category_name",
        right_on="product_category_name",
        how="left",
        validate="m:1",
    )

    dim_product = pd.DataFrame(
        {
            "product_id": products["product_id"],
            "category_name": products["product_category_name"],
            "category_name_english": coalesce_category_translation(
                products["product_category_name"],
                products["product_category_name_english"],
            ),
            "weight_g": to_nullable_int(products["product_weight_g"]),
            "length_cm": to_nullable_int(products["product_length_cm"]),
            "height_cm": to_nullable_int(products["product_height_cm"]),
            "width_cm": to_nullable_int(products["product_width_cm"]),
        }
    )

    return {
        "dim_date": build_dim_date(raw["orders"]),
        "dim_customer": _clean_for_db(customers),
        "dim_product": _clean_for_db(dim_product),
        "dim_order": _clean_for_db(build_dim_order(raw["orders"])),
    }


def build_facts(raw: Dict[str, pd.DataFrame]) -> Dict[str, pd.DataFrame]:
    """Constrói os fatos de itens e pagamentos ao grão correto.

    O ``customer_id`` e o ``date_key`` não existem nos CSVs de itens e
    pagamentos: vêm de ``orders`` por ``order_id``. Esta junção é m:1 (orders
    tem uma linha por pedido), por isso não introduz fan-out. O
    ``validate="m:1"`` garante que a contagem de linhas dos fatos é preservada.

    Args:
        raw: Dicionário com ``orders``, ``items`` e ``payments``.

    Returns:
        Dicionário ``tabela -> DataFrame``.
    """
    orders = raw["orders"].copy()
    purchase = pd.to_datetime(orders["order_purchase_timestamp"], errors="coerce")
    orders["date_key"] = purchase.dt.strftime("%Y%m%d").astype("Int64")
    order_lookup = orders[["order_id", "customer_id", "date_key"]]

    # Itens: conserva o grão (order_id, order_item_id).
    items = raw["items"].merge(
        order_lookup,
        on="order_id",
        how="left",
        validate="m:1",
    )
    fact_order_item = pd.DataFrame(
        {
            "order_id": items["order_id"],
            "order_item_id": to_nullable_int(items["order_item_id"]),
            "product_id": items["product_id"],
            "customer_id": items["customer_id"],
            "seller_id": items["seller_id"],
            "date_key": to_nullable_int(items["date_key"]),
            "price": to_decimal(items["price"]),
            "freight_value": to_decimal(items["freight_value"]),
        }
    )

    # Pagamentos: conserva o grão (order_id, payment_sequential).
    payments = raw["payments"].merge(
        order_lookup,
        on="order_id",
        how="left",
        validate="m:1",
    )
    fact_payment = pd.DataFrame(
        {
            "order_id": payments["order_id"],
            "payment_sequential": to_nullable_int(payments["payment_sequential"]),
            "payment_type": payments["payment_type"],
            "installments": to_nullable_int(payments["payment_installments"]),
            "payment_value": to_decimal(payments["payment_value"]),
            "date_key": to_nullable_int(payments["date_key"]),
        }
    )

    return {
        "fact_order_item": _clean_for_db(fact_order_item),
        "fact_payment": _clean_for_db(fact_payment),
    }
