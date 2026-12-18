"""项目全局配置：路径、随机种子、模拟时间范围。

所有脚本都从这里读取配置，避免在各文件里写死路径。
"""
import os
from pathlib import Path

# ---- 路径 ----
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"                       # 真实数据（默认不提交 Git）
SYNTHETIC_DIR = DATA_DIR / "synthetic"           # 模拟数据
SYNTHETIC_EXPORT_DIR = SYNTHETIC_DIR / "raw_export"  # 模拟“系统导出”的原始 CSV（含少量脏数据）
PROCESSED_DIR = DATA_DIR / "processed"           # 清洗后的数据
DB_DIR = ROOT / "database"
DB_PATH = DB_DIR / "huajuiq.db"
SCHEMA_SQL = DB_DIR / "schema.sql"
VIEWS_SQL = DB_DIR / "views.sql"
OUTPUT_DIR = ROOT / "outputs"

# ---- 模拟数据参数 ----
SEED = 42                      # 固定随机种子：同一种子 → 完全相同的数据
START_DATE = "2025-07-01"
END_DATE = "2026-06-30"        # 共 12 个月，覆盖春节
CURRENCY = "CNY"

# 数据来源标签：页面和报告必须显示，禁止与真实数据混用
DATA_SOURCE = "SIMULATED"

# ---- 真实数据（经授权，仅限本地）----
# 原始 Excel 放在 data/raw/，生成的数据库 huajuiq_real.db 与模拟库完全分开。
# data/raw/、database/*.db、outputs/ 均已加入 .gitignore，不会被提交。
REAL_SCHEMA_SQL = DB_DIR / "schema_real.sql"
REAL_DATA_SOURCE = "AUTHORIZED_REAL"
# 文件类型按内容自动识别（见 src/real/detect.py），文件名可以随意


# ---- 每个账号一块独立空间（只在“空白上传版”网站里使用）----
# 下面 6 个路径平时就是固定的本地路径；空白上传版里，登录后调用 use_session_dir(账号文件夹)，
# 这些路径会自动指向这个账号自己的文件夹，不同账号的数据互相看不到。
import threading  # noqa: E402

_local = threading.local()
_REAL_DEFAULTS = {
    "raw": RAW_DIR,
    "processed": PROCESSED_DIR / "real",
    "db": DB_DIR / "huajuiq_real.db",
    "output": OUTPUT_DIR / "real",
    "history_db": RAW_DIR / "history.db",            # 上传记录与历史报告（“记忆”）
    "report_dir": OUTPUT_DIR / "real" / "history",   # 历史报告文件
}
_SESSION_LAYOUT = {"raw": "raw", "processed": "processed", "db": "real.db", "output": "out",
                   "history_db": "raw/history.db", "report_dir": "out/history"}


def use_session_dir(root) -> None:
    """让当前线程（= 当前浏览器会话这一次运行）使用指定的文件夹；传 None 恢复默认。"""
    _local.root = Path(root) if root else None


def session_dir():
    return getattr(_local, "root", None)


class _RealPath(os.PathLike):
    """一个“会跟着会话变化”的路径。用法和普通 Path 一样（/、exists()、open()、sqlite3 都可以直接用）。"""

    def __init__(self, key: str):
        self._key = key

    def path(self) -> Path:
        root = session_dir()
        return root / _SESSION_LAYOUT[self._key] if root else _REAL_DEFAULTS[self._key]

    def __fspath__(self) -> str:
        return str(self.path())

    def __str__(self) -> str:
        return str(self.path())

    def __repr__(self) -> str:
        return f"RealPath({self.path()!s})"

    def __truediv__(self, other) -> Path:
        return self.path() / other

    def __eq__(self, other) -> bool:
        return Path(self) == Path(other)

    def __hash__(self) -> int:
        return hash(str(self.path()))

    def __getattr__(self, name):
        return getattr(self.path(), name)


REAL_RAW_DIR = _RealPath("raw")
REAL_PROCESSED_DIR = _RealPath("processed")
REAL_DB_PATH = _RealPath("db")
REAL_OUTPUT_DIR = _RealPath("output")
REAL_HISTORY_DB = _RealPath("history_db")
REAL_REPORT_DIR = _RealPath("report_dir")

# ---- 示例企业数据（虚构，格式与公司系统导出一致，由 src/sample_company.py 生成）----
SAMPLE_DIR = ROOT / "samples"

# ---- 演示模式 ----
# 以下任一条件成立就启用（演示包和公开网站使用）：
#   1. 环境变量 HUAJUIQ_DEMO=1
#   2. 项目根目录里有名为 DEMO_MODE 的文件（公开仓库里放这个文件；本地完整版不要放）
# 演示模式下，“真实数据”的位置放的是虚构的示例企业数据，所有功能（上传、历史报告等）都可以完整演示。
DEMO_MODE = os.environ.get("HUAJUIQ_DEMO", "").strip() == "1" or (ROOT / "DEMO_MODE").exists()
# 公开网站：所有访客共用一台服务器，因此关闭上传（项目根目录放 PUBLIC_SITE 文件，或设置 HUAJUIQ_PUBLIC=1）
PUBLIC_SITE = os.environ.get("HUAJUIQ_PUBLIC", "").strip() == "1" or (ROOT / "PUBLIC_SITE").exists()

# 空白上传版网站：打开时没有任何数据；访客注册 / 登录账号后上传自己的 Excel，
# 数据保存在 DATA_ROOT/users/<账号 ID>/，下次登录还在。不提供模拟数据，不开放 GPT。
# 项目根目录放 UPLOAD_ONLY 文件，或设置环境变量 HUAJUIQ_UPLOAD_ONLY=1。
UPLOAD_ONLY = os.environ.get("HUAJUIQ_UPLOAD_ONLY", "").strip() == "1" or (ROOT / "UPLOAD_ONLY").exists()
# 账号和账号数据的保存位置。部署到服务器时，要指向一块“重启后不会清空”的磁盘（环境变量 HUAJUIQ_DATA_ROOT）。
DATA_ROOT = Path(os.environ.get("HUAJUIQ_DATA_ROOT", "") or (ROOT / "userdata"))
MAX_UPLOAD_MB = 50             # 空白上传版单个文件大小上限
# 云端保存（Streamlit Community Cloud 这类“重启就清空硬盘”的免费服务器用）：
# 设置 HUAJUIQ_STORE_URL = PostgreSQL 连接地址（例如 Neon）后，账号和每个账号的数据包（上传过的原始 Excel）
# 保存在数据库的 site schema 里；服务器重启后，用户登录时自动从数据包恢复全部分析。
STORE_URL = os.environ.get("HUAJUIQ_STORE_URL", "").strip()
RETENTION_DAYS = int(os.environ.get("HUAJUIQ_RETENTION_DAYS", "30") or 30)   # 账号连续多少天没登录就自动删除
STORE_PACKAGE_MAX_MB = 40      # 每个账号在云端保存的数据包上限（压缩后）

# 访客模式（不注册）：临时空间放在系统临时文件夹，超过 GUEST_TTL_HOURS 小时没有使用自动清除
GUEST_ROOT = Path(os.environ.get("HUAJUIQ_GUEST_ROOT", "") or (Path(__import__("tempfile").gettempdir()) / "huajuiq_guests"))
GUEST_TTL_HOURS = 3
# 访客能否把数据保存到“本电脑的文件夹”：只在自己电脑上运行时打开（HUAJUIQ_ALLOW_LOCAL_FOLDER=1）。
# 发布到服务器时一定不要打开：否则访客可以指定服务器上的任意路径写文件。
ALLOW_LOCAL_FOLDER = os.environ.get("HUAJUIQ_ALLOW_LOCAL_FOLDER", "").strip() == "1"
