-- HuajuIQ 数据库结构（SQLite）
-- 约定：日期 TEXT 'YYYY-MM-DD'；金额单位人民币元；数量单位见 products.unit
PRAGMA foreign_keys = ON;

-- 数据来源元信息：每个库只能是一种来源，禁止模拟与真实混用
CREATE TABLE IF NOT EXISTS metadata (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stores (
    store_id          TEXT PRIMARY KEY,
    store_name_alias  TEXT NOT NULL,
    region            TEXT NOT NULL,
    opening_date      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    product_id        TEXT PRIMARY KEY,
    product_name      TEXT NOT NULL,
    category          TEXT NOT NULL,
    unit              TEXT NOT NULL CHECK (unit IN ('kg')),
    shelf_life_days   INTEGER NOT NULL CHECK (shelf_life_days > 0)
);

-- 销售明细：一行 = 某天某门店某 SKU 某渠道的一笔汇总销售（或退货）
CREATE TABLE IF NOT EXISTS sales (
    sale_id          TEXT PRIMARY KEY,
    date             TEXT NOT NULL,
    store_id         TEXT NOT NULL REFERENCES stores(store_id),
    product_id       TEXT NOT NULL REFERENCES products(product_id),
    channel          TEXT NOT NULL CHECK (channel IN ('门店', '外卖')),
    quantity         REAL NOT NULL CHECK (quantity <> 0),      -- 退货为负
    unit_price       REAL NOT NULL CHECK (unit_price > 0),     -- 标价（折前）
    discount_rate    REAL NOT NULL CHECK (discount_rate >= 0 AND discount_rate < 1),
    net_revenue      REAL NOT NULL,                            -- 折后净额，退货为负
    cogs             REAL NOT NULL,                            -- 销售成本（移动加权平均法）
    promotion_flag   INTEGER NOT NULL CHECK (promotion_flag IN (0, 1)),
    is_return        INTEGER NOT NULL CHECK (is_return IN (0, 1)),
    CHECK ((is_return = 1 AND quantity < 0) OR (is_return = 0 AND quantity > 0))
);

CREATE TABLE IF NOT EXISTS purchases (
    purchase_id      TEXT PRIMARY KEY,
    date             TEXT NOT NULL,            -- 到货入库日期
    store_id         TEXT NOT NULL REFERENCES stores(store_id),
    product_id       TEXT NOT NULL REFERENCES products(product_id),
    quantity         REAL NOT NULL CHECK (quantity > 0),
    unit_cost        REAL NOT NULL CHECK (unit_cost > 0),
    purchase_cost    REAL NOT NULL CHECK (purchase_cost > 0),
    supplier_alias   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS expenses (
    expense_id       TEXT PRIMARY KEY,
    date             TEXT NOT NULL,
    store_id         TEXT NOT NULL REFERENCES stores(store_id),
    category         TEXT NOT NULL CHECK (category IN ('房租', '人工', '水电', '营销', '库存报损')),
    amount           REAL NOT NULL CHECK (amount >= 0)
);

-- 每日库存：门店 + 日期 + SKU 唯一
-- 恒等式：closing = opening + received - sold + transfer_in - transfer_out - waste + other_adjustment
CREATE TABLE IF NOT EXISTS inventory_daily (
    date              TEXT NOT NULL,
    store_id          TEXT NOT NULL REFERENCES stores(store_id),
    product_id        TEXT NOT NULL REFERENCES products(product_id),
    opening_qty       REAL NOT NULL,
    received_qty      REAL NOT NULL CHECK (received_qty >= 0),
    sold_qty          REAL NOT NULL,             -- 净销量（销售 - 退货）
    transfer_in_qty   REAL NOT NULL CHECK (transfer_in_qty >= 0),
    transfer_out_qty  REAL NOT NULL CHECK (transfer_out_qty >= 0),
    waste_qty         REAL NOT NULL CHECK (waste_qty >= 0),
    other_adjustment  REAL NOT NULL,             -- 盘点差异，可正可负
    closing_qty       REAL NOT NULL CHECK (closing_qty >= 0),
    PRIMARY KEY (date, store_id, product_id)
);

CREATE TABLE IF NOT EXISTS holidays (
    date          TEXT PRIMARY KEY,
    holiday_flag  INTEGER NOT NULL CHECK (holiday_flag IN (0, 1)),
    holiday_name  TEXT
);

-- 索引：加快按日期/门店的查询
CREATE INDEX IF NOT EXISTS idx_sales_date_store    ON sales(date, store_id);
CREATE INDEX IF NOT EXISTS idx_sales_product       ON sales(product_id);
CREATE INDEX IF NOT EXISTS idx_purchases_date      ON purchases(date, store_id);
CREATE INDEX IF NOT EXISTS idx_expenses_date_store ON expenses(date, store_id);
