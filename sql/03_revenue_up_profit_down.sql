-- 问题：哪些门店在哪个月出现了“收入增长、利润反而下降”？
-- 用到：窗口函数 LAG ... PARTITION BY 门店，CTE 过滤
-- 怎么看：这是最常见的“假繁荣”：常见原因是促销让利过多、进价上涨或费用增加。
WITH s AS (
    SELECT f.store_key, f.month_key, f.revenue, f.operating_profit,
           f.gross_profit / NULLIF(f.revenue, 0)                                    AS gross_margin,
           LAG(f.revenue)          OVER (PARTITION BY f.store_key ORDER BY f.month_key) AS prev_revenue,
           LAG(f.operating_profit) OVER (PARTITION BY f.store_key ORDER BY f.month_key) AS prev_profit,
           LAG(f.gross_profit / NULLIF(f.revenue, 0))
                                   OVER (PARTITION BY f.store_key ORDER BY f.month_key) AS prev_gross_margin
    FROM fact_store_month f
)
SELECT d.store_name, s.month_key,
       s.revenue / NULLIF(s.prev_revenue, 0) - 1  AS revenue_growth,
       s.operating_profit - s.prev_profit         AS profit_change,
       s.gross_margin - s.prev_gross_margin       AS gross_margin_change
FROM s
JOIN dim_store d ON d.store_key = s.store_key
WHERE s.revenue > s.prev_revenue
  AND s.operating_profit < s.prev_profit
ORDER BY s.month_key, profit_change;
