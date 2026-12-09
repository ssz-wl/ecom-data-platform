"""构建 DWD 层：把 ODS 清洗、关联、落成订单明细宽表。

做三件事：
    1. 建 DWD/ADS 表结构（幂等）
    2. 生成日期维表
    3. 按规则把脏数据挑出来丢进 dwd_bad_records，剩下的写进 dwd_order_detail

设计取舍：DWD 只放"可信数据"。宁可少几行，也不让脏数据流到下游——
否则后面每个指标都要带着一堆 CASE WHEN 去躲它，越写越乱。
被剔除的记录全部留痕，能查是"哪条、什么规则、为什么"。

用法：
    python scripts/07_build_dwd.py
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import ROOT_DIR, dw_db, get_engine, split_sql  # noqa: E402

SCHEMA_FILE = ROOT_DIR / "sql" / "03_dwd_ads_schema.sql"
BUSINESS_START = date(2024, 1, 1)   # 业务起算日，早于这天的下单时间视为异常

# (规则名, SQL) —— 每条 SQL 挑出违反规则的记录
BAD_RULES: list[tuple[str, str]] = [
    (
        "明细金额非正",
        """
        INSERT INTO dwd_bad_records (source_table, record_key, rule_name, detail, batch_id, created_at)
        SELECT 'ods_order_items', CAST(item_id AS CHAR), '明细金额非正',
               CONCAT('item_id=', item_id, ', amount=', amount), :batch, :now
        FROM ods_order_items WHERE amount <= 0
        """,
    ),
    (
        "孤儿明细-订单不存在",
        """
        INSERT INTO dwd_bad_records (source_table, record_key, rule_name, detail, batch_id, created_at)
        SELECT 'ods_order_items', CAST(i.item_id AS CHAR), '孤儿明细-订单不存在',
               CONCAT('order_id=', i.order_id), :batch, :now
        FROM ods_order_items i
        LEFT JOIN ods_orders o ON i.order_id = o.order_id
        WHERE o.order_id IS NULL
        """,
    ),
    (
        "订单状态非法",
        """
        INSERT INTO dwd_bad_records (source_table, record_key, rule_name, detail, batch_id, created_at)
        SELECT 'ods_orders', CAST(order_id AS CHAR), '订单状态非法',
               CONCAT('order_status=', order_status), :batch, :now
        FROM ods_orders WHERE order_status NOT BETWEEN 1 AND 6
        """,
    ),
    (
        "下单时间早于业务起始日",
        """
        INSERT INTO dwd_bad_records (source_table, record_key, rule_name, detail, batch_id, created_at)
        SELECT 'ods_orders', CAST(order_id AS CHAR), '下单时间早于业务起始日',
               CONCAT('created_at=', created_at), :batch, :now
        FROM ods_orders WHERE created_at < :start
        """,
    ),
    (
        "实付金额大于商品总额",
        """
        INSERT INTO dwd_bad_records (source_table, record_key, rule_name, detail, batch_id, created_at)
        SELECT 'ods_orders', CAST(order_id AS CHAR), '实付金额大于商品总额',
               CONCAT('pay=', pay_amount, ', total=', total_amount), :batch, :now
        FROM ods_orders WHERE pay_amount > total_amount + 0.01
        """,
    ),
]

BUILD_DWD_SQL = """
INSERT INTO dwd_order_detail (
  item_id, order_id, product_id, user_id, channel_id, channel_name, channel_type,
  category_id, category_name, parent_category_id, parent_category_name, brand,
  quantity, unit_price, item_amount, order_total_amount, order_pay_amount,
  order_status, order_date, created_at, paid_at, city, member_level,
  etl_batch_id, etl_load_time
)
SELECT
  i.item_id, o.order_id, i.product_id, o.user_id, o.channel_id, ch.channel_name, ch.channel_type,
  p.category_id, c.category_name, c.parent_id, COALESCE(pc.category_name, '未知类目'), p.brand,
  i.quantity, i.unit_price, i.amount, o.total_amount, o.pay_amount,
  o.order_status, DATE(o.created_at), o.created_at, o.paid_at, u.city, u.member_level,
  :batch, :now
FROM ods_order_items i
JOIN ods_orders o      ON i.order_id = o.order_id
LEFT JOIN ods_products p   ON i.product_id = p.product_id
LEFT JOIN ods_categories c ON p.category_id = c.category_id
LEFT JOIN ods_categories pc ON c.parent_id = pc.category_id
LEFT JOIN ods_channels ch  ON o.channel_id = ch.channel_id
LEFT JOIN ods_users u      ON o.user_id = u.user_id
WHERE o.order_status BETWEEN 1 AND 6
  AND o.created_at >= :start
  AND o.pay_amount <= o.total_amount + 0.01
  AND i.amount > 0
"""


def build_dim_date(engine, start: date, end: date) -> int:
    rows = []
    d = start
    while d <= end:
        rows.append(
            {
                "k": int(d.strftime("%Y%m%d")),
                "d": d,
                "y": d.year,
                "m": d.month,
                "day": d.day,
                "w": d.isoweekday(),
                "we": 1 if d.isoweekday() >= 6 else 0,
                "wo": d.isocalendar().week,
            }
        )
        d += timedelta(days=1)

    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE dim_date"))
        conn.execute(
            text(
                "INSERT INTO dim_date (date_key, full_date, year, month, day, weekday, is_weekend, week_of_year) "
                "VALUES (:k,:d,:y,:m,:day,:w,:we,:wo)"
            ),
            rows,
        )
    return len(rows)


def main() -> None:
    engine = get_engine(dw_db())

    # 1) 建表
    statements = split_sql(SCHEMA_FILE.read_text(encoding="utf-8"))
    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))
    print(f"[ok] 建表 {len(statements)} 条")

    # 2) 日期维
    n = build_dim_date(engine, date(2024, 1, 1), date(2027, 12, 31))
    print(f"[ok] dim_date {n:,} 天")

    batch = datetime.now().strftime("%Y%m%d%H%M%S")
    now = datetime.now()
    params = {"batch": batch, "now": now, "start": BUSINESS_START}

    # 3) 清空并挑脏数据
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE dwd_order_detail"))
        conn.execute(text("TRUNCATE TABLE dwd_bad_records"))
        for _rule, sql in BAD_RULES:
            conn.execute(text(sql), params)

    # 4) 构建宽表
    with engine.begin() as conn:
        result = conn.execute(text(BUILD_DWD_SQL), params)
        loaded = result.rowcount

    # 5) 报告
    with engine.connect() as conn:
        src_items = conn.execute(text("SELECT COUNT(*) FROM ods_order_items")).scalar_one()
        src_orders = conn.execute(text("SELECT COUNT(*) FROM ods_orders")).scalar_one()
        dwd_rows = conn.execute(text("SELECT COUNT(*) FROM dwd_order_detail")).scalar_one()
        dwd_orders = conn.execute(text("SELECT COUNT(DISTINCT order_id) FROM dwd_order_detail")).scalar_one()
        rules = conn.execute(
            text(
                "SELECT rule_name, COUNT(*) AS n FROM dwd_bad_records "
                "GROUP BY rule_name ORDER BY n DESC"
            )
        ).fetchall()

    print(f"\n源：订单 {src_orders:,} 行 / 明细 {src_items:,} 行")
    print(f"DWD：订单 {dwd_orders:,} 个 / 明细 {dwd_rows:,} 行（本次写入 {loaded:,}）")
    print("\n剔除记录：")
    total_bad = 0
    for name, n_bad in rules:
        total_bad += n_bad
        print(f"  {name:<20} {n_bad:>4}")
    print(f"  {'合计':<20} {total_bad:>4}")

    if dwd_orders == 0:
        print("\n[!] DWD 为空，请先跑 04_extract_ods.py")
        sys.exit(1)


if __name__ == "__main__":
    main()
