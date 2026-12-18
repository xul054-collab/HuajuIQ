"""门店日销售额预测（未来 7 天）。

设计要点（面试时要能讲清楚）：
1. 直接多步预测：站在“预测起点”o 这一天，预测 o+1 … o+7。
   所有特征都只用 o 当天及以前的数据，因此不会偷看未来（无时间泄漏）：
     - lag7：目标日的“上周同一天”。因为目标日 ≤ o+7，所以上周同一天 ≤ o，一定已知
     - lag14：两周前同一天
     - mean7 / mean28：截至 o 的过去 7 / 28 天平均
     - 星期几、预测步长 h、门店
   模型预测的是“目标日销售额 / 过去 28 天平均”这个比例，再乘回去。
   这样大店小店用同一个模型，模型学到的是星期效应和近期趋势，而不是门店规模。
2. 对照基准：
     - 过去 7 天平均（naive_mean7）
     - 上周同一天（seasonal_naive）
3. 时间顺序切分，不随机打乱：
     训练起点 … | 验证 3 周（用来选方法） | 测试 3 周（只用来报告）
   最终方法由验证期决定，测试期的成绩不参与选择，所以测试结果是诚实的。
4. 指标：WAPE（总误差 / 总销售额，越小越好）、Bias（预测整体偏高还是偏低）、MAE、RMSE。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

HORIZON = 7
FEATURES = ["h", "dow", "lag7_ratio", "lag14_ratio", "mean7_ratio", "store_code"]
METHOD_NAMES = {"model": "机器学习模型", "naive_mean7": "过去7天平均", "seasonal_naive": "上周同一天"}


# ---------------------------------------------------------------------------
# 1. 整理成“门店 × 日期”的完整面板
# ---------------------------------------------------------------------------
def make_panel(daily: pd.DataFrame, min_coverage: float = 0.9) -> pd.DataFrame:
    """daily: 列 date, store, y。只保留数据覆盖率足够的门店；门店营业期间缺失的日期记为 0。"""
    d = daily.copy()
    d["date"] = pd.to_datetime(d["date"])
    dates = pd.date_range(d["date"].min(), d["date"].max(), freq="D")
    keep = d.groupby("store")["date"].nunique() >= min_coverage * len(dates)
    d = d[d["store"].isin(keep[keep].index)]
    idx = pd.MultiIndex.from_product([sorted(d["store"].unique()), dates], names=["store", "date"])
    return d.groupby(["store", "date"])["y"].sum().reindex(idx, fill_value=0.0).reset_index()


# ---------------------------------------------------------------------------
# 2. 构造训练/预测样本（每个起点 o × 每个步长 h × 每家门店）
# ---------------------------------------------------------------------------
def build_samples(panel: pd.DataFrame, origins) -> pd.DataFrame:
    wide = panel.pivot(index="date", columns="store", values="y").sort_index()
    stores = list(wide.columns)
    codes = {s: i for i, s in enumerate(stores)}
    rows = []
    for o in origins:
        o = pd.Timestamp(o)
        hist = wide.loc[:o]
        if len(hist) < 28:
            continue
        mean7, mean28 = hist.iloc[-7:].mean(), hist.iloc[-28:].mean()
        for h in range(1, HORIZON + 1):
            t = o + pd.Timedelta(days=h)
            lag7, lag14 = t - pd.Timedelta(days=7), t - pd.Timedelta(days=14)
            for s in stores:
                base = mean28[s]
                if base <= 0:
                    continue
                y = wide.at[t, s] if t in wide.index else np.nan
                rows.append(dict(origin=o, date=t, store=s, h=h, dow=t.day_of_week, base=base,
                                 lag7=wide.at[lag7, s], lag14=wide.at[lag14, s], mean7=mean7[s],
                                 lag7_ratio=wide.at[lag7, s] / base, lag14_ratio=wide.at[lag14, s] / base,
                                 mean7_ratio=mean7[s] / base, store_code=codes[s], y=y))
    return pd.DataFrame(rows)


def _fit(train: pd.DataFrame) -> HistGradientBoostingRegressor:
    m = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
                                      min_samples_leaf=20, l2_regularization=1.0, random_state=42,
                                      categorical_features=[FEATURES.index("store_code")])
    m.fit(train[FEATURES], train["y"] / train["base"])
    return m


def _predict_all(model, s: pd.DataFrame) -> pd.DataFrame:
    s = s.copy()
    s["model"] = np.clip(model.predict(s[FEATURES]), 0, None) * s["base"]
    s["naive_mean7"] = s["mean7"]
    s["seasonal_naive"] = s["lag7"]
    return s


def metrics(df: pd.DataFrame, methods=("model", "naive_mean7", "seasonal_naive")) -> pd.DataFrame:
    out = []
    for m in methods:
        err = df[m] - df["y"]
        tot = df["y"].abs().sum()
        out.append(dict(method=m, 方法=METHOD_NAMES[m], n=len(df),
                        WAPE=err.abs().sum() / tot if tot else np.nan,
                        # 偏差：正数 = 整体预测偏高（备货会偏多），负数 = 整体偏低（可能缺货）
                        Bias=err.sum() / tot if tot else np.nan,
                        MAE=err.abs().mean(), RMSE=float(np.sqrt((err ** 2).mean()))))
    return pd.DataFrame(out)


# ---------------------------------------------------------------------------
# 3. 回测 + 选方法 + 未来 7 天预测
# ---------------------------------------------------------------------------
@dataclass
class ForecastResult:
    chosen: str
    validation: pd.DataFrame
    test: pd.DataFrame
    test_by_store: pd.DataFrame
    test_predictions: pd.DataFrame
    future: pd.DataFrame
    info: dict = field(default_factory=dict)


def run(daily: pd.DataFrame, test_days: int = 21, val_days: int = 21) -> ForecastResult:
    panel = make_panel(daily)
    dates = sorted(panel["date"].unique())
    last = pd.Timestamp(dates[-1])
    test_start = last - pd.Timedelta(days=test_days - 1)
    val_start = test_start - pd.Timedelta(days=val_days)
    first_origin = pd.Timestamp(dates[0]) + pd.Timedelta(days=27)

    # 每个起点的预测目标都不越过下一段的开始 → 训练样本里没有验证/测试期的真实值
    def origins_between(a, b_exclusive_target):
        return [o for o in pd.date_range(a, b_exclusive_target - pd.Timedelta(days=HORIZON + 1), freq="D")]

    if val_start - first_origin < pd.Timedelta(days=14):
        raise ValueError("数据太短：至少需要约 28 天预热 + 2 周训练 + 验证期 + 测试期")

    # 验证：用 val_start 之前的数据训练，在验证期评估（起点每 7 天一个，覆盖整个验证期）
    train1 = build_samples(panel, origins_between(first_origin, val_start))
    val_origins = pd.date_range(val_start - pd.Timedelta(days=1), test_start - pd.Timedelta(days=HORIZON + 1), freq="7D")
    val = _predict_all(_fit(train1), build_samples(panel, val_origins))
    val = val[val["date"] < test_start]
    val_m = metrics(val)
    chosen = val_m.sort_values("WAPE").iloc[0]["method"]

    # 测试：用 test_start 之前的全部数据重新训练，在测试期评估（只报告，不再选择）
    train2 = build_samples(panel, origins_between(first_origin, test_start))
    test_origins = pd.date_range(test_start - pd.Timedelta(days=1), last - pd.Timedelta(days=1), freq="7D")
    test = _predict_all(_fit(train2), build_samples(panel, test_origins))
    test = test[test["date"] <= last].dropna(subset=["y"])
    test_m = metrics(test)
    by_store = (test.groupby("store")
                .apply(lambda g: pd.Series({METHOD_NAMES[m]: (g[m] - g["y"]).abs().sum() / g["y"].sum()
                                            for m in ("model", "naive_mean7", "seasonal_naive")}),
                       include_groups=False).reset_index())

    # 未来 7 天：用全部历史训练，起点 = 最后一天
    train3 = build_samples(panel, origins_between(first_origin, last + pd.Timedelta(days=1)))
    fut = _predict_all(_fit(train3), build_samples(panel, [last]))
    fut["forecast"] = fut[chosen]
    info = dict(stores=panel["store"].nunique(), first_date=str(pd.Timestamp(dates[0]).date()),
                last_date=str(last.date()), val_period=f"{val_start.date()} ~ {(test_start - pd.Timedelta(days=1)).date()}",
                test_period=f"{test_start.date()} ~ {last.date()}", train_samples=len(train2),
                chosen_name=METHOD_NAMES[chosen])
    return ForecastResult(chosen, val_m, test_m, by_store,
                          test[["date", "store", "y", "model", "naive_mean7", "seasonal_naive"]],
                          fut[["date", "store", "forecast", "naive_mean7", "seasonal_naive"]], info)
