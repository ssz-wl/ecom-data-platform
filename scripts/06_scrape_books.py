"""网页数据采集：抓取 books.toscrape.com 的书目与价格，写入 ecom_dw.ods_book_price。

为什么抓这个站：它是一个专门给爬虫练习用的公开站点，结构稳定、
无登录无验证码、允许抓取。用"竞品价格监控"的业务口径来讲，
就是每天去看一眼对手的商品页面，把书名、价格、评分、库存扒下来。

这个脚本要演示的是 JD 里写的"网页数据采集、数据解析及异常处理"：
    1) 列表页翻页（50 页 × 20 条 = 1000 条）
    2) HTML 解析（BeautifulSoup + CSS 选择器）
    3) 单条解析失败不影响整体（坏数据跳过并记日志）
    4) 整页失败会重试，重试仍失败则跳过该页继续，不中断任务

用法：
    python scripts/06_scrape_books.py                  # 抓全部 50 页
    python scripts/06_scrape_books.py --pages 3        # 只抓前 3 页（调试用）
    python scripts/06_scrape_books.py --reset
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import dw_db, get_engine  # noqa: E402
from http_client import FetchError, HttpClient  # noqa: E402

BASE_URL = "https://books.toscrape.com/catalogue/page-{page}.html"
MAX_PAGES = 50

RATING_MAP = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}

UPSERT_SQL = """
INSERT INTO ods_book_price
  (book_id, title, price_gbp, rating, in_stock, stock_qty, product_url, source_page,
   etl_batch_id, etl_load_time, etl_src)
VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
ON DUPLICATE KEY UPDATE
  title = VALUES(title),
  price_gbp = VALUES(price_gbp),
  rating = VALUES(rating),
  in_stock = VALUES(in_stock),
  stock_qty = VALUES(stock_qty),
  product_url = VALUES(product_url),
  source_page = VALUES(source_page),
  etl_batch_id = VALUES(etl_batch_id),
  etl_load_time = VALUES(etl_load_time)
"""


def make_id(key: str) -> str:
    """稳定主键。

    优先用商品 URL 做哈希，因为 URL 里带唯一后缀（如 xxx_929），
    而标题会重名（本站就有两本 The Star-Touched Queen）。
    早期版本用标题做主键，结果 1000 条只入库 999 行。
    """
    return hashlib.sha1(key.strip().encode("utf-8")).hexdigest()[:16]


def parse_price(text_: str) -> float | None:
    """'£51.77' -> 51.77；解析不出来返回 None，不抛异常。"""
    m = re.search(r"(\d+(?:\.\d+)?)", text_ or "")
    return float(m.group(1)) if m else None


def parse_rating(classes: list[str]) -> int | None:
    for cls in classes:
        if cls in RATING_MAP:
            return RATING_MAP[cls]
    return None


def parse_page(html: str, page_no: int) -> tuple[list[dict], int, list[str]]:
    """解析一个列表页，返回 (记录列表, 解析失败数, 失败原因)。"""
    soup = BeautifulSoup(html, "lxml")
    records, errors = [], []

    for pod in soup.select("article.product_pod"):
        try:
            link = pod.select_one("h3 a")
            title = (link.get("title") if link else "") or (link.get_text(strip=True) if link else "")
            price = parse_price(pod.select_one("p.price_color").get_text() if pod.select_one("p.price_color") else "")
            rating_el = pod.select_one("p.star-rating")
            rating = parse_rating(rating_el.get("class", [])) if rating_el else None

            avail_el = pod.select_one("p.instock.availability")
            avail_text = avail_el.get_text(" ", strip=True) if avail_el else ""
            stock_m = re.search(r"\((\d+)\s*available\)", avail_text)
            in_stock = 1 if "In stock" in avail_text else 0

            href = link.get("href") if link else ""
            product_url = f"https://books.toscrape.com/catalogue/{href}" if href else None

            if not title or price is None:
                errors.append(f"第{page_no}页 缺标题或价格: {title!r}")
                continue

            records.append(
                {
                    "book_id": make_id(product_url or title),
                    "title": title[:300],
                    "price_gbp": price,
                    "rating": rating,
                    "in_stock": in_stock,
                    "stock_qty": int(stock_m.group(1)) if stock_m else None,
                    "product_url": (product_url or "")[:300],
                    "source_page": page_no,
                }
            )
        except Exception as exc:  # noqa: BLE001 —— 单条坏数据不能拖垮整页
            errors.append(f"第{page_no}页 解析异常: {exc!r}")

    return records, len(errors), errors


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pages", type=int, default=MAX_PAGES, help="最多抓多少页")
    parser.add_argument("--reset", action="store_true", help="先清空表")
    args = parser.parse_args()

    dw = get_engine(dw_db())
    if args.reset:
        with dw.begin() as conn:
            conn.execute(text("TRUNCATE TABLE ods_book_price"))
        print("[ok] 已清空 ods_book_price")

    batch_id = datetime.now().strftime("%Y%m%d%H%M%S")
    load_time = datetime.now()
    client = HttpClient(source="books.toscrape", min_interval=0.4, max_attempts=3)

    all_rows: list[dict] = []
    all_errors: list[str] = []
    failed_pages: list[int] = []
    empty_streak = 0
    t0 = time.time()

    print(f"批次 {batch_id}，最多 {args.pages} 页")

    for page in range(1, args.pages + 1):
        url = BASE_URL.format(page=page)
        try:
            html = client.get_html(url)
        except FetchError as exc:
            failed_pages.append(page)
            print(f"  第 {page:>2} 页 失败：{exc}")
            empty_streak += 1
            if empty_streak >= 3:
                print("  连续 3 页失败，提前结束")
                break
            continue

        records, n_err, errors = parse_page(html, page)
        if not records:
            print(f"  第 {page:>2} 页 无数据，结束翻页")
            break

        empty_streak = 0
        all_rows.extend(records)
        all_errors.extend(errors)
        if page % 10 == 0 or page == 1:
            print(f"  第 {page:>2} 页 {len(records):>3} 条，累计 {len(all_rows):>5} 条")

    if all_rows:
        raw = dw.raw_connection()
        try:
            cur = raw.cursor()
            tuples = [
                (
                    r["book_id"], r["title"], r["price_gbp"], r["rating"], r["in_stock"],
                    r["stock_qty"], r["product_url"], r["source_page"], batch_id, load_time,
                    "books.toscrape.com",
                )
                for r in all_rows
            ]
            for i in range(0, len(tuples), 500):
                cur.executemany(UPSERT_SQL, tuples[i : i + 500])
            raw.commit()
        finally:
            raw.close()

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
                        "b": batch_id, "s": r.source, "e": r.endpoint[:300], "h": r.http_status,
                        "a": r.attempt, "ok": 1 if r.success else 0, "ms": r.elapsed_ms,
                        "m": r.message[:500], "c": r.created_at,
                    }
                    for r in client.records
                ],
            )

    print(
        f"\n完成：抓取 {len(all_rows):,} 条，耗时 {time.time() - t0:.1f}s，"
        f"解析失败 {len(all_errors)} 条，整页失败 {failed_pages or '无'}"
    )
    for e in all_errors[:5]:
        print("  !", e)

    with dw.connect() as conn:
        total = conn.execute(text("SELECT COUNT(*) FROM ods_book_price")).scalar_one()
        stat = conn.execute(
            text("SELECT ROUND(AVG(price_gbp),2), ROUND(MIN(price_gbp),2), ROUND(MAX(price_gbp),2) FROM ods_book_price")
        ).one()
        dist = conn.execute(
            text("SELECT rating, COUNT(*) FROM ods_book_price GROUP BY rating ORDER BY rating")
        ).fetchall()
    print(f"\nods_book_price 共 {total:,} 行｜均价 £{stat[0]}｜价格区间 £{stat[1]} ~ £{stat[2]}")
    print("评分分布：" + "，".join(f"{r or '未知'}星 {c}" for r, c in dist))


if __name__ == "__main__":
    main()
