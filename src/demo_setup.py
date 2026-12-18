"""演示模式的数据准备：生成模拟数据 + 虚构的示例企业数据，并入库、生成历史报告。

演示包的“一键启动.bat”和看板第一次启动时都会调用。只在演示模式下使用，
本地完整版（有真实数据）不会运行这里的代码。
"""
from __future__ import annotations

import shutil
import threading
from pathlib import Path

import config

# 网站上同时打开的多个浏览器会话在同一个进程里：只让一个会话生成数据，其他会话等它做完。
# 全部生成成功后才写“完成标记”，中途失败留下的半成品数据库不会被当成已完成。
_LOCK = threading.Lock()
READY_MARK = Path(config.ROOT) / "outputs" / ".demo_ready"


def demo_ready() -> bool:
    return READY_MARK.exists()


def ensure_sim_data(say=print) -> None:
    """只需要模拟数据时（非演示模式第一次启动）：同样加锁，避免并发生成。"""
    with _LOCK:
        if config.DB_PATH.exists():
            return
        say("正在生成模拟数据……")
        from src import pipeline
        pipeline.main()


def ensure_demo_data(say=print) -> None:
    with _LOCK:
        if demo_ready():
            return
        _build_demo(say)
        READY_MARK.parent.mkdir(parents=True, exist_ok=True)
        READY_MARK.write_text("ok", encoding="utf-8")


def _build_demo(say) -> None:
    say("正在生成模拟数据……")
    from src import pipeline
    pipeline.main()                                   # 总是从头重建：上次如果中途失败，不留半成品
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
