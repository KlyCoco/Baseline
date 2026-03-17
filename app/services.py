from __future__ import annotations

import pandas as pd
from reportlab.pdfgen import canvas
import os
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from datetime import datetime
from reportlab.lib.pagesizes import A4
from app.db import get_stock_name

def _register_chinese_font() -> str:
    """
    尝试在 Windows 常见路径中找到中文字体并注册到 ReportLab。
    返回可用字体名；若找不到，返回 Helvetica（可能仍会出现方块）。
    """
    candidates = [
        # 微软雅黑
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyh.ttf",
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\msyhbd.ttf",
        # 宋体
        r"C:\Windows\Fonts\simsun.ttc",
        r"C:\Windows\Fonts\simsun.ttf",
        # 黑体
        r"C:\Windows\Fonts\simhei.ttf",
        # 等线
        r"C:\Windows\Fonts\deng.ttf",
    ]

    for fp in candidates:
        if os.path.exists(fp):
            font_name = "CNFont"
            try:
                pdfmetrics.registerFont(TTFont(font_name, fp))
                return font_name
            except Exception:
                # 某些 .ttc 在部分环境可能注册失败，继续尝试下一个
                continue

    return "Helvetica"

def _normalize_scan_df(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    # 常见来源字段统一到中文列
    if "代码" not in df.columns:
        if "ts_code" in df.columns:
            df = df.rename(columns={"ts_code": "代码"})
        elif "symbol" in df.columns:
            df = df.rename(columns={"symbol": "代码"})

    if "名称" not in df.columns:
        if "name" in df.columns:
            df = df.rename(columns={"name": "名称"})

    return df

def generate_mock_scan_df() -> pd.DataFrame:
    # 按你爸最关心的列顺序：代码/名称/PB/ROE/负债率
    data = [
        {"代码": "000001.SZ", "名称": "平安银行", "PB": 0.82, "ROE": 9.1, "资产负债率": 91.2,
         "扣非净利润近5年为正": True, "有息负债率": 6.5, "股权质押率": 0.0,
         "近3年最低收盘价": 9.81, "本周收盘价": 9.81, "是否=近3年最低收盘价": True,
         "满足条目数(3-7)": 3, "加分项_股息支付率>30%": True, "加分项_无减持": None},
        {"代码": "600036.SH", "名称": "招商银行", "PB": 0.95, "ROE": 12.3, "资产负债率": 92.8,
         "扣非净利润近5年为正": True, "有息负债率": 5.1, "股权质押率": 0.0,
         "近3年最低收盘价": 28.30, "本周收盘价": 30.12, "是否=近3年最低收盘价": False,
         "满足条目数(3-7)": 4, "加分项_股息支付率>30%": True, "加分项_无减持": True},
        {"代码": "600519.SH", "名称": "贵州茅台", "PB": 7.20, "ROE": 32.0, "资产负债率": 12.0,
         "扣非净利润近5年为正": True, "有息负债率": 0.0, "股权质押率": 0.0,
         "近3年最低收盘价": 1400.0, "本周收盘价": 1600.0, "是否=近3年最低收盘价": False,
         "满足条目数(3-7)": 2, "加分项_股息支付率>30%": False, "加分项_无减持": True},
    ]
    df = pd.DataFrame(data)

    # 这一列以后用于“必选项+至少满足三条”的最终结果
    df["是否入选"] = df.apply(lambda r: (r["PB"] < 1) and r["扣非净利润近5年为正"] and (r["满足条目数(3-7)"] >= 3), axis=1)
    return df


def export_excel(df: pd.DataFrame, path: str) -> None:
    """
    导出一个包含三张表的 Excel：
    Sheet1：本周入选清单
    Sheet2：规则明细
    Sheet3：统计摘要
    """
    df = df.copy()
    df = _normalize_scan_df(df)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        # =========================
        # Sheet 1：本周入选清单
        # =========================
        sheet1_cols = [
            "代码", "名称", "PB", "ROE", "资产负债率",
            "满足条目数(3-6)", "是否入选",
            "加分项_股息支付率>30%", "加分项_无减持"
        ]
        sheet1_cols = [c for c in sheet1_cols if c in df.columns]

        df_sheet1 = df[sheet1_cols].copy()
        df_sheet1.to_excel(writer, index=False, sheet_name="本周入选清单")

        ws1 = writer.book["本周入选清单"]
        ws1.freeze_panes = "A2"

        # =========================
        # Sheet 2：规则明细
        # =========================
        rule_cols = [
            # 规则判断
            "PB", "扣非净利润近5年为正", "ROE", "资产负债率",
            "有息负债率", "股权质押率",
            #"是否=近3年最低收盘价",
            # 规则所用数值
            #"近3年最低收盘价", "本周收盘价"
        ]
        rule_cols = ["代码", "名称"] + [c for c in rule_cols if c in df.columns]
        rule_cols = [c for c in rule_cols if c in df.columns]  # ✅ 再过滤一次，保证都存在

        if not rule_cols:
            # 极端情况：啥都没有，就导出原始df，至少不崩
            df_sheet2 = df.copy()
        else:
            df_sheet2 = df[rule_cols].copy()

        df_sheet2.to_excel(writer, index=False, sheet_name="规则明细")

        ws2 = writer.book["规则明细"]
        ws2.freeze_panes = "A2"

        # =========================
        # Sheet 3：统计摘要
        # =========================
        summary_rows = []

        total_cnt = len(df)
        selected_cnt = int(df["是否入选"].sum()) if "是否入选" in df.columns else 0
        selected_ratio = selected_cnt / total_cnt if total_cnt > 0 else 0

        summary_rows.append(["扫描股票总数", total_cnt])
        summary_rows.append(["入选数量", selected_cnt])
        summary_rows.append(["入选比例", f"{selected_ratio:.2%}"])

        # 数值型统计
        for col in ["PB", "ROE", "资产负债率"]:
            if col in df.columns:
                s = pd.to_numeric(df[col], errors="coerce").dropna()
                if not s.empty:
                    summary_rows.append([f"{col} 平均值", round(float(s.mean()), 4)])
                    summary_rows.append([f"{col} 中位数", round(float(s.median()), 4)])

        # --- 防御式：布尔列可能是 None/NaN（真实数据源未补齐时很常见）---
        bool_cols = [
            "扣非净利润近5年为正",
            #"是否=近3年最低收盘价",
            "加分项_股息支付率>30%",
            "加分项_无减持",
            "是否入选",
        ]
        for c in bool_cols:
            if c in df.columns:
                df[c] = df[c].fillna(False).astype(bool)

        # 规则失败次数统计
        rule_fail_stats = {
            "PB ≥ 1": (df["PB"] >= 1).sum() if "PB" in df.columns else None,
            "扣非净利润不满足": (~df["扣非净利润近5年为正"]).sum()
            if "扣非净利润近5年为正" in df.columns else None,
            "ROE ≤ 6%": (df["ROE"] <= 6).sum() if "ROE" in df.columns else None,
            "资产负债率 ≥ 50%": (df["资产负债率"] >= 50).sum()
            if "资产负债率" in df.columns else None,
            "有息负债率 ≥ 10%": (df["有息负债率"] >= 10).sum()
            if "有息负债率" in df.columns else None,
            #"未处于3年最低价": (~df["是否=近3年最低收盘价"]).sum()
            #if "是否=近3年最低收盘价" in df.columns else None,
        }

        summary_rows.append(["", ""])
        summary_rows.append(["规则失败统计", ""])

        for k, v in rule_fail_stats.items():
            if v is not None:
                summary_rows.append([k, int(v)])

        df_summary = pd.DataFrame(summary_rows, columns=["指标", "数值"])
        df_summary.to_excel(writer, index=False, sheet_name="统计摘要")

        ws3 = writer.book["统计摘要"]
        ws3.freeze_panes = "A2"

        # =========================
        # 自动列宽（简单但好用）
        # =========================
        for ws in [ws1, ws2, ws3]:
            for col_cells in ws.columns:
                max_len = max(len(str(cell.value)) if cell.value else 0 for cell in col_cells)
                ws.column_dimensions[col_cells[0].column_letter].width = min(max_len + 2, 40)


def export_pdf(df: pd.DataFrame, path: str) -> None:
    df = df.copy()
    df = _normalize_scan_df(df)
    font_name = _register_chinese_font()
    c = canvas.Canvas(path, pagesize=A4)
    w, h = A4

    # =========================
    # Page 1：统计摘要
    # =========================
    y = h - 40
    c.setFont(font_name, 16)
    c.drawString(40, y, "Baseline — A股基本面规则扫描器")
    y -= 26

    c.setFont(font_name, 10)
    c.drawString(40, y, f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    y -= 22

    total_cnt = len(df)
    selected_cnt = int(df["是否入选"].sum()) if "是否入选" in df.columns else 0
    selected_ratio = selected_cnt / total_cnt if total_cnt > 0 else 0

    summary_lines = [
        f"扫描股票总数：{total_cnt}",
        f"入选数量：{selected_cnt}",
        f"入选比例：{selected_ratio:.2%}",
        "",
    ]

    for col in ["PB", "ROE", "资产负债率"]:
        if col in df.columns:
            summary_lines.append(
                f"{col}：均值 {df[col].mean():.2f}，中位数 {df[col].median():.2f}"
            )

    summary_lines.append("")
    summary_lines.append("规则失败统计：")

    # --- 防御式：布尔列可能是 None/NaN（真实数据源未补齐时很常见）---
    bool_cols = [
        "扣非净利润近5年为正",
        "是否=近3年最低收盘价",
        "加分项_股息支付率>30%",
        "加分项_无减持",
        "是否入选",
    ]
    for col in bool_cols:
        if col in df.columns:
            df[col] = df[col].fillna(False).astype(bool)

    rule_fail_stats = {
        "PB ≥ 1": (df["PB"] >= 1).sum() if "PB" in df.columns else None,
        "扣非净利润不满足": (~df["扣非净利润近5年为正"]).sum()
        if "扣非净利润近5年为正" in df.columns else None,
        "ROE ≤ 6%": (df["ROE"] <= 6).sum() if "ROE" in df.columns else None,
        "资产负债率 ≥ 50%": (df["资产负债率"] >= 50).sum()
        if "资产负债率" in df.columns else None,
        "有息负债率 ≥ 10%": (df["有息负债率"] >= 10).sum()
        if "有息负债率" in df.columns else None,
        "未处于3年最低价": (~df["是否=近3年最低收盘价"]).sum()
        if "是否=近3年最低收盘价" in df.columns else None,
    }

    for k, v in rule_fail_stats.items():
        if v is not None:
            summary_lines.append(f"- {k}：{int(v)}")

    c.setFont(font_name, 11)
    for line in summary_lines:
        c.drawString(40, y, line)
        y -= 16
        if y < 60:
            c.showPage()
            y = h - 40
            c.setFont(font_name, 11)

    # =========================
    # Page 2+：入选清单
    # =========================
    c.showPage()
    y = h - 40
    c.setFont(font_name, 14)
    c.drawString(40, y, "本周入选清单")
    y -= 24

    headers = ["代码", "名称", "PB", "ROE", "资产负债率", "是否入选"]
    c.setFont(font_name, 10)
    c.drawString(40, y, " | ".join(headers))
    y -= 16

    for _, row in df.iterrows():
        line = (
            f"{row.get('代码','')} | {row.get('名称','')} | "
            f"{row.get('PB','')} | {row.get('ROE','')} | "
            f"{row.get('资产负债率','')} | {row.get('是否入选','')}"
        )
        c.drawString(40, y, line[:120])
        y -= 14
        if y < 60:
            c.showPage()
            y = h - 40
            c.setFont(font_name, 10)

    c.save()

def calc_holdings_from_trades(trades: list[dict]) -> pd.DataFrame:
    """
    根据交易记录计算持仓汇总（简化版：移动加权平均成本法）。
    - BUY 增加持仓与成本
    - SELL 减少持仓（按当前平均成本减少成本）
    不计算已实现盈亏（后面可加）。
    """
    if not trades:
        return pd.DataFrame(columns=["代码", "名称", "持仓数量", "平均成本", "备注"])

    # 统一排序：按日期、再按ID，保证逻辑稳定
    df = pd.DataFrame(trades).copy()
    if "trade_date" in df.columns:
        df["trade_date"] = df["trade_date"].astype(str)
    df = df.sort_values(by=["trade_date", "trade_id"], ascending=[True, True])

    pos = {}  # ts_code -> dict(qty, cost)

    for _, r in df.iterrows():
        code = str(r["ts_code"]).strip()
        side = str(r["side"]).upper()
        qty = float(r["qty"])
        price = float(r["price"])

        if code not in pos:
            pos[code] = {"qty": 0.0, "cost": 0.0}

        cur_qty = pos[code]["qty"]
        cur_cost = pos[code]["cost"]
        cur_avg = (cur_cost / cur_qty) if cur_qty > 0 else 0.0

        if side == "BUY":
            pos[code]["qty"] = cur_qty + qty
            pos[code]["cost"] = cur_cost + qty * price

        elif side == "SELL":
            # 卖出：减少数量；成本按当前平均成本扣减（简化处理）
            sell_qty = min(qty, cur_qty) if cur_qty > 0 else 0.0
            pos[code]["qty"] = cur_qty - sell_qty
            pos[code]["cost"] = max(cur_cost - sell_qty * cur_avg, 0.0)

        else:
            # 未来如果要支持更多类型，这里扩展
            continue

    name_map = {}
    # 先从 trades 自带 name 收集
    if "name" in df.columns:
        for _, r in df.iterrows():
            code = str(r["ts_code"]).strip()
            nm = str(r.get("name", "")).strip()
            if nm:
                name_map[code] = nm

    # 再对缺失的 code 从 stock_master 补一次（更稳）
    for code in pos.keys():
        if code not in name_map:
            nm = get_stock_name(code)
            if nm:
                name_map[code] = nm

    rows = []
    for code, v in pos.items():
        qty = v["qty"]
        cost = v["cost"]
        if qty <= 0:
            continue
        avg = cost / qty if qty > 0 else 0.0
        rows.append({
            "代码": code,
            "名称": name_map.get(code, ""),
            "持仓数量": round(qty, 4),
            "平均成本": round(avg, 4),
            "备注": ""
        })

    out = pd.DataFrame(rows)

    if out.empty:
        return pd.DataFrame(columns=["代码", "名称", "持仓数量", "平均成本", "备注"])

    out = out.sort_values(by=["代码"], ascending=True)
    return out


def export_trades_excel(trades: list[dict], path: str) -> None:
    """
    导出交易记录 Excel：两张表
    - Sheet1：交易明细
    - Sheet2：持仓汇总
    """
    df_trades = pd.DataFrame(trades)
    if df_trades.empty:
        df_trades = pd.DataFrame(columns=[
            "trade_id", "ts_code", "name", "trade_date", "side", "price", "qty",
            "take_profit_price", "note", "created_at"
        ])

    # 让列顺序更友好
    col_order = [
        "trade_id", "ts_code", "name", "trade_date", "side", "price", "qty",
        "take_profit_price", "note", "created_at"
    ]

    df_trades = df_trades[[c for c in col_order if c in df_trades.columns]]

    df_hold = calc_holdings_from_trades(trades)

    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df_trades.to_excel(writer, index=False, sheet_name="交易明细")
        df_hold.to_excel(writer, index=False, sheet_name="持仓汇总")

        ws1 = writer.book["交易明细"]
        ws2 = writer.book["持仓汇总"]
        ws1.freeze_panes = "A2"
        ws2.freeze_panes = "A2"

        # 自动列宽（简单但够用）
        for ws in [ws1, ws2]:
            for col_cells in ws.columns:
                max_len = max(len(str(cell.value)) if cell.value else 0 for cell in col_cells)
                ws.column_dimensions[col_cells[0].column_letter].width = min(max_len + 2, 45)