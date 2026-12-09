"""ETL 任务配置：一张表一条规格，抽取逻辑全部由规格驱动。

新增一张表只要在这里加一行，不用改抽取代码 —— 这是配置与逻辑分离。

mode 说明：
    full       全量覆盖写入。适合小维度表（几万行以内），简单可靠，
               缺点是数据量涨上去以后单次耗时线性增长。
    incr_time  按更新时间增量。需要源表有 updated_at 类字段。
               配合 lookback_days 回刷窗口，防止"迟到数据"漏抽
               （比如订单在下单 2 天后才改状态，只抽 created_at 会漏掉）。
    incr_id    按自增主键增量。适合只追加、不修改的表，成本最低。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TableSpec:
    src_table: str          # 源表
    ods_table: str          # 目标 ODS 表
    mode: str               # full / incr_time / incr_id
    cursor_col: str         # 游标列
    pk_col: str             # 主键列（单列主键，够用且简单）
    lookback_days: int = 0  # 回刷窗口，仅 incr_time 有效


# 顺序有意义：维度先于事实，便于以后做外键式校验
SPECS: list[TableSpec] = [
    # ---- 维度：量小，全量 ----
    TableSpec("categories", "ods_categories", "full", "category_id", "category_id"),
    TableSpec("channels", "ods_channels", "full", "channel_id", "channel_id"),
    TableSpec("products", "ods_products", "full", "product_id", "product_id"),
    TableSpec("users", "ods_users", "full", "user_id", "user_id"),
    # ---- 事实：大表，增量 ----
    TableSpec("orders", "ods_orders", "incr_time", "updated_at", "order_id", lookback_days=3),
    TableSpec("refunds", "ods_refunds", "incr_time", "updated_at", "refund_id", lookback_days=3),
    TableSpec("order_items", "ods_order_items", "incr_id", "item_id", "item_id"),
    TableSpec("ad_spend", "ods_ad_spend", "incr_id", "spend_id", "spend_id"),
]

SPEC_BY_SRC = {s.src_table: s for s in SPECS}
