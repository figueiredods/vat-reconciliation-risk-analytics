# Relatório de Qualidade de Dados

Gerado automaticamente por `src/load_validate.py`.

## 1. Valores nulos (colunas-chave)

| Coluna | Nulos |
| --- | ---: |
| orders.order_id | 0 |
| orders.customer_id | 0 |
| items.order_id | 0 |
| items.price | 0 |
| items.freight_value | 0 |
| payments.order_id | 0 |
| payments.payment_value | 0 |
| customers.customer_id | 0 |

## 2. Duplicados (chaves primárias)

| Tabela | Duplicados |
| --- | ---: |
| orders | 0 |
| items | 0 |
| payments | 0 |
| customers | 0 |

## 3. Chaves órfãs

| Regra | Registos |
| --- | ---: |
| itens sem pedido em orders | 0 |
| pagamentos sem pedido em orders | 0 |
| pedidos sem cliente em customers | 0 |

## 4. Reconciliação por status

| Status | Pedidos |
| --- | ---: |
| ok | 98362 |
| divergent | 303 |
| missing_payment | 1 |
| missing_items | 775 |

## 5. Cruzamento com `order_status`

| order_status | Pedidos | Nota |
| --- | ---: | --- |
| delivered | 96478 |  |
| shipped | 1107 |  |
| canceled | 625 | **risco** |
| unavailable | 609 | **risco** |
| invoiced | 314 |  |
| processing | 301 |  |
| created | 5 |  |
| approved | 2 |  |

Estados `canceled` e `unavailable` assinalados como risco.

## 6. Top 10 pedidos por |diferença|

| # | order_id | Pagamentos (€) | Itens (€) | Diferença (€) | Status |
| ---: | --- | ---: | ---: | ---: | --- |
| 1 | `ce6d150fb29ada17d2082f4847107665` | 1586.47 | 1403.66 | 182.81 | divergent |
| 2 | `6e5fe7366a2e1bfbf3257dba0af1267f` | 406.92 | 287.91 | 119.01 | divergent |
| 3 | `70b742795bc441e94a44a084b6d9ce7a` | 578.82 | 466.93 | 111.89 | divergent |
| 4 | `996c7e73600ad3723e8627ab7bef81e4` | 664.43 | 587.90 | 76.53 | divergent |
| 5 | `70b7e94ea46d3e8b5bc12a50186edaf0` | 274.84 | 213.15 | 61.69 | divergent |
| 6 | `bc2c82b0ef78d2252b6176d1972db7c9` | 303.02 | 242.01 | 61.01 | divergent |
| 7 | `af9ffff2ce6b3defd34fd4c78857a379` | 466.97 | 413.17 | 53.80 | divergent |
| 8 | `262118ce178bb3e4590a3adcf6d62e6b` | 126.12 | 177.74 | -51.62 | divergent |
| 9 | `bfdb5bbb06458d600a33d61f5f287472` | 394.36 | 348.93 | 45.43 | divergent |
| 10 | `8d9c0dc8d5a2ce804f6b925d8f8e6c1d` | 293.89 | 254.45 | 39.44 | divergent |
