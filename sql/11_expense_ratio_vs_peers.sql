-- 问题：哪些门店的人工、房租占收入的比例明显高于同月其他门店？
-- 用到：窗口函数 AVG() OVER (PARTITION BY 月份) 求同月平均、和平均值比较
-- 怎么看：比同月平均高出很多的门店，可能是排班过多、租金过高，或者收入太低把占比“抬”高了。
WITH r AS (
    SELECT f.month_key, f.store_key,
           f.labor / NULLIF(f.revenue, 0) AS labor_ratio,
           f.rent  / NULLIF(f.revenue, 0) AS rent_ratio
    FROM fact_store_month f
    WHERE f.revenue > 0
),
p AS (
    SELECT r.month_key, r.store_key,
           r.labor_ratio,
           r.labor_ratio - AVG(r.labor_ratio) OVER (PARTITION BY r.month_key) AS labor_vs_peers,
           r.rent_ratio,
           r.rent_ratio  - AVG(r.rent_ratio)  OVER (PARTITION BY r.month_key) AS rent_vs_peers
    FROM r
)
SELECT p.month_key, s.store_name, p.labor_ratio, p.labor_vs_peers, p.rent_ratio, p.rent_vs_peers
FROM p
JOIN dim_store s ON s.store_key = p.store_key
ORDER BY p.month_key, p.labor_vs_peers IS NULL, p.labor_vs_peers DESC, s.store_name;   -- 空值统一排最后
