// HuajuIQ 数据仓库导入代码（由 src/powerbi_kit.py 自动生成，请勿手改）
// 用法：先新建参数 DataFolder = CSV 文件夹的完整路径（末尾不要带 \），
//       再为下面每张表新建一个“空查询”，把对应的 let … in 代码粘贴进“高级编辑器”，查询名称改成表名。

// ===== dim_date：日期维度：每天一行，含月份、季度、周、周几、节假日 =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\dim_date.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"date_key", type date},
        {"month_key", type text},
        {"year", Int64.Type},
        {"quarter", Int64.Type},
        {"month", Int64.Type},
        {"month_index", Int64.Type},
        {"week_start", type date},
        {"week_key", type text},
        {"quarter_key", type text},
        {"weekday", Int64.Type},
        {"is_weekend", Int64.Type},
        {"is_holiday", Int64.Type},
        {"holiday_name", type text}
    }, "en-US")
in
    Typed

// ===== dim_period：报告期间：周报 / 月报 / 季报的每一期（只含数据完整覆盖的期间）；period_seq = 同类型内的序号，上期 = 序号 - 1 =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\dim_period.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"period_key", type text},
        {"period_type", type text},
        {"type_order", Int64.Type},
        {"period_seq", Int64.Type},
        {"period_start", type date},
        {"period_end", type date},
        {"days", Int64.Type}
    }, "en-US")
in
    Typed

// ===== bridge_period_date：期间 ↔ 日期桥表：选中某一期 = 筛选出这一期的所有日期 =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\bridge_period_date.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"period_key", type text},
        {"date_key", type date}
    }, "en-US")
in
    Typed

// ===== dim_store：门店维度：只有代号，没有真实店名 =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\dim_store.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"store_key", type text},
        {"store_name", type text},
        {"store_type", type text},
        {"region", type text}
    }, "en-US")
in
    Typed

// ===== dim_product：商品维度 =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\dim_product.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"product_key", type text},
        {"product_name", type text},
        {"category", type text}
    }, "en-US")
in
    Typed

// ===== fact_sales：销售事实：日 × 门店 × 商品 × 渠道 =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\fact_sales.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"date_key", type date},
        {"store_key", type text},
        {"product_key", type text},
        {"channel", type text},
        {"quantity", type number},
        {"gross_amount", type number},
        {"discount_amount", type number},
        {"net_amount", type number},
        {"cost_amount", type number}
    }, "en-US")
in
    Typed

// ===== fact_store_day：门店日汇总：销售额、小票数、外卖额（客单价 = 销售额 / 小票数，不能从商品粒度加总） =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\fact_store_day.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"date_key", type date},
        {"store_key", type text},
        {"net_amount", type number},
        {"tickets", Int64.Type},
        {"takeaway_amount", type number}
    }, "en-US")
in
    Typed

// ===== fact_store_month：门店月度损益：收入、成本、毛利、人工、房租、其他费用、经营利润（month_date = 当月 1 日，Power BI 时间智能用） =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\fact_store_month.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"month_key", type text},
        {"store_key", type text},
        {"month_date", type date},
        {"revenue", type number},
        {"cogs", type number},
        {"gross_profit", type number},
        {"labor", type number},
        {"rent", type number},
        {"other_opex", type number},
        {"opex", type number},
        {"operating_profit", type number}
    }, "en-US")
in
    Typed

// ===== fact_member_month：会员月度消费（会员编号已加密，无法对应到个人） =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\fact_member_month.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"member_key", type text},
        {"month_key", type text},
        {"store_key", type text},
        {"month_date", type date},
        {"net_amount", type number},
        {"lines", Int64.Type}
    }, "en-US")
in
    Typed

// ===== fact_alert：异常预警（规则 + Isolation Forest） =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\fact_alert.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"alert_id", Int64.Type},
        {"start_date", type date},
        {"end_date", type date},
        {"store_key", type text},
        {"store_name", type text},
        {"object", type text},
        {"alert_type", type text},
        {"severity", type text},
        {"severity_rank", Int64.Type},
        {"metric", type text},
        {"observed", type number},
        {"baseline", type number},
        {"change", type number},
        {"evidence", type text},
        {"to_check", type text}
    }, "en-US")
in
    Typed

// ===== fact_forecast：未来 7 天门店销售预测 =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\fact_forecast.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {
        {"date_key", type date},
        {"store_key", type text},
        {"forecast_amount", type number},
        {"method", type text}
    }, "en-US")
in
    Typed
