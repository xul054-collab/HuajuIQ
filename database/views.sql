-- HuajuIQ 指标视图
-- 核心原则：先把每张事实表“各自聚合到同一粒度”，再 JOIN。
-- 反例：sales（一天一店多行）直接 JOIN expenses（一天一店多行）会让行数相乘，收入和费用被重复计入。

-- ---------------------------------------------------------------
-- 1. 门店 × 月 经营表现（经营利润 = 毛利 - 经营费用）
-- ---------------------------------------------------------------
DROP VIEW IF EXISTS v_store_monthly;
CREATE VIEW v_store_monthly AS
WITH s AS (                                  -- 销售先聚合到 门店×月
    SELECT store_id, substr(date, 1, 7) AS month,
           SUM(net_revenue) AS net_revenue,
           SUM(cogs)        AS cogs,
           SUM(quantity)    AS net_quantity_kg
    FROM sales
    GROUP BY store_id, month
),
e AS (                                       -- 费用也先聚合到 门店×月，并按类别拆列
    SELECT store_id, substr(date, 1, 7) AS month,
           SUM(amount) AS opex,
           SUM(CASE WHEN category = '房租'     THEN amount ELSE 0 END) AS rent,
           SUM(CASE WHEN category = '人工'     THEN amount ELSE 0 END) AS labor,
           SUM(CASE WHEN category = '水电'     THEN amount ELSE 0 END) AS utilities,
           SUM(CASE WHEN category = '营销'     THEN amount ELSE 0 END) AS marketing,
           SUM(CASE WHEN category = '库存报损' THEN amount ELSE 0 END) AS waste_cost
    FROM expenses
    GROUP BY store_id, month
),
keys AS (                                    -- 所有出现过的 门店×月，避免某一边无数据时丢行
    SELECT store_id, month FROM s UNION SELECT store_id, month FROM e
)
SELECT k.store_id, st.store_name_alias, k.month,
       -- 某月某店无销售记录 = 当月销售为 0；用 COALESCE 补 0 才能让费用正确计入利润。
       -- 比率在收入为 0 时用 NULLIF 返回 NULL，避免除零和伪造比率。
       COALESCE(s.net_revenue, 0) AS net_revenue, COALESCE(s.cogs, 0) AS cogs,
       COALESCE(s.net_quantity_kg, 0) AS net_quantity_kg,
       COALESCE(s.net_revenue, 0) - COALESCE(s.cogs, 0)            AS gross_profit,
       (s.net_revenue - s.cogs) / NULLIF(s.net_revenue, 0)          AS gross_margin,
       COALESCE(e.opex, 0) AS opex, COALESCE(e.rent, 0) AS rent, COALESCE(e.labor, 0) AS labor,
       COALESCE(e.utilities, 0) AS utilities, COALESCE(e.marketing, 0) AS marketing,
       COALESCE(e.waste_cost, 0) AS waste_cost,
       COALESCE(s.net_revenue, 0) - COALESCE(s.cogs, 0) - COALESCE(e.opex, 0) AS operating_profit,
       (COALESCE(s.net_revenue, 0) - COALESCE(s.cogs, 0) - COALESCE(e.opex, 0))
           / NULLIF(s.net_revenue, 0)                               AS operating_margin,
       e.labor / NULLIF(s.net_revenue, 0)                           AS labor_ratio,
       e.rent  / NULLIF(s.net_revenue, 0)                           AS rent_ratio
FROM keys k
JOIN stores st ON st.store_id = k.store_id
LEFT JOIN s ON s.store_id = k.store_id AND s.month = k.month
LEFT JOIN e ON e.store_id = k.store_id AND e.month = k.month;

-- ---------------------------------------------------------------
-- 2. 公司 × 月 KPI + 环比（窗口函数 LAG）
-- ---------------------------------------------------------------
DROP VIEW IF EXISTS v_company_monthly;
CREATE VIEW v_company_monthly AS
WITH m AS (
    SELECT month,
           SUM(net_revenue) AS net_revenue, SUM(cogs) AS cogs,
           SUM(gross_profit) AS gross_profit, SUM(opex) AS opex,
           SUM(operating_profit) AS operating_profit
    FROM v_store_monthly
    GROUP BY month
)
SELECT month, net_revenue, cogs, gross_profit,
       gross_profit / NULLIF(net_revenue, 0)          AS gross_margin,
       opex, operating_profit,
       operating_profit / NULLIF(net_revenue, 0)      AS operating_margin,
       LAG(net_revenue) OVER (ORDER BY month)         AS prev_net_revenue,
       (net_revenue - LAG(net_revenue) OVER (ORDER BY month))
           / NULLIF(LAG(net_revenue) OVER (ORDER BY month), 0)       AS revenue_mom,
       LAG(operating_profit) OVER (ORDER BY month)    AS prev_operating_profit
FROM m;
-- 注意：经营利润环比不在 SQL 里直接算百分比，因为上期可能为负或接近 0，百分比会误导；
-- 由 metrics.safe_change() 统一处理。

-- ---------------------------------------------------------------
-- 3. 商品 × 月 表现（只到毛利：经营费用无法合理分摊到单个 SKU）
-- ---------------------------------------------------------------
DROP VIEW IF EXISTS v_product_monthly;
CREATE VIEW v_product_monthly AS
SELECT s.product_id, p.product_name, p.category, p.unit, substr(s.date, 1, 7) AS month,
       SUM(s.quantity)                                   AS net_quantity,
       SUM(s.net_revenue)                                AS net_revenue,
       SUM(s.cogs)                                       AS cogs,
       SUM(s.net_revenue) - SUM(s.cogs)                  AS gross_profit,
       (SUM(s.net_revenue) - SUM(s.cogs)) / NULLIF(SUM(s.net_revenue), 0) AS gross_margin,
       SUM(CASE WHEN s.promotion_flag = 1 THEN s.net_revenue ELSE 0 END)
           / NULLIF(SUM(s.net_revenue), 0)               AS promo_revenue_share
FROM sales s
JOIN products p ON p.product_id = s.product_id     -- products 一个 SKU 一行，JOIN 不会放大
GROUP BY s.product_id, month;

-- ---------------------------------------------------------------
-- 4. 门店 × 商品 × 月 库存损耗率
--    损耗率 = 报损数量 / 可供销售数量（期初 + 入库 + 调入）；同一单位（kg）内计算
-- ---------------------------------------------------------------
DROP VIEW IF EXISTS v_inventory_waste_monthly;
CREATE VIEW v_inventory_waste_monthly AS
WITH firstday AS (                   -- 月初第一天的期初库存
    SELECT store_id, product_id, substr(date, 1, 7) AS month, opening_qty,
           ROW_NUMBER() OVER (PARTITION BY store_id, product_id, substr(date, 1, 7)
                              ORDER BY date) AS rn
    FROM inventory_daily
),
agg AS (
    SELECT store_id, product_id, substr(date, 1, 7) AS month,
           SUM(received_qty) AS received_qty, SUM(transfer_in_qty) AS transfer_in_qty,
           SUM(sold_qty) AS sold_qty, SUM(waste_qty) AS waste_qty
    FROM inventory_daily
    GROUP BY store_id, product_id, month
)
SELECT a.store_id, a.product_id, p.product_name, p.unit, a.month,
       f.opening_qty AS month_opening_qty, a.received_qty, a.transfer_in_qty,
       a.sold_qty, a.waste_qty,
       f.opening_qty + a.received_qty + a.transfer_in_qty               AS available_qty,
       a.waste_qty / NULLIF(f.opening_qty + a.received_qty + a.transfer_in_qty, 0) AS waste_rate
FROM agg a
JOIN firstday f ON f.store_id = a.store_id AND f.product_id = a.product_id
               AND f.month = a.month AND f.rn = 1
JOIN products p ON p.product_id = a.product_id;
