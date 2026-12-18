-- 问题：每家门店的日销售趋势怎么样？（去掉每天的波动，看 7 日移动平均）
-- 用到：窗口函数的“滑动窗口” ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
-- 怎么看：7 日均值持续向下的门店，比单日下降更值得关注；单日骤降可能只是天气或节假日。
SELECT s.store_name, f.date_key, f.net_amount,
       AVG(f.net_amount) OVER (PARTITION BY f.store_key ORDER BY f.date_key
                               ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)      AS ma7,
       COUNT(*)          OVER (PARTITION BY f.store_key ORDER BY f.date_key
                               ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)      AS days_in_window
FROM fact_store_day f
JOIN dim_store s ON s.store_key = f.store_key
ORDER BY s.store_name, f.date_key;
