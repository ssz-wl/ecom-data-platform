"""构建 ADS 层：从 DWD 汇总出 4 张面向分析的指标表。

一个业务问题一张表：
    ads_daily_gmv           每天生意好不好（GMV、订单、客单价、退款率、环比同比）
    ads_channel_daily       钱花在哪个渠道值（GMV / 广告花费 = ROI）
    ads_category_daily      哪个品类在卖（件数、金额）
    ads_city_weather_daily  天气对生意有没有影响（雨天 vs 晴天）

⚠️ 最容易踩的坑：GMV 一定要在"订单粒度"去重后再汇总。
   dwd_order_detail 是一行一个商品，一个订单有多行，
   直接 SUM(order_pay_amount) 会把同一笔钱重复算好几次。

用法：
    python scripts/08_build_ads.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import dw_db, get_engine  # noqa: E402

# 已完成的订单才算成交；退款只认"已同意/已到账"
DONE_STATUS = 4
REFUND_VALID = (2, 4)

SQL_DAILY_GMV = f"""
INSERT INTO ads_daily_gmv (
  stat_date, order_cnt, pay_user_cnt, gmv, avg_order_amt, refund_amt, refund_rate, gmv_dod, gmv_wow
)
SELECT
  d.stat_date,
  d.order_cnt,
  d.pay_user_cnt,
  d.gmv,
  ROUND(d.gmv / NULLIF(d.order_cnt, 0), 2)                         AS avg_order_amt,
  COALESCE(r.refund_amt, 0)                                        AS refund_amt,
  ROUND(COALESCE(r.refund_amt, 0) / NULLIF(d.gmv, 0), 4)           AS refund_rate,
  ROUND((d.gmv - LAG(d.gmv) OVER w) / NULLIF(LAG(d.gmv) OVER w, 0), 4)     AS gmv_dod,
  ROUND((d.gmv - LAG(d.gmv, 7) OVER w) / NULLIF(LAG(d.gmv, 7) OVER w, 0), 4) AS gmv_wow
FROM (
  SELECT order_date AS stat_date,
         COUNT(*)                    AS order_cnt,
         COUNT(DISTINCT user_id)     AS pay_user_cnt,
         ROUND(SUM(order_pay_amount), 2) AS gmv
  FROM (
    SELECT DISTINCT order_id, user_id, order_date, order_pay_amount
    FROM dwd_order_detail
    WHERE order_status = {DONE_STATUS}
  ) o
  GROUP BY order_date
) d
LEFT JOIN (
  SELECT DATE(created_at) AS stat_date, ROUND(SUM(refund_amount), 2) AS refund_amt
  FROM ods_refunds
  WHERE refund_status IN {REFUND_VALID}
  GROUP BY DATE(created_at)
) r ON d.stat_date = r.stat_date
WINDOW w AS (ORDER BY d.stat_date)
"""

SQL_CHANNEL_DAILY = f"""
INSERT INTO ads_channel_daily (
  stat_date, channel_id, channel_name, channel_type, order_cnt, gmv, ad_cost, roi
)
SELECT
  o.stat_date, o.channel_id, ch.channel_name, ch.channel_type,
  o.order_cnt, o.gmv, COALESCE(a.ad_cost, 0) AS ad_cost,
  CASE WHEN COALESCE(a.ad_cost, 0) > 0 THEN ROUND(o.gmv / a.ad_cost, 4) END AS roi
FROM (
  SELECT order_date AS stat_date, channel_id,
         COUNT(*) AS order_cnt, ROUND(SUM(order_pay_amount), 2) AS gmv
  FROM (
    SELECT DISTINCT order_id, channel_id, order_date, order_pay_amount
    FROM dwd_order_detail
    WHERE order_status = {DONE_STATUS}
  ) x
  GROUP BY order_date, channel_id
) o
JOIN ods_channels ch ON o.channel_id = ch.channel_id
LEFT JOIN (
  SELECT stat_date, channel_id, SUM(cost) AS ad_cost
  FROM ods_ad_spend GROUP BY stat_date, channel_id
) a ON a.stat_date = o.stat_date AND a.channel_id = o.channel_id
"""

SQL_CATEGORY_DAILY = f"""
INSERT INTO ads_category_daily (
  stat_date, parent_category_id, parent_category_name, order_cnt, item_qty, gmv
)
SELECT
  order_date AS stat_date,
  parent_category_id,
  MAX(parent_category_name)          AS parent_category_name,
  COUNT(DISTINCT order_id)           AS order_cnt,
  SUM(quantity)                      AS item_qty,
  ROUND(SUM(item_amount), 2)         AS gmv
FROM dwd_order_detail
WHERE order_status = {DONE_STATUS}
  AND parent_category_id IS NOT NULL
GROUP BY order_date, parent_category_id
"""

SQL_CITY_WEATHER = f"""
INSERT INTO ads_city_weather_daily (
  stat_date, city, weather_type, precipitation, temp_max, order_cnt, gmv
)
SELECT
  o.stat_date, o.city,
  CASE
    WHEN w.precipitation IS NULL THEN 'unknown'
    WHEN w.precipitation >= 10   THEN 'rainy_heavy'
    WHEN w.precipitation > 0     THEN 'rainy'
    ELSE 'dry'
  END AS weather_type,
  w.precipitation, w.temp_max,
  o.order_cnt, o.gmv
FROM (
  SELECT order_date AS stat_date, city,
         COUNT(*) AS order_cnt, ROUND(SUM(order_pay_amount), 2) AS gmv
  FROM (
    SELECT DISTINCT order_id, city, order_date, order_pay_amount
    FROM dwd_order_detail
    WHERE order_status = {DONE_STATUS} AND city IS NOT NULL
  ) x
  GROUP BY order_date, city
) o
LEFT JOIN ods_weather w
  ON w.city_name = o.city AND w.stat_date = o.stat_date
"""

TARGETS = [
    ("ads_daily_gmv", SQL_DAILY_GMV),
    ("ads_channel_daily", SQL_CHANNEL_DAILY),
    ("ads_category_daily", SQL_CATEGORY_DAILY),
    ("ads_city_weather_daily", SQL_CITY_WEATHER),
]


def main() -> None:
    engine = get_engine(dw_db())

    with engine.connect() as conn:
        n = conn.execute(text("SELECT COUNT(*) FROM dwd_order_detail")).scalar_one()
    if n == 0:
        raise SystemExit("DWD 为空，请先执行 scripts/07_build_dwd.py")
    print(f"DWD 现有 {n:,} 行，开始汇总\n")

    for table, sql in TARGETS:
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE TABLE {table}"))
            rows = conn.execute(text(sql)).rowcount
        print(f"[ok] {table:<24} {rows:>8,} 行")

    # 结果速览
    with engine.connect() as conn:
        head = conn.execute(
            text(
                "SELECT stat_date, order_cnt, gmv, avg_order_amt, refund_rate, gmv_wow "
                "FROM ads_daily_gmv ORDER BY stat_date DESC LIMIT 5"
            )
        ).fetchall()
        total = conn.execute(
            text("SELECT ROUND(SUM(gmv),2), SUM(order_cnt) FROM ads_daily_gmv")
        ).one()
        best = conn.execute(
            text(
                "SELECT parent_category_name, ROUND(SUM(gmv),2) AS gmv FROM ads_category_daily "
                "GROUP BY parent_category_name ORDER BY gmv DESC LIMIT 3"
            )
        ).fetchall()
        weather = conn.execute(
            text(
                "SELECT weather_type, COUNT(*) AS days, ROUND(AVG(order_cnt),1) AS avg_orders "
                "FROM ads_city_weather_daily GROUP BY weather_type ORDER BY avg_orders DESC"
            )
        ).fetchall()

    print(f"\n累计 GMV £{float(total[0]):,.0f}｜订单 {total[1]:,}")
    print("\n最近 5 天：")
    print(f"  {'日期':<12}{'订单':>6}{'GMV':>12}{'客单价':>10}{'退款率':>9}{'周同比':>9}")
    for r in head:
        wow = f"{float(r[5]):.2%}" if r[5] is not None else "-"
        print(
            f"  {str(r[0]):<12}{r[1]:>6}{float(r[2]):>12,.0f}"
            f"{float(r[3]):>10.2f}{float(r[4] or 0):>9.2%}{wow:>9}"
        )

    print("\n品类 TOP3：" + "，".join(f"{a} {float(b):,.0f}" for a, b in best))
    print("天气 vs 日均订单：" + "，".join(f"{a} {b}天/{float(c):.1f}单" for a, b, c in weather))


if __name__ == "__main__":
    main()
