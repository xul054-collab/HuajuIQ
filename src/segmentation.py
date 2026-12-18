"""分类分析：商品 ABC-XYZ、门店分群、会员分层。

- 商品 ABC：按销售额累计贡献排序。A = 贡献前 70% 的商品（主力品），B = 接下来 20%，C = 最后 10%（长尾）。
- 商品 XYZ：按每周销量的波动程度（变异系数 CV = 标准差 / 平均值）。X 稳定（CV<0.5），Y 一般（<1.0），Z 波动大。
  两者组合：AX 是又重要又稳定的商品，适合保证不断货；AZ 重要但不稳定，需要更灵活的备货。
- 门店分群：K-Means 聚类。先把每个指标标准化（否则销售额这种大数会主导结果），
  再用轮廓系数（silhouette）在 2~5 类里选最合适的类数。门店太少时不做聚类。
- 会员分层：会员明细只有月份、没有具体日期，因此用“最近活跃月份 + 活跃月数 + 消费金额”做简化版 RFM。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler


# ---------------------------------------------------------------------------
# 商品 ABC-XYZ
# ---------------------------------------------------------------------------
def abc_xyz(sales: pd.DataFrame, item: str = "product", value: str = "amount", date: str = "date",
            a_cut: float = 0.7, b_cut: float = 0.9) -> pd.DataFrame:
    """sales: 每行一个 (日期, 商品, 金额)。返回每个商品的 ABC、XYZ 分类。"""
    s = sales.copy()
    s[date] = pd.to_datetime(s[date])
    tot = s.groupby(item)[value].sum().sort_values(ascending=False)
    tot = tot[tot > 0]
    share = tot / tot.sum()
    cum = share.cumsum()
    # 累计占比“进入该档之前”的位置决定档位，保证第一名一定是 A
    prev_cum = cum - share
    abc = np.where(prev_cum < a_cut, "A", np.where(prev_cum < b_cut, "B", "C"))

    s["week"] = s[date].dt.to_period("W").dt.start_time
    weeks = pd.date_range(s["week"].min(), s["week"].max(), freq="7D")
    weekly = (s[s[item].isin(tot.index)].groupby([item, "week"])[value].sum()
              .unstack(fill_value=0.0).reindex(columns=weeks, fill_value=0.0))
    cv = (weekly.std(axis=1, ddof=0) / weekly.mean(axis=1)).reindex(tot.index)
    xyz = np.where(cv < 0.5, "X", np.where(cv < 1.0, "Y", "Z"))

    out = pd.DataFrame({item: tot.index, "amount": tot.values, "share": share.values, "cum_share": cum.values,
                        "ABC": abc, "cv": cv.values, "XYZ": xyz})
    out["class"] = out["ABC"] + out["XYZ"]
    return out.reset_index(drop=True)


ABC_ADVICE = {
    "AX": "主力且稳定：保证不断货，可以按固定节奏备货",
    "AY": "主力、波动一般：关注节假日和促销前的备货",
    "AZ": "主力但波动大：需要更灵活的备货，避免缺货或积压",
    "BX": "中等贡献且稳定：维持现状",
    "BY": "中等贡献：定期复盘", "BZ": "中等贡献但不稳定：小批量补货",
    "CX": "长尾但稳定：可以保留，压缩库存", "CY": "长尾：考虑精简",
    "CZ": "长尾且不稳定：优先评估是否下架（需结合口碑和搭售作用）",
}


# ---------------------------------------------------------------------------
# 门店分群
# ---------------------------------------------------------------------------
def cluster_stores(features: pd.DataFrame, id_col: str = "store", k_range=range(2, 6),
                   min_stores: int = 8, seed: int = 42) -> tuple[pd.DataFrame, dict]:
    """features: 每行一家门店，除 id_col 外都是数值特征。"""
    f = features.dropna().reset_index(drop=True)
    if len(f) < min_stores:
        return f.assign(cluster=np.nan), {"note": f"门店只有 {len(f)} 家，少于 {min_stores} 家，不做聚类"}
    X = StandardScaler().fit_transform(f.drop(columns=[id_col]))
    best = None
    for k in k_range:
        if k >= len(f):
            break
        km = KMeans(n_clusters=k, n_init=10, random_state=seed).fit(X)
        sc = silhouette_score(X, km.labels_)
        if best is None or sc > best[1]:
            best = (k, sc, km)
    k, sc, km = best
    f["cluster"] = km.labels_
    # 按每类平均日销售额从高到低重新编号，类别名稳定、好解释
    order = f.groupby("cluster")[f.columns[1]].mean().sort_values(ascending=False).index
    f["cluster"] = f["cluster"].map({c: i + 1 for i, c in enumerate(order)})
    return f, {"k": k, "silhouette": sc}


def describe_clusters(f: pd.DataFrame, id_col: str = "store") -> pd.DataFrame:
    """每一类的平均特征，以及相对全体平均的高/低，用于给类别起名字。"""
    num = f.drop(columns=[id_col]).columns.drop("cluster")
    prof = f.groupby("cluster")[list(num)].mean()
    prof.insert(0, "门店数", f.groupby("cluster").size())
    overall = f[list(num)].mean()
    tags = []
    for c, r in prof.iterrows():
        rel = (r[num] - overall) / overall.replace(0, np.nan)
        hi = rel.sort_values(ascending=False)
        tag = [f"{n}偏高" for n, v in hi.items() if v > 0.2][:2] + [f"{n}偏低" for n, v in hi[::-1].items() if v < -0.2][:1]
        tags.append("、".join(tag) or "接近平均")
    prof["特征"] = tags
    return prof.reset_index()


# ---------------------------------------------------------------------------
# 会员分层（简化 RFM：月度粒度）
# ---------------------------------------------------------------------------
def member_rfm(member: pd.DataFrame) -> pd.DataFrame:
    """member: 列 member_key, month, net_amount。"""
    months = sorted(member["month"].unique())
    if not months:                                   # 没有会员数据
        return pd.DataFrame(columns=["member_key", "last_month", "active_months", "amount", "lines",
                                     "recency_months", "segment"])
    last_month = months[-1]
    g = member.groupby("member_key").agg(last_month=("month", "max"), active_months=("month", "nunique"),
                                         amount=("net_amount", "sum"), lines=("net_amount", "size"))
    g["recency_months"] = g["last_month"].map(lambda m: months.index(last_month) - months.index(m))
    high_value = g["amount"] >= g["amount"].quantile(0.8)

    def seg(r, hv):
        if r.recency_months == 0 and r.active_months == len(months) and hv:
            return "核心会员"
        if r.recency_months == 0 and r.active_months >= 2:
            return "活跃会员"
        if r.recency_months == 0:
            return "新近/单月会员"
        if hv:
            return "高价值流失风险"
        return "沉睡会员"

    g["segment"] = [seg(r, hv) for r, hv in zip(g.itertuples(), high_value)]
    return g.reset_index()


SEGMENT_ADVICE = {
    "核心会员": "每个月都来、消费高：重点维护，适合会员日专享",
    "活跃会员": "最近仍在消费：可以引导提高消费频次",
    "新近/单月会员": "只在最近一个月出现：关注第二次到店转化",
    "高价值流失风险": "过去消费高，但最近一个月没来：优先召回",
    "沉睡会员": "最近没来、消费不高：低成本触达即可",
}
