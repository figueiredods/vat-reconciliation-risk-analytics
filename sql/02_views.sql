-- =============================================================================
-- View de reconciliação financeira ao grão de order_id
-- -----------------------------------------------------------------------------
-- Prevenção de fan-out: os totais de itens e de pagamentos são agregados em
-- CTEs separadas ANTES do JOIN. Se juntássemos as tabelas de fato linha a
-- linha, um pedido com 3 itens e 2 pagamentos geraria 6 linhas e os totais
-- ficariam multiplicados.
--
-- A view acrescenta atributos para filtrar falsos positivos:
--   order_status  -> veio de dim_order (ex.: canceled/unavailable)
--   date_key      -> veio de dim_order, para análises temporais
--   state         -> veio de dim_customer, via customer_id dos itens
--
-- As quatro categorias replicam exatamente a lógica do Pandas:
--   missing_payment -> tem itens, não tem pagamentos
--   missing_items   -> tem pagamentos, não tem itens
--   divergent       -> ambos existem e |diferença| > 1 cêntimo
--   ok              -> ambos existem e a diferença está dentro da tolerância
--
-- A diferença é calculada em cêntimos inteiros (ROUND(x * 100)) para evitar
-- erros de vírgula flutuante. As colunas financeiras ficam NULL quando o lado
-- não existe; não são preenchidas com zero antes de classificar.
-- =============================================================================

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
    -- A base são os pedidos com movimento; dim_order é usada apenas para
    -- enriquecer com estado e data.
    SELECT order_id FROM items_agg
    UNION
    SELECT order_id FROM payments_agg
),
order_customer AS (
    -- Um pedido tem sempre o mesmo cliente em todas as linhas de item.
    -- O MIN evita fan-out caso exista mais do que uma linha por pedido.
    SELECT
        order_id,
        MIN(customer_id) AS customer_id
    FROM fact_order_item
    GROUP BY order_id
)
SELECT
    o.order_id,
    d.order_status,
    d.date_key,
    c.state,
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
LEFT JOIN items_agg i       ON i.order_id = o.order_id
LEFT JOIN payments_agg p    ON p.order_id = o.order_id
LEFT JOIN dim_order d       ON d.order_id = o.order_id
LEFT JOIN order_customer oc ON oc.order_id = o.order_id
LEFT JOIN dim_customer c    ON c.customer_id = oc.customer_id;
