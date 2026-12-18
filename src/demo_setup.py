"""演示模式的数据准备：生成模拟数据 + 虚构的示例企业数据，并入库、生成历史报告。

演示包的“一键启动.bat”和看板第一次启动时都会调用。只在演示模式下使用，
本地完整版（有真实数据）不会运行这里的代码。
"""
from __future__ import annotations

import shutil

import config


def ensure_demo_data(say=print) -> None:
    if not config.DB_PATH.exists():
        say("正在生成模拟数据……")
        from src import pipeline
        pipeline.main()
    if config.REAL_DB_PATH.exists():
        return
    from src import sample_company
    base = config.SAMPLE_DIR / "示例企业数据"
    if not base.exists():
        say("正在生成示例企业数据（虚构）……")
        sample_company.generate()
    target = config.REAL_RAW_DIR / "示例企业数据"
    if not target.exists():
        shutil.copytree(base, target)
    shutil.copy(config.SAMPLE_DIR / "direct_stores.csv", config.REAL_RAW_DIR / "direct_stores.csv")
    say("正在分析示例企业数据并生成历史报告（约 30 秒）……")
    from src.real.build_real_db import build
    from src.reports import generate_all
    build()
    generate_all()


if __name__ == "__main__":
    if not config.DEMO_MODE:
        raise SystemExit("当前不是演示模式（项目里没有 DEMO_MODE 文件），不需要准备演示数据。")
    ensure_demo_data()
    print("[demo] 演示数据已准备好。")
