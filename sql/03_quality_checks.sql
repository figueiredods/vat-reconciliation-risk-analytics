-- =============================================================================
-- Verificações de qualidade de dados para validação automática
-- -----------------------------------------------------------------------------
-- Cada consulta devolve exatamente uma linha com:
--   check_name -> nome legível da regra
--   result     -> 'PASS' ou 'FAIL'
--   total      -> número de registos que violam a regra
--
-- O Python (src/load_mysql.py) executa este ficheiro e falha o pipeline se
-- qualquer resultado for diferente de 'PASS'.
--
-- Foram removidos os checks redundantes:
--   * duplicados de PK -> garantidos pela PRIMARY KEY
--   * nulos em chaves   -> garantidos por NOT NULL
--
-- Os casos de negócio esperados (pedidos sem itens ou sem pagamentos) NÃO são
-- erros de integridade: aparecem na view como missing_items/missing_payment.
-- =============================================================================

-- 1. Itens cujo order_id não existe em dim_order (tabela pai).
SELECT
    'fact_order_item_orphan_order' AS check_name,
    IF(COUNT(DISTINCT f.order_id) = 0, 'PASS', 'FAIL') AS result,
    COUNT(DISTINCT f.order_id) AS total
FROM fact_order_item f
LEFT JOIN dim_order o ON o.order_id = f.order_id
WHERE o.order_id IS NULL;

-- 2. Pagamentos cujo order_id não existe em dim_order (tabela pai).
SELECT
    'fact_payment_orphan_order' AS check_name,
    IF(COUNT(DISTINCT p.order_id) = 0, 'PASS', 'FAIL') AS result,
    COUNT(DISTINCT p.order_id) AS total
FROM fact_payment p
LEFT JOIN dim_order o ON o.order_id = p.order_id
WHERE o.order_id IS NULL;

-- 3. Itens cujo customer_id não existe em dim_customer.
SELECT
    'fact_order_item_orphan_customer' AS check_name,
    IF(COUNT(DISTINCT f.order_id) = 0, 'PASS', 'FAIL') AS result,
    COUNT(DISTINCT f.order_id) AS total
FROM fact_order_item f
LEFT JOIN dim_customer c ON c.customer_id = f.customer_id
WHERE f.customer_id IS NOT NULL AND c.customer_id IS NULL;

-- 4. Itens cujo product_id não existe em dim_product.
SELECT
    'fact_order_item_orphan_product' AS check_name,
    IF(COUNT(*) = 0, 'PASS', 'FAIL') AS result,
    COUNT(*) AS total
FROM fact_order_item f
LEFT JOIN dim_product p ON p.product_id = f.product_id
WHERE f.product_id IS NOT NULL AND p.product_id IS NULL;

-- 5. Itens cuja date_key não existe em dim_date.
SELECT
    'fact_order_item_orphan_date' AS check_name,
    IF(COUNT(*) = 0, 'PASS', 'FAIL') AS result,
    COUNT(*) AS total
FROM fact_order_item f
LEFT JOIN dim_date d ON d.date_key = f.date_key
WHERE f.date_key IS NOT NULL AND d.date_key IS NULL;

-- 6. Pagamentos cuja date_key não existe em dim_date.
SELECT
    'fact_payment_orphan_date' AS check_name,
    IF(COUNT(*) = 0, 'PASS', 'FAIL') AS result,
    COUNT(*) AS total
FROM fact_payment p
LEFT JOIN dim_date d ON d.date_key = p.date_key
WHERE p.date_key IS NOT NULL AND d.date_key IS NULL;
