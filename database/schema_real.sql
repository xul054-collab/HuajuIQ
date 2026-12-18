-- HuajuIQ 真实数据库结构（仅存在于本地电脑，禁止提交 Git）
-- 两条业务线：直营门店零售（收银流水）+ 总部向加盟商批发供货（ERP）
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- 来源文件登记（只记录文件名和校验码，便于追溯）
CREATE TABLE IF NOT EXISTS source_files (
    file_name TEXT NOT NULL, file_type TEXT NOT NULL, md5 TEXT PRIMARY KEY, rows_loaded INTEGER
);

-- 门店：real_name 只在本地使用，对外展示一律用 alias
CREATE TABLE IF NOT EXISTS stores (
    store_id        TEXT PRIMARY KEY,           -- D01… 直营；F001… 加盟/合作
    alias           TEXT NOT NULL UNIQUE,       -- 展示代号
    store_type      TEXT NOT NULL CHECK (store_type IN ('直营', '加盟')),
    real_name       TEXT NOT NULL,
    region          TEXT,
    trial_open_date TEXT,
    area_m2         REAL,
    annual_rent     REAL
);

-- 收银流水：一行 = 一张小票上的一行商品（同一商品多件可能多行，均为真实交易，不去重）
CREATE TABLE IF NOT EXISTS pos_sales (
    store_id        TEXT NOT NULL REFERENCES stores(store_id),
    business_date   TEXT NOT NULL,
    ticket_key      TEXT NOT NULL,              -- 门店ID + 流水号（流水号只在门店内唯一）
    line_no         INTEGER NOT NULL,
    product_code    TEXT NOT NULL,
    product_name    TEXT NOT NULL,
    category        TEXT,
    department      TEXT,
    channel         TEXT NOT NULL CHECK (channel IN ('门店', '外卖')),
    unit_raw        TEXT,
    qty_raw         REAL NOT NULL,
    qty_kg          REAL,                       -- 称重商品换算为 kg（1 斤 = 0.5 kg），按份/个计的为 NULL
    list_price      REAL,
    gross_amount    REAL NOT NULL,              -- 原金额
    discount_amount REAL NOT NULL,              -- 各类优惠合计
    net_amount      REAL NOT NULL,              -- 商品金额（实收口径），退款为负
    is_refund       INTEGER NOT NULL,
    is_groupbuy     INTEGER NOT NULL,
    flag_gift       INTEGER NOT NULL,
    flag_special    INTEGER NOT NULL,
    flag_combo      INTEGER NOT NULL,
    PRIMARY KEY (ticket_key, line_no)
);

-- 会员消费（无姓名、无手机号；member_key 为加盐哈希，无法还原）
CREATE TABLE IF NOT EXISTS member_sales (
    member_key   TEXT NOT NULL,
    month        TEXT NOT NULL,
    store_id     TEXT REFERENCES stores(store_id),
    card_type    TEXT,
    member_level TEXT,
    category     TEXT,
    product_name TEXT,
    qty_raw      REAL,
    gross_amount REAL,
    net_amount   REAL
);

-- 总部批发：销货单（收入）与出库单（成本）先各自按 单据+存货 聚合，再关联
CREATE TABLE IF NOT EXISTS wholesale_sales (
    doc_no          TEXT NOT NULL,
    doc_date        TEXT NOT NULL,
    customer_type   TEXT NOT NULL CHECK (customer_type IN ('加盟', '直营', '关联方/其他')),
    store_id        TEXT REFERENCES stores(store_id),
    item_code       TEXT NOT NULL,
    item_name       TEXT,
    spec            TEXT,
    sales_unit      TEXT,
    qty             REAL,
    amount_incl_tax REAL,
    cost_amount     REAL,                       -- 来自出库单；NULL 表示未匹配到
    PRIMARY KEY (doc_no, item_code)
);

-- 直营门店月度损益（经营报表，长表）
CREATE TABLE IF NOT EXISTS store_pnl_monthly (
    store_id  TEXT NOT NULL REFERENCES stores(store_id),
    month     TEXT NOT NULL,
    section   TEXT,
    line_item TEXT NOT NULL,
    amount    REAL NOT NULL,
    note      TEXT,
    PRIMARY KEY (store_id, month, line_item)
);

-- 直营门店月度库存与成本（成本汇总表）
CREATE TABLE IF NOT EXISTS store_inventory_monthly (
    store_id         TEXT NOT NULL REFERENCES stores(store_id),
    month            TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('商品', '日杂')),
    opening_amount   REAL, inbound_amount REAL, outbound_cost REAL,
    transfer_out     REAL, transfer_in REAL, count_amount REAL,
    gift_amount      REAL, tasting_amount REAL, waste_amount REAL,
    reported_revenue REAL, reported_cost REAL,
    PRIMARY KEY (store_id, month, kind)
);

CREATE INDEX IF NOT EXISTS idx_pos_store_date ON pos_sales(store_id, business_date);
CREATE INDEX IF NOT EXISTS idx_pos_product    ON pos_sales(product_code);
CREATE INDEX IF NOT EXISTS idx_ws_date        ON wholesale_sales(doc_date, store_id);

-- ---------------- 视图 ----------------
-- 门店 × 月 收银汇总（含外卖、团购、退款拆分，便于对账）
DROP VIEW IF EXISTS v_pos_store_month;
CREATE VIEW v_pos_store_month AS
SELECT store_id, substr(business_date, 1, 7) AS month,
       COUNT(DISTINCT ticket_key)                                  AS tickets,
       SUM(net_amount)                                             AS net_amount,
       SUM(gross_amount)                                           AS gross_amount,
       SUM(CASE WHEN channel = '外卖' THEN net_amount ELSE 0 END)   AS takeaway_amount,
       SUM(CASE WHEN is_groupbuy = 1 THEN net_amount ELSE 0 END)   AS groupbuy_amount,
       SUM(CASE WHEN is_refund = 1 THEN net_amount ELSE 0 END)     AS refund_amount,
       SUM(net_amount) / NULLIF(COUNT(DISTINCT ticket_key), 0)     AS avg_ticket
FROM pos_sales
GROUP BY store_id, month;

-- 直营门店月度损益（宽表）
DROP VIEW IF EXISTS v_direct_pnl_month;
CREATE VIEW v_direct_pnl_month AS
SELECT store_id, month,
       SUM(CASE WHEN line_item = '主营业务收入' THEN amount END) AS revenue,
       SUM(CASE WHEN line_item = '主营业务成本' THEN amount END) AS cogs,
       SUM(CASE WHEN line_item = '毛利'         THEN amount END) AS gross_profit,
       SUM(CASE WHEN line_item = '费用总合计'   THEN amount END) AS opex,
       SUM(CASE WHEN line_item = '10职工薪酬'   THEN amount END) AS labor,
       SUM(CASE WHEN line_item = '06租赁费'     THEN amount END) AS rent,
       SUM(CASE WHEN line_item = '损益'         THEN amount END) AS operating_profit
FROM store_pnl_monthly
GROUP BY store_id, month;

-- 加盟批发 × 月
DROP VIEW IF EXISTS v_wholesale_month;
CREATE VIEW v_wholesale_month AS
SELECT substr(doc_date, 1, 7) AS month, customer_type,
       COUNT(DISTINCT store_id)                         AS customers,
       SUM(amount_incl_tax)                             AS revenue_incl_tax,
       SUM(cost_amount)                                 AS cost_amount,
       1 - SUM(cost_amount) / NULLIF(SUM(amount_incl_tax), 0) AS gross_margin_incl_tax
FROM wholesale_sales
GROUP BY month, customer_type;
