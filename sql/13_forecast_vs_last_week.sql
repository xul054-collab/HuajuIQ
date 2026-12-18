-- 问题：模型预测下周每家店卖多少？和最近一周的实际销售比，是增长还是下降？
-- 用到：两个汇总结果 JOIN、子查询取最近 7 天（用日期维度的序号，不依赖数据库的日期函数）
-- 怎么看：预测比上周低很多的门店，提前排查原因；预测高的门店要提前备货、排班。
WITH last_days AS (
    SELECT date_key FROM (
        SELECT date_key, ROW_NUMBER() OVER (ORDER BY date_key DESC) AS rn
        FROM (SELECT DISTINCT date_key FROM fact_store_day) x
    ) y WHERE rn <= 7
),
actual AS (
    SELECT f.store_key, SUM(f.net_amount) AS last_7_days
    FROM fact_store_day f JOIN last_days d ON d.date_key = f.date_key
    GROUP BY f.store_key
),
fc AS (
    SELECT store_key, SUM(forecast_amount) AS next_7_days, MAX(method) AS method
    FROM fact_forecast GROUP BY store_key
)
SELECT s.store_name, a.last_7_days, fc.next_7_days,
       fc.next_7_days / NULLIF(a.last_7_days, 0) - 1 AS change, fc.method
FROM fc
JOIN actual a    ON a.store_key = fc.store_key
JOIN dim_store s ON s.store_key = fc.store_key
ORDER BY ROUND(fc.next_7_days / NULLIF(a.last_7_days, 0) - 1, 4), s.store_name;   -- 先四舍五入再排序，避免极小的计算误差影响顺序
