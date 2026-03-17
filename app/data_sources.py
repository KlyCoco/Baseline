from __future__ import annotations
import pandas as pd

# ==============
# 0) Mock（验证用）
# ==============
def generate_scan_df_mock() -> pd.DataFrame:
    """
    统一从 data_sources 导出 mock 扫描结果（内部复用 services.py 的假数据）。
    这样 UI 未来只需要 import data_sources，不用分散 import。
    """
    from app.services import generate_mock_scan_df
    return generate_mock_scan_df()


# ==============
# 1) AkShare（当前主力）
# ==============
import akshare as ak
import os, time, json, re
import pandas as pd
from pathlib import Path
from datetime import datetime,timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
import random

# ------- 可调参数（先稳为主）-------
AK_DEBUG = True

AK_MAX_WORKERS = 3          #速度相关，越大越快，越容易断连
AK_BATCH_SIZE = 30          # 300 -> 10批
AK_SLEEP_EACH = 0.2         # 每只小停顿
AK_BATCH_SLEEP = 1          # 每批停顿

def _dbg(*args):
    if AK_DEBUG:
        print(*args)

def _disable_proxies_env():
    # 你现在别走代理（会 ProxyError）；也别强制禁用代理以外的东西
    for k in ["http_proxy", "https_proxy", "all_proxy",
              "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"]:
        os.environ.pop(k, None)
    os.environ["NO_PROXY"] = "*"

def _call_ak_abstract_with_retry(symbol_6: str, tries: int = 3) -> pd.DataFrame | None:
    """
    返回 DataFrame 或 None
    - JSONDecodeError / 空响应：按网络失败处理
    - 每次失败做指数退避 + 随机抖动
    """
    last_err = None
    for i in range(tries):
        try:
            df = ak.stock_financial_abstract(symbol=symbol_6)
            if isinstance(df, pd.DataFrame) and len(df) > 0:
                return df
            # 空 df 也算失败（很多时候是被限流后的“空返回”）
            last_err = RuntimeError("empty df")
        except json.JSONDecodeError as e:
            last_err = e
        except Exception as e:
            last_err = e

        # 退避：0.8s、1.6s、3.2s... + 抖动
        sleep_s = (0.8 * (2 ** i)) + random.uniform(0, 0.6)
        time.sleep(sleep_s)

    return None

def _call_ak_analysis_with_retry(symbol_6: str, tries: int = 3) -> pd.DataFrame | None:
    """
    stock_financial_analysis_indicator 的重试包装
    """
    last_err = None
    for i in range(tries):
        try:
            df = ak.stock_financial_analysis_indicator(symbol=symbol_6)
            if isinstance(df, pd.DataFrame) and len(df) > 0:
                return df
            last_err = RuntimeError("analysis empty df")
        except json.JSONDecodeError as e:
            last_err = e
        except Exception as e:
            last_err = e

        sleep_s = (0.8 * (2 ** i)) + random.uniform(0, 0.6)
        time.sleep(sleep_s)

    #_dbg("[ak][analysis] failed", symbol_6, repr(last_err)) #在控制台打印每一条错误情况
    return None

def _safe_float(x):
    try:
        if x is None:
            return None
        if isinstance(x, str):
            x = x.strip().replace("%", "")
        v = pd.to_numeric(x, errors="coerce")
        if pd.isna(v):
            return None
        return float(v)
    except Exception:
        return None

def _to_ts_code(symbol: str) -> str:
    s = str(symbol).strip().zfill(6)
    if s.startswith(("6", "9")):
        return f"{s}.SH"
    return f"{s}.SZ"

def _date_yyyymmdd(dt: datetime) -> str:
    return dt.strftime("%Y%m%d")

def _ts_to_ak_symbol(ts_code: str) -> str:
    # ts_code: '600000.SH' -> '600000'
    return ts_code.split(".")[0]

def _ak_fetch_3y_low_close(symbol6: str, tries: int = 3) -> tuple[float | None, float | None]:
    """
    返回 (low_3y_close, last_close)
    - 自动兼容列名：收盘 / 收盘价 / close / Close
    - 带重试 + 指数退避
    """
    end = datetime.now()
    start = end - timedelta(days=365 * 3 + 30)
    start_date = start.strftime("%Y%m%d")
    end_date = end.strftime("%Y%m%d")

    last_err = None
    for i in range(tries):
        try:
            hist = ak.stock_zh_a_hist(
                symbol=symbol6,
                period="daily",
                start_date=start_date,
                end_date=end_date,
                adjust="qfq",
            )

            if not isinstance(hist, pd.DataFrame) or hist.empty:
                last_err = RuntimeError("hist empty")
                raise last_err

            # 兼容不同列名
            close_col = None
            for c in ["收盘", "收盘价", "close", "Close"]:
                if c in hist.columns:
                    close_col = c
                    break
            if close_col is None:
                last_err = RuntimeError(f"no close column, cols={list(hist.columns)}")
                raise last_err

            close = pd.to_numeric(hist[close_col], errors="coerce").dropna()
            if close.empty:
                last_err = RuntimeError("close all NaN")
                raise last_err

            low_3y = float(close.min())
            last_close = float(close.iloc[-1])
            return low_3y, last_close

        except Exception as e:
            last_err = e
            # 退避 + 抖动
            time.sleep((0.6 * (2 ** i)) + random.uniform(0.0, 0.4))

    # 只打印每个 symbol 一次（避免刷屏）
    #_dbg("[ak][hist] failed sample", symbol6, repr(last_err))

    return None, None

# ------- 缓存（强烈建议保留，避免重复打接口）-------
from app.bootstrap import get_output_dir

AK_CACHE_DIR = get_output_dir() / "ak_cache"
AK_CACHE_DIR.mkdir(parents=True, exist_ok=True)

def _cache_path(symbol6: str) -> Path:
    day = datetime.now().strftime("%Y%m%d")
    return AK_CACHE_DIR / f"{day}_{symbol6}.json"

def _read_cache(symbol6: str) -> dict | None:
    fp = _cache_path(symbol6)
    if fp.exists():
        try:
            return json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None

def _write_cache(symbol6: str, data: dict):
    fp = _cache_path(symbol6)
    try:
        fp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

def _pick_latest_period_col(cols) -> str | None:
    # abstract 的财报期列名是 "20250930" 这种
    ps = [c for c in cols if isinstance(c, str) and re.fullmatch(r"\d{8}", c)]
    if not ps:
        return None
    ps.sort()
    return ps[-1]

def _find_indicator_value(df_abs: pd.DataFrame, indicator_keywords: list[str], period_col: str):
    """
    df_abs: stock_financial_abstract 的返回
    结构：['选项','指标', '20250930','20250630',...]
    """
    if df_abs is None or df_abs.empty:
        return None
    if "指标" not in df_abs.columns or period_col not in df_abs.columns:
        return None
    s = df_abs["指标"].astype(str)
    mask = False
    for kw in indicator_keywords:
        mask = mask | s.str.contains(kw, na=False)
    sub = df_abs[mask]
    if sub.empty:
        return None
    v = sub.iloc[0][period_col]
    return _safe_float(v)

def _fetch_financial_one(symbol6: str, ts_code: str, latest_price: float | None, pro=None) -> dict:
    """
    返回 dict（含财务 + 日线）
    - 财务：analysis_indicator 优先，abstract 兜底
    - 日线：AkShare 优先；若失败且 pro 存在则 TuShare 兜底
    """
    need_keys = {"PB", "ROE", "资产负债率"} #, "近3年最低收盘价", "本周收盘价", "是否=近3年最低收盘价"}

    cached = _read_cache(symbol6)
    if isinstance(cached, dict):
        cached["symbol"] = symbol6
        res = cached
    else:
        res = {"symbol": symbol6}

    # 确保所有键存在，但不覆盖已有值
    res.setdefault("PB", None)
    res.setdefault("ROE", None)
    res.setdefault("资产负债率", None)
    res.setdefault("近3年最低收盘价", None)
    res.setdefault("本周收盘价", None)
    res.setdefault("是否=近3年最低收盘价", None)

    # ========== A) analysis_indicator ==========
    try:
        time.sleep(random.uniform(0.15, 0.45))
        df_an = _call_ak_analysis_with_retry(symbol6, tries=3)

        if isinstance(df_an, pd.DataFrame) and len(df_an) > 0:
            # 过滤 1900-01-01 占位
            if "日期" in df_an.columns:
                df_an2 = df_an.copy()
                df_an2["日期"] = pd.to_datetime(df_an2["日期"], errors="coerce")
                df_an2 = df_an2[df_an2["日期"].notna()]
                df_an2 = df_an2[df_an2["日期"] > pd.Timestamp("1950-01-01")]
                row = df_an2.sort_values("日期").iloc[-1] if len(df_an2) > 0 else df_an.iloc[-1]
            else:
                row = df_an.iloc[-1]

            # ROE
            roe = None
            for k in ["净资产收益率(%)", "加权净资产收益率(%)", "净资产报酬率(%)", "股本报酬率(%)"]:
                if k in df_an.columns:
                    roe = _safe_float(row.get(k))
                    if roe is not None:
                        break

            # 资产负债率
            debt = None
            for k in ["资产负债率(%)", "资产负债率"]:
                if k in df_an.columns:
                    debt = _safe_float(row.get(k))
                    if debt is not None:
                        break

            # BPS
            bps = None
            for k in ["每股净资产_调整后(元)", "每股净资产_调整前(元)", "每股净资产(元)"]:
                if k in df_an.columns:
                    bps = _safe_float(row.get(k))
                    if bps is not None:
                        break

            res["ROE"] = roe
            res["资产负债率"] = debt
            if latest_price is not None and bps is not None and bps != 0:
                res["PB"] = float(latest_price / bps)

    except Exception as e:
        _dbg("[ak][analysis] exception", symbol6, repr(e))

    # ========== B) abstract fallback（如果 analysis 没拿到关键字段时） ==========
    if res["ROE"] is None or res["资产负债率"] is None or res["PB"] is None:
        last_err = None
        for attempt in range(3):
            try:
                time.sleep(random.uniform(0.15, 0.45))

                df_abs = _call_ak_abstract_with_retry(symbol6)
                if not isinstance(df_abs, pd.DataFrame) or df_abs.empty:
                    raise RuntimeError("abstract empty")

                pcol = _pick_latest_period_col(list(df_abs.columns))
                if not pcol:
                    raise RuntimeError("no period columns")

                if res["ROE"] is None:
                    roe = _find_indicator_value(df_abs, ["净资产收益率", "ROE"], pcol)
                    if roe is None:
                        roe = _find_indicator_value(df_abs, ["加权净资产收益率"], pcol)
                    res["ROE"] = roe

                if res["资产负债率"] is None:
                    res["资产负债率"] = _find_indicator_value(df_abs, ["资产负债率"], pcol)

                if res["PB"] is None:
                    bps = _find_indicator_value(df_abs, ["每股净资产_调整后", "每股净资产"], pcol)
                    if latest_price is not None and bps is not None and bps != 0:
                        res["PB"] = float(latest_price / bps)

                break

            except Exception as e:
                last_err = e
                backoff = (1.2 ** attempt) + random.uniform(0.2, 0.8)
                time.sleep(backoff)

        if last_err is not None and AK_DEBUG:
            _dbg("[ak][abstract] maybe failed", symbol6, repr(last_err))

    '''
    # ========== C) 日线：近3年低位 + 最新收盘（AkShare 优先，失败则 TuShare 兜底） ==========
    low_3y, last_close = _ak_fetch_3y_low_close(symbol6)

    if (low_3y is None or last_close is None) and pro is not None:
        # 仅对失败股票走 tushare，避免额度爆炸
        low_3y2, last_close2 = _tushare_fetch_3y_low_close(pro, ts_code)
        if low_3y is None:
            low_3y = low_3y2
        if last_close is None:
            last_close = last_close2

    res["近3年最低收盘价"] = low_3y
    res["本周收盘价"] = last_close

    if low_3y is not None and last_close is not None:
        threshold = 0.1  # 处于10%的低位
        res["是否=近3年最低收盘价"] = (last_close <= low_3y * (1 + threshold))
    else:
        res["是否=近3年最低收盘价"] = None
        
    '''

    # 不再拉近3年低位（提速）
    res["近3年最低收盘价"] = None
    res["本周收盘价"] = None
    res["是否=近3年最低收盘价"] = None

    _write_cache(symbol6, res)
    return res

def generate_real_scan_df_akshare(limit: int | None = None) -> pd.DataFrame:
    """
    ✅ 稳定路线：
      - 股票列表&最新价：ak.stock_zh_a_spot()（新浪源）
      - 财务：analysis_indicator 优先，abstract 兜底
      - 日线：近3年最低收盘价 + 最新收盘价（先当“本周收盘价”用）
      - PB：最新价 / 每股净资产（BPS）
    """
    _disable_proxies_env()

    _dbg("[ak] spot(sina) start")

    pro = None
    try:
        pro = _get_pro()
        _dbg("[ak] tushare pro ok")
    except Exception as e:
        _dbg("[ak] tushare pro not available:", repr(e))
        pro = None

    spot = ak.stock_zh_a_spot()

    if not isinstance(spot, pd.DataFrame) or spot.empty:
        raise RuntimeError("ak.stock_zh_a_spot() 返回为空")

    df = spot.rename(columns={"代码": "symbol", "名称": "name", "最新价": "price"}).copy()
    df["symbol"] = df["symbol"].astype(str).str.replace(r"\D", "", regex=True).str.zfill(6)
    df["price"] = pd.to_numeric(df["price"], errors="coerce")

    # 过滤北交所 + 只保留常见沪深A号段
    prefix_ok = df["symbol"].str.startswith(
        ("600", "601", "603", "605", "688", "000", "001", "002", "003", "300", "301")
    )
    df = df[prefix_ok].copy()

    if limit:
        df = df.head(int(limit)).copy()

    # 打乱顺序（减少被限流“顺序扫”特征）
    df = df.sample(frac=1, random_state=42).reset_index(drop=True)

    df["ts_code"] = df["symbol"].apply(_to_ts_code)

    base = df[["ts_code", "symbol", "name", "price"]].copy()
    _dbg("[ak] spot(sina) ok, rows=", len(base))

    symbols = base["symbol"].tolist()
    price_map = dict(zip(base["symbol"], base["price"]))
    ts_map = dict(zip(base["symbol"], base["ts_code"]))

    rows = []
    total = len(symbols)
    batches = (total - 1) // AK_BATCH_SIZE + 1

    for bi in range(batches):
        st = bi * AK_BATCH_SIZE
        batch = symbols[st: st + AK_BATCH_SIZE]
        _dbg(f"[ak] fin batch {bi+1}/{batches} size={len(batch)}")

        with ThreadPoolExecutor(max_workers=AK_MAX_WORKERS) as ex:
            futs = {
                ex.submit(
                    _fetch_financial_one,
                    s,
                    ts_map.get(s),
                    None if pd.isna(price_map.get(s)) else float(price_map.get(s)),
                    pro, # 是否启用 tushare 日线兜底。启用-pro，不启用-None
                ): s for s in batch
            }

            for fut in as_completed(futs):
                s = futs[fut]
                try:
                    rows.append(fut.result())
                except Exception as e:
                    _dbg("[ak][fin] future failed", s, repr(e))
                    rows.append({
                        "symbol": s,
                        "PB": None,
                        "ROE": None,
                        "资产负债率": None,
                        "近3年最低收盘价": None,
                        "本周收盘价": None,
                        "是否=近3年最低收盘价": None,
                    })
                time.sleep(AK_SLEEP_EACH)

        time.sleep(AK_BATCH_SLEEP)

    extra = pd.DataFrame(rows)
    out = base.merge(extra, on="symbol", how="left")

    out = out.rename(columns={"ts_code": "代码", "name": "名称"}).copy()

    # ===== 用 TuShare 补三项（扣非/有息/质押），但绝不允许因此把整次扫描弄崩 =====
    # 先无条件保证三列存在（防止任何 KeyError）
    for c in ["扣非净利润近5年为正", "有息负债率", "股权质押率"]:
        if c not in out.columns:
            out[c] = None

    if pro is not None:
        codes = out["代码"].tolist()

        # --- 1) 扣非 + 有息 ---
        try:
            dedt_and_interest = _tushare_fetch_profit_dedt_5y_and_interest_debt_ratio(pro, codes, n_years=5)
            if isinstance(dedt_and_interest, pd.DataFrame) and not dedt_and_interest.empty:
                # 只保留需要的列，避免 merge 出现 _x/_y
                keep_cols = ["代码", "扣非净利润近5年为正", "有息负债率"]
                for k in keep_cols:
                    if k not in dedt_and_interest.columns:
                        dedt_and_interest[k] = None
                dedt_and_interest = dedt_and_interest[keep_cols]
                out = out.merge(dedt_and_interest, on="代码", how="left", suffixes=("", "_ts"))

                # 如果出现 _ts 列，就用它补主列，再删掉
                if "扣非净利润近5年为正_ts" in out.columns:
                    out["扣非净利润近5年为正"] = out["扣非净利润近5年为正"].combine_first(out["扣非净利润近5年为正_ts"])
                    out.drop(columns=["扣非净利润近5年为正_ts"], inplace=True)
                if "有息负债率_ts" in out.columns:
                    out["有息负债率"] = out["有息负债率"].combine_first(out["有息负债率_ts"])
                    out.drop(columns=["有息负债率_ts"], inplace=True)

        except Exception as e:
            _dbg("[ak][ts] dedt/interest failed:", repr(e))
            # 不做任何事，保留 None 即可

        # --- 2) 股权质押率 ---
        try:
            pledge = _tushare_fetch_pledge_ratio(pro, codes)

            # 即使 pledge 为空，也构造占位表，确保 merge 后不会缺列
            if not isinstance(pledge, pd.DataFrame) or pledge.empty:
                pledge = pd.DataFrame({"代码": codes, "股权质押率": [None] * len(codes)})
            else:
                if "股权质押率" not in pledge.columns:
                    pledge["股权质押率"] = None
                pledge = pledge[["代码", "股权质押率"]]

            out = out.merge(pledge, on="代码", how="left", suffixes=("", "_plg"))
            if "股权质押率_plg" in out.columns:
                out["股权质押率"] = out["股权质押率"].combine_first(out["股权质押率_plg"])
                out.drop(columns=["股权质押率_plg"], inplace=True)

        except Exception as e:
            _dbg("[ak][ts] pledge failed:", repr(e))
            # 不做任何事，保留 None 即可

        # --- 3) 最后再打印统计（现在三列一定存在，不会 KeyError）---
        _dbg("[ak][ts] filled 扣非=", out["扣非净利润近5年为正"].notna().sum(), "/", len(out))
        _dbg("[ak][ts] filled 有息=", out["有息负债率"].notna().sum(), "/", len(out))
        _dbg("[ak][ts] filled 质押=", out["股权质押率"].notna().sum(), "/", len(out))

    # ===== 关键：把要导出的列都保证存在 =====
    # 最终输出列（你想导出哪些就写哪些）
    cols = [
        "代码", "名称", "PB", "ROE", "资产负债率",
        #"近3年最低收盘价", "本周收盘价", "是否=近3年最低收盘价",
        "扣非净利润近5年为正", "有息负债率", "股权质押率",
        "满足条目数(3-7)", "加分项_股息支付率>30%", "加分项_无减持", "是否入选",
        "_source"
    ]
    for c in cols:
        if c not in out.columns:
            out[c] = None

    ok_pb = out["PB"].notna().sum()
    ok_roe = out["ROE"].notna().sum()
    ok_debt = out["资产负债率"].notna().sum()
    '''ok_low = out["近3年最低收盘价"].notna().sum()
    ok_close = out["本周收盘价"].notna().sum()
    ok_flag = out["是否=近3年最低收盘价"].notna().sum()'''

    print(f"[ak] filled PB={ok_pb}/{len(out)} ROE={ok_roe}/{len(out)} Debt={ok_debt}/{len(out)} ")
         # f"Low3Y={ok_low}/{len(out)} LastClose={ok_close}/{len(out)} Flag={ok_flag}/{len(out)}")

    # ===== 补回 UI/导出需要的其它列（避免“列消失”）=====
    placeholders = [
        ("扣非净利润近5年为正", None),
        ("有息负债率", None),
        ("股权质押率", None),
        ("满足条目数(3-7)", 0),
        ("加分项_股息支付率>30%", None),
        ("加分项_无减持", None),
        ("是否入选", False),
    ]
    for col, default in placeholders:
        if col not in out.columns:
            out[col] = default

    out["_source"] = "akshare(sina_spot+analysis/abstract+hist_3y_low)"
    return out[cols]


# ==============
# 2) TuShare（兜底/权威，待你认证到权限后启用）
# ==============
def _get_pro():
    import tushare as ts
    token = os.getenv("TUSHARE_TOKEN", "").strip()
    if not token:
        raise RuntimeError("未检测到环境变量 TUSHARE_TOKEN。")
    ts.set_token(token)
    return ts.pro_api()

def _get_last_trade_date(pro) -> str:
    """返回 yyyymmdd 的最近开市日（用于 daily_basic）"""
    today = datetime.now().strftime("%Y%m%d")
    cal = pro.trade_cal(exchange="", start_date=today[:4] + "0101", end_date=today,
                        fields="cal_date,is_open")
    cal = cal[cal["is_open"] == 1]
    if cal.empty:
        return today
    return str(cal.iloc[-1]["cal_date"])

def _pick_latest_periods() -> list[str]:
    """返回已经结束的财报期（yyyymmdd），从新到旧"""
    now = datetime.now()
    y = now.year

    # 这些是“年内已结束”的季末（按时间顺序）
    ended = []
    # Q1 0331：4月以后认为已结束
    if (now.month, now.day) >= (4, 1):
        ended.append(f"{y}0331")
    # Q2 0630：7月以后
    if (now.month, now.day) >= (7, 1):
        ended.append(f"{y}0630")
    # Q3 0930：10月以后
    if (now.month, now.day) >= (10, 1):
        ended.append(f"{y}0930")
    # 年报 1231：次年 1 月以后才算结束（但披露有延迟，我们仍把它放候选里）
    if (now.month, now.day) >= (1, 1):  # 永远 true，只是为了表达
        ended.append(f"{y-1}1231")

    # 再补一层上一年的季报兜底
    ended += [f"{y-1}0930", f"{y-1}0630", f"{y-1}0331", f"{y-2}1231"]

    # 从“更近”到“更远”
    return ended

def _fetch_roe_latest_for_codes(pro, codes: list[str]) -> tuple[pd.DataFrame, str]:
    """
    对 codes 逐只拉最新一期 ROE（roe_dt）。
    返回 (df, period_used)。df 列：代码, ROE
    """
    periods = _pick_latest_periods()
    last_err = None

    for p in periods:
        rows = []
        ok_cnt = 0
        for code in codes:
            try:
                fi = pro.fina_indicator(ts_code=code, period=p, fields="ts_code,roe_dt")
                # 有时返回空 df
                if fi is not None and len(fi) > 0:
                    ok_cnt += 1
                    roe = fi.iloc[0].get("roe_dt", None)
                    rows.append({"代码": code, "ROE": roe})
                else:
                    rows.append({"代码": code, "ROE": None})
            except Exception as e:
                last_err = e
                rows.append({"代码": code, "ROE": None})

        # 这一期如果至少有一部分取到，就用它（不必全市场都有）
        if ok_cnt > 0:
            df = pd.DataFrame(rows)
            return df, p

    # 全部期都失败
    print("[WARN] fina_indicator all periods failed. last_err=", repr(last_err))
    return pd.DataFrame({"代码": codes, "ROE": [None]*len(codes)}), "unknown"

def _fetch_debt_ratio_for_codes(pro, codes: list[str], period: str) -> pd.DataFrame:
    """
    逐只拉资产负债表计算资产负债率 = total_liab / total_assets
    返回 df 列：代码, 资产负债率
    """
    rows = []
    for code in codes:
        try:
            bs = pro.balancesheet(ts_code=code, period=period, fields="ts_code,total_assets,total_liab")
            if bs is None or len(bs) == 0:
                rows.append({"代码": code, "资产负债率": None})
                continue

            total_assets = pd.to_numeric(bs.iloc[0].get("total_assets", None), errors="coerce")
            total_liab = pd.to_numeric(bs.iloc[0].get("total_liab", None), errors="coerce")
            val = None
            if pd.notna(total_assets) and total_assets != 0 and pd.notna(total_liab):
                val = float(total_liab / total_assets)

            rows.append({"代码": code, "资产负债率": val})

        except Exception:
            rows.append({"代码": code, "资产负债率": None})

    return pd.DataFrame(rows)

def _tushare_pick_year_ends(n_years: int = 5) -> list[str]:
    """返回最近 n 个年报期 yyyymmdd，如 20241231、20231231..."""
    y = datetime.now().year
    years = [y-1, y-2, y-3, y-4, y-5, y-6]  # 多给一层兜底
    return [f"{yy}1231" for yy in years[:n_years]]

def _tushare_fetch_profit_dedt_5y_and_interest_debt_ratio(pro, codes: list[str], n_years: int = 5) -> pd.DataFrame:
    """
    返回 df：代码, 扣非净利润近5年为正, 有息负债率
    规则：
    - 扣非净利润近5年为正：
        年报(1231)近5期 profit_dedt 全>0 => True
        年报期不足 / 有NaN => None
        有足够年报但存在<=0 => False
    - 有息负债率：
        取最新一期能同时拿到 interestdebt 和 total_assets 的期，计算 interestdebt/total_assets*100
        拿不到 => None
    """
    rows = []
    for ts_code in codes:
        # 1) 扣非净利润近5年为正
        profit_flag = None
        try:
            fi = pro.fina_indicator(ts_code=ts_code, fields="ts_code,end_date,profit_dedt,interestdebt")
            if fi is not None and not fi.empty:
                fi["end_date"] = fi["end_date"].astype(str)
                y = fi[fi["end_date"].str.endswith("1231")].copy()
                y = y.sort_values("end_date").tail(n_years)

                if len(y) == n_years:
                    vals = pd.to_numeric(y["profit_dedt"], errors="coerce")
                    if vals.notna().all():
                        profit_flag = bool((vals > 0).all())
        except Exception:
            profit_flag = None

        # 2) 有息负债率
        ratio = None
        try:
            fi = pro.fina_indicator(ts_code=ts_code, fields="ts_code,end_date,interestdebt")
            bs = pro.balancesheet(ts_code=ts_code, fields="ts_code,end_date,total_assets")
            if fi is not None and not fi.empty and bs is not None and not bs.empty:
                fi["end_date"] = fi["end_date"].astype(str)
                bs["end_date"] = bs["end_date"].astype(str)
                common = sorted(set(fi["end_date"]).intersection(set(bs["end_date"])))
                if common:
                    latest = common[-1]
                    idebt = pd.to_numeric(fi[fi["end_date"] == latest]["interestdebt"].iloc[0], errors="coerce")
                    ta = pd.to_numeric(bs[bs["end_date"] == latest]["total_assets"].iloc[0], errors="coerce")
                    if pd.notna(idebt) and pd.notna(ta) and ta != 0:
                        ratio = float(idebt / ta * 100.0)
        except Exception:
            ratio = None

        rows.append({"代码": ts_code, "扣非净利润近5年为正": profit_flag, "有息负债率": ratio})

        # 节奏别太快（tushare也会限）
        time.sleep(0.08 + random.uniform(0, 0.05))

    return pd.DataFrame(rows)

def _tushare_fetch_3y_low_close(pro, ts_code: str) -> tuple[float | None, float | None]:
    """
    TuShare 兜底：用 pro.daily 拉 3 年日线收盘价
    返回 (low_3y_close, last_close)
    """
    try:
        end = datetime.now()
        start = end - timedelta(days=365 * 3 + 30)
        start_date = _date_yyyymmdd(start)
        end_date = _date_yyyymmdd(end)

        df = pro.daily(ts_code=ts_code, start_date=start_date, end_date=end_date, fields="ts_code,trade_date,close")
        if not isinstance(df, pd.DataFrame) or df.empty:
            return None, None

        # TuShare daily 通常 trade_date 是倒序
        df = df.sort_values("trade_date")
        close = pd.to_numeric(df["close"], errors="coerce").dropna()
        if close.empty:
            return None, None

        low_3y = float(close.min())
        last_close = float(close.iloc[-1])
        return low_3y, last_close

    except Exception:
        return None, None

def _tushare_fetch_pledge_ratio(pro, codes: list[str]) -> pd.DataFrame:
    """
    返回 df：代码, 股权质押率
    pledge_stat 返回字段可能因账号权限/版本略不同，这里做“多字段兜底”。
    """
    rows = []
    for c in codes:
        val = None
        try:
            ps = pro.pledge_stat(ts_code=c)  # 不传 fields 让它返回全字段
            if ps is not None and not ps.empty:
                # 常见字段名兜底：pledge_ratio / pledge_ratio_total / ... 你跑一次看列名即可
                for k in ["pledge_ratio", "pledge_ratio_total", "pledge_ratio_avg"]:
                    if k in ps.columns:
                        vv = pd.to_numeric(ps.iloc[0].get(k, None), errors="coerce")
                        if pd.notna(vv):
                            val = float(vv)
                            break
        except Exception:
            pass

        rows.append({"代码": c, "股权质押率": val})
    return pd.DataFrame(rows)

def generate_real_scan_df_tushare(limit: int | None = None) -> pd.DataFrame:
    """
    TuShare 真实扫描（先把主界面摘要需要的 PB/ROE/资产负债率 做实）
    其它列先保持 None/占位，不影响 UI/导出/历史保存的结构
    """
    pro = _get_pro()

    # 1) 股票列表（代码/名称）
    stocks = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
    stocks = stocks[~stocks["ts_code"].str.endswith(".BJ")].copy()  # 过滤北交所
    if limit is not None and limit > 0:
        stocks = stocks.head(int(limit)).copy()

    out = pd.DataFrame({
        "代码": stocks["ts_code"],
        "名称": stocks["name"],
    })

    # 给后面逐只拉用
    codes = out["代码"].tolist()

    # 2) PB（最近交易日 daily_basic 一次拉全市场）
    db = None
    src_parts = []
    td = _get_last_trade_date(pro)

    try:
        db = pro.daily_basic(trade_date=td, fields="ts_code,pb")
        if db is None or len(db) == 0:
            out["PB"] = None
            src_parts.append(f"tushare(daily_basic:{td}:empty)")
        else:
            db = db.rename(columns={"ts_code": "代码", "pb": "PB"})
            out = out.merge(db[["代码", "PB"]], on="代码", how="left")
            src_parts.append(f"tushare(daily_basic:{td})")
    except Exception:
        out["PB"] = None
        src_parts.append(f"tushare(daily_basic:{td}:failed)")

    # 3) ROE（逐只拉最新一期 fina_indicator）
    fi = None
    period = "unknown"
    try:
        fi, period = _fetch_roe_latest_for_codes(pro, codes)  # df: 代码, ROE
        out = out.merge(fi, on="代码", how="left")
        src_parts.append(f"fina_indicator:{period}")
    except Exception:
        # 确保列存在，避免 UI/导出报错
        out["ROE"] = None
        src_parts.append("fina_indicator:failed")

    # 4) 资产负债率（同一期逐只拉 balancesheet 计算）
    debt = None
    try:
        if period != "unknown":
            debt = _fetch_debt_ratio_for_codes(pro, codes, period)  # df: 代码, 资产负债率
            out = out.merge(debt, on="代码", how="left")
            src_parts.append(f"balancesheet:{period}")
        else:
            out["资产负债率"] = None
            src_parts.append("balancesheet:unknown")
    except Exception:
        out["资产负债率"] = None
        src_parts.append("balancesheet:failed")

    # 打印（不会因为变量未定义而炸）
    print("[tushare] daily_basic rows:", len(db) if isinstance(db, pd.DataFrame) else 0)
    print("[tushare] fina_indicator rows:", len(fi) if isinstance(fi, pd.DataFrame) else 0)
    print("[tushare] balancesheet rows:", len(debt) if isinstance(debt, pd.DataFrame) else 0)

    # 5) 其它列：保持占位（你原来的结构）
    for col, default in [
        ("扣非净利润近5年为正", None),
        ("有息负债率", None),
        ("股权质押率", None),
        ("近3年最低收盘价", None),
        ("本周收盘价", None),
        ("是否=近3年最低收盘价", None),
        ("满足条目数(3-7)", 0),
        ("加分项_股息支付率>30%", None),
        ("加分项_无减持", None),
        ("是否入选", False),
    ]:
        if col not in out.columns:
            out[col] = default

    # 6) 来源字段（给 UI 状态栏用）
    out["_source"] = "tushare(" + "+".join(src_parts) + ")"
    return out


'''def generate_real_scan_df(limit: int | None = None) -> pd.DataFrame:
    try:
        df = generate_real_scan_df_akshare(limit=limit)
        df["_source"] = "akshare"
        return df
    except Exception as e:
        print("[WARN] AKShare 失败，回退 TuShare：", e)
        df = generate_real_scan_df_tushare(limit=limit)
        if "_source" not in df.columns:
            df["_source"] = "tushare"
        return df'''

def generate_real_scan_df(limit: int | None = None) -> pd.DataFrame:
    df = generate_real_scan_df_akshare(limit=limit)
    df["_source"] = "akshare"
    return df