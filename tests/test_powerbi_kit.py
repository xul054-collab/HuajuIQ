"""Power BI 工具包：导入代码覆盖所有表和列，DAX 和关系里引用的表、列都真实存在。"""
import json
import re

from src import powerbi_kit as K
from src.warehouse import TABLES

CALC_COLUMNS = {("fact_member_month", "首次消费月"), ("fact_member_month", "第几个月")}


def test_power_query_covers_every_table_and_column():
    m = K.power_query()
    for t, spec in TABLES.items():
        assert f'DataFolder & "\\{t}.csv"' in m
        for c in spec["cols"]:
            assert f'{{"{c}", ' in m, (t, c)


def test_dax_references_exist():
    refs = set(re.findall(r"\b((?:dim|fact)_[a-z_]+)\[([^\]]+)\]", K.MEASURES))
    assert refs
    for t, c in refs:
        assert t in TABLES, t
        assert c in TABLES[t]["cols"] or (t, c) in CALC_COLUMNS, (t, c)


def test_measure_references_are_defined():
    defined = {m.strip() for m in re.findall(r"^([^/\n=][^=\n]*?)\s=\s", K.MEASURES, flags=re.M)}
    used = set(re.findall(r"(?<![\w\]])\[([^\]]+)\]", K.MEASURES))
    cols = {c for s in TABLES.values() for c in s["cols"]} | {c for _, c in CALC_COLUMNS}
    missing = {u for u in used if u not in defined and u not in cols}
    assert not missing, missing


def test_relationships_and_theme():
    for many, one in K.RELATIONSHIPS:
        for ref in (many, one):
            t, c = re.match(r"(\w+)\[(\w+)\]", ref).groups()
            assert c in TABLES[t]["cols"], ref
        assert one.split("[")[0].startswith("dim_")
    th = K.theme()
    assert len(th["dataColors"]) == 8 and json.dumps(th)


def test_tmdl_has_every_measure_with_format_and_folder():
    import re
    from src import powerbi_kit as K
    ms = K.parse_measures()
    names = {m["name"] for m in ms}
    assert len(ms) == len(names) >= 45
    # 公式里引用的 [度量值] 都存在（表名后面的 [列] 不算）
    for m in ms:
        for ref in re.findall(r"(?<![\w'\]])\[([^\]]+)\]", m["expr"]):
            assert ref in names, (m["name"], ref)
        assert m["folder"], m["name"]
    t = K.tmdl()
    assert t.count("\t\tmeasure '") == len(ms)
    assert K.measure_format("利润桥 毛利率影响") == "#,0" and K.measure_format("毛利率 变化") == "0.0%"
    assert "上月" not in K.MEASURES.split("// ================= 计算列")[0].replace("上个月", "")
    assert 'fact_alert[severity] = "High"' in K.MEASURES
