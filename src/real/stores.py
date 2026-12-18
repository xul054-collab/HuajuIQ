"""门店识别与脱敏代号。

同一家门店在不同系统里写法不同，例如（示例为虚构店名）：
    收银系统  品牌（南京甲街东路店）
    经营报表  [004]甲街店
    成本汇总  甲街路商品 / 甲街路店
    ERP 客户  某某（城市乙路店）
本模块把这些写法统一成一个门店 ID，并给每家店分配展示用的代号（直营店1、加盟店F001…），
对外展示时只显示代号，不显示真实店名。
"""
from __future__ import annotations

import csv
import hashlib
import re
from difflib import SequenceMatcher
from pathlib import Path

# 直营门店登记表：不写在代码里（避免公开仓库泄露真实店名），
# 而是从本地文件 data/raw/direct_stores.csv 读取（该目录已被 .gitignore 忽略）。
# 文件格式（UTF-8）：
#     store_id,alias,keywords
#     D01,直营店1,关键词A|关键词B
# 名称中包含任一关键词即识别为该直营店。
DIRECT_STORES: list[tuple[str, str, list[str]]] = []


def load_registry(path: Path) -> None:
    """从本地 CSV 读取直营门店登记表。"""
    global DIRECT_STORES
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"缺少直营门店登记表：{path}\n请按以下格式创建（UTF-8）：\n"
            "store_id,alias,keywords\nD01,直营店1,店名关键词\n")
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            keys = [k.strip() for k in r["keywords"].split("|") if k.strip()]
            rows.append((r["store_id"].strip(), r["alias"].strip(), keys))
    DIRECT_STORES = rows


_NOT_STORE = {"类别", "总计", "合计", "小计", "备注", "项目", "科目", ""}


def infer_registry(pnl_headers: list[str], pos_names: list[str]) -> list[tuple[str, str, str]]:
    """没有登记表时自动生成（空白上传版的访客不会有这个文件）：
    - 有直营门店经营报表：报表表头里的门店 = 直营店，其余收银门店按加盟店处理；
    - 没有经营报表：收银流水里的所有门店都按直营店处理。
    返回 [(store_id, alias, keyword)]，关键词用门店核心名（去掉编号、括号、“店”字）。"""
    names = [h for h in pnl_headers if str(h).strip() not in _NOT_STORE
             and (re.match(r"^\[?\d+\]", str(h)) or "店" in str(h))]
    if not names:
        names = list(pos_names)
    cores = []
    for n in names:
        c = store_core(n)
        if len(c) >= 2 and c not in cores:
            cores.append(c)
    rows = []
    for i, c in enumerate(cores, start=1):
        keys = [c]
        short = re.split(r"[市区县]", c)[-1]                 # “演示市东湖路” → 也认“东湖路”（其他系统常省略城市）
        if len(short) >= 2 and short != c and sum(short in x for x in cores) == 1:
            keys.append(short)
        rows.append((f"D{i:02d}", f"直营店{i}", "|".join(keys)))
    return rows


def write_registry(path: Path, rows: list[tuple[str, str, str]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["store_id", "alias", "keywords"])
        w.writerows(rows)


def registry_fingerprint() -> str:
    return hashlib.md5(repr(DIRECT_STORES).encode()).hexdigest()[:8]


def match_direct(name: str | None) -> str | None:
    """名称中包含直营店关键词 → 返回直营店 ID，否则 None。"""
    if not name:
        return None
    for sid, _, keys in DIRECT_STORES:
        if any(k in str(name) for k in keys):
            return sid
    return None


def store_core(name: str | None) -> str:
    """提取门店核心名，用于跨系统匹配：
    '张三（城市丙路店）' → '城市丙路'；'0002-品牌（城市甲街店）' → '城市甲街'
    """
    if name is None:
        return ""
    s = str(name).strip()
    s = re.sub(r"^\[?\d+(?:\.\d+)?\]?-?", "", s)              # 去掉编号前缀，如 '[001]'、'0002-'、'2.0'

    m = re.findall(r"[（(]([^（）()]+)[)）]", s)               # 取最后一个括号里的内容
    if m:
        s = m[-1]
    s = re.sub(r"[（）()\s]", "", s)
    s = re.sub(r"^\d+(?:\.\d+)?", "", s)                      # 括号内的新店型前缀，如 '2.0城市甲路…'
    s = re.sub(r"(门店|店)$", "", s)
    return s


def edit_distance(a: str, b: str) -> int:
    """编辑距离：把 a 改成 b 最少需要增、删、改几个字。"""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def best_match(core: str, candidates: list[str]) -> tuple[str | None, float]:
    """跨系统匹配门店核心名，规则刻意保守（宁可不配，也不错配）：
    1. 一个名字完整包含另一个，如 '丙城丁路' ⊂ '甲市丙城丁路' → 匹配；
    2. 只差 1 个字（错别字），如 '甲市青风路' / '甲市清风路' → 匹配；
    其余一律不匹配，交给人工核对。例如 '甲区新龙路' / '甲区分龙岗' 差 2 个字，不会被误配。
    返回 (匹配到的核心名, 可信度)。
    """
    if not core:
        return None, 0.0
    hits = []
    for c in candidates:
        if len(core) >= 3 and (core in c or c in core):
            hits.append((c, 0.95))
        elif min(len(core), len(c)) >= 4 and edit_distance(core, c) <= 1:
            hits.append((c, 0.85))
    if len(hits) != 1:          # 没有或者有多个候选 → 不自动匹配
        return None, 0.0 if not hits else 0.5
    return hits[0]


# ---------------------------------------------------------------------------
# 品牌名脱敏：对外展示时，把商品名、预警文字里的品牌名换成“品牌”
# ---------------------------------------------------------------------------
def brand_words(real_store_names, extra_file: Path | None = None) -> list[str]:
    """从门店真实名称里找品牌：括号前面的部分，被 2 家以上门店共用的就是品牌
    （加盟商个人姓名只对应一家店，不会被当成品牌）。另外加上品牌的前两个字（商品名里常用简称）。
    extra_file：可选，本地 data/raw/redact_words.txt，每行一个需要隐藏的词。词按长度从长到短返回。"""
    from collections import Counter
    prefixes = Counter()
    for n in real_store_names:
        if not n:
            continue
        p = re.sub(r"^[\d\[\]\-\.]+", "", re.split(r"[（(]", str(n))[0].strip())
        if len(p) >= 2:
            prefixes[p] += 1
    words = set()
    for p, k in prefixes.items():
        if k >= 2:
            words.add(p)
            if re.match(r"[\u4e00-\u9fff]{2}", p):
                words.add(p[:2])
    if extra_file and Path(extra_file).exists():
        words |= {w.strip() for w in Path(extra_file).read_text(encoding="utf-8-sig").splitlines() if len(w.strip()) >= 2}
    return sorted(words, key=len, reverse=True)


def redact(text, words: list[str], placeholder: str = "品牌"):
    if not isinstance(text, str) or not words:
        return text
    for w in words:
        text = text.replace(w, placeholder)
    return text
