from PySide6.QtCore import Qt, QThread, Signal, QObject, QTimer
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QFileDialog, QMessageBox,
    QDialog, QFormLayout, QLineEdit, QComboBox, QDoubleSpinBox, QTextEdit,
    QTableWidget, QTableWidgetItem, QInputDialog, QProgressBar
)

from datetime import date, datetime
from pathlib import Path
import pandas as pd
import traceback
import concurrent.futures as cf
import threading

from app.services import generate_mock_scan_df, export_excel, export_pdf, export_trades_excel, calc_holdings_from_trades

from app.db import (
    insert_trade, list_trades, get_stock_name, upsert_stock_name,
    get_trade, update_trade, delete_trade,
    list_scan_runs, insert_scan_run, insert_scan_results, get_scan_df
)

from app.data_sources import generate_real_scan_df
from app.filters import apply_sloshenti_filters
from app.bootstrap import get_output_dir


DEBUG_UI = False  # ✅ 调试开关：需要定位时改 True
def _ui_log(msg: str):
    if not DEBUG_UI:
        return
    out_dir = get_output_dir()
    fp = out_dir / "ui_debug.log"

    # 超过 1MB 就重置
    try:
        if fp.exists() and fp.stat().st_size > 1_000_000:
            fp.unlink()
    except Exception:
        pass

    fp.write_text(
        (fp.read_text(encoding="utf-8", errors="ignore") if fp.exists() else "") + msg + "\n",
        encoding="utf-8",
        errors="ignore"
    )

def _scan_job(limit: int):
    """
    子进程执行：拉取数据 + 计算筛选规则 + 返回df
    """
    df = generate_real_scan_df(limit=limit)
    df = apply_sloshenti_filters(df)  # ✅ 在子进程里做筛选
    return df


class ScanWorker(QObject):
    finished = Signal(object)   # df
    failed = Signal(str)

    def __init__(self, scan_func, kwargs):
        super().__init__()
        self.scan_func = scan_func
        self.kwargs = kwargs

    def run(self):
        try:
            if DEBUG_UI:
                print("[ScanWorker] thread:", QThread.currentThread())

            df = self.scan_func(**self.kwargs)
            self.finished.emit(df)
        except Exception:
            self.failed.emit(traceback.format_exc())

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Baseline — A股基本面规则扫描器")
        self.resize(645, 400)
        self.setStyleSheet("""
            QPushButton { padding: 10px 14px; }
            QLabel { line-height: 1.3; }
        """)

        self.status_label = QLabel("状态：就绪")
        self.status_label.setAlignment(Qt.AlignLeft)
        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        self.summary_label.setVisible(False)  # ✅ 默认隐藏
        self.status_label.setObjectName("status_label")
        self.summary_label.setObjectName("summary_label")
        self._pending_quick_df = None

        # 进度条（默认隐藏）
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)  # 非忙碌状态
        self.progress.setValue(0)
        self.progress.setVisible(False)

        self.btn_cancel_scan = QPushButton("取消扫描")
        self.btn_cancel_scan.setVisible(False)
        self.btn_cancel_scan.clicked.connect(self.on_cancel_scan)

        prog_row = QHBoxLayout()
        prog_row.addWidget(self.progress)
        prog_row.addWidget(self.btn_cancel_scan)

        btn_add_trade = QPushButton("录入交易")
        btn_view_trades = QPushButton("查看交易记录")
        btn_export_trades = QPushButton("导出交易Excel")
        btn_holdings = QPushButton("持仓汇总")
        btn_run = QPushButton("开始扫描")
        btn_excel = QPushButton("导出 Excel")
        btn_pdf = QPushButton("导出 PDF")
        btn_save_scan = QPushButton("保存本次扫描到历史")
        btn_view_scans = QPushButton("查看扫描历史")
        btn_quick_scan = QPushButton("快捷扫描")
        btn_clear_cache = QPushButton("删除扫描缓存")

        self._scan_buttons = [btn_run, btn_excel, btn_pdf, btn_save_scan, btn_view_scans, btn_quick_scan]
        self._trade_buttons = [btn_add_trade, btn_view_trades, btn_holdings, btn_export_trades]

        btn_run.clicked.connect(lambda: self.start_scan(limit=None)) #扫描多少支股票，改成None则为全市场，下面的一样
        btn_add_trade.clicked.connect(self.on_add_trade)
        btn_view_trades.clicked.connect(self.on_view_trades)
        btn_export_trades.clicked.connect(self.on_export_trades_excel)
        btn_holdings.clicked.connect(self.on_view_holdings)
        btn_excel.clicked.connect(self.on_export_excel)
        btn_pdf.clicked.connect(self.on_export_pdf)
        btn_save_scan.clicked.connect(self.on_save_scan_history)
        btn_view_scans.clicked.connect(self.on_view_scan_history)
        btn_quick_scan.clicked.connect(lambda: self.start_scan(limit=None, mode="quick"))
        btn_clear_cache.clicked.connect(self.on_clear_scan_cache)

        row1 = QHBoxLayout()  # 交易相关
        row1.addWidget(btn_add_trade)
        row1.addWidget(btn_view_trades)
        row1.addWidget(btn_holdings)
        row1.addWidget(btn_export_trades)
        row1.addStretch(1)

        row2 = QHBoxLayout()  # 扫描/导出
        row2.addWidget(btn_run)
        row2.addWidget(btn_excel)
        row2.addWidget(btn_pdf)
        row2.addWidget(btn_save_scan)
        row2.addWidget(btn_view_scans)
        row2.addStretch(1)

        row3 = QHBoxLayout()  # 快捷
        row3.addWidget(btn_quick_scan)
        quick_tip = QLabel("快捷扫描：自动生成扫描结果 → 保存到历史 → 依次导出 Excel / PDF（可取消）")
        quick_tip.setWordWrap(True)
        quick_tip.setStyleSheet("color: #666;")
        row3.addSpacing(12)  # 按钮和提示之间留点空
        row3.addWidget(quick_tip)
        row3.addStretch(1)
        row3.addWidget(btn_clear_cache)

        root = QVBoxLayout()
        root.addLayout(row1)
        root.addLayout(row2)
        root.addSpacing(20) #让第二排按钮和第三排按钮之间有空隙
        root.addLayout(row3)
        root.addSpacing(10)
        root.addLayout(prog_row)
        root.addWidget(self.status_label)
        root.addWidget(self.summary_label)

        wrapper = QWidget()
        wrapper.setLayout(root)
        self.setCentralWidget(wrapper)

        self._pool = cf.ProcessPoolExecutor(max_workers=1)
        self._scan_future = None
        self._scan_poll_timer = QTimer(self)
        self._scan_poll_timer.setInterval(150)  # 150ms 轮询一次
        self._scan_poll_timer.timeout.connect(self._poll_scan_future)

        self._latest_df = None

    @staticmethod
    def _now_str():
        return datetime.now().strftime("%Y-%m-%d_%H-%M")

    def _ensure_df(self) -> bool:
        if self._latest_df is None:
            QMessageBox.warning(self, "提示", "请先点击“开始扫描”。")
            return False
        return True

    def on_export_excel(self):
        if not self._ensure_df():
            return
        fname = f"扫描结果_{self._now_str()}.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存 Excel", fname, "Excel Files (*.xlsx)"
        )
        if not path:
            return
        export_excel(self._latest_df, path)
        QMessageBox.information(self, "完成", f"已导出 Excel：\n{path}")

    def on_export_pdf(self):
        if not self._ensure_df():
            return
        fname = f"扫描结果_{self._now_str()}.pdf"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存 PDF", fname, "PDF Files (*.pdf)"
        )
        if not path:
            return
        export_pdf(self._latest_df, path)
        QMessageBox.information(self, "完成", f"已导出 PDF：\n{path}")

    def on_add_trade(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("录入交易")
        dlg.resize(420, 380)

        form = QFormLayout(dlg)

        inp_code = QLineEdit()
        inp_code.setPlaceholderText("例如：600036.SH 或 000001.SZ")
        inp_code.setFocus()

        inp_name = QLineEdit()
        inp_name.setPlaceholderText("例如：招商银行（可自动带出）")

        inp_date = QLineEdit()
        inp_date.setPlaceholderText("YYYY-MM-DD 例如：2026-01-23")
        inp_date.setText(date.today().isoformat())

        inp_side = QComboBox()
        inp_side.addItems(["BUY", "SELL"])

        inp_price = QDoubleSpinBox()
        inp_price.setRange(0, 1_000_000)
        inp_price.setDecimals(4)

        inp_qty = QDoubleSpinBox()
        inp_qty.setRange(0, 1_000_000_000)
        inp_qty.setDecimals(2)

        inp_tp = QDoubleSpinBox()
        inp_tp.setRange(0, 1_000_000)
        inp_tp.setDecimals(4)
        inp_tp.setSpecialValueText("不设置")
        inp_tp.setValue(0)

        inp_note = QTextEdit()
        inp_note.setPlaceholderText("可选：备注")

        form.addRow("代码", inp_code)
        form.addRow("名称", inp_name)
        form.addRow("日期", inp_date)
        form.addRow("方向", inp_side)
        form.addRow("价格", inp_price)
        form.addRow("数量", inp_qty)
        form.addRow("止盈价", inp_tp)
        form.addRow("备注", inp_note)

        btn_ok = QPushButton("保存")
        btn_cancel = QPushButton("取消")

        btn_row = QHBoxLayout()
        btn_row.addWidget(btn_ok)
        btn_row.addWidget(btn_cancel)
        form.addRow(btn_row)

        def _auto_fill_name():
            code = inp_code.text().strip()
            if not code:
                return
            name = get_stock_name(code)
            if name and not inp_name.text().strip():
                inp_name.setText(name)

        inp_code.editingFinished.connect(_auto_fill_name)

        def _save():
            code = inp_code.text().strip()
            date = inp_date.text().strip()
            if not code or not date:
                QMessageBox.warning(self, "提示", "代码为必填。")
                return

            tp_val = None if inp_tp.value() == 0 else float(inp_tp.value())

            name = inp_name.text().strip()
            if name:
                upsert_stock_name(code, name)

            insert_trade(
                ts_code=code,
                trade_date=date,
                side=inp_side.currentText(),
                price=float(inp_price.value()),
                qty=float(inp_qty.value()),
                take_profit_price=tp_val,
                note=inp_note.toPlainText().strip()
            )
            dlg.accept()
            QMessageBox.information(self, "完成", "已保存交易记录。")

        btn_ok.clicked.connect(_save)
        btn_cancel.clicked.connect(dlg.reject)

        dlg.exec()

    def on_view_trades(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("交易记录（最近 300 条）")
        dlg.resize(980, 520)

        layout = QVBoxLayout(dlg)

        table = QTableWidget()
        cols = ["trade_id", "ts_code", "name", "trade_date", "side", "price", "qty", "take_profit_price", "note",
                "created_at"]
        col_names = ["ID", "代码", "名称", "日期", "方向", "价格", "数量", "止盈价", "备注", "录入时间"]

        def refresh_table():
            data = list_trades(limit=300)
            table.setColumnCount(len(cols))
            table.setHorizontalHeaderLabels(col_names)
            table.setRowCount(len(data))

            for r, row in enumerate(data):
                for c, key in enumerate(cols):
                    val = row.get(key, "")
                    item = QTableWidgetItem("" if val is None else str(val))
                    table.setItem(r, c, item)

            table.resizeColumnsToContents()

        def get_selected_trade_id() -> int | None:
            r = table.currentRow()
            if r < 0:
                return None
            item = table.item(r, 0)  # 第一列是 trade_id
            if item is None or not item.text().strip():
                return None
            try:
                return int(item.text())
            except ValueError:
                return None

        def on_delete():
            tid = get_selected_trade_id()
            if tid is None:
                QMessageBox.warning(dlg, "提示", "请先选中一条交易记录。")
                return
            ok = QMessageBox.question(dlg, "确认删除", f"确定删除这条交易记录吗？\nID={tid}")
            if ok != QMessageBox.StandardButton.Yes:
                return
            delete_trade(tid)
            refresh_table()
            QMessageBox.information(dlg, "完成", "已删除。")

        def on_edit():
            tid = get_selected_trade_id()
            if tid is None:
                QMessageBox.warning(dlg, "提示", "请先选中一条交易记录。")
                return
            trade = get_trade(tid)
            if trade is None:
                QMessageBox.warning(dlg, "提示", "找不到该记录，可能已被删除。")
                refresh_table()
                return

            # 取名称（不在 trades 表里，所以从 stock_master 查）
            current_code = trade["ts_code"]
            current_name = get_stock_name(current_code) or ""

            edit_dlg = QDialog(dlg)
            edit_dlg.setWindowTitle(f"修改交易（ID={tid}）")
            edit_dlg.resize(440, 360)

            form = QFormLayout(edit_dlg)

            inp_code = QLineEdit(current_code)
            inp_name = QLineEdit(current_name)
            inp_date = QLineEdit(trade["trade_date"])
            inp_side = QComboBox()
            inp_side.addItems(["BUY", "SELL"])
            inp_side.setCurrentText(trade["side"])

            inp_price = QDoubleSpinBox()
            inp_price.setRange(0, 1_000_000)
            inp_price.setDecimals(4)
            inp_price.setValue(float(trade["price"]))

            inp_qty = QDoubleSpinBox()
            inp_qty.setRange(0, 1_000_000_000)
            inp_qty.setDecimals(2)
            inp_qty.setValue(float(trade["qty"]))

            inp_tp = QDoubleSpinBox()
            inp_tp.setRange(0, 1_000_000)
            inp_tp.setDecimals(4)
            inp_tp.setSpecialValueText("不设置")
            tp_val = trade.get("take_profit_price", None)
            inp_tp.setValue(0 if tp_val in (None, "") else float(tp_val))

            inp_note = QTextEdit()
            inp_note.setPlainText("" if trade.get("note") is None else str(trade.get("note")))

            form.addRow("代码", inp_code)
            form.addRow("名称", inp_name)
            form.addRow("日期", inp_date)
            form.addRow("方向", inp_side)
            form.addRow("价格", inp_price)
            form.addRow("数量", inp_qty)
            form.addRow("止盈价", inp_tp)
            form.addRow("备注", inp_note)

            btn_ok = QPushButton("保存修改")
            btn_cancel = QPushButton("取消")
            btn_row = QHBoxLayout()
            btn_row.addWidget(btn_ok)
            btn_row.addWidget(btn_cancel)
            form.addRow(btn_row)

            def _auto_fill_name():
                code = inp_code.text().strip()
                if not code:
                    return
                name = get_stock_name(code)
                if name and not inp_name.text().strip():
                    inp_name.setText(name)

            inp_code.editingFinished.connect(_auto_fill_name)

            def _save_edit():
                code = inp_code.text().strip()
                date_str = inp_date.text().strip()
                if not code or not date_str:
                    QMessageBox.warning(edit_dlg, "提示", "代码和日期为必填。")
                    return

                name_str = inp_name.text().strip()
                if name_str:
                    upsert_stock_name(code, name_str)

                tp = None if inp_tp.value() == 0 else float(inp_tp.value())
                update_trade(
                    trade_id=tid,
                    ts_code=code,
                    trade_date=date_str,
                    side=inp_side.currentText(),
                    price=float(inp_price.value()),
                    qty=float(inp_qty.value()),
                    take_profit_price=tp,
                    note=inp_note.toPlainText().strip()
                )
                edit_dlg.accept()

            btn_ok.clicked.connect(_save_edit)
            btn_cancel.clicked.connect(edit_dlg.reject)

            if edit_dlg.exec() == QDialog.Accepted:
                refresh_table()
                QMessageBox.information(dlg, "完成", "已更新。")

        layout.addWidget(table)

        btn_bar = QHBoxLayout()
        btn_edit = QPushButton("修改选中")
        btn_del = QPushButton("删除选中")
        btn_close = QPushButton("关闭")
        btn_bar.addWidget(btn_edit)
        btn_bar.addWidget(btn_del)
        btn_bar.addStretch(1)
        btn_bar.addWidget(btn_close)

        btn_edit.clicked.connect(on_edit)
        btn_del.clicked.connect(on_delete)
        btn_close.clicked.connect(dlg.accept)

        layout.addLayout(btn_bar)

        refresh_table()
        dlg.exec()

    def on_export_trades_excel(self):
        trades = list_trades(limit=5000)  # 够用了；后面可做“导出全部”
        fname = f"交易记录_{self._now_str()}.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存交易Excel", fname, "Excel Files (*.xlsx)"
        )
        if not path:
            return
        export_trades_excel(trades, path)
        QMessageBox.information(self, "完成", f"已导出交易Excel：\n{path}")

    def on_view_holdings(self):
        trades = list_trades(limit=5000)
        df_hold = calc_holdings_from_trades(trades)

        dlg = QDialog(self)
        dlg.setWindowTitle("持仓汇总（简化成本法）")
        dlg.resize(680, 420)

        layout = QVBoxLayout(dlg)

        table = QTableWidget()
        cols = list(df_hold.columns)
        table.setColumnCount(len(cols))
        table.setHorizontalHeaderLabels(cols)
        table.setRowCount(len(df_hold))

        for r in range(len(df_hold)):
            for c, key in enumerate(cols):
                val = df_hold.iloc[r][key]
                item = QTableWidgetItem("" if val is None else str(val))
                table.setItem(r, c, item)

        table.resizeColumnsToContents()
        layout.addWidget(table)

        tip = QLabel("说明：成本为移动加权平均法（卖出按当前平均成本扣减）。")
        tip.setWordWrap(True)
        layout.addWidget(tip)

        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        layout.addWidget(btn_close)

        dlg.exec()

    def on_save_scan_history(self):
        if not self._ensure_df():
            return

        # 允许写一个备注（可选，点取消就当空备注）
        note, ok = QInputDialog.getText(self, "备注（可选）", "给这次扫描写个备注：")
        if not ok:
            note = None

        df = self._latest_df
        total_cnt = len(df)
        selected_cnt = int(df["是否入选"].sum()) if "是否入选" in df.columns else 0

        run_id = insert_scan_run(total_cnt=total_cnt, selected_cnt=selected_cnt, note=note)
        insert_scan_results(run_id, df)

        QMessageBox.information(self, "完成", f"已保存本次扫描到历史。\nrun_id={run_id}")

    def on_view_scan_history(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("扫描历史（最近 200 次）")
        dlg.resize(980, 520)

        layout = QVBoxLayout(dlg)

        table = QTableWidget()
        cols = ["run_id", "run_time", "total_cnt", "selected_cnt", "ratio", "note"]
        col_names = ["ID", "时间", "总数", "入选数", "入选比例", "备注"]

        def refresh():
            runs = list_scan_runs(limit=200)
            table.setColumnCount(len(cols))
            table.setHorizontalHeaderLabels(col_names)
            table.setRowCount(len(runs))

            for r, row in enumerate(runs):
                total_cnt = int(row.get("total_cnt", 0))
                selected_cnt = int(row.get("selected_cnt", 0))
                ratio = (selected_cnt / total_cnt) if total_cnt > 0 else 0
                row_view = {
                    "run_id": row.get("run_id"),
                    "run_time": row.get("run_time"),
                    "total_cnt": total_cnt,
                    "selected_cnt": selected_cnt,
                    "ratio": f"{ratio:.2%}",
                    "note": row.get("note", "")
                }
                for c, key in enumerate(cols):
                    val = row_view.get(key, "")
                    table.setItem(r, c, QTableWidgetItem("" if val is None else str(val)))

            table.resizeColumnsToContents()

        def get_selected_run_id() -> int | None:
            r = table.currentRow()
            if r < 0:
                return None
            item = table.item(r, 0)  # 第 1 列是 run_id
            if item is None or not item.text().strip():
                return None
            try:
                return int(item.text())
            except ValueError:
                return None

        def get_selected_run_date() -> str | None:
            r = table.currentRow()
            if r < 0:
                return None
            item = table.item(r, 1)  # run_time
            if item is None:
                return None
            txt = item.text().strip()
            if len(txt) >= 10:
                return txt[:10]  # 直接取 YYYY-MM-DD
            return None

        def view_detail():
            run_id = get_selected_run_id()
            if run_id is None:
                QMessageBox.warning(dlg, "提示", "请先选中一条历史记录。")
                return
            df = get_scan_df(run_id)

            sub = QDialog(dlg)
            sub.setWindowTitle(f"扫描明细（run_id={run_id}）")
            sub.resize(980, 520)
            sub_layout = QVBoxLayout(sub)

            t = QTableWidget()
            show_cols = [c for c in ["代码", "名称", "PB", "ROE", "资产负债率", "是否入选"] if c in df.columns]
            if not show_cols:
                show_cols = list(df.columns)

            t.setColumnCount(len(show_cols))
            t.setHorizontalHeaderLabels(show_cols)
            t.setRowCount(len(df))

            for i in range(len(df)):
                for j, k in enumerate(show_cols):
                    t.setItem(i, j, QTableWidgetItem("" if df.iloc[i][k] is None else str(df.iloc[i][k])))

            t.resizeColumnsToContents()
            sub_layout.addWidget(t)

            btn_close = QPushButton("关闭")
            btn_close.clicked.connect(sub.accept)
            sub_layout.addWidget(btn_close)

            sub.exec()

        def export_selected_excel():
            run_id = get_selected_run_id()
            if run_id is None:
                QMessageBox.warning(dlg, "提示", "请先选中一条历史记录。")
                return
            df = get_scan_df(run_id)
            run_date = get_selected_run_date() or "unknown"
            fname = f"扫描结果_{run_date}_run{run_id}.xlsx"

            path, _ = QFileDialog.getSaveFileName(
                self, "导出该次Excel", fname, "Excel Files (*.xlsx)"
            )
            if not path:
                return
            export_excel(df, path)
            QMessageBox.information(dlg, "完成", f"已导出：\n{path}")

        def export_selected_pdf():
            run_id = get_selected_run_id()
            if run_id is None:
                QMessageBox.warning(dlg, "提示", "请先选中一条历史记录。")
                return
            df = get_scan_df(run_id)
            run_date = get_selected_run_date() or "unknown"
            fname = f"扫描结果_{run_date}_run{run_id}.pdf"

            path, _ = QFileDialog.getSaveFileName(
                self, "导出该次PDF", fname, "PDF Files (*.pdf)"
            )
            if not path:
                return
            export_pdf(df, path)
            QMessageBox.information(dlg, "完成", f"已导出：\n{path}")

        layout.addWidget(table)

        btn_bar = QHBoxLayout()
        btn_detail = QPushButton("查看明细")
        btn_xlsx = QPushButton("导出该次Excel")
        btn_pdf = QPushButton("导出该次PDF")
        btn_close = QPushButton("关闭")

        btn_detail.clicked.connect(view_detail)
        btn_xlsx.clicked.connect(export_selected_excel)
        btn_pdf.clicked.connect(export_selected_pdf)
        btn_close.clicked.connect(dlg.accept)

        btn_bar.addWidget(btn_detail)
        btn_bar.addWidget(btn_xlsx)
        btn_bar.addWidget(btn_pdf)
        btn_bar.addStretch(1)
        btn_bar.addWidget(btn_close)

        layout.addLayout(btn_bar)

        refresh()
        dlg.exec()

    def on_clear_scan_cache(self):
        """
        删除 AkShare 缓存：
        - 默认建议删“今日”
        - 也可选择“全部”
        """
        try:
            cache_dir = Path("output") / "ak_cache"
            if not cache_dir.exists():
                QMessageBox.information(self, "提示", "没有找到缓存目录：output/ak_cache\n（目前无需删除）")
                return

            day = datetime.now().strftime("%Y%m%d")

            choice = QMessageBox.question(
                self,
                "删除扫描缓存",
                f"你想删除哪一种缓存？\n\n"
                f"Yes：只删除今日（{day}）缓存（推荐）\n"
                f"No：删除全部缓存（更彻底）\n"
                f"Cancel：取消",
                QMessageBox.StandardButton.Yes |
                QMessageBox.StandardButton.No |
                QMessageBox.StandardButton.Cancel
            )

            if choice == QMessageBox.StandardButton.Cancel:
                return

            if choice == QMessageBox.StandardButton.Yes:
                files = list(cache_dir.glob(f"{day}_*.json"))
                scope_desc = f"今日（{day}）"
            else:
                files = list(cache_dir.glob("*.json"))
                scope_desc = "全部"

            if not files:
                QMessageBox.information(self, "提示", f"{scope_desc}缓存文件为空，无需删除。")
                return

            ok = QMessageBox.question(
                self,
                "确认删除",
                f"将删除 {scope_desc} 缓存文件 {len(files)} 个。\n确定继续吗？"
            )
            if ok != QMessageBox.StandardButton.Yes:
                return

            deleted, failed = 0, 0
            for fp in files:
                try:
                    fp.unlink()
                    deleted += 1
                except Exception:
                    failed += 1

            QMessageBox.information(self, "完成", f"已删除：{deleted} 个\n失败：{failed} 个")

        except Exception:
            tb = traceback.format_exc()
            self._append_log(tb)
            QMessageBox.warning(self, "删除失败", f"删除缓存失败（详见 output/scan_error.log）：\n\n{tb}")

    def _set_scanning_ui(self, scanning: bool):
        # 进度条：扫描中用“无限进度”
        self.progress.setVisible(scanning)
        self.btn_cancel_scan.setVisible(scanning)
        if scanning:
            self.progress.setRange(0, 0)  # busy
        else:
            self.progress.setRange(0, 1)
            self.progress.setValue(0)

        # 禁用按钮，避免重复点击/并发扫描
        for b in (self._scan_buttons + self._trade_buttons):
            b.setEnabled(not scanning)

    def start_scan(self, limit: int = 300, mode: str = "normal"):
        self._scan_mode = mode

        if getattr(self, "_scan_running", False):
            return

        self._scan_running = True
        self._scan_canceled = False

        self.status_label.setText("状态：扫描中…")
        _ui_log(f"\n[scan] start_scan mode={mode} limit={limit} thread={threading.current_thread().name}")
        self._dump_labels("BEFORE_SCAN")
        self.summary_label.setVisible(False)
        self.summary_label.setText("")
        self._set_scanning_ui(True)

        # 提交到子进程
        safe_limit = None if limit is None else int(limit)
        self._scan_future = self._pool.submit(_scan_job, safe_limit)
        self._scan_poll_timer.start()

    def _poll_scan_future(self):
        try:
            if self._scan_future is None:
                return
            if not self._scan_future.done():
                return

            self._scan_poll_timer.stop()
            self._scan_running = False
            self._set_scanning_ui(False)

            if self._scan_canceled:
                self.status_label.setText("状态：已取消（忽略本次扫描结果）")
                self._scan_future = None
                return

            df = self._scan_future.result()
            self._scan_future = None

            self._latest_df = df
            src = self._get_source_name(df)
            self.status_label.setText(f"状态：扫描完成（{len(df)} 条，来源：{src}）")

            self._set_scan_summary(df)

            if getattr(self, "_scan_mode", "normal") == "quick":
                QTimer.singleShot(0, lambda: self._after_quick_scan(df))

        except KeyboardInterrupt:
            # ✅ PyCharm/命令行强制停止时的正常中断
            try:
                self._scan_poll_timer.stop()
            except Exception:
                pass
            self._scan_running = False
            # 不弹窗、不打印长堆栈
            return

        except SystemExit:
            # ✅ 有时停止会走 SystemExit
            return

        except Exception:
            tb = traceback.format_exc()
            self._append_log(tb)
            self.status_label.setText("状态：扫描失败（详见 output/scan_error.log）")
            QMessageBox.warning(self, "扫描失败", f"扫描失败（已写入 output/scan_error.log）：\n\n{tb}")
            self.raise_()
            self.activateWindow()
            self._scan_future = None

    def on_cancel_scan(self):
        self._scan_canceled = True
        self.status_label.setText("状态：取消中…（将终止后台任务）")

        # 停掉轮询
        try:
            self._scan_poll_timer.stop()
        except Exception:
            pass

        # 直接干掉子进程并重建（关键！）
        try:
            self._pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

        self._pool = cf.ProcessPoolExecutor(max_workers=1)
        self._scan_future = None

        self._scan_running = False
        self._set_scanning_ui(False)
        self.status_label.setText("状态：已取消")

    def _append_log(self, text: str):
        out_dir = get_output_dir()
        fp = out_dir / "scan_error.log"

        stamp = datetime.now().isoformat(timespec="seconds")
        chunk = f"\n\n==== {stamp} ====\n{text}\n"

        if fp.exists():
            fp.write_text(fp.read_text(encoding="utf-8", errors="ignore") + chunk,
                          encoding="utf-8", errors="ignore")
        else:
            fp.write_text(f"==== {stamp} ====\n{text}\n",
                          encoding="utf-8", errors="ignore")

    def _dump_labels(self, title: str):
        try:
            _ui_log("\n==== " + title + " ====")
            labels = self.findChildren(QLabel)
            _ui_log(f"[labels] count={len(labels)}")
            for i, lb in enumerate(labels):
                name = lb.objectName() or "(no-name)"
                txt = (lb.text() or "").replace("\r\n", "\n")
                txt_preview = txt[:240].replace("\n", "\\n")
                _ui_log(f"[{i}] name={name} visible={lb.isVisible()} len={len(txt)} text={txt_preview}")
        except Exception:
            _ui_log("[dump_labels] failed:\n" + traceback.format_exc())

    def _set_scan_summary(self, df):
        try:
            if df is None or len(df) == 0:
                self.summary_label.setText("")
                self.summary_label.setVisible(False)
                return

            total_cnt = int(len(df))

            # ---- 入选统计：兼容 bool/None/"TRUE"/1 等 ----
            has_pick_col = "是否入选" in df.columns
            if has_pick_col:
                picked_mask = df["是否入选"].fillna(False).astype(bool)
                picked_cnt = int(picked_mask.sum())
                picked_df = df[picked_mask].copy()
            else:
                picked_cnt = 0
                picked_df = df.iloc[0:0].copy()  # 空表，表示“没有入选概念”

            ratio = (picked_cnt / total_cnt) if total_cnt else 0.0

            # ✅ 统计口径：
            # - 有入选 -> 用入选样本的中位数更符合“我关心入选的整体质量”
            # - 没入选/入选为0 -> 用全量 df（否则全是 —）
            stats_df = picked_df if picked_cnt > 0 else df

            def _median(col: str):
                if col not in stats_df.columns:
                    return None
                s = pd.to_numeric(stats_df[col], errors="coerce").dropna()
                if s.empty:
                    return None
                return float(s.median())

            pb_med = _median("PB")
            roe_med = _median("ROE")
            debt_med = _median("资产负债率")

            # 可选：如果你想“ROE/资产负债率在UI上显示百分号”，这里就只做展示层格式
            lines = [
                f"扫描股票总数：{total_cnt}",
                f"入选数量：{picked_cnt}" if has_pick_col else "入选数量：—（本次结果未计算“是否入选”）",
                f"入选比例：{ratio:.2%}" if has_pick_col else "入选比例：—",
                f"PB（中位数）：{pb_med:.2f}" if pb_med is not None else "PB（中位数）：—",
                f"ROE（中位数）：{roe_med:.2f}%" if roe_med is not None else "ROE（中位数）：—",
                f"资产负债率（中位数）：{debt_med:.2f}%" if debt_med is not None else "资产负债率（中位数）：—",
            ]

            self.summary_label.setText("\n".join(lines))
            self.summary_label.setVisible(True)

        except Exception:
            tb = traceback.format_exc()
            self._append_log(tb)
            self.summary_label.setText("摘要生成失败（详见 output/scan_error.log）")
            self.summary_label.setVisible(True)

    def _after_quick_scan(self, df):
        # 取消了就不继续导出
        if getattr(self, "_scan_canceled", False):
            self.status_label.setText("状态：已取消（快捷扫描后续已跳过）")
            return

        try:
            total_cnt = len(df)
            selected_cnt = int(df["是否入选"].sum()) if "是否入选" in df.columns else 0

            run_id = insert_scan_run(total_cnt=total_cnt, selected_cnt=selected_cnt, note="快捷扫描")
            insert_scan_results(run_id, df)

            run_date = date.today().isoformat()
            base = f"扫描结果_{run_date}_run{run_id}"

            exported = []

            xlsx_path, _ = QFileDialog.getSaveFileName(
                self, "导出该次Excel", f"{base}.xlsx", "Excel Files (*.xlsx)"
            )
            if xlsx_path:
                export_excel(df, xlsx_path)
                exported.append(xlsx_path)

            pdf_path, _ = QFileDialog.getSaveFileName(
                self, "导出该次PDF", f"{base}.pdf", "PDF Files (*.pdf)"
            )
            if pdf_path:
                export_pdf(df, pdf_path)
                exported.append(pdf_path)

            if exported:
                QMessageBox.information(
                    self,
                    "完成",
                    "快捷扫描已完成：\n"
                    f"- 已保存历史 run_id={run_id}\n"
                    "- 已导出：\n" + "\n".join(exported)
                )
            else:
                QMessageBox.information(
                    self,
                    "完成",
                    f"快捷扫描已完成：已保存历史 run_id={run_id}\n（你取消了导出）"
                )

        except Exception:
            tb = traceback.format_exc()
            self._append_log(tb)
            QMessageBox.warning(self, "快捷扫描失败", f"快捷扫描后处理失败（已写入 output/scan_error.log）：\n\n{tb}")
            self.raise_()
            self.activateWindow()

    def _finish_ui_now(self):
        self._scan_running = False
        self._set_scanning_ui(False)

    def _get_source_name(self, df) -> str:
        try:
            if df is None:
                return "?"
            if hasattr(df, "columns") and "_source" in df.columns:
                # _source 这一列通常全是同一个值；用众数/第一个非空值都行
                s = df["_source"]
                if hasattr(s, "dropna"):
                    s2 = s.dropna()
                    if not s2.empty:
                        return str(s2.iloc[0])
                return "?"
            # 如果以后改成 df.attrs["source"] 也能兼容
            if hasattr(df, "attrs") and isinstance(df.attrs, dict) and "source" in df.attrs:
                return str(df.attrs.get("source") or "?")
            return "?"
        except Exception:
            return "?"