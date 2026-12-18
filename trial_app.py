"""试用版网站的入口（用户上传自己的数据分析）。

Streamlit Community Cloud 规定：同一个仓库 + 分支 + 入口文件只能部署一个网站。
演示版用 app.py，试用版就用这个文件，两边运行的是同一套代码，只是模式不同。

这里默认打开“上传分析模式”，即使网站的 Secrets 漏填了 HUAJUIQ_UPLOAD_ONLY，
试用版也不会变成本地完整版。本地运行： streamlit run trial_app.py
"""
import os
import runpy
from pathlib import Path

os.environ.setdefault("HUAJUIQ_UPLOAD_ONLY", "1")

runpy.run_path(str(Path(__file__).with_name("app.py")), run_name="__main__")
