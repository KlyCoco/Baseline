import sys, os
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont
from app.ui_main import MainWindow
from app.db import init_db

def _disable_proxy_for_process():
    for k in ["HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy"]:
        os.environ.pop(k, None)

def main():
    _disable_proxy_for_process()
    init_db()
    app = QApplication(sys.argv)
    font = QFont()
    font.setPointSize(12)
    app.setFont(font)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()