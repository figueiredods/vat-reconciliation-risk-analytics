-- =============================================================================
-- Qualidade de dados e view de reconciliação
-- -----------------------------------------------------------------------------
-- Este ficheiro contém:
--   1. Verificações de duplicados, órfãos e nulos.
--   2. A view v_order_reconciliation, ao grão de order_id.
--
-- Prevenção de fan-out: os totais de itens e de pagamentos são agregados em
-- CTEs separadas ANTES do JOIN. Se juntássemos as tabelas de fato linha a
-- linha, um pedido com 3 itens e 2 pagamentos geraria 6 linhas e os totais
-- ficariam multiplicados.
-- =============================================================================

USE vat_risk_analytics;

-- -----------------------------------------------------------------------------
-- 1. Verificações de qualidade
-- -----------------------------------------------------------------------------

-- 1.1 Duplicados na chave primária de cada tabela de fato.
--     Esperado: 0 linhas em ambos os resultados.
SELECT 'fact_order_item_duplicates' AS check_name, COUNT(*) AS total
FROM (
    SELECT order_id, order_item_id
    FROM fact_order_item
    GROUP BY order_id, order_item_id
    HAVING COUNT(*) > 1
) AS dup_items;

SELECT 'fact_payment_duplicates' AS check_name, COUNT(*) AS total
FROM (
    SELECT order_id, payment_sequential
    FROM fact_payment
    GROUP BY order_id, payment_sequential
    HAVING COUNT(*) > 1
) AS dup_payments;

-- 1.2 Órfãos: itens ou pagamentos cujo order_id não existe em fact_order_item
--     ou que não têm correspondência entre si. Neste modelo não existe tabela
--     de pedidos, por isso verificamos também datas e produtos sem dimensão.
SELECT 'payment_without_items' AS check_name, COUNT(*) AS total
FROM fact_payment p
LEFT JOIN fact_order_item i ON i.order_id = p.order_id
WHERE i.order_id IS NULL;

SELECT 'item_without_payment' AS check_name, COUNT(*) AS total
FROM fact_order_item i
LEFT JOIN fact_payment p ON p.order_id = i.order_id
WHERE p.order_id IS NULL;

SELECT 'item_without_product' AS check_name, COUNT(*) AS total
FROM fact_order_item i
LEFT JOIN dim_product d ON d.product_id = i.product_id
WHERE i.product_id IS NOT NULL AND d.product_id IS NULL;

SELECT 'fact_without_date' AS check_name, COUNT(*) AS total
FROM fact_order_item i
LEFT JOIN dim_date d ON d.date_key = i.date_key
WHERE i.date_key IS NOT NULL AND d.date_key IS NULL;

-- 1.3 Nulos em colunas financeiras e chaves obrigatórias.
SELECT 'fact_order_item_financial_nulls' AS check_name, COUNT(*) AS total
FROM fact_order_item
WHERE price IS NULL OR freight_value IS NULL;

SELECT 'fact_payment_financial_nulls' AS check_name, COUNT(*) AS total
FROM fact_payment
WHERE payment_value IS NULL;

SELECT 'fact_order_item_key_nulls' AS check_name, COUNT(*) AS total
FROM fact_order_item
WHERE order_id IS NULL OR order_item_id IS NULL;

SELECT 'fact_payment_key_nulls' AS check_name, COUNT(*) AS total
FROM fact_payment
WHERE order_id IS NULL OR payment_sequential IS NULL;

-- -----------------------------------------------------------------------------
-- 2. View de reconciliação ao grão de order_id
-- -----------------------------------------------------------------------------
-- Categorias de status, replicando a lógica do Pandas:
--   missing_payment -> tem itens, não tem pagamentos
--   missing_items   -> tem pagamentos, não tem itens
--   divergent       -> ambos existem e |diferença| > 1 cêntimo
--   ok              -> ambos existem e a diferença está dentro da tolerância
--
-- A diferença é calculada em cêntimos inteiros (ROUND(x * 100)) para evitar
-- erros de vírgula flutuante. As colunas financeiras ficam NULL quando o lado
-- não existe; não são preenchidas com zero antes de classificar.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_order_reconciliation AS
WITH items_agg AS (
    -- Agrega primeiro, ao grão de order_id. Isto é o que evita o fan-out.
    SELECT
        order_id,
        SUM(ROUND(price * 100) + ROUND(freight_value * 100)) AS items_total_cents,
        COUNT(*) AS item_lines
    FROM fact_order_item
    GROUP BY order_id
),
payments_agg AS (
    -- Agrega pagamentos ao mesmo grão antes de qualquer JOIN.
    SELECT
        order_id,
        SUM(ROUND(payment_value * 100)) AS payment_total_cents,
        COUNT(*) AS payment_lines
    FROM fact_payment
    GROUP BY order_id
),
order_ids AS (
    -- União das chaves para simular um FULL OUTER JOIN em MySQL.
    SELECT order_id FROM items_agg
    UNION
    SELECT order_id FROM payments_agg
)
SELECT
    o.order_id,
    p.payment_total_cents,
    i.items_total_cents,
    (p.payment_total_cents - i.items_total_cents) AS difference_cents,
    CASE
        WHEN i.order_id IS NULL THEN 'missing_items'
        WHEN p.order_id IS NULL THEN 'missing_payment'
        WHEN ABS(p.payment_total_cents - i.items_total_cents) > 1 THEN 'divergent'
        ELSE 'ok'
    END AS status,
    i.item_lines,
    p.payment_lines
FROM order_ids o
LEFT JOIN items_agg i    ON i.order_id = o.order_id
LEFT JOIN payments_agg p ON p.order_id = o.order_id;
