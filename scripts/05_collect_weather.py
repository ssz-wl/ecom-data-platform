"""通过公开 API 采集 20 个城市的天气，写入 ecom_dw.ods_weather。

为什么采天气：电商销量和天气强相关（雨具、饮品、服饰都是典型）。
有了这张表，第 3 周才能做"雨天 vs 晴天订单量对比"这类分析，
也才有资格说自己是"多源数据"，而不是只有一张业务库。

数据源：open-meteo.com（免费、无需注册、无需 key）
    历史：https://archive-api.open-meteo.com/v1/archive
    近期：https://api.open-meteo.com/v1/forecast

用法：
    python scripts/05_collect_weather.py                # 近 365 天 + 未来 7 天
    python scripts/05_collect_weather.py --days 90
    python scripts/05_collect_weather.py --cities 上海,杭州 --no-forecast
    python scripts/05_collect_weather.py --reset        # 先清空 ods_weather
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import dw_db, get_engine  # noqa: E402
from http_client import FetchError, HttpClient  # noqa: E402

# (拼音码, 中文名, 纬度, 经度)
CITIES = [
    ("beijing", "北京", 39.90, 116.41),
    ("shanghai", "上海", 31.23, 121.47),
    ("guangzhou", "广州", 23.13, 113.26),
    ("shenzhen", "深圳", 22.54, 114.06),
    ("hangzhou", "杭州", 30.27, 120.16),
    ("chengdu", "成都", 30.57, 104.07),
    ("wuhan", "武汉", 30.59, 114.31),
    ("nanjing", "南京", 32.06, 118.80),
    ("xian", "西安", 34.34, 108.94),
    ("chongqing", "重庆", 29.56, 106.55),
    ("suzhou", "苏州", 31.30, 120.58),
    ("tianjin", "天津", 39.08, 117.20),
    ("changsha", "长沙", 28.23, 112.94),
    ("zhengzhou", "郑州", 34.75, 113.63),
    ("qingdao", "青岛", 36.07, 120.38),
    ("ningbo", "宁波", 29.87, 121.54),
    ("dongguan", "东莞", 23.02, 113.75),
    ("foshan", "佛山", 23.02, 113.12),
    ("hefei", "合肥", 31.82, 117.23),
    ("fuzhou", "福州", 26.07, 119.30),
]

HISTORY_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
DAILY_FIELDS = "temperature_2m_max,temperature_2m_min,precipitation_sum,weather_code"
UPSERT_SQL = """
INSERT INTO ods_weather
  (city_code, city_name, stat_date, temp_max, temp_min, precipitation, weather_code,
   etl_batch_id, etl_load_time, etl_src)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
ON DUPLICATE KEY UPDATE
  city_name = VALUES(city_name),
  temp_max = VALUES(temp_max),
  temp_min = VALUES(temp_min),
  precipitation = VALUES(precipitation),
  weather_code = VALUES(weather_code),
  etl_batch_id = VALUES(etl_batch_id),
  etl_load_time = VALUES(etl_load_time)
"""


def parse_daily(payload: dict) -> list[tuple]:
    """把 open-meteo 的 daily 结构转成 (date, 最高温, 最低温, 降水, 天气码) 列表。"""
    daily = payload.get("daily") or {}
    dates = daily.get("time") or []
    out = []
    for i, d in enumerate(dates):
        out.append(
            (
                d,
                _pick(daily, "temperature_2m_max", i),
                _pick(daily, "temperature_2m_min", i),
                _pick(daily, "precipitation_sum", i),
                _pick(daily, "weather_code", i),
            )
        )
    return out


def _pick(daily: dict, key: str, i: int):
    arr = daily.get(key)
    if not arr or i >= len(arr):
        return None
    return arr[i]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=365, help="历史天数，默认 365")
    parser.add_argument("--cities", default="", help="只采指定城市，中文名逗号分隔")
    parser.add_argument("--no-forecast", action="store_true", help="不采未来 7 天预报")
    parser.add_argument("--reset", action="store_true", help="先清空 ods_weather")
    args = parser.parse_args()

    cities = CITIES
    if args.cities:
        wanted = {c.strip() for c in args.cities.split(",") if c.strip()}
        cities = [c for c in CITIES if c[1] in wanted or c[0] in wanted]
        if not cities:
            raise SystemExit(f"未识别的城市：{args.cities}")

    dw = get_engine(dw_db())
    if args.reset:
        with dw.begin() as conn:
            conn.execute(text("TRUNCATE TABLE ods_weather"))
        print("[ok] 已清空 ods_weather")

    batch_id = datetime.now().strftime("%Y%m%d%H%M%S")
    load_time = datetime.now()
    today = date.today()
    hist_end = today - timedelta(days=7)          # 归档接口有约 5 天延迟
    hist_start = today - timedelta(days=args.days)

    client = HttpClient(source="open-meteo", min_interval=0.6, max_attempts=3)

    print(f"批次 {batch_id}｜城市 {len(cities)} 个｜历史 {hist_start} ~ {hist_end}")
    rows: list[tuple] = []
    failed_cities: list[str] = []
    t0 = time.time()

    for code, name, lat, lon in cities:
        city_rows: list[tuple] = []
        try:
            payload = client.get_json(
                HISTORY_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "start_date": hist_start.isoformat(),
                    "end_date": hist_end.isoformat(),
                    "daily": DAILY_FIELDS,
                    "timezone": "Asia/Shanghai",
                },
            )
            for d, tmax, tmin, prec, wcode in parse_daily(payload):
                city_rows.append((code, name, d, tmax, tmin, prec, wcode, batch_id, load_time, "open-meteo"))

            if not args.no_forecast:
                payload = client.get_json(
                    FORECAST_URL,
                    params={
                        "latitude": lat,
                        "longitude": lon,
                        "daily": DAILY_FIELDS,
                        "timezone": "Asia/Shanghai",
                        "past_days": 7,
                        "forecast_days": 7,
                    },
                )
                for d, tmax, tmin, prec, wcode in parse_daily(payload):
                    city_rows.append((code, name, d, tmax, tmin, prec, wcode, batch_id, load_time, "open-meteo"))

            rows.extend(city_rows)
            print(f"  {name:<4} {len(city_rows):>4} 天")
        except FetchError as exc:
            failed_cities.append(name)
            print(f"  {name:<4} 失败：{exc}")

    if rows:
        raw = dw.raw_connection()
        try:
            cur = raw.cursor()
            for i in range(0, len(rows), 1000):
                cur.executemany(UPSERT_SQL, rows[i : i + 1000])
            raw.commit()
        finally:
            raw.close()

    # 请求日志落库
    if client.records:
        with dw.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO etl_fetch_log "
                    "(batch_id, source, endpoint, http_status, attempt, success, elapsed_ms, message, created_at) "
                    "VALUES (:b,:s,:e,:h,:a,:ok,:ms,:m,:c)"
                ),
                [
                    {
                        "b": batch_id,
                        "s": r.source,
                        "e": r.endpoint[:300],
                        "h": r.http_status,
                        "a": r.attempt,
                        "ok": 1 if r.success else 0,
                        "ms": r.elapsed_ms,
                        "m": r.message[:500],
                        "c": r.created_at,
                    }
                    for r in client.records
                ],
            )

    ok_req = sum(1 for r in client.records if r.success)
    retried = sum(1 for r in client.records if not r.success)
    print(
        f"\n完成：写入 {len(rows):,} 行，耗时 {time.time() - t0:.1f}s\n"
        f"请求 {len(client.records)} 次（成功 {ok_req}，失败 {retried}），失败城市：{failed_cities or '无'}"
    )

    with dw.connect() as conn:
        n = conn.execute(text("SELECT COUNT(*) FROM ods_weather")).scalar_one()
        rng = conn.execute(text("SELECT MIN(stat_date), MAX(stat_date), COUNT(DISTINCT city_code) FROM ods_weather")).one()
    print(f"ods_weather 现有 {n:,} 行，日期 {rng[0]} ~ {rng[1]}，覆盖 {rng[2]} 个城市")


if __name__ == "__main__":
    main()
