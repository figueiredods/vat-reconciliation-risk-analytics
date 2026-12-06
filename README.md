# VAT Reconciliation & Risk Analytics

> ⚠️ **Aviso de dados sintéticos**
> As taxas de IVA da UE, a atribuição de países e os erros de IVA deste projeto
> são **simulação**. São aplicados sobre o dataset público real Olist para fins
> de portefólio e demonstração analítica. **Não representam a realidade fiscal
> das transações originais nem constituem aconselhamento fiscal.**

## 1. Pergunta de negócio

Quais encomendas apresentam divergências de IVA ou de pagamento, qual é o valor
em risco e como priorizar a revisão?

O projeto responde com duas camadas separadas:

- **Reconciliação real de pagamentos** — compara o valor pago com o valor
  faturado (`price + freight_value`) em cada pedido Olist.
- **Simulação sintética de IVA UE** — atribui país, taxa oficial e erros
  controlados a cada linha de item, permitindo medir a capacidade de deteção.

O resultado alimenta um dashboard Power BI com valor esperado, valor declarado,
gap, valor em risco, taxa de exceção e evolução temporal.

## 2. Aviso de dados sintéticos

Toda a camada de IVA é sintética:

- Os países `PT`, `ES`, `FR` e `DE` são atribuídos aleatoriamente com seed fixa.
- As taxas usadas são taxas oficiais de referência, mas a sua aplicação às
  linhas Olist é uma simulação.
- Os cinco tipos de erro são injetados de forma controlada.
- Todas as tabelas sintéticas têm `is_synthetic = 1`.

A camada de reconciliação de pagamentos usa os valores reais do dataset Olist.
As duas camadas nunca devem ser somadas como se fossem a mesma realidade.

## 3. Dataset e licença

- **Dataset:** Brazilian E-Commerce Public Dataset by Olist.
- **Kaggle:** https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce
- **Licença:** CC BY-NC-SA 4.0 —
  https://creativecommons.org/licenses/by-nc-sa/4.0/
- **Uso:** educacional e de portefólio, não comercial.

Instruções:

1. Descarregar o dataset no Kaggle.
2. Extrair todos os CSVs para `data/raw/`, incluindo
   `product_category_name_translation.csv`.
3. O ficheiro `data/vat_rates.csv` é uma referência versionada do projeto e não
   faz parte do dataset original.

## 4. Fluxo da arquitetura

```text
CSV (data/raw/)
   -> Pandas (load.py, validate.py, transform.py)
   -> MySQL 8+ (star schema + views)
   -> Power BI (modelo, _Measures e 4 páginas)
```

Estrutura principal:

```text
data/raw/                 CSVs originais (ignorados pelo Git)
data/vat_rates.csv        taxas de IVA de referência (versionado)
src/load.py               leitura tipada dos CSVs
src/validate.py           reconciliação em cêntimos inteiros
src/transform.py          transformações puras para o star schema
src/load_mysql.py         carga do star schema
src/synthetic_vat.py      simulação de IVA e injeção de erros
sql/01_schema.sql         DDL do star schema
sql/02_views.sql          view de reconciliação de pagamentos
sql/03_quality_checks.sql checks PASS/FAIL
sql/04_vat_model.sql      modelo de IVA e v_vat_exceptions
sql/05_detection_eval.sql matriz de deteção e falsos positivos
powerbi/measures.dax      medidas DAX para _Measures
docs/data_quality.md      relatório de qualidade gerado
docs/img/                 capturas do dashboard
```

## 5. Modelo de dados e grãos

| Objeto | Tipo | Grão | Chave |
|---|---|---|---|
| `dim_date` | Dimensão | Um dia de calendário | `date_key` (YYYYMMDD) |
| `dim_customer` | Dimensão | Um cliente | `customer_id` |
| `dim_product` | Dimensão | Um produto | `product_id` |
| `dim_order` | Dimensão | Um pedido | `order_id` |
| `fact_order_item` | Fato | Uma linha de item | `order_id + order_item_id` |
| `fact_payment` | Fato | Um pagamento | `order_id + payment_sequential` |
| `dim_country` | Dimensão sintética | Um país | `country_code` |
| `dim_vat_rate` | Dimensão sintética | Uma taxa por país/grupo | `country_code + category_group` |
| `fact_vat` | Fato sintético | Uma linha de item | `order_id + order_item_id` |
| `synthetic_error_log` | Registo sintético | Uma ocorrência de erro | `error_id` |
| `v_order_reconciliation` | View | Um pedido | `order_id` |
| `v_vat_exceptions` | View | Uma linha de item | `order_id + order_item_id` |
| `v_detection_matrix` | View | Um tipo de erro | `injected_error` |
| `v_false_positive_rate` | View | Uma linha agregada | — |

As views de reconciliação e de IVA agregam os factos em CTEs separadas antes do
`JOIN`, evitando fan-out quando um pedido tem vários itens e vários pagamentos.

## 6. Pressupostos de IVA

| País | Taxa geral | Taxa reduzida | Validade | Fonte |
|---|---:|---:|---|---|
| PT | 23,0% | 6,0% | 2024-01-01 | Comissão Europeia — TEDB |
| ES | 21,0% | 4,0% | 2024-01-01 | Comissão Europeia — TEDB |
| FR | 20,0% | 5,5% | 2024-01-01 | Comissão Europeia — TEDB |
| DE | 19,0% | 7,0% | 2024-01-01 | Comissão Europeia — TEDB |

Fonte: https://ec.europa.eu/taxation_customs/tedb/

Cálculo:

```text
gross = price + freight_value          # valor bruto com IVA incluído
r     = taxa / 100
vat   = round(gross * r / (1 + r), 2)  # em cêntimos inteiros
net   = gross - vat
```

Simplificações:

- O frete é tratado como parte do valor bruto tributável, à mesma taxa dos bens.
  Não há tratamento separado de transporte, isenções ou taxas distintas.
- Os produtos das categorias de livros usam a taxa reduzida; os restantes usam
  a taxa geral.
- As taxas são estáticas (`valid_from = 2024-01-01`); não há histórico de
  alterações legislativas.

## 7. Resultados reais vs. sintéticos

### Camada real — Olist

| Resultado | Valor |
|---|---:|
| Pedidos reconciliados | 99 441 |
| `ok` | 98 362 |
| `divergent` | **303** |
| `missing_items` | 775 |
| `missing_payment` | 1 |
| Pedidos `canceled` ou `unavailable` | **1 234** (625 + 609) |
| Soma absoluta das divergências de pagamento | 3 269,22 € |

### Camada sintética — IVA UE

| Resultado | Valor |
|---|---:|
| Linhas de item simuladas | 112 650 |
| Erros de IVA injetados | **8 465** |
| Exceções detetadas | 6 819 |
| Taxa global de deteção | 80,55% |
| Valor em risco (soma de `abs_gap`) | 53 737,09 € |
| Falsos positivos | 0 / 104 185 |

Matriz de deteção por tipo de erro:

| Erro injetado | Injetados | Detetados | Taxa |
|---|---:|---:|---:|
| `duplicate_declaration` | 578 | 578 | 100,00% |
| `rounding` | 3 306 | 1 660 | 50,21% |
| `vat_omitted` | 1 183 | 1 183 | 100,00% |
| `wrong_country_rate` | 2 271 | 2 271 | 100,00% |
| `wrong_destination` | 1 127 | 1 127 | 100,00% |
| **Total** | **8 465** | **6 819** | **80,55%** |

O erro de arredondamento é detetado em cerca de metade dos casos porque os
desvios de ±1 cêntimo ficam dentro da tolerância de 1 cêntimo; os de ±2 cêntimos
são assinalados.

## 8. Dashboard Power BI

O relatório tem quatro páginas:

1. **Resumo executivo** — Expected VAT, Declared VAT, VAT Gap, Value at Risk,
   Exception Rate e evolução MoM/YTD.
   [Ver captura](docs/img/01_resumo.png)
2. **Reconciliação de pagamentos** — estados `ok`, `divergent`,
   `missing_items` e `missing_payment`, Top divergências e pedidos
   `canceled`/`unavailable`.
   [Ver captura](docs/img/02_reconciliacao.png)
3. **IVA e exceções** — exceções por país e categoria, tipos de exceção,
   matriz de deteção e valor em risco.
   [Ver captura](docs/img/03_iva_excecoes.png)
4. **Qualidade e avaliação** — checks de qualidade, erros sintéticos detetados,
   falsos positivos e limitações da simulação.
   [Ver captura](docs/img/04_qualidade.png)

As medidas DAX estão em [`powerbi/measures.dax`](powerbi/measures.dax), prontas
a colar na tabela `_Measures`. As capturas devem ser colocadas em `docs/img/`
com os nomes acima.

## 9. Como executar do zero

Requisitos:

- Python 3.10+
- MySQL 8+ (necessário para as CTEs `WITH` usadas nas views)
- CSVs do Olist em `data/raw/`

Cinco comandos:

```bash
# 1. Ambiente e dependências
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt

# 2. Credenciais (editar DB_PASSWORD no .env)
cp .env.example .env

# 3. Validar CSVs e gerar docs/data_quality.md
python3 src/load_validate.py

# 4. Carregar o star schema e simular IVA
python3 src/load_mysql.py && python3 src/synthetic_vat.py --seed 42

# 5. Testar
pytest -v
```

Alternativa automatizada:

```bash
make install
cp .env.example .env   # editar DB_PASSWORD
make all               # validate -> load-db -> vat-sim -> test
```

Também é possível passar a password diretamente:

```bash
DB_PASSWORD='...' make all
```

## 10. Testes automatizados

`pytest` corre **17 testes**:

| Ficheiro | Testes | Cobertura |
|---|---:|---|
| `tests/test_reconciliation.py` | 11 | tolerância em cêntimos, status, ausências, múltiplos pagamentos, subpagamento, Top 10, nulos, duplicados e órfãos |
| `tests/test_load_mysql.py` | 2 | preservação de linhas no merge m:1, `Decimal` exato e `split_sql_statements` |
| `tests/test_synthetic_vat.py` | 4 | determinismo da seed 42, taxas de erro ±0,5 pp, matemática exata e preservação de linhas |

Exemplo de verificação matemática: `123,00 €` a `23%` produz `23,00 €` de IVA e
`100,00 €` líquidos.

## 11. Limitações

- **Não constitui aconselhamento fiscal.** É um exercício técnico com dados
  sintéticos.
- Não modela **B2B**, *reverse charge*, **OSS**, limiares de vendas à distância,
  isenções ou regimes especiais.
- A base original é **brasileira**; países, endereços e taxas da UE são uma
  adaptação sintética.
- O frete é simplificado como parte do valor bruto tributável à mesma taxa.
- As taxas são estáticas e não refletem alterações históricas.
- A tolerância de 1 cêntimo absorve arredondamentos legítimos, mas também
  reduz a deteção de erros de ±1 cêntimo.
- As capturas do Power BI são placeholders até serem adicionadas a `docs/img/`.

## 12. Competências demonstradas por vaga

> Este projeto demonstra competências técnicas aplicadas a um domínio
> simulado. Não alega experiência fiscal prévia nem substitui formação
> específica em IVA.

| Vaga alvo | Competências demonstradas | Evidência no projeto |
|---|---|---|
| **Sovos** (tax technology) | lógica de determinação de IVA, reconciliação, deteção de exceções, SQL analítico, DAX, qualidade de dados | `src/synthetic_vat.py`, `sql/04_vat_model.sql`, `sql/05_detection_eval.sql`, `powerbi/measures.dax` |
| **MC Sonae** (retail / finance analytics) | star schema, MySQL, Power BI, DAX, ETL em lotes, automação e reporting | `sql/01_schema.sql`, `sql/02_views.sql`, `src/load_mysql.py`, `Makefile` |
| **Devoteam** (data & analytics consulting) | entrega end-to-end, testes automatizados, documentação, reprodutibilidade e comunicação de resultados | `tests/`, `README.md`, `Makefile`, `docs/data_quality.md` |

## Relatório de qualidade

O relatório gerado pela validação está em
[`docs/data_quality.md`](docs/data_quality.md).
