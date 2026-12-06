"""Carregamento dos CSVs reais do Olist.

Este módulo centraliza a leitura dos ficheiros em ``data/raw/``. Cada dataset é
lido apenas com as colunas necessárias (``usecols``) e com tipos explícitos
(``dtype``), o que reduz memória e evita inferências erradas — por exemplo,
tratar ``order_id`` como número e perder zeros à esquerda.

Regra de negócio: os identificadores são sempre texto; os valores financeiros
são sempre ``float`` para permitir a conversão segura para cêntimos em
:mod:`validate`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

import pandas as pd

# Raiz do projeto (duas pastas acima deste ficheiro: src/load.py -> raiz).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Os dados brutos vivem sempre em data/raw/, que está ignorada pelo Git.
RAW_DIR = PROJECT_ROOT / "data" / "raw"

# Especificação de cada dataset: ficheiro, colunas a ler e tipos explícitos.
# Só carregamos o que é usado na validação e na reconciliação.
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


def load_dataset(name: str, raw_dir: Path = RAW_DIR) -> pd.DataFrame:
    """Carrega um dataset pelo nome, com colunas e tipos explícitos.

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

    spec = DATASETS[name]
    path = raw_dir / spec["filename"]
    if not path.exists():
        raise FileNotFoundError(
            f"Ficheiro em falta: {path}. Consulte o README para obter os dados."
        )

    return pd.read_csv(
        path,
        usecols=spec["usecols"],
        dtype=spec["dtype"],
    )


def load_all(raw_dir: Path = RAW_DIR) -> Dict[str, pd.DataFrame]:
    """Carrega todos os datasets necessários de uma só vez.

    Args:
        raw_dir: Diretório dos CSVs brutos.

    Returns:
        Dicionário ``nome -> DataFrame`` para ``orders``, ``items``,
        ``payments`` e ``customers``.
    """
    return {name: load_dataset(name, raw_dir=raw_dir) for name in DATASETS}
