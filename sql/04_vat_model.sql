-- =============================================================================
-- Modelo de IVA sintético e view de exceções
-- -----------------------------------------------------------------------------
-- Este ficheiro cria as tabelas do simulador de IVA da UE e a view que compara
-- o IVA declarado com um IVA recalculado de forma independente.
--
-- IMPORTANTE: as taxas e as vendas são uma SIMULAÇÃO. O dataset Olist é
-- brasileiro e real, mas os países da UE, as taxas e os erros injetados são
-- sintéticos, aplicados apenas para fins de análise e deteção.
--
-- Princípio de não circularidade:
--   * `fact_vat` guarda apenas o que seria observável numa declaração:
--     order_id, order_item_id, gross_cents, declared_country_code,
--     declared_vat_cents e is_synthetic.
--   * O país verdadeiro e o IVA esperado ficam só em synthetic_error_log,
--     para auditoria. A view NÃO usa essa tabela.
--   * A view deriva o país de referência do cliente (dim_customer.country_code)
--     e recalcula o IVA com a taxa oficial correspondente.
--
-- Todas as tabelas têm ``is_synthetic = 1``.
--
-- Idempotência: a view e as tabelas são apagadas antes de serem recriadas.
-- =============================================================================

-- As views dependem de fact_vat, synthetic_error_log e dim_vat_rate. Têm de
-- ser removidas primeiro para evitar erros de dependência (MySQL 3730).
DROP VIEW IF EXISTS v_detection_matrix;
DROP VIEW IF EXISTS v_false_positive_rate;
DROP VIEW IF EXISTS v_vat_exceptions;

-- Remoção dos factos antes das dimensões (respeita as chaves estrangeiras).
DROP TABLE IF EXISTS synthetic_error_log;
DROP TABLE IF EXISTS fact_vat;
DROP TABLE IF EXISTS dim_vat_rate;
DROP TABLE IF EXISTS dim_country;

-- -----------------------------------------------------------------------------
-- Dimensão: país
-- Apenas os quatro países usados na simulação. O nome é legível para os
-- relatórios; o código de duas letras é a chave.
-- -----------------------------------------------------------------------------
CREATE TABLE dim_country (
    country_code    CHAR(2)      NOT NULL,
    country_name    VARCHAR(60)  NOT NULL,
    is_synthetic    TINYINT(1)   NOT NULL DEFAULT 1,
    PRIMARY KEY (country_code)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Países da simulação de IVA da UE';

-- -----------------------------------------------------------------------------
-- Dimensão: taxa de IVA oficial
-- ``category_group`` distingue a taxa geral da reduzida. ``valid_from`` e
-- ``source_url`` documentam a origem da taxa (Comissão Europeia - TEDB).
-- A chave é composta por país e grupo de categoria; não há histórico de
-- versões (SCD Type 2) nesta simulação, apenas a taxa em vigor.
-- -----------------------------------------------------------------------------
CREATE TABLE dim_vat_rate (
    country_code    CHAR(2)       NOT NULL,
    category_group  VARCHAR(20)   NOT NULL,
    rate            DECIMAL(5,2)  NOT NULL,
    valid_from      DATE          NOT NULL,
    source_url      VARCHAR(255)  NOT NULL,
    is_synthetic    TINYINT(1)    NOT NULL DEFAULT 1,
    PRIMARY KEY (country_code, category_group),
    CONSTRAINT fk_vat_rate_country
        FOREIGN KEY (country_code) REFERENCES dim_country (country_code)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Taxas de IVA oficiais usadas na simulação (TEDB)';

-- -----------------------------------------------------------------------------
-- Fato: declaração observável de IVA por linha de item
-- Grão: (order_id, order_item_id), exatamente o grão de fact_order_item.
--
-- Só entram colunas observáveis. Não há `expected_vat_cents`, `rate`,
-- `category_group`, `injected_error` nem `declaration_count`: isso tornaria a
-- deteção circular. O país verdadeiro e o valor esperado ficam no log de
-- auditoria (synthetic_error_log), que a view de deteção não consulta.
--
-- A declaração duplicada é representada pelo valor declarado a dobrar; o grão
-- factual mantém-se único.
--
-- Todas as colunas order_id usam CHAR(32) ascii_bin, alinhadas com as FKs de
-- fact_order_item e synthetic_error_log para evitar o erro MySQL 3780.
-- -----------------------------------------------------------------------------
CREATE TABLE fact_vat (
    order_id                CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    order_item_id           INT           NOT NULL,
    gross_cents             BIGINT        NOT NULL,
    declared_country_code   CHAR(2)       NOT NULL,
    declared_vat_cents      BIGINT        NOT NULL,
    is_synthetic            TINYINT(1)    NOT NULL DEFAULT 1,
    PRIMARY KEY (order_id, order_item_id),
    KEY idx_fact_vat_country (declared_country_code),
    CONSTRAINT fk_fact_vat_order_item
        FOREIGN KEY (order_id, order_item_id)
        REFERENCES fact_order_item (order_id, order_item_id),
    CONSTRAINT fk_fact_vat_country
        FOREIGN KEY (declared_country_code) REFERENCES dim_country (country_code)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Declaração observável de IVA por linha de item (sintética)';

-- -----------------------------------------------------------------------------
-- Registo de erros injetados (verdade de base para auditoria)
-- Uma linha por ocorrência. ``true_country_code`` e ``expected_vat_cents``
-- existem apenas aqui: a view de deteção não os usa.
--
-- ``error_type`` usa os cinco tipos controlados:
-- wrong_country_rate, vat_omitted, rounding, duplicate_declaration e
-- wrong_destination. ``detail`` explica o erro em linguagem legível.
-- -----------------------------------------------------------------------------
CREATE TABLE synthetic_error_log (
    error_id             BIGINT       NOT NULL AUTO_INCREMENT,
    order_id             CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    order_item_id        INT          NOT NULL,
    error_type           VARCHAR(30)  NOT NULL,
    detail               VARCHAR(255) NOT NULL,
    true_country_code    CHAR(2)      NOT NULL,
    expected_vat_cents   BIGINT       NOT NULL,
    declared_vat_cents   BIGINT       NOT NULL,
    is_synthetic         TINYINT(1)   NOT NULL DEFAULT 1,
    PRIMARY KEY (error_id),
    KEY idx_error_order_item (order_id, order_item_id),
    KEY idx_error_type (error_type),
    CONSTRAINT fk_error_fact_vat
        FOREIGN KEY (order_id, order_item_id)
        REFERENCES fact_vat (order_id, order_item_id),
    CONSTRAINT fk_error_true_country
        FOREIGN KEY (true_country_code) REFERENCES dim_country (country_code)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Verdade de base dos erros de IVA injetados na simulação';

-- -----------------------------------------------------------------------------
-- View de exceções de IVA (deteção independente)
-- -----------------------------------------------------------------------------
-- O IVA esperado é recalculado de forma cega:
--   1. O país de referência vem de dim_customer.country_code, não do log de
--      erros nem de fact_vat.
--   2. O grupo de categoria vem do produto (livros -> reduced; resto -> general).
--   3. A taxa oficial vem de dim_vat_rate para (país de referência, grupo).
--   4. recalculated_vat_cents = ROUND(gross_cents * rate / (1 + rate)), com
--      rate em decimal (23.00 / 100 = 0.23).
--
-- Só depois se compara com declared_vat_cents. Assim a view não sabe qual foi
-- o erro injetado e não pode "copiar" a resposta certa.
--
-- ``is_exception`` = 1 quando |gap| > 1 cêntimo. A tolerância absorve
-- arredondamentos legítimos de 1 cêntimo.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_vat_exceptions AS
WITH base AS (
    SELECT
        f.order_id,
        f.order_item_id,
        f.gross_cents,
        f.declared_country_code,
        f.declared_vat_cents,
        c.country_code AS reference_country_code,
        CASE
            WHEN LOWER(
                CONCAT(
                    COALESCE(p.category_name, ''),
                    ' ',
                    COALESCE(p.category_name_english, '')
                )
            ) REGEXP 'livro|book'
                THEN 'reduced'
            ELSE 'general'
        END AS category_group
    FROM fact_vat f
    JOIN fact_order_item i
        ON i.order_id = f.order_id
       AND i.order_item_id = f.order_item_id
    JOIN dim_customer c
        ON c.customer_id = i.customer_id
    LEFT JOIN dim_product p
        ON p.product_id = i.product_id
),
calc AS (
    SELECT
        b.order_id,
        b.order_item_id,
        b.gross_cents,
        b.declared_country_code,
        b.reference_country_code,
        b.category_group,
        r.rate,
        ROUND(
            b.gross_cents * (r.rate / 100) / (1 + (r.rate / 100))
        ) AS recalculated_vat_cents,
        b.declared_vat_cents
    FROM base b
    LEFT JOIN dim_vat_rate r
        ON r.country_code = b.reference_country_code
       AND r.category_group = b.category_group
)
SELECT
    order_id,
    order_item_id,
    gross_cents,
    declared_country_code,
    reference_country_code,
    category_group,
    rate,
    recalculated_vat_cents,
    declared_vat_cents,
    (declared_vat_cents - recalculated_vat_cents) AS vat_gap_cents,
    ABS(declared_vat_cents - recalculated_vat_cents) AS abs_gap,
    CASE
        WHEN ABS(declared_vat_cents - recalculated_vat_cents) <= 1
            THEN 'none'
        WHEN declared_country_code <> reference_country_code
            THEN 'wrong_destination'
        WHEN declared_vat_cents = 0
            THEN 'vat_omitted'
        ELSE 'value_mismatch'
    END AS exception_type,
    CASE
        WHEN ABS(declared_vat_cents - recalculated_vat_cents) > 1 THEN 1
        ELSE 0
    END AS is_exception
FROM calc;
