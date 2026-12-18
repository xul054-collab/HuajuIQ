-- 问题：公司每个月的收入、毛利率、经营利润率是多少？和上个月比变化多少？
-- 用到：CTE、聚合、窗口函数 LAG、NULLIF 防止除以 0
-- 怎么看：毛利率环比下降但收入上升，通常是打折促销或进价上涨；经营利润率下降更多，说明费用也在涨。
WITH m AS (
    SELECT month_key,
           SUM(revenue)          AS revenue,
           SUM(gross_profit)     AS gross_profit,
           SUM(opex)             AS opex,
           SUM(operating_profit) AS operating_profit
    FROM fact_store_month
    GROUP BY month_key
)
SELECT month_key,
       revenue,
       gross_profit / NULLIF(revenue, 0)                                   AS gross_margin,
       operating_profit,
       operating_profit / NULLIF(revenue, 0)                               AS operating_margin,
       revenue / NULLIF(LAG(revenue) OVER (ORDER BY month_key), 0) - 1     AS revenue_mom,
       gross_profit / NULLIF(revenue, 0)
         - LAG(gross_profit / NULLIF(revenue, 0)) OVER (ORDER BY month_key) AS gross_margin_change
FROM m
ORDER BY month_key;
