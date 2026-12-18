-- 问题：最近一个月，哪家门店赚得最多？每家店的利润占全公司多少？
-- 用到：子查询取最近月份、RANK() 排名、SUM() OVER () 求占比、JOIN 维度表
-- 注意：空值（NULL）在不同数据库里排序位置不同（SQLite 排最后，PostgreSQL 排最前），所以先把空值过滤掉。
-- 怎么看：利润排名和收入排名不一致的门店，说明毛利率或费用结构有差异，值得单独看。
WITH latest AS (SELECT MAX(month_key) AS month_key FROM fact_store_month)
SELECT s.store_name,
       f.revenue,
       f.operating_profit,
       f.operating_profit / NULLIF(f.revenue, 0)                        AS operating_margin,
       RANK() OVER (ORDER BY f.operating_profit DESC)                   AS profit_rank,
       RANK() OVER (ORDER BY f.revenue DESC)                            AS revenue_rank,
       f.revenue / NULLIF(SUM(f.revenue) OVER (), 0)                    AS revenue_share
FROM fact_store_month f
JOIN latest l   ON f.month_key = l.month_key
JOIN dim_store s ON s.store_key = f.store_key
WHERE f.revenue IS NOT NULL                        -- 只比较有损益数据的门店
ORDER BY profit_rank, s.store_name;
