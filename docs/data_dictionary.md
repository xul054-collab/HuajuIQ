# 数据字典

数据来源：模拟数据（SIMULATED）｜币种：人民币元｜数量单位：kg｜日期格式：YYYY-MM-DD

## 表结构

### stores 门店（粒度：每个门店一行）
| 字段 | 类型 | 说明 |
|---|---|---|
| store_id | TEXT PK | 门店编号，S01–S05 |
| store_name_alias | TEXT | 脱敏别名（门店A–E） |
| region | TEXT | 区域 |
| opening_date | TEXT | 开业日期 |

### products 商品（粒度：每个 SKU 一行）
| 字段 | 类型 | 说明 |
|---|---|---|
| product_id | TEXT PK | P01–P10 |
| product_name | TEXT | 商品名称 |
| category | TEXT | 鲜切 / 高端鲜切 / 冷冻 / 加工品 / 副产品 |
| unit | TEXT | 计量单位，统一为 kg |
| shelf_life_days | INTEGER | 保质期（天） |

### sales 销售明细（粒度：日期 × 门店 × SKU × 渠道，退货单独一行）
| 字段 | 类型 | 说明 |
|---|---|---|
| sale_id | TEXT PK | 销售记录编号 |
| date, store_id, product_id | | 外键关联 |
| channel | TEXT | 门店 / 外卖 |
| quantity | REAL | 数量 kg；退货为负 |
| unit_price | REAL | 折前标价 元/kg |
| discount_rate | REAL | 折扣率，0–1 |
| net_revenue | REAL | **净销售额** = 数量 × 标价 × (1 − 折扣)；退货为负 |
| cogs | REAL | **销售成本** = 数量 × 当时移动加权平均进价；退货为负 |
| promotion_flag | INTEGER | 是否促销 |
| is_return | INTEGER | 是否退货（退回的鲜肉不能再售，计入报损） |

> 注意：同一天同一门店同一 SKU 可能有多行（两个渠道 + 退货），与其他多行表 JOIN 前必须先聚合。

### purchases 采购入库（粒度：每笔到货）
| 字段 | 说明 |
|---|---|
| purchase_id | PK |
| date | **到货入库日期**（前一天下单，次日到货） |
| quantity, unit_cost, purchase_cost | 数量 kg、单价、金额 |
| supplier_alias | 供应商别名 |

> 采购金额 ≠ 销售成本。采购是“买进来”，销售成本是“卖出去的那部分值多少钱”，差额体现为库存变化和报损。

### expenses 经营费用（粒度：每笔费用）
| category | 记账日期 | 生成逻辑 |
|---|---|---|
| 房租 | 每月 1 日 | 各门店固定 |
| 人工 | 每月月末 | 固定 20,000 + 当月营业额 × 4% |
| 水电 | 每月月末 | 约 4,000，6–9 月冷链电费 ×1.3 |
| 营销 | 有促销的日子 | 150–250 元/天 |
| 库存报损 | 每日 | 报损数量 × 移动加权平均成本 |

### inventory_daily 每日库存（粒度：日期 × 门店 × SKU，复合主键）
恒等式：`closing = opening + received − sold + transfer_in − transfer_out − waste + other_adjustment`

| 字段 | 说明 |
|---|---|
| opening_qty / closing_qty | 期初 / 期末，今天期初 = 昨天期末 |
| received_qty | 当日采购到货，等于 purchases 当日汇总 |
| sold_qty | 净销量，等于 sales 当日汇总（含退货冲减） |
| transfer_in/out_qty | 门店间调拨（门店A → 门店D） |
| waste_qty | 报损：变质 + 顾客退货 |
| other_adjustment | 月末盘点差异，可正可负 |

### holidays 节假日（粒度：每天）
近似节假日日历，仅用于模拟，不作为官方放假安排依据。

### metadata 元信息
`data_source`（SIMULATED / AUTHORIZED_REAL）、币种、日期范围、随机种子。

## 指标视图

| 视图 | 粒度 | 内容 |
|---|---|---|
| v_store_monthly | 门店 × 月 | 收入、成本、毛利、各类费用、经营利润、利润率、人工/租金占比 |
| v_company_monthly | 月 | 公司 KPI + 收入环比（LAG 窗口函数） |
| v_product_monthly | SKU × 月 | 销量、收入、毛利、促销收入占比（不分摊经营费用） |
| v_inventory_waste_monthly | 门店 × SKU × 月 | 可供销售量、报损量、损耗率 |

## 已知局限

- 缺货时销量被库存截断（“删失需求”），真实需求可能高于记录销量，后续预测需注意
- 月末盘点差异未计入费用，因此 采购额 ≈ 销售成本 + 报损成本 + 库存变化 只近似成立
- 3 条缺失金额的营销费用被隔离，未计入经营利润（金额很小，报告中列明）
