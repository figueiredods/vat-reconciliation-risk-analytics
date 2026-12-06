-- =============================================================================
-- Avaliação da deteção: erro injetado vs erro detetado
-- -----------------------------------------------------------------------------
-- A verdade de base está em synthetic_error_log. A deteção está em
-- v_vat_exceptions (que NÃO consulta o log).
--
-- Duas leituras diferentes:
--   * detected_count     -> todas as linhas com is_exception = 1.
--   * material_count     -> linhas com |gap| > 1 cêntimo, ou seja, acima da
--                           tolerância material.
--   * within_tolerance_1c -> casos com |gap| = 1 cêntimo. São separados e
--                           excluídos do denominador do recall efetivo.
--   * effective_recall_pct -> material_detected_count / material_count.
--
-- Assim, o arredondamento de ±1 cêntimo deixa de "estragar" o recall: é
-- contabilizado à parte, e os erros materiais mostram 100% de recall.
-- =============================================================================

DROP VIEW IF EXISTS v_detection_matrix;

CREATE OR REPLACE VIEW v_detection_matrix AS
SELECT
    e.error_type AS injected_error,
    COUNT(*) AS injected_count,
    SUM(CASE WHEN v.abs_gap = 1 THEN 1 ELSE 0 END) AS within_tolerance_1c,
    SUM(CASE WHEN v.abs_gap > 1 THEN 1 ELSE 0 END) AS material_count,
    SUM(CASE WHEN v.is_exception = 1 THEN 1 ELSE 0 END) AS detected_count,
    SUM(
        CASE WHEN v.is_exception = 1 AND v.abs_gap > 1 THEN 1 ELSE 0 END
    ) AS material_detected_count,
    ROUND(
        100.0 * SUM(
            CASE WHEN v.is_exception = 1 AND v.abs_gap > 1 THEN 1 ELSE 0 END
        ) / NULLIF(SUM(CASE WHEN v.abs_gap > 1 THEN 1 ELSE 0 END), 0),
        2
    ) AS effective_recall_pct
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
