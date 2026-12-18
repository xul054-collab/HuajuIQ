-- 问题：每个月新来的会员，之后几个月还有多少人回来消费？（会员留存 / Cohort 分析）
-- 用到：多层 CTE、MIN() 求首次消费月、用月份序号相减算“第几个月”、COUNT(DISTINCT)
-- 怎么看：第 0 个月一定是 100%；第 1 个月的留存率是最重要的指标，低说明新会员没有留住。
-- 注意：数据最早一个月的会员里，有一部分其实是更早就来过的老会员（数据看不到更早的记录）。
WITH months AS (
    SELECT DISTINCT month_key, month_index FROM dim_date
),
mm AS (
    SELECT DISTINCT f.member_key, m.month_index
    FROM fact_member_month f
    JOIN months m ON m.month_key = f.month_key
),
first_month AS (
    SELECT member_key, MIN(month_index) AS cohort_index
    FROM mm
    GROUP BY member_key
),
activity AS (
    SELECT fm.cohort_index, mm.month_index - fm.cohort_index AS months_since_first, mm.member_key
    FROM mm
    JOIN first_month fm ON fm.member_key = mm.member_key
),
sizes AS (
    SELECT cohort_index, COUNT(DISTINCT member_key) AS cohort_size
    FROM activity WHERE months_since_first = 0
    GROUP BY cohort_index
)
SELECT m.month_key                                         AS cohort_month,
       a.months_since_first,
       COUNT(DISTINCT a.member_key)                        AS active_members,
       s.cohort_size,
       COUNT(DISTINCT a.member_key) * 1.0 / s.cohort_size  AS retention_rate
FROM activity a
JOIN sizes s ON s.cohort_index = a.cohort_index
JOIN (SELECT DISTINCT month_key, month_index FROM dim_date) m ON m.month_index = a.cohort_index
GROUP BY m.month_key, a.months_since_first, s.cohort_size
ORDER BY cohort_month, a.months_since_first;
