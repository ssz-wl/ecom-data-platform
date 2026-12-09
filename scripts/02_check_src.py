"""校验 ecom_src 数据完整性（第 1 周收尾自检）。

用法：
    python scripts/02_check_src.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import get_engine, src_db  # noqa: E402

TABLES = [
    "categories", "products", "users", "channels",
    "orders", "order_items", "refunds", "ad_spend",
]


def main() -> None:
    engine = get_engine(src_db())

    print("=" * 62)
    print("表行数")
    print("=" * 62)
    total = 0
    with engine.connect() as conn:
        for t in TABLES:
            n = conn.execute(text(f"SELECT COUNT(*) FROM `{t}`")).scalar_one()
            total += n
            print(f"  {t:<12} {n:>9,}")
    print(f"  {'合计':<12} {total:>9,}")

    print()
    print("=" * 62)
    print("订单时间范围与关键指标")
    print("=" * 62)
    sql = """
        SELECT MIN(created_at) AS 最早下单,
               MAX(created_at) AS 最晚下单,
               COUNT(*)        AS 订单数,
               ROUND(SUM(pay_amount), 2) AS 实付总额
        FROM orders
    """
    with engine.connect() as conn:
        row = conn.execute(text(sql)).mappings().one()
    for k, v in row.items():
        print(f"  {k:<10} {v}")

    print()
    print("=" * 62)
    print("最近 7 天日 GMV（已完成订单）")
    print("=" * 62)
    sql = """
        SELECT DATE(created_at) AS dt,
               COUNT(*)         AS 订单量,
               ROUND(SUM(pay_amount), 2) AS GMV
        FROM orders
        WHERE order_status = 4
          AND created_at >= CURDATE() - INTERVAL 7 DAY
        GROUP BY DATE(created_at)
        ORDER BY dt
    """
    with engine.connect() as conn:
        df = pd.read_sql(text(sql), conn)
    print(df.to_string(index=False))

    print()
    print("=" * 62)
    print("空值检查（应为 0，除 users.city 的刻意脏数据）")
    print("=" * 62)
    with engine.connect() as conn:
        for t, col in [("users", "city"), ("orders", "paid_at"), ("orders", "created_at")]:
            n = conn.execute(text(f"SELECT COUNT(*) FROM `{t}` WHERE `{col}` IS NULL")).scalar_one()
            print(f"  {t}.{col:<12} {n}")

    print("\n[ok] 自检完成")


if __name__ == "__main__":
    main()
