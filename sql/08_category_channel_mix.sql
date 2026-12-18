-- 问题：各品类在门店和外卖两个渠道各卖了多少？外卖占比多少？
-- 用到：条件聚合（用 CASE 把行转成列，相当于透视表）、NULLIF
-- 怎么看：外卖占比高的品类适合做外卖套餐；外卖平台有扣点，毛利要单独核算。
SELECT COALESCE(p.category, '未分类')                                                AS category,
       SUM(CASE WHEN f.channel = '门店' THEN f.net_amount ELSE 0 END)                  AS store_sales,
       SUM(CASE WHEN f.channel = '外卖' THEN f.net_amount ELSE 0 END)                  AS takeaway_sales,
       SUM(f.net_amount)                                                               AS total_sales,
       SUM(CASE WHEN f.channel = '外卖' THEN f.net_amount ELSE 0 END) / NULLIF(SUM(f.net_amount), 0) AS takeaway_share,
       SUM(f.discount_amount) / NULLIF(SUM(f.gross_amount), 0)                         AS discount_rate
FROM fact_sales f
JOIN dim_product p ON p.product_key = f.product_key
GROUP BY COALESCE(p.category, '未分类')
ORDER BY total_sales DESC;
