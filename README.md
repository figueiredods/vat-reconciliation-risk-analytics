# VAT Reconciliation & Risk Analytics

> ⚠️ **Synthetic data notice**
> The EU VAT rates, country assignment and VAT errors in this project are a
> **simulation**. They are applied on top of the real public Olist dataset for
> portfolio and analytical demonstration purposes. **They do not represent the
> tax reality of the original transactions and are not tax advice.**

## 1. Business question

Which orders show VAT or payment discrepancies, what is the value at risk, and
how should the review be prioritised?

The project answers with two separate layers:

- **Real payment reconciliation** — compares the amount paid with the amount
  invoiced (`price + freight_value`) for each Olist order.
- **Synthetic EU VAT simulation** — assigns a country, an official rate and
  controlled errors to each item line, so detection capability can be measured.

The output feeds a Power BI dashboard with expected value, declared value, gap,
value at risk, exception rate and trend over time.

## 2. Synthetic data notice

The whole VAT layer is synthetic:

- The countries `PT`, `ES`, `FR` and `DE` are assigned randomly with a fixed seed.
- The rates are official reference rates, but applying them to Olist lines is a
  simulation.
- The five error types are injected in a controlled way.
- Every synthetic table has `is_synthetic = 1`.

The payment reconciliation layer uses the real values from the Olist dataset.
The two layers must never be added together as if they described the same
reality.

## 3. Dataset and licence

- **Dataset:** Brazilian E-Commerce Public Dataset by Olist.
- **Kaggle:** https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce
- **Licence:** CC BY-NC-SA 4.0 —
  https://creativecommons.org/licenses/by-nc-sa/4.0/
- **Use:** educational and portfolio, non-commercial.

Instructions:

1. Download the dataset from Kaggle.
2. Extract all CSVs into `data/raw/`, including
   `product_category_name_translation.csv`.
3. `data/vat_rates.csv` is a versioned reference file of this project and is not
   part of the original dataset.

## 4. Architecture flow

```text
CSV (data/raw/)
   -> Pandas (load.py, validate.py, transform.py)
   -> MySQL 8+ (star schema + views)
   -> Power BI (model, _Measures and 4 pages)
```

Main structure:

```text
data/raw/                 original CSVs (ignored by Git)
data/vat_rates.csv        reference VAT rates (versioned)
src/load.py               typed CSV reading
src/validate.py           reconciliation in integer cents
src/transform.py          pure transformations for the star schema
src/load_mysql.py         star schema load
src/synthetic_vat.py      VAT simulation and error injection
sql/01_schema.sql         star schema DDL
sql/02_views.sql          payment reconciliation view
sql/03_quality_checks.sql PASS/FAIL checks
sql/04_vat_model.sql      VAT model and v_vat_exceptions
sql/05_detection_eval.sql detection matrix and false positives
powerbi/measures.dax      DAX measures for _Measures
docs/data_quality.md      generated quality report
docs/img/                 dashboard screenshots
```

## 5. Data model and grains

| Object | Type | Grain | Key |
|---|---|---|---|
| `dim_date` | Dimension | One calendar day | `date_key` (YYYYMMDD) |
| `dim_customer` | Dimension | One customer | `customer_id` |
| `dim_product` | Dimension | One product | `product_id` |
| `dim_order` | Dimension | One order | `order_id` |
| `fact_order_item` | Fact | One item line | `order_id + order_item_id` |
| `fact_payment` | Fact | One payment | `order_id + payment_sequential` |
| `dim_country` | Synthetic dimension | One country | `country_code` |
| `dim_vat_rate` | Synthetic dimension | One rate per country/group | `country_code + category_group` |
| `fact_vat` | Synthetic fact | One item line | `order_id + order_item_id` |
| `synthetic_error_log` | Synthetic record (audit) | One error occurrence | `error_id` |
| `v_order_reconciliation` | View | One order | `order_id` |
| `v_vat_exceptions` | View | One item line | `order_id + order_item_id` |
| `v_detection_matrix` | View | One error type | `injected_error` |
| `v_false_positive_rate` | View | One aggregated row | — |

The reconciliation and VAT views aggregate the facts in separate CTEs before the
`JOIN`, avoiding fan-out when an order has several items and several payments.

**Observable data vs. ground truth.** `fact_vat` keeps only what would be visible
in a tax return: `order_id`, `order_item_id`, `gross_cents`,
`declared_country_code`, `declared_vat_cents` and `is_synthetic`. The true
country (`true_country_code`) and the expected VAT (`expected_vat_cents`) live
only in `synthetic_error_log`, for audit. The `v_vat_exceptions` view does
**not** query that log: it derives the reference country from
`dim_customer.country_code` and recalculates VAT with `dim_vat_rate`, which
avoids a circular detector.

## 6. VAT assumptions

| Country | Standard rate | Reduced rate | Valid from | Source |
|---|---:|---:|---|---|
| PT | 23.0% | 6.0% | 2024-01-01 | European Commission — TEDB |
| ES | 21.0% | 4.0% | 2024-01-01 | European Commission — TEDB |
| FR | 20.0% | 5.5% | 2024-01-01 | European Commission — TEDB |
| DE | 19.0% | 7.0% | 2024-01-01 | European Commission — TEDB |

Source: https://ec.europa.eu/taxation_customs/tedb/

Calculation:

```text
gross = price + freight_value               # gross amount, VAT included
r     = rate / 100                          # decimal rate, e.g. 0.23
vat   = round(gross * r / (1 + r), 2)       # embedded VAT, in integer cents
net   = gross - vat
```

The detection view recalculates VAT independently from
`dim_customer.country_code` and `dim_vat_rate`, and compares the result with
`declared_vat_cents`. Differences above 1 cent are exceptions.

Simplifications and tax assumptions:

- Freight is treated as part of the taxable gross amount, at the same rate as
  the goods. There is no separate treatment of transport, exemptions or
  different rates.
- Products in book categories use the reduced rate; all others use the standard
  rate.
- **Currency:** `gross_cents` values derive from BRL (Olist dataset) and are
  treated directly as synthetic monetary units, **with no currency conversion**.
  Amounts are shown as euros only by convention of the simulation.
- **OSS scheme:** applying the destination country rate from the first euro
  assumes registration under the *One-Stop Shop* (OSS) scheme. The EU threshold
  of €10,000 per year for distance sales is **not** modelled.
- **Rate timing:** the rates used are in force in 2026 and are applied
  retroactively to historical orders from 2016–2018. There is no history table
  (SCD Type 2) in `dim_vat_rate`; `valid_from` only documents the reference date
  of the rate.
- Rates are static; there is no history of legislative changes per country.

## 7. Real vs. synthetic results

### Real layer — Olist

| Result | Value |
|---|---:|
| Orders reconciled | 99,441 |
| `ok` | 98,362 |
| `divergent` | **303** |
| `missing_items` | 775 |
| `missing_payment` | 1 |
| `canceled` or `unavailable` orders | **1,234** (625 + 609) |
| Absolute sum of payment discrepancies | €3,269.22 |

### Synthetic layer — EU VAT

| Result | Value |
|---|---:|
| Simulated item lines | 112,650 |
| Injected VAT errors | **8,516** |
| Exceptions detected (material, > 1 cent) | 6,763 |
| Effective recall above tolerance | **100.00%** |
| Rounding cases within 1 cent (reported separately) | 1,753 |
| Value at risk (sum of `abs_gap`) | €48,366.00 |
| False positives | 0 / 104,134 |

Detection matrix per error type (1-cent tolerance shown separately):

| Injected error | Injected | Within 1 cent | Material | Detected (material) | Effective recall |
|---|---:|---:|---:|---:|---:|
| `duplicate_declaration` | 536 | 0 | 536 | 536 | 100.00% |
| `rounding` | 3,456 | 1,753 | 1,703 | 1,703 | 100.00% |
| `vat_omitted` | 1,134 | 0 | 1,134 | 1,134 | 100.00% |
| `wrong_country_rate` | 2,247 | 0 | 2,247 | 2,247 | 100.00% |
| `wrong_destination` | 1,143 | 0 | 1,143 | 1,143 | 100.00% |
| **Total** | **8,516** | **1,753** | **6,763** | **6,763** | **100.00%** |

`rounding` errors of ±1 cent are counted separately (`within_tolerance_1c`) and
excluded from the recall denominator, because the 1-cent tolerance absorbs them
by design. Every material error (deviation above 1 cent) is detected.

Exception types in the view: `value_mismatch` (4,486), `vat_omitted` (1,134) and
`wrong_destination` (1,143). `wrong_country_rate` errors show up as
`value_mismatch`, because the declared country is correct but the applied rate
is not; the view does not use the error log to classify them.

## 8. Power BI Executive Dashboard

The report has four pages.

### 8.1 Executive summary

Expected VAT, Declared VAT, VAT Gap, Value at Risk, Exception Rate and MoM/YTD
trend.

![Power BI dashboard executive summary](docs/img/01_resumo.png)

### 8.2 Payment reconciliation

`ok`, `divergent`, `missing_items` and `missing_payment` statuses, top
discrepancies and `canceled`/`unavailable` orders.

![Payment reconciliation](docs/img/02_reconciliacao.png)

### 8.3 VAT and exceptions

Exceptions by country and category, exception types, detection matrix and value
at risk.

![VAT exceptions](docs/img/03_excecoes_iva.png)

### 8.4 Quality and evaluation

Quality checks, synthetic errors detected, false positives and limitations of
the simulation.

![Quality and evaluation](docs/img/04_qualidade.png)

The DAX measures are in [`powerbi/measures.dax`](powerbi/measures.dax), ready to
paste into the `_Measures` table. The screenshots are in `docs/img/` under the
names above.

## 9. Running from scratch

Requirements:

- Python 3.10+
- MySQL 8+ (needed for the `WITH` CTEs used in the views)
- Olist CSVs in `data/raw/`

Five commands:

```bash
# 1. Environment and dependencies
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt

# 2. Credentials (edit DB_PASSWORD in .env)
cp .env.example .env

# 3. Validate the CSVs and generate docs/data_quality.md
python3 src/load_validate.py

# 4. Load the star schema and simulate VAT
python3 src/load_mysql.py && python3 src/synthetic_vat.py --seed 42

# 5. Test
pytest -v
```

Automated alternative:

```bash
make install
cp .env.example .env   # edit DB_PASSWORD
make all               # validate -> load-db -> vat-sim -> test
```

The password can also be passed directly:

```bash
DB_PASSWORD='...' make all
```

## 10. Automated tests

`pytest` runs **18 tests**:

| File | Tests | Coverage |
|---|---:|---|
| `tests/test_reconciliation.py` | 11 | tolerance in cents, status, missing records, multiple payments, underpayment, Top 10, nulls, duplicates and orphans |
| `tests/test_load_mysql.py` | 3 | row preservation in the m:1 merge, exact `Decimal` and `split_sql_statements` (including `;` inside literals) |
| `tests/test_synthetic_vat.py` | 4 | determinism of seed 42, error rates within ±0.5 pp, exact arithmetic and row preservation without ground-truth columns |

Example of the arithmetic check: `€123.00` at `23%` yields `€23.00` of VAT and
`€100.00` net.

## 11. Limitations

- **This is not tax advice.** It is a technical exercise with synthetic data.
- It does not model **B2B**, *reverse charge*, exemptions or special schemes.
- It does not model the EU OSS threshold of €10,000 per year: the destination
  country rate is applied from the first euro, which assumes OSS registration.
- **Currency:** `gross_cents` derives from BRL and is treated as a synthetic
  monetary unit, with no currency conversion.
- The source data is **Brazilian**; EU countries, addresses and rates are a
  synthetic adaptation.
- **Timing:** rates in force in 2026 applied to 2016–2018 orders; there is no
  rate history (SCD Type 2) in `dim_vat_rate`.
- Freight is simplified as part of the taxable gross amount at the same rate.
- The 1-cent tolerance absorbs legitimate rounding; cases within that tolerance
  are reported separately in the evaluation matrix and excluded from effective
  recall.

## 12. Skills demonstrated per role

> This project demonstrates technical skills applied to a simulated domain. It
> does not claim previous tax experience and does not replace specific VAT
> training.

| Target role | Skills demonstrated | Evidence in the project |
|---|---|---|
| **Sovos** (tax technology) | VAT determination logic, reconciliation, exception detection, analytical SQL, DAX, data quality | `src/synthetic_vat.py`, `sql/04_vat_model.sql`, `sql/05_detection_eval.sql`, `powerbi/measures.dax` |
| **MC Sonae** (retail / finance analytics) | star schema, MySQL, Power BI, DAX, batch ETL, automation and reporting | `sql/01_schema.sql`, `sql/02_views.sql`, `src/load_mysql.py`, `Makefile` |
| **Devoteam** (data & analytics consulting) | end-to-end delivery, automated tests, documentation, reproducibility and communication of results | `tests/`, `README.md`, `Makefile`, `docs/data_quality.md` |

## Quality report

The report generated by the validation step is in
[`docs/data_quality.md`](docs/data_quality.md).
