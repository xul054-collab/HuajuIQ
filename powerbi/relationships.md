# Power BI 模型关系

| 多的一端 | 一的一端 | 基数 | 筛选方向 |
|---|---|---|---|
| `bridge_period_date[period_key]` | `dim_period[period_key]` | 多对一 | 单向（维度 → 事实） |
| `bridge_period_date[date_key]` | `dim_date[date_key]` | 多对一 | **双向**（期间 → 桥表 → 日期） |
| `fact_sales[date_key]` | `dim_date[date_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_sales[store_key]` | `dim_store[store_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_sales[product_key]` | `dim_product[product_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_store_day[date_key]` | `dim_date[date_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_store_day[store_key]` | `dim_store[store_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_store_month[month_date]` | `dim_date[date_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_store_month[store_key]` | `dim_store[store_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_member_month[month_date]` | `dim_date[date_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_member_month[store_key]` | `dim_store[store_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_forecast[date_key]` | `dim_date[date_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_forecast[store_key]` | `dim_store[store_key]` | 多对一 | 单向（维度 → 事实） |
| `fact_alert[store_key]` | `dim_store[store_key]` | 多对一 | 单向（维度 → 事实） |

另外：`dim_period[period_key]` 按 `period_seq` 排序，`fact_alert[severity]` 按 `severity_rank` 排序（表格视图 → 选中列 → 列工具 → 按列排序）；`dim_date` 标记为日期表（日期列 `date_key`）。
