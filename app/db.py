import sqlite3
from datetime import datetime
import json
from app.bootstrap import bootstrap_seed_db

APP_NAME = "Baseline"

DB_PATH = bootstrap_seed_db()  # ✅ 统一入口：确保seed->AppData迁移完成后再连库
DB_PATH = str(DB_PATH)         # sqlite3.connect 更稳（也兼容 Path）

def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db() -> None:
    with get_conn() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            trade_id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts_code TEXT NOT NULL,
            trade_date TEXT NOT NULL,
            side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
            price REAL NOT NULL,
            qty REAL NOT NULL,
            take_profit_price REAL,
            note TEXT,
            created_at TEXT NOT NULL
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS stock_master (
            ts_code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS scan_runs (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_time TEXT NOT NULL,
            total_cnt INTEGER NOT NULL,
            selected_cnt INTEGER NOT NULL,
            note TEXT
        )
        """)
        conn.execute("""
        CREATE TABLE IF NOT EXISTS scan_results (
            run_id INTEGER NOT NULL,
            row_json TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES scan_runs(run_id)
        )
        """)
        conn.commit()

def insert_trade(ts_code: str, trade_date: str, side: str, price: float, qty: float,
                 take_profit_price: float | None, note: str | None) -> None:
    with get_conn() as conn:
        conn.execute("""
        INSERT INTO trades (ts_code, trade_date, side, price, qty, take_profit_price, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            ts_code.strip(),
            trade_date.strip(),
            side.strip().upper(),
            float(price),
            float(qty),
            None if take_profit_price in (None, "") else float(take_profit_price),
            None if not note else note.strip(),
            datetime.now().isoformat(timespec="seconds")
        ))
        conn.commit()

def list_trades(limit: int = 200) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("""
        SELECT
            t.trade_id, t.ts_code,
            COALESCE(sm.name, '') AS name,
            t.trade_date, t.side, t.price, t.qty, t.take_profit_price, t.note, t.created_at
        FROM trades t
        LEFT JOIN stock_master sm ON sm.ts_code = t.ts_code
        ORDER BY t.trade_date DESC, t.trade_id DESC
        LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]

def get_stock_name(ts_code: str) -> str | None:
    with get_conn() as conn:
        r = conn.execute("SELECT name FROM stock_master WHERE ts_code = ?", (ts_code.strip(),)).fetchone()
        return None if r is None else r["name"]

def upsert_stock_name(ts_code: str, name: str) -> None:
    with get_conn() as conn:
        conn.execute("""
        INSERT INTO stock_master (ts_code, name, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(ts_code) DO UPDATE SET
            name = excluded.name,
            updated_at = excluded.updated_at
        """, (ts_code.strip(), name.strip(), datetime.now().isoformat(timespec="seconds")))
        conn.commit()

def get_trade(trade_id: int) -> dict | None:
    with get_conn() as conn:
        r = conn.execute("""
        SELECT trade_id, ts_code, trade_date, side, price, qty, take_profit_price, note, created_at
        FROM trades
        WHERE trade_id = ?
        """, (int(trade_id),)).fetchone()
        return None if r is None else dict(r)

def update_trade(trade_id: int, ts_code: str, trade_date: str, side: str,
                 price: float, qty: float, take_profit_price: float | None, note: str | None) -> None:
    with get_conn() as conn:
        conn.execute("""
        UPDATE trades
        SET ts_code = ?, trade_date = ?, side = ?, price = ?, qty = ?, take_profit_price = ?, note = ?
        WHERE trade_id = ?
        """, (
            ts_code.strip(),
            trade_date.strip(),
            side.strip().upper(),
            float(price),
            float(qty),
            None if take_profit_price in (None, "") else float(take_profit_price),
            None if not note else note.strip(),
            int(trade_id)
        ))
        conn.commit()

def delete_trade(trade_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM trades WHERE trade_id = ?", (int(trade_id),))
        conn.commit()

def insert_scan_run(total_cnt: int, selected_cnt: int, note: str | None = None) -> int:
    with get_conn() as conn:
        cur = conn.execute("""
        INSERT INTO scan_runs (run_time, total_cnt, selected_cnt, note)
        VALUES (?, ?, ?, ?)
        """, (
            datetime.now().isoformat(timespec="seconds"),
            int(total_cnt),
            int(selected_cnt),
            None if not note else note.strip()
        ))
        conn.commit()
        return int(cur.lastrowid)

def insert_scan_results(run_id: int, df) -> None:
    # df: pandas.DataFrame
    rows = []
    for _, r in df.iterrows():
        row_json = json.dumps(r.to_dict(), ensure_ascii=False)
        rows.append((int(run_id), row_json))

    with get_conn() as conn:
        conn.executemany("""
        INSERT INTO scan_results (run_id, row_json)
        VALUES (?, ?)
        """, rows)
        conn.commit()

def list_scan_runs(limit: int = 200) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("""
        SELECT run_id, run_time, total_cnt, selected_cnt, note
        FROM scan_runs
        ORDER BY run_id DESC
        LIMIT ?
        """, (int(limit),)).fetchall()
        return [dict(r) for r in rows]

def get_scan_df(run_id: int):
    import pandas as pd
    import json
    with get_conn() as conn:
        rows = conn.execute("""
        SELECT row_json
        FROM scan_results
        WHERE run_id = ?
        """, (int(run_id),)).fetchall()

    data = [json.loads(r["row_json"]) for r in rows]
    return pd.DataFrame(data)