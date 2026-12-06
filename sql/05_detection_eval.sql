-- =============================================================================
-- Avaliação da deteção: erro injetado vs erro detetado
-- -----------------------------------------------------------------------------
-- A verdade de base está em synthetic_error_log. A deteção está em
-- v_vat_exceptions. Esta view junta as duas pelo grão (order_id,
-- order_item_id) e calcula, por tipo de erro:
--   injected_count     -> quantas ocorrências foram injetadas
--   detected_count     -> quantas dessas foram assinaladas (is_exception = 1)
--   detection_rate_pct -> percentagem detetada
--
-- Uma linha pode ter no máximo um erro injetado (o simulador escolhe uma
-- categoria por linha), pelo que não há dupla contagem.
-- =============================================================================

DROP VIEW IF EXISTS v_detection_matrix;

CREATE OR REPLACE VIEW v_detection_matrix AS
SELECT
    e.error_type AS injected_error,
    COUNT(*) AS injected_count,
    SUM(CASE WHEN v.is_exception = 1 THEN 1 ELSE 0 END) AS detected_count,
    ROUND(
        100.0 * SUM(CASE WHEN v.is_exception = 1 THEN 1 ELSE 0 END) / COUNT(*),
        2
    ) AS detection_rate_pct
FROM synthetic_error_log e
JOIN v_vat_exceptions v
    ON v.order_id = e.order_id
   AND v.order_item_id = e.order_item_id
GROUP BY e.error_type;

-- -----------------------------------------------------------------------------
-- Falsos positivos: linhas sem erro injetado que a view assinalou como
-- exceção. É o complemento da matriz e permite avaliar o custo do detetor.
-- -----------------------------------------------------------------------------
DROP VIEW IF EXISTS v_false_positive_rate;

CREATE OR REPLACE VIEW v_false_positive_rate AS
SELECT
    COUNT(*) AS clean_rows,
    SUM(CASE WHEN v.is_exception = 1 THEN 1 ELSE 0 END) AS false_positives,
    ROUND(
        100.0 * SUM(CASE WHEN v.is_exception = 1 THEN 1 ELSE 0 END) / COUNT(*),
        2
    ) AS false_positive_rate_pct
FROM fact_vat f
LEFT JOIN synthetic_error_log e
    ON e.order_id = f.order_id
   AND e.order_item_id = f.order_item_id
JOIN v_vat_exceptions v
    ON v.order_id = f.order_id
   AND v.order_item_id = f.order_item_id
WHERE e.error_id IS NULL;
