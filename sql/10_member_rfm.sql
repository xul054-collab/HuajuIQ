-- 问题：怎么给会员分层？哪些是核心会员，哪些有流失风险？（RFM 分层）
-- 用到：多层 CTE、CUME_DIST() 累计分布求“消费金额排在前 20%”、CASE 组合规则
-- R（Recency）最近一次消费离现在几个月；F（Frequency）消费过几个月；M（Monetary）消费金额。
-- 规则和 Python 版（src/segmentation.py）一致：
--   核心会员 = 本月有消费 + 每个月都来 + 金额前 20%；活跃会员 = 本月有消费 + 来过 2 个月以上；
--   新近/单月会员 = 本月有消费；高价值流失风险 = 本月没来但金额前 20%；其余为沉睡会员。
-- 为什么用 CUME_DIST 而不用 NTILE：金额相同的会员，NTILE 会随机分到不同组，换一个数据库结果就可能不同；
--   CUME_DIST 对相同的值给出相同的结果，SQLite 和 PostgreSQL 完全一致。
-- 怎么看：“高价值流失风险”的会员召回优先级最高；核心会员人数少、贡献大，要重点维护。
WITH months AS (SELECT DISTINCT month_key, month_index FROM dim_date),
data_months AS (
    SELECT MAX(mo.month_index) AS last_index, COUNT(DISTINCT f.month_key) AS n_months
    FROM fact_member_month f JOIN months mo ON mo.month_key = f.month_key
),
m AS (
    SELECT f.member_key,
           MAX(mo.month_index)          AS last_index,
           COUNT(DISTINCT f.month_key)  AS active_months,
           SUM(f.net_amount)            AS amount
    FROM fact_member_month f
    JOIN months mo ON mo.month_key = f.month_key
    GROUP BY f.member_key
),
scored AS (
    SELECT m.member_key, m.active_months, m.amount, d.n_months,
           d.last_index - m.last_index                     AS months_since_last,
           CUME_DIST() OVER (ORDER BY m.amount)            AS amount_cume
    FROM m CROSS JOIN data_months d
)
SELECT CASE WHEN months_since_last = 0 AND active_months = n_months AND amount_cume > 0.8 THEN '核心会员'
            WHEN months_since_last = 0 AND active_months >= 2                           THEN '活跃会员'
            WHEN months_since_last = 0                                                  THEN '新近/单月会员'
            WHEN amount_cume > 0.8                                                      THEN '高价值流失风险'
            ELSE '沉睡会员' END                          AS segment,
       COUNT(*)                                          AS members,
       SUM(amount)                                       AS amount,
       SUM(amount) / NULLIF((SELECT SUM(amount) FROM m), 0) AS amount_share
FROM scored
GROUP BY 1
ORDER BY amount DESC;
