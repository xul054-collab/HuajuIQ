-- 问题：一周里哪几天卖得最好？周末比工作日高多少？
-- 用到：维度表 JOIN、CASE WHEN 分组、AVG、窗口函数 AVG() OVER () 求整体均值作对比
-- 怎么看：指数 > 1 表示比平均日好。排班、备货、促销可以按这个节奏安排。
WITH daily AS (
    SELECT d.date_key, d.weekday, d.is_weekend, SUM(f.net_amount) AS net_amount
    FROM fact_store_day f
    JOIN dim_date d ON d.date_key = f.date_key
    GROUP BY d.date_key, d.weekday, d.is_weekend
),
by_weekday AS (
    SELECT weekday,
           CASE WHEN weekday IN (6, 7) THEN '周末' ELSE '工作日' END AS day_type,
           AVG(net_amount) AS avg_daily_sales,
           COUNT(*)        AS days
    FROM daily
    GROUP BY weekday
)
SELECT weekday, day_type, avg_daily_sales, days,
       avg_daily_sales / NULLIF(AVG(avg_daily_sales) OVER (), 0) AS index_vs_average
FROM by_weekday
ORDER BY weekday;
