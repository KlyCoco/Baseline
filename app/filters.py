from __future__ import annotations
import pandas as pd

def apply_sloshenti_filters(df: pd.DataFrame) -> pd.DataFrame:
    """
    斯洛施烟蒂筛选：
    必选：PB<1 且 扣非净利润近5年为正
    3-6：4项中至少满足2项
    """
    out = df.copy()

    # 必选
    out["必选_PB"] = out["PB"] < 1
    out["必选_扣非"] = out["扣非净利润近5年为正"] == True
    out["通过必选"] = out["必选_PB"] & out["必选_扣非"]

    # 4项（去掉低位）
    out["条件3_ROE"] = out["ROE"] > 6
    out["条件4_资产负债率"] = out["资产负债率"] < 50
    out["条件5_有息负债率"] = out["有息负债率"] < 10
    out["条件6_股权质押率"] = out["股权质押率"] < 10

    cond_cols = ["条件3_ROE", "条件4_资产负债率", "条件5_有息负债率", "条件6_股权质押率"]
    out["满足条目数(3-6)"] = out[cond_cols].fillna(False).astype(bool).sum(axis=1)

    # 最终入选：满足2项即可
    out["是否入选"] = out["通过必选"] & (out["满足条目数(3-6)"] >= 2)

    return out