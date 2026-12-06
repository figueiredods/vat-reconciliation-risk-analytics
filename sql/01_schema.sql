-- =============================================================================
-- DDL do star schema de risco e reconciliação de IVA
-- -----------------------------------------------------------------------------
-- Modelo em estrela:
--   dim_date, dim_customer, dim_product, dim_order   -> dimensões
--   fact_order_item, fact_payment                    -> fatos
--
-- Grãos:
--   fact_order_item -> (order_id, order_item_id): uma linha por linha de item.
--   fact_payment    -> (order_id, payment_sequential): uma linha por pagamento.
--
-- Manter grãos ao nível da linha evita fan-out: um pedido com 3 itens e 2
-- pagamentos produz 3 linhas de item e 2 de pagamento, nunca 6.
--
-- NOTA: este ficheiro NÃO contém o nome da base de dados nem ``USE``. O nome
-- vem do ``DB_NAME`` do .env e é aplicado por ``src/db.py`` com backticks.
--
-- O script é idempotente: apaga a view e as tabelas antes de recriar, para
-- permitir correr do zero com um único comando.
-- =============================================================================

-- As views de IVA dependem de fact_order_item e das tabelas de IVA. Têm de ser
-- removidas antes de qualquer DROP TABLE para evitar o erro MySQL 3730
-- (foreign key/objeto dependente) ao reexecutar a carga.
DROP VIEW IF EXISTS v_detection_matrix;
DROP VIEW IF EXISTS v_false_positive_rate;
DROP VIEW IF EXISTS v_vat_exceptions;
DROP VIEW IF EXISTS v_order_reconciliation;

-- Ordem de remoção respeita as chaves estrangeiras:
--   1. registo de erros (depende de fact_vat)
--   2. fact_vat (depende de fact_order_item e dim_country)
--   3. factos de pedidos
--   4. dimensões
-- Sem os dois primeiros DROPs, o MariaDB/MySQL devolve o erro 3730 ao tentar
-- apagar fact_order_item, porque fact_vat ainda tem uma FK para essa tabela.
DROP TABLE IF EXISTS synthetic_error_log;
DROP TABLE IF EXISTS fact_vat;
DROP TABLE IF EXISTS fact_payment;
DROP TABLE IF EXISTS fact_order_item;
DROP TABLE IF EXISTS dim_order;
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
--
-- As chaves MD5 usam CHAR(32) ascii + ascii_bin: são hashes hexadecimais
-- fixos, por isso não precisam de utf8mb4 e a collation binária é mais justa
-- e rápida para igualdade exata.
-- -----------------------------------------------------------------------------
CREATE TABLE dim_customer (
    customer_id          CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    customer_unique_id   CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    zip_code_prefix      VARCHAR(10) NULL,
    city                 VARCHAR(100) NULL,
    state                CHAR(2)      NULL,
    country_code         CHAR(2)      NULL COMMENT 'País de referência UE; preenchido pela simulação de IVA',
    PRIMARY KEY (customer_id),
    KEY idx_dim_customer_unique (customer_unique_id),
    KEY idx_dim_customer_state (state),
    KEY idx_dim_customer_country (country_code)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Clientes com localização geográfica';

-- -----------------------------------------------------------------------------
-- Dimensão: produto
-- Inclui a tradução da categoria (CSV à parte) para permitir relatórios em
-- inglês sem perder o nome original em português. As duas categorias sem
-- tradução mantêm o nome original via COALESCE em transform.py.
-- -----------------------------------------------------------------------------
CREATE TABLE dim_product (
    product_id                  CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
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
-- Dimensão: pedido
-- Tabela pai de itens e pagamentos. Guardar o estado do pedido aqui permite
-- filtrar falsos positivos de reconciliação em pedidos canceled/unavailable
-- sem juntar o CSV de orders a cada consulta.
-- -----------------------------------------------------------------------------
CREATE TABLE dim_order (
    order_id                    CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    order_status                VARCHAR(30)  NOT NULL,
    order_purchase_timestamp    DATETIME     NOT NULL,
    date_key                    INT          NOT NULL,
    PRIMARY KEY (order_id),
    KEY idx_dim_order_status (order_status),
    KEY idx_dim_order_date (date_key),
    CONSTRAINT fk_dim_order_date
        FOREIGN KEY (date_key) REFERENCES dim_date (date_key)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Pedidos com estado e data de compra';

-- -----------------------------------------------------------------------------
-- Fato: linhas de encomenda
-- Uma linha por (order_id, order_item_id). O customer_id e o date_key vêm de
-- orders, permitindo filtrar itens por cliente e por data sem juntar orders.
--
-- Não há índice separado em order_id: a chave primária composta
-- (order_id, order_item_id) já tem order_id como prefixo, pelo que um índice
-- adicional seria redundante.
-- -----------------------------------------------------------------------------
CREATE TABLE fact_order_item (
    order_id        CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    order_item_id   INT           NOT NULL,
    product_id      CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    customer_id     CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    seller_id       CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NULL,
    date_key        INT           NULL,
    price           DECIMAL(12,2) NULL,
    freight_value   DECIMAL(12,2) NULL,
    PRIMARY KEY (order_id, order_item_id),
    KEY idx_fact_item_date (date_key),
    KEY idx_fact_item_product (product_id),
    KEY idx_fact_item_customer (customer_id),
    CONSTRAINT fk_fact_item_order
        FOREIGN KEY (order_id) REFERENCES dim_order (order_id),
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
--
-- Tal como nos itens, não há índice separado em order_id: a PK composta já o
-- cobre como prefixo.
-- -----------------------------------------------------------------------------
CREATE TABLE fact_payment (
    order_id            CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    payment_sequential  INT           NOT NULL,
    payment_type        VARCHAR(30)   NULL,
    installments        INT           NULL,
    payment_value       DECIMAL(12,2) NULL,
    date_key            INT           NULL,
    PRIMARY KEY (order_id, payment_sequential),
    KEY idx_fact_payment_date (date_key),
    KEY idx_fact_payment_type (payment_type),
    CONSTRAINT fk_fact_payment_order
        FOREIGN KEY (order_id) REFERENCES dim_order (order_id),
    CONSTRAINT fk_fact_payment_date
        FOREIGN KEY (date_key) REFERENCES dim_date (date_key)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_unicode_ci
  COMMENT = 'Fato ao grão order_id + payment_sequential';
