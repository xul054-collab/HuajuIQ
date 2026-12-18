-- 问题：哪些商品贡献了大部分销售额？（帕累托 / ABC 分类）
-- 用到：窗口函数求累计占比 SUM() OVER (ORDER BY ... ROWS UNBOUNDED PRECEDING)、CASE 分档
-- 分档规则：按销售额从高到低累加，进入该商品之前的累计占比 < 70% 为 A，< 90% 为 B，其余为 C。
-- 注意：排序时先把金额四舍五入到 6 位小数，再按商品编码排：金额完全相同的商品，两种数据库排出来的顺序一样。
-- 怎么看：A 类商品要保证不断货；C 类长尾商品可以考虑精简，减少库存和损耗。
WITH p AS (
    SELECT f.product_key, SUM(f.net_amount) AS net_amount
    FROM fact_sales f
    GROUP BY f.product_key
    HAVING SUM(f.net_amount) > 0
),
c AS (
    SELECT product_key, net_amount,
           net_amount / SUM(net_amount) OVER ()                                         AS share,
           SUM(net_amount) OVER (ORDER BY ROUND(net_amount, 6) DESC, product_key ROWS UNBOUNDED PRECEDING)
             / SUM(net_amount) OVER ()                                                  AS cum_share
    FROM p
)
SELECT d.product_name, d.category, c.net_amount, c.share, c.cum_share,
       CASE WHEN c.cum_share - c.share < 0.7 THEN 'A'
            WHEN c.cum_share - c.share < 0.9 THEN 'B'
            ELSE 'C' END AS abc_class
FROM c
JOIN dim_product d ON d.product_key = c.product_key
ORDER BY c.cum_share, c.product_key;
