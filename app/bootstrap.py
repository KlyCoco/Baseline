from __future__ import annotations

import os
import sys
import shutil
from pathlib import Path

APP_NAME = "Baseline"


def is_frozen() -> bool:
    """是否为 PyInstaller 打包后的运行环境"""
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")


def get_appdata_dir() -> Path:
    """
    返回可写的数据目录：
    Windows: %APPDATA%\\Baseline
    """
    base = os.environ.get("APPDATA")
    if base:
        root = Path(base)
    else:
        # 兜底：用户目录
        root = Path.home() / "AppData" / "Roaming"
    d = root / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_output_dir() -> Path:
    """
    统一输出目录（可写）：%APPDATA%\\Baseline\\output
    """
    out = get_appdata_dir() / "output"
    out.mkdir(parents=True, exist_ok=True)
    return out


def get_seed_dir() -> Path:
    """
    seed 目录：
    - 开发环境：项目根目录/seed
    - 打包环境：exe 同目录/_internal/seed  （你现在的 onedir 就是这个结构）
    """
    if is_frozen():
        # onedir: dist/Baseline/Baseline.exe -> dist/Baseline/_internal/...
        exe_dir = Path(sys.executable).resolve().parent
        return exe_dir / "_internal" / "seed"
    else:
        # 源码运行：以当前工作目录为基准（你项目根目录）
        return Path.cwd() / "seed"


def bootstrap_seed_db(db_filename: str = "baseline.db") -> Path:
    """
    ✅ 核心：确保数据库在 AppData（可写）里
    规则：
    - AppData 中已存在 baseline.db：直接用
    - 不存在：尝试从 seed/baseline.db 复制过去
    - seed 不存在：就创建空文件（后续 init_db 会建表）
    """
    app_dir = get_appdata_dir()
    target = app_dir / db_filename

    if target.exists():
        return target

    seed_dir = get_seed_dir()
    seed_db = seed_dir / db_filename

    try:
        if seed_db.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(seed_db, target)
        else:
            # 没有 seed 也不炸：创建一个空 db 文件
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch(exist_ok=True)
    except Exception:
        # 兜底：哪怕 copy 失败也要保证 target 存在
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch(exist_ok=True)
        except Exception:
            pass

    return target