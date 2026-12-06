"""Carregamento dos CSVs reais do Olist.

Este módulo é a **única camada de leitura** do projeto. Há dois consumidores
com necessidades diferentes:

* :func:`load_all` — usado pela validação em Pandas (``load_validate.py``).
  Os valores monetários são lidos como ``float64`` porque a validação converte
  tudo para cêntimos inteiros antes de comparar.
* :func:`load_raw_csvs` — usado pela carga MySQL (``load_mysql.py``). Aqui os
  valores monetários são lidos como **texto** (``string``) para, em
  :mod:`transform`, serem convertidos em ``Decimal`` exato. Evita-se assim o
  ruído binário do ``float64`` antes de gravar em colunas ``DECIMAL(12,2)``.

Regras de negócio:

* Todos os dados vêm de ``data/raw/``. Não existe qualquer leitura da antiga
  pasta de dados do projeto original.
* Os identificadores são sempre texto (nunca números), para não perder zeros
  à esquerda nem sofrer arredondamentos.
* O CSV de tradução de categorias é lido aqui, na camada de I/O, para que
  :mod:`transform` receba tudo em memória e permaneça 100% puro.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import pandas as pd

# Raiz do projeto (duas pastas acima deste ficheiro: src/load.py -> raiz).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Os dados brutos vivem sempre em data/raw/, que está ignorada pelo Git.
RAW_DIR = PROJECT_ROOT / "data" / "raw"

# Ficheiro auxiliar com a tradução das categorias de produto.
TRANSLATION_FILE = "product_category_name_translation.csv"

# ---------------------------------------------------------------------------
# Especificação da leitura usada pela validação em Pandas.
# Só carregamos o que é usado na validação e na reconciliação.
# ---------------------------------------------------------------------------
DATASETS: Dict[str, Dict[str, Any]] = {
    "orders": {
        "filename": "olist_orders_dataset.csv",
        "usecols": ["order_id", "customer_id", "order_status"],
        "dtype": {
            "order_id": "string",
            "customer_id": "string",
            "order_status": "string",
        },
    },
    "items": {
        "filename": "olist_order_items_dataset.csv",
        "usecols": ["order_id", "order_item_id", "price", "freight_value"],
        "dtype": {
            "order_id": "string",
            "order_item_id": "int64",
            "price": "float64",
            "freight_value": "float64",
        },
    },
    "payments": {
        "filename": "olist_order_payments_dataset.csv",
        "usecols": ["order_id", "payment_sequential", "payment_value"],
        "dtype": {
            "order_id": "string",
            "payment_sequential": "int64",
            "payment_value": "float64",
        },
    },
    "customers": {
        "filename": "olist_customers_dataset.csv",
        "usecols": ["customer_id", "customer_unique_id"],
        "dtype": {
            "customer_id": "string",
            "customer_unique_id": "string",
        },
    },
}

# ---------------------------------------------------------------------------
# Especificação da leitura usada pela carga MySQL.
# A diferença essencial: os valores monetários são texto exato, não float.
# ---------------------------------------------------------------------------
MYSQL_DATASETS: Dict[str, Dict[str, Any]] = {
    "orders": {
        "filename": "olist_orders_dataset.csv",
        "usecols": [
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
        ],
        "dtype": {
            "order_id": "string",
            "customer_id": "string",
            "order_status": "string",
            "order_purchase_timestamp": "string",
        },
    },
    "customers": {
        "filename": "olist_customers_dataset.csv",
        "usecols": [
            "customer_id",
            "customer_unique_id",
            "customer_zip_code_prefix",
            "customer_city",
            "customer_state",
        ],
        "dtype": {
            "customer_id": "string",
            "customer_unique_id": "string",
            "customer_zip_code_prefix": "string",
            "customer_city": "string",
            "customer_state": "string",
        },
    },
    "products": {
        "filename": "olist_products_dataset.csv",
        "usecols": [
            "product_id",
            "product_category_name",
            "product_weight_g",
            "product_length_cm",
            "product_height_cm",
            "product_width_cm",
        ],
        "dtype": {
            "product_id": "string",
            "product_category_name": "string",
            "product_weight_g": "Int64",
            "product_length_cm": "Int64",
            "product_height_cm": "Int64",
            "product_width_cm": "Int64",
        },
    },
    "items": {
        "filename": "olist_order_items_dataset.csv",
        "usecols": [
            "order_id",
            "order_item_id",
            "product_id",
            "seller_id",
            "price",
            "freight_value",
        ],
        "dtype": {
            "order_id": "string",
            "order_item_id": "int64",
            "product_id": "string",
            "seller_id": "string",
            # Texto exato: convertido em Decimal em transform.py.
            "price": "string",
            "freight_value": "string",
        },
    },
    "payments": {
        "filename": "olist_order_payments_dataset.csv",
        "usecols": [
            "order_id",
            "payment_sequential",
            "payment_type",
            "payment_installments",
            "payment_value",
        ],
        "dtype": {
            "order_id": "string",
            "payment_sequential": "int64",
            "payment_type": "string",
            "payment_installments": "Int64",
            # Texto exato: convertido em Decimal em transform.py.
            "payment_value": "string",
        },
    },
}


def _read_spec(spec: Dict[str, Any], raw_dir: Path) -> pd.DataFrame:
    """Lê um CSV segundo uma especificação de ``usecols``/``dtype``.

    Args:
        spec: Especificação com ``filename``, ``usecols`` e ``dtype``.
        raw_dir: Diretório onde o CSV se encontra.

    Returns:
        DataFrame com apenas as colunas e os tipos pedidos.

    Raises:
        FileNotFoundError: Se o ficheiro não existir em ``raw_dir``.
    """
    path = raw_dir / spec["filename"]
    if not path.exists():
        raise FileNotFoundError(
            f"Ficheiro em falta: {path}. Consulte o README para obter os dados."
        )
    return pd.read_csv(path, usecols=spec["usecols"], dtype=spec["dtype"])


def load_dataset(name: str, raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    """Carrega um dataset de validação pelo nome, com tipos explícitos.

    Args:
        name: Chave em :data:`DATASETS` (``orders``, ``items``, ``payments``
            ou ``customers``).
        raw_dir: Diretório dos CSVs brutos.

    Returns:
        DataFrame com apenas as colunas e os tipos definidos na especificação.

    Raises:
        KeyError: Se ``name`` não for um dataset conhecido.
        FileNotFoundError: Se o CSV não existir em ``raw_dir``.
    """
    if name not in DATASETS:
        raise KeyError(f"Dataset desconhecido: {name!r}. Opções: {list(DATASETS)}")
    return _read_spec(DATASETS[name], raw_dir)


def load_all(raw_dir: Path = RAW_DIR) -> Dict[str, pd.DataFrame]:
    """Carrega todos os datasets de validação de uma só vez.

    Args:
        raw_dir: Diretório dos CSVs brutos.

    Returns:
        Dicionário ``nome -> DataFrame`` para ``orders``, ``items``,
        ``payments`` e ``customers``.
    """
    return {name: load_dataset(name, raw_dir=raw_dir) for name in DATASETS}


def load_raw_csvs(raw_dir: Path = RAW_DIR) -> Dict[str, pd.DataFrame]:
    """Lê todos os CSVs necessários ao star schema, incluindo a tradução.

    Os valores monetários são lidos como ``string`` para preservar exatamente
    o que está no CSV. A conversão para ``Decimal`` acontece exclusivamente em
    :mod:`transform`, mantendo as transformações puras e testáveis.

    O CSV ``product_category_name_translation.csv`` é lido aqui, na camada de
    I/O, para que as funções de transformação recebam um DataFrame em memória
    e não façam elas próprias acesso a ficheiros.

    Args:
        raw_dir: Diretório dos CSVs brutos.

    Returns:
        Dicionário ``nome -> DataFrame`` com ``orders``, ``customers``,
        ``products``, ``items``, ``payments`` e ``translation``.

    Raises:
        FileNotFoundError: Se algum CSV necessário não existir.
    """
    frames = {
        name: _read_spec(spec, raw_dir)
        for name, spec in MYSQL_DATASETS.items()
    }

    translation_path = raw_dir / TRANSLATION_FILE
    if not translation_path.exists():
        raise FileNotFoundError(
            f"Ficheiro em falta: {translation_path}. "
            "Consulte o README para obter os dados."
        )

    # O CSV de tradução tem BOM no primeiro campo, daí o utf-8-sig.
    frames["translation"] = pd.read_csv(
        translation_path,
        encoding="utf-8-sig",
        dtype={
            "product_category_name": "string",
            "product_category_name_english": "string",
        },
    )
    return frames
