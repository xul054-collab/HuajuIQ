"""一条命令从零重建：生成模拟数据 → 清洗验证 → 导入 SQLite。

运行：python -m src.pipeline
"""
from src import clean_data, generate_data, load_database


def main() -> None:
    generate_data.main()
    report = clean_data.main()
    if not report.all_passed:
        raise SystemExit("[pipeline] 数据质量检查未通过，已停止导入。请查看 outputs/data_quality_report.md")
    load_database.main()
    print("[pipeline] 完成。")


if __name__ == "__main__":
    main()
