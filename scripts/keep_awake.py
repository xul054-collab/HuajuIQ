"""让两个 Streamlit 网站保持清醒（由 GitHub Actions 定时运行，见 .github/workflows/keep_awake.yml）。

Streamlit Community Cloud 的网站 12 小时没人访问就会休眠。普通的网页请求不算访问，
所以这里用一个看不见的真浏览器（Playwright + Chromium）打开网站：
  - 网站醒着：等页面真正加载出来，算一次访问；
  - 网站休眠：自动点 “Yes, get this app back up!”，再等它启动完成。
任何一个网站最后没加载出来，脚本以失败结束，GitHub 会把这次运行标红并发邮件提醒。

本地运行：  python scripts/keep_awake.py
只检查某个网址：python scripts/keep_awake.py https://huajuiq-demo.streamlit.app
"""
from __future__ import annotations

import sys
import time

from playwright.sync_api import sync_playwright

# 网址 → 页面加载成功后一定会出现的文字
SITES = {
    "https://huajuiq-demo.streamlit.app": "经营概览",
    "https://huajuiq-trial.streamlit.app": "注册新账号",
}
WAKE_TEXT = "get this app back up"
TIMEOUT_S = 300          # 休眠后重新启动 + 第一次生成演示数据，最多等 5 分钟


def _frames_contain(page, text: str) -> bool:
    for frame in page.frames:
        try:
            if text in frame.inner_text("body", timeout=2000):
                return True
        except Exception:
            pass
    return False


def _click_wake_button(page) -> bool:
    for frame in page.frames:
        try:
            button = frame.get_by_role("button", name=WAKE_TEXT, exact=False)
            if button.count() > 0:
                button.first.click(timeout=5000)
                return True
        except Exception:
            pass
    return False


def visit(page, url: str, expect: str) -> str:
    page.goto(url, wait_until="domcontentloaded", timeout=120_000)
    woke = False
    deadline = time.monotonic() + TIMEOUT_S
    while time.monotonic() < deadline:
        if not woke and _click_wake_button(page):
            woke = True
            print(f"  {url}：网站在休眠，已点击唤醒按钮，等待启动……", flush=True)
        if _frames_contain(page, expect):
            page.wait_for_timeout(5000)          # 多停留几秒，让这次访问被记录
            return "已唤醒" if woke else "正常"
        page.wait_for_timeout(5000)
    raise TimeoutError(f"{TIMEOUT_S} 秒内没有看到“{expect}”")


def main(urls: list[str]) -> int:
    sites = {u: SITES.get(u.rstrip("/"), "HuajuIQ") for u in urls} if urls else SITES
    failed = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for url, expect in sites.items():
            page = browser.new_page()
            try:
                status = visit(page, url, expect)
                print(f"OK    {url}  （{status}）", flush=True)
            except Exception as e:  # noqa: BLE001 — 记录后继续检查下一个网站
                print(f"FAIL  {url}  {type(e).__name__}: {e}", flush=True)
                failed.append(url)
            finally:
                page.close()
        browser.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
