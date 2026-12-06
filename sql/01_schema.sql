-- =============================================================================
-- DDL do star schema de risco e reconciliação de IVA
-- -----------------------------------------------------------------------------
-- Modelo em estrela:
--   dim_date, dim_customer, dim_product  -> dimensões
--   fact_order_item, fact_payment        -> fatos
--
-- Grãos:
--   fact_order_item -> (order_id, order_item_id): uma linha por linha de item.
--   fact_payment    -> (order_id, payment_sequential): uma linha por pagamento.
--
-- Manter grãos ao nível da linha evita fan-out: um pedido com 3 itens e 2
-- pagamentos produz 3 linhas de item e 2 de pagamento, nunca 6.
--
-- O script é idempotente: apaga a view e as tabelas antes de recriar, para
-- permitir correr do zero com um único comando.
-- =============================================================================

CREATE DATABASE IF NOT EXISTS vat_risk_analytics
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE vat_risk_analytics;

-- A view depende das tabelas, por isso é removida primeiro.
DROP VIEW IF EXISTS v_order_reconciliation;

-- Ordem de remoção respeita as chaves estrangeiras (fatos antes das dimensões).
DROP TABLE IF EXISTS fact_payment;
DROP TABLE IF EXISTS fact_order_item;
DROP TABLE IF EXISTS dim_product;
DROP TABLE IF EXISTS dim_customer;
DROP TABLE IF EXISTS dim_date;

-- -----------------------------------------------------------------------------
-- Dimensão: data
-- Chave natural no formato YYYYMMDD, o que a torna legível e ordenável.
-- -----------------------------------------------------------------------------
CREATE TABLE dim_date (
    date_key        INT           NOT NULL,
    full_date       DATE          NOT NULL,
    year_number     SMALLINT      NOT NULL,
    quarter_number  TINYINT       NOT NULL,
    month_number    TINYINT       NOT NULL,
    month_name      VARCHAR(20)   NOT NULL,
    day_number      TINYINT       NOT NULL,
    weekday_number  TINYINT       NOT NULL COMMENT '1=segunda ... 7=domingo',
    weekday_name    VARCHAR(20)   NOT NULL,
    is_weekend      TINYINT(1)    NOT NULL DEFAULT 0,
    PRIMARY KEY (date_key),
    UNIQUE KEY uq_dim_date_full_date (full_date),
    KEY idx_dim_date_year_month (year_number, month_number)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Calendário derivado das datas de compra dos pedidos';

-- -----------------------------------------------------------------------------
-- Dimensão: cliente
-- Chave natural customer_id (o customer_unique_id identifica a pessoa real;
-- um mesmo cliente pode ter vários customer_id em compras distintas).
-- -----------------------------------------------------------------------------
CREATE TABLE dim_customer (
    customer_id          VARCHAR(32)  NOT NULL,
    customer_unique_id   VARCHAR(32)  NULL,
    zip_code_prefix      VARCHAR(10)  NULL,
    city                 VARCHAR(100) NULL,
    state                CHAR(2)      NULL,
    PRIMARY KEY (customer_id),
    KEY idx_dim_customer_unique (customer_unique_id),
    KEY idx_dim_customer_state (state)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Clientes com localização geográfica';

-- -----------------------------------------------------------------------------
-- Dimensão: produto
-- Inclui a tradução da categoria (CSV à parte) para permitir relatórios em
-- inglês sem perder o nome original em português.
-- -----------------------------------------------------------------------------
CREATE TABLE dim_product (
    product_id                  VARCHAR(32)  NOT NULL,
    category_name               VARCHAR(100) NULL,
    category_name_english       VARCHAR(100) NULL,
    weight_g                    INT          NULL,
    length_cm                   INT          NULL,
    height_cm                   INT          NULL,
    width_cm                    INT          NULL,
    PRIMARY KEY (product_id),
    KEY idx_dim_product_category (category_name),
    KEY idx_dim_product_category_en (category_name_english)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Produtos com categoria original e traduzida';

-- -----------------------------------------------------------------------------
-- Fato: linhas de encomenda
-- Uma linha por (order_id, order_item_id). O customer_id e o date_key vêm de
-- orders, permitindo filtrar itens por cliente e por data sem juntar orders.
-- -----------------------------------------------------------------------------
CREATE TABLE fact_order_item (
    order_id        VARCHAR(32)   NOT NULL,
    order_item_id   INT           NOT NULL,
    product_id      VARCHAR(32)   NULL,
    customer_id     VARCHAR(32)   NULL,
    seller_id       VARCHAR(32)   NULL,
    date_key        INT           NULL,
    price           DECIMAL(12,2) NULL,
    freight_value   DECIMAL(12,2) NULL,
    PRIMARY KEY (order_id, order_item_id),
    KEY idx_fact_item_order (order_id),
    KEY idx_fact_item_date (date_key),
    KEY idx_fact_item_product (product_id),
    KEY idx_fact_item_customer (customer_id),
    CONSTRAINT fk_fact_item_product
        FOREIGN KEY (product_id) REFERENCES dim_product (product_id),
    CONSTRAINT fk_fact_item_customer
        FOREIGN KEY (customer_id) REFERENCES dim_customer (customer_id),
    CONSTRAINT fk_fact_item_date
        FOREIGN KEY (date_key) REFERENCES dim_date (date_key)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Fato ao grão order_id + order_item_id';

-- -----------------------------------------------------------------------------
-- Fato: pagamentos
-- Uma linha por (order_id, payment_sequential). Vários pagamentos do mesmo
-- pedido (cartão + voucher) são linhas distintas, somadas só na view.
-- -----------------------------------------------------------------------------
CREATE TABLE fact_payment (
    order_id            VARCHAR(32)   NOT NULL,
    payment_sequential  INT           NOT NULL,
    payment_type        VARCHAR(30)   NULL,
    installments        INT           NULL,
    payment_value       DECIMAL(12,2) NULL,
    date_key            INT           NULL,
    PRIMARY KEY (order_id, payment_sequential),
    KEY idx_fact_payment_order (order_id),
    KEY idx_fact_payment_date (date_key),
    KEY idx_fact_payment_type (payment_type),
    CONSTRAINT fk_fact_payment_date
        FOREIGN KEY (date_key) REFERENCES dim_date (date_key)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Fato ao grão order_id + payment_sequential';
