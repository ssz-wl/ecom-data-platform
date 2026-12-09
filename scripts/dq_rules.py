"""数据质量规则配置。

约定：每条规则的 SQL 必须返回一行三列 —— (total_rows, failed_rows, metric_value)
    total_rows    参与检查的总行数
    failed_rows   违反规则的行数
    metric_value  规则关心的度量值（如最小值、波动率），可空

判定：failed_rows <= max_failed 即通过。

severity：
    ERROR  阻断级，不通过要告警，流水线返回失败
    WARN   提示级，记录但不阻断（我们的模拟数据里刻意埋了脏数据，属于这一类）

新增规则只要在 RULES 里加一条，不用改执行代码。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    rule_id: str
    name: str
    category: str
    severity: str
    target_table: str
    sql: str
    max_failed: int = 0
    note: str = ""


RULES: list[Rule] = [
    # ---------------- 唯一性 ----------------
    Rule(
        "DQ001", "订单主键唯一", "唯一性", "ERROR", "ods_orders",
        "SELECT COUNT(*), COUNT(*) - COUNT(DISTINCT order_id), NULL FROM ods_orders",
        note="主键重复会导致下游重复计算",
    ),
    Rule(
        "DQ002", "明细主键唯一", "唯一性", "ERROR", "ods_order_items",
        "SELECT COUNT(*), COUNT(*) - COUNT(DISTINCT item_id), NULL FROM ods_order_items",
    ),

    # ---------------- 非空 ----------------
    Rule(
        "DQ003", "用户城市非空率", "非空", "WARN", "ods_users",
        "SELECT COUNT(*), SUM(city IS NULL), ROUND(SUM(city IS NULL) / COUNT(*), 4) FROM ods_users",
        note="城市缺失会导致天气关联分析丢数据",
    ),

    # ---------------- 业务规则 ----------------
    Rule(
        "DQ004", "明细金额必须为正", "业务规则", "WARN", "ods_order_items",
        "SELECT COUNT(*), SUM(amount <= 0), MIN(amount) FROM ods_order_items",
    ),
    Rule(
        "DQ005", "订单状态必须合法", "业务规则", "WARN", "ods_orders",
        "SELECT COUNT(*), SUM(order_status NOT BETWEEN 1 AND 6), NULL FROM ods_orders",
    ),
    Rule(
        "DQ006", "实付不得大于商品总额", "业务规则", "WARN", "ods_orders",
        "SELECT COUNT(*), SUM(pay_amount > total_amount + 0.01), NULL FROM ods_orders",
    ),
    Rule(
        "DQ007", "退款不得大于订单实付", "业务规则", "WARN", "ods_refunds",
        """
        SELECT COUNT(*), SUM(r.refund_amount > o.pay_amount), NULL
        FROM ods_refunds r JOIN ods_orders o ON r.order_id = o.order_id
        """,
    ),
    Rule(
        "DQ008", "成本价不得高于售价", "业务规则", "WARN", "ods_products",
        "SELECT COUNT(*), SUM(cost_price > sale_price), NULL FROM ods_products",
    ),
    Rule(
        "DQ009", "类目父节点必须存在", "业务规则", "WARN", "ods_categories",
        """
        SELECT COUNT(*), SUM(p.category_id IS NULL), NULL
        FROM ods_categories c
        LEFT JOIN ods_categories p ON c.parent_id = p.category_id
        WHERE c.level = 2
        """,
    ),
    Rule(
        "DQ010", "点击量不得大于曝光量", "业务规则", "WARN", "ods_ad_spend",
        "SELECT COUNT(*), SUM(clicks > impressions), NULL FROM ods_ad_spend",
    ),
    Rule(
        "DQ011", "已完成订单必须有支付时间", "业务规则", "WARN", "ods_orders",
        "SELECT COUNT(*), SUM(paid_at IS NULL), NULL FROM ods_orders WHERE order_status = 4",
    ),

    # ---------------- 一致性 ----------------
    Rule(
        "DQ012", "明细合计与订单总额一致", "一致性", "ERROR", "ods_orders",
        """
        SELECT COUNT(*), SUM(ABS(diff) > 0.01), MAX(ABS(diff))
        FROM (
          SELECT o.order_id, o.total_amount - COALESCE(SUM(i.amount), 0) AS diff
          FROM ods_orders o
          LEFT JOIN ods_order_items i ON i.order_id = o.order_id
          GROUP BY o.order_id, o.total_amount
        ) t
        """,
        note="金额勾稽：订单总额应等于其明细金额之和",
    ),

    # ---------------- 时效 ----------------
    Rule(
        "DQ013", "订单数据时效（不超过 2 天）", "时效", "ERROR", "ods_orders",
        """
        SELECT 1,
               IF(DATEDIFF(CURDATE(), MAX(created_at)) > 2, 1, 0),
               DATEDIFF(CURDATE(), MAX(created_at))
        FROM ods_orders
        """,
        note="滞后超过 2 天说明抽取任务可能挂了",
    ),
    Rule(
        "DQ014", "ADS 近 30 天无缺失", "时效", "ERROR", "ads_daily_gmv",
        """
        SELECT 30,
               30 - COUNT(*),
               COUNT(*)
        FROM ads_daily_gmv
        WHERE stat_date >= CURDATE() - INTERVAL 30 DAY
        """,
    ),

    # ---------------- 波动 ----------------
    Rule(
        "DQ015", "GMV 日环比异常（超过 300%）", "波动", "WARN", "ads_daily_gmv",
        """
        SELECT COUNT(*), SUM(ABS(gmv_dod) > 3), MAX(ABS(gmv_dod))
        FROM ads_daily_gmv WHERE gmv_dod IS NOT NULL
        """,
        note="大促日天然波动大，这里只做提示，不作为错误",
    ),
]

RULE_BY_ID = {r.rule_id: r for r in RULES}
