-- 问题：每家门店最近一个月的经营利润比上月变了多少？分别是收入、毛利率、费用带来的影响是多少？
-- 用到：自连接（本月 JOIN 上月）、利润桥（Profit Bridge）拆解
-- 拆解公式：利润变化 = (本月收入 − 上月收入) × 上月毛利率      ← 收入（量）的影响
--                    + 本月收入 × (本月毛利率 − 上月毛利率)    ← 毛利率（价/成本）的影响
--                    − (本月费用 − 上月费用)                    ← 费用的影响
--           三项加起来正好等于实际的利润变化，可以用 check_total 列核对。
-- 怎么看：绝对值最大的那一项就是利润变化的主要原因；毛利率影响为负，先查折扣和进价。
WITH months AS (
    SELECT month_key, ROW_NUMBER() OVER (ORDER BY month_key DESC) AS rn
    FROM (SELECT DISTINCT month_key FROM fact_store_month) x
),
cur AS (SELECT f.* FROM fact_store_month f JOIN months m ON f.month_key = m.month_key AND m.rn = 1),
prv AS (SELECT f.* FROM fact_store_month f JOIN months m ON f.month_key = m.month_key AND m.rn = 2)
SELECT d.store_name,
       c.month_key,
       c.operating_profit - p.operating_profit                                          AS profit_change,
       (c.revenue - p.revenue) * (p.gross_profit / NULLIF(p.revenue, 0))                AS volume_effect,
       c.revenue * (c.gross_profit / NULLIF(c.revenue, 0) - p.gross_profit / NULLIF(p.revenue, 0)) AS margin_effect,
       -(c.opex - p.opex)                                                               AS expense_effect,
       (c.revenue - p.revenue) * (p.gross_profit / NULLIF(p.revenue, 0))
         + c.revenue * (c.gross_profit / NULLIF(c.revenue, 0) - p.gross_profit / NULLIF(p.revenue, 0))
         - (c.opex - p.opex)                                                            AS check_total
FROM cur c
JOIN prv p       ON p.store_key = c.store_key
JOIN dim_store d ON d.store_key = c.store_key
ORDER BY profit_change;
