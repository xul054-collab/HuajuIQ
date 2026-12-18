-- 问题：按周报 / 月报 / 季报看销售额，每一期比上一期涨了还是跌了？
-- 用到：期间维度 + 桥表（一张表同时支持周 / 月 / 季）、按期间类型分区的 LAG 窗口函数
-- 怎么看：周报看短期波动（促销、节假日），月报 / 季报看趋势；只统计完整的期间，半周、半月不进报表。
WITH period_sales AS (
    SELECT p.period_type, p.type_order, p.period_seq, p.period_key, p.days,
           SUM(s.net_amount)                                         AS sales
    FROM dim_period p
    JOIN bridge_period_date b ON b.period_key = p.period_key
    JOIN fact_store_day s     ON s.date_key = b.date_key
    GROUP BY p.period_type, p.type_order, p.period_seq, p.period_key, p.days
)
SELECT period_type,
       period_key,
       ROUND(sales, 2)                                                          AS sales,
       ROUND(sales / days, 2)                                                   AS sales_per_day,
       ROUND(LAG(sales) OVER (PARTITION BY period_type ORDER BY period_seq), 2)  AS prev_sales,
       ROUND(sales / NULLIF(LAG(sales) OVER (PARTITION BY period_type ORDER BY period_seq), 0) - 1, 4)
                                                                                AS change_vs_prev
FROM period_sales
ORDER BY type_order, period_seq;
