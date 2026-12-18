-- 问题：最近有哪些经营异常？按类型、严重程度汇总，哪些门店预警最多？
-- 用到：GROUP BY 多列、条件计数、子查询取最近日期
-- 怎么看：先处理 High 级预警（High / Mid / Low = 高 / 中 / 低）；同一门店多种预警同时出现，往往是同一个根本原因。
SELECT alert_type,
       COALESCE(store_name, '全公司')                               AS store_name,
       COUNT(*)                                                     AS alerts,
       SUM(CASE WHEN severity = 'High' THEN 1 ELSE 0 END)              AS high,
       SUM(CASE WHEN severity = 'Mid' THEN 1 ELSE 0 END)              AS medium,
       MIN(start_date)                                              AS first_seen,
       MAX(end_date)                                                AS last_seen
FROM fact_alert
GROUP BY alert_type, COALESCE(store_name, '全公司')
ORDER BY high DESC, alerts DESC, alert_type, store_name;
