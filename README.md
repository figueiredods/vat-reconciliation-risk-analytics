# VAT Reconciliation & Risk Analytics

## Objetivo de negócio

Detetar divergências de reconciliação financeira e riscos de conformidade de IVA em
transações de e-commerce. O projeto cruza pagamentos, itens e clientes para validar se
o valor cobrado corresponde ao valor dos bens e portes, quantificar divergências e
sinalizar transações que exigem análise fiscal.

## Stack

- **Python / Pandas** — ingestão, validação e reconciliação.
- **MySQL** — modelação relacional e consultas analíticas.
- **Power BI / DAX** — dashboard de risco e reconciliação.

## Dados

Dataset público **Brazilian E-Commerce Public Dataset by Olist**, disponível em:

- https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce

Instrução: descarregar o dataset e extrair **todos os CSVs** para a pasta
`data/raw/` na raiz do projeto. O script `src/load_validate.py` lê diretamente
`data/raw/olist_orders_dataset.csv`,
`data/raw/olist_order_items_dataset.csv`,
`data/raw/olist_order_payments_dataset.csv` e
`data/raw/olist_customers_dataset.csv`.

## Nota importante sobre os dados

As **taxas de IVA da UE** e as **divergências fiscais** usadas neste projeto são
**regras sintéticas** aplicadas sobre dados públicos reais. O objetivo é exclusivamente
de **simulação analítica** — não representam a realidade fiscal das transações originais
nem constituem aconselhamento fiscal.

## Como executar

```bash
python3 src/load_validate.py
pytest
```

O relatório de qualidade de dados é gerado em `docs/data_quality.md`.
