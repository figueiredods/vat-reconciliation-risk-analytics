-- =============================================================================
-- Modelo de IVA sintético e view de exceções
-- -----------------------------------------------------------------------------
-- Este ficheiro cria as tabelas do simulador de IVA da UE e a view que compara
-- o IVA esperado com o IVA declarado.
--
-- IMPORTANTE: as taxas e as vendas são uma SIMULAÇÃO. O dataset Olist é
-- brasileiro e real, mas os países da UE, as taxas e os erros injetados são
-- sintéticos, aplicados apenas para fins de análise e deteção.
--
-- Todas as tabelas têm ``is_synthetic = 1`` para nunca serem confundidas com
-- dados reais de produção.
--
-- Idempotência: a view e as tabelas são apagadas antes de serem recriadas,
-- pelo que o script pode correr repetidamente.
-- =============================================================================

-- A view de avaliação depende da view de exceções e da tabela de erros, por
-- isso é removida primeiro. A view de exceções depende de fact_vat e de
-- dim_vat_rate.
DROP VIEW IF EXISTS v_detection_matrix;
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
-- versões nesta simulação, apenas a taxa em vigor.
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
-- Fato: IVA por linha de item
-- Grão: (order_id, order_item_id), exatamente o grão de fact_order_item.
-- O valor bruto inclui IVA. ``expected_vat_cents`` é calculado com a taxa
-- correta; ``declared_vat_cents`` é o valor efetivamente declarado, que pode
-- conter um erro injetado.
--
-- ``declaration_count`` permite representar uma declaração duplicada sem
-- duplicar a linha factual (o grão tem de permanecer único): 1 = normal,
-- 2 = o mesmo item foi declarado duas vezes.
--
-- ``injected_error`` guarda o rótulo do erro para auditoria e avaliação; não
-- deve ser usado pelo detetor, que só pode olhar para os valores observados.
-- -----------------------------------------------------------------------------
CREATE TABLE fact_vat (
    order_id            CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    order_item_id       INT           NOT NULL,
    country_code        CHAR(2)       NOT NULL,
    category_group      VARCHAR(20)   NOT NULL,
    gross_cents         BIGINT        NOT NULL,
    rate                DECIMAL(5,2)  NOT NULL,
    expected_vat_cents  BIGINT        NOT NULL,
    declared_vat_cents  BIGINT        NOT NULL,
    declaration_count   INT           NOT NULL DEFAULT 1,
    injected_error      VARCHAR(30)   NULL,
    is_synthetic        TINYINT(1)    NOT NULL DEFAULT 1,
    PRIMARY KEY (order_id, order_item_id),
    KEY idx_fact_vat_country (country_code),
    KEY idx_fact_vat_error (injected_error),
    CONSTRAINT fk_fact_vat_order_item
        FOREIGN KEY (order_id, order_item_id)
        REFERENCES fact_order_item (order_id, order_item_id),
    CONSTRAINT fk_fact_vat_country
        FOREIGN KEY (country_code) REFERENCES dim_country (country_code)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'IVA esperado vs declarado por linha de item (sintético)';

-- -----------------------------------------------------------------------------
-- Registo de erros injetados
-- Uma linha por ocorrência. ``error_type`` usa os cinco tipos controlados:
-- wrong_country_rate, vat_omitted, rounding, duplicate_declaration e
-- wrong_destination. ``detail`` explica o erro em linguagem legível.
-- -----------------------------------------------------------------------------
CREATE TABLE synthetic_error_log (
    error_id             BIGINT       NOT NULL AUTO_INCREMENT,
    order_id             CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    order_item_id        INT          NOT NULL,
    error_type           VARCHAR(30)  NOT NULL,
    detail               VARCHAR(255) NOT NULL,
    expected_vat_cents   BIGINT       NOT NULL,
    declared_vat_cents   BIGINT       NOT NULL,
    is_synthetic         TINYINT(1)   NOT NULL DEFAULT 1,
    PRIMARY KEY (error_id),
    KEY idx_error_order_item (order_id, order_item_id),
    KEY idx_error_type (error_type),
    CONSTRAINT fk_error_fact_vat
        FOREIGN KEY (order_id, order_item_id)
        REFERENCES fact_vat (order_id, order_item_id)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Verdade de base dos erros de IVA injetados na simulação';

-- -----------------------------------------------------------------------------
-- View de exceções de IVA
-- -----------------------------------------------------------------------------
-- ``vat_gap_cents`` = declarado - esperado (positivo = IVA a mais).
-- ``abs_gap`` = valor absoluto da diferença.
-- ``is_exception`` = 1 apenas quando |diferença| > 1 cêntimo. A tolerância de
-- 1 cêntimo absorve arredondamentos legítimos, mas deixa passar erros de 2
-- cêntimos ou mais.
--
-- ``exception_type`` dá prioridade à causa mais específica:
--   duplicate_declaration -> declaration_count > 1
--   vat_omitted           -> declarado a zero com esperado positivo
--   wrong_rate            -> taxa gravada não corresponde à taxa oficial do
--                            país/grupo registado (inclui taxa de outro país)
--   value_mismatch        -> qualquer outra diferença acima da tolerância
--   none                  -> dentro da tolerância
--
-- Nota: um país de destino errado pode aparecer como value_mismatch, porque a
-- taxa gravada é coerente com o país errado; a view não conhece o país real.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_vat_exceptions AS
SELECT
    f.order_id,
    f.order_item_id,
    f.country_code,
    f.category_group,
    f.gross_cents,
    f.rate,
    f.expected_vat_cents,
    f.declared_vat_cents,
    f.declaration_count,
    f.injected_error,
    (f.declared_vat_cents - f.expected_vat_cents) AS vat_gap_cents,
    ABS(f.declared_vat_cents - f.expected_vat_cents) AS abs_gap,
    CASE
        WHEN ABS(f.declared_vat_cents - f.expected_vat_cents) <= 1
            THEN 'none'
        WHEN f.declaration_count > 1
            THEN 'duplicate_declaration'
        WHEN f.declared_vat_cents = 0 AND f.expected_vat_cents > 0
            THEN 'vat_omitted'
        WHEN r.rate IS NULL OR f.rate <> r.rate
            THEN 'wrong_rate'
        ELSE 'value_mismatch'
    END AS exception_type,
    CASE
        WHEN ABS(f.declared_vat_cents - f.expected_vat_cents) > 1 THEN 1
        ELSE 0
    END AS is_exception
FROM fact_vat f
LEFT JOIN dim_vat_rate r
    ON r.country_code = f.country_code
   AND r.category_group = f.category_group;
