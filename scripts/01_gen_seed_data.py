"""生成 ecom_src 的模拟业务数据（约 33 万行）。

用法：
    python scripts/01_gen_seed_data.py --reset     # 清空后重新生成（推荐首次）
    python scripts/01_gen_seed_data.py --dry-run   # 只生成不落库，输出预览 CSV

设计要点：
  1) 随机种子固定（42），任何机器上结果一致，便于复现问题。
  2) 订单量带周末效应、增长趋势和 618/双11/双12 大促脉冲，便于后面做环比、异常检测。
  3) 末尾刻意注入 10 类脏数据，供第 4 周的数据质量模块发现——这是项目最重要的素材。
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import ROOT_DIR, get_engine, src_db  # noqa: E402

SEED = 42
N_USERS = 20_000
N_PRODUCTS = 2_000
N_DAYS = 365
BASE_ORDERS_PER_DAY = 220
BATCH = 5_000

rng = np.random.default_rng(SEED)

TOP_CATS = [
    "手机数码", "家用电器", "服饰鞋包", "食品生鲜", "美妆个护",
    "母婴玩具", "运动户外", "家居日用", "图书文娱", "汽车用品",
]
SUB_CATS = {
    "手机数码": ["手机", "耳机", "智能手表", "充电配件"],
    "家用电器": ["冰箱", "洗衣机", "厨房小电", "空调"],
    "服饰鞋包": ["女装", "男装", "运动鞋", "箱包"],
    "食品生鲜": ["休闲零食", "粮油调味", "生鲜水果", "乳品饮料"],
    "美妆个护": ["面部护肤", "彩妆", "洗发护发", "口腔护理"],
    "母婴玩具": ["纸尿裤", "婴儿喂养", "玩具", "童装"],
    "运动户外": ["健身器材", "户外装备", "瑜伽用品", "骑行"],
    "家居日用": ["家纺", "收纳整理", "清洁用品", "餐具"],
    "图书文娱": ["图书", "文具", "乐器", "影音"],
    "汽车用品": ["车载电器", "汽车内饰", "养护用品", "轮胎"],
}
BRANDS = [
    "星辰", "云启", "简素", "北岸", "南山", "轻语", "拾光", "青禾", "木白", "远山",
    "小满", "风屿", "知行", "合众", "新元", "朗科", "米可", "橙果", "白鹭", "沐光",
]
CITIES = [
    "北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京", "西安", "重庆",
    "苏州", "天津", "长沙", "郑州", "青岛", "宁波", "东莞", "佛山", "合肥", "福州",
]
# (渠道名, 渠道类型, 订单占比, 日均广告花费)
CHANNELS = [
    ("自然搜索", "search", 0.27, 0),
    ("站内推荐", "search", 0.10, 800),
    ("直通车", "ads", 0.17, 3200),
    ("联盟推广", "ads", 0.05, 700),
    ("抖音", "social", 0.15, 2600),
    ("小红书", "social", 0.10, 1300),
    ("微信私域", "social", 0.09, 350),
    ("邮件营销", "direct", 0.02, 90),
    ("线下门店", "direct", 0.04, 0),
    ("其他", "direct", 0.01, 0),
]
REFUND_REASONS = ["七天无理由", "质量问题", "发错货", "物流破损", "不想要了", "尺寸不符"]


# --------------------------------------------------------------------------
# 各表生成
# --------------------------------------------------------------------------
def gen_categories() -> pd.DataFrame:
    rows = [(i, name, 0, 1) for i, name in enumerate(TOP_CATS, start=1)]
    cid = len(TOP_CATS) + 1
    for i, top in enumerate(TOP_CATS, start=1):
        for sub in SUB_CATS[top]:
            rows.append((cid, sub, i, 2))
            cid += 1
    return pd.DataFrame(rows, columns=["category_id", "category_name", "parent_id", "level"])


def gen_products(cats: pd.DataFrame, start: date) -> pd.DataFrame:
    subs = cats.loc[cats["level"] == 2].reset_index(drop=True)
    n = N_PRODUCTS

    pick = rng.integers(0, len(subs), n)
    brand = rng.choice(BRANDS, n)
    cost = np.clip(np.round(rng.lognormal(4.2, 0.55, n), 2), 5.0, 5000.0)
    sale = np.round(cost * rng.uniform(1.25, 2.60, n), 2)

    created_base = pd.Timestamp(start) - pd.Timedelta(days=400)
    created = created_base + pd.to_timedelta(rng.integers(0, 400 * 86400, n), unit="s")

    return pd.DataFrame(
        {
            "product_id": np.arange(1, n + 1),
            "product_name": [
                f"{b}{subs.at[i, 'category_name']}{pid}" for i, b, pid in zip(pick, brand, range(1, n + 1))
            ],
            "category_id": subs["category_id"].values[pick],
            "brand": brand,
            "cost_price": cost,
            "sale_price": sale,
            "status": np.where(rng.random(n) < 0.95, 1, 0),
            "created_at": created,
        }
    )


def gen_users(start: date) -> pd.DataFrame:
    n = N_USERS
    begin = pd.Timestamp(start) - pd.Timedelta(days=730)
    register = begin + pd.to_timedelta(rng.integers(0, 730 * 86400, n), unit="s")
    return pd.DataFrame(
        {
            "user_id": np.arange(1, n + 1),
            "user_name": [f"user_{i:05d}" for i in range(1, n + 1)],
            "gender": rng.choice([0, 1, 2], n, p=[0.05, 0.47, 0.48]),
            "city": rng.choice(CITIES, n),
            "register_time": register,
            "member_level": rng.choice([1, 2, 3, 4, 5], n, p=[0.45, 0.28, 0.17, 0.07, 0.03]),
        }
    )


def gen_channels() -> pd.DataFrame:
    return pd.DataFrame(
        [(i, name, ctype) for i, (name, ctype, _, _) in enumerate(CHANNELS, start=1)],
        columns=["channel_id", "channel_name", "channel_type"],
    )


def daily_factor(dates: pd.DatetimeIndex) -> np.ndarray:
    f = np.ones(len(dates))
    dow = dates.day_of_week.values
    f *= np.where(dow >= 5, 1.28, 1.0)      # 周末
    f *= np.where(dow == 4, 1.10, 1.0)      # 周五
    f *= np.linspace(1.0, 1.35, len(dates))  # 一年内的增长趋势
    md = dates.strftime("%m-%d")
    f *= np.where(md == "06-18", 3.0, 1.0)
    f *= np.where(md == "11-11", 4.0, 1.0)
    f *= np.where(md == "12-12", 3.2, 1.0)
    f *= np.where(dates.day == 1, 1.25, 1.0)
    return f


def gen_orders(start: date, end: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    dates = pd.date_range(start, end, freq="D")
    counts = rng.poisson(BASE_ORDERS_PER_DAY * daily_factor(dates))
    counts = np.maximum(counts, 40)
    total = int(counts.sum())

    created = pd.to_datetime(np.repeat(dates.values, counts)) + pd.to_timedelta(
        rng.integers(0, 86400, total), unit="s"
    )
    order_id = np.arange(1, total + 1)

    ch_ids = np.array([i for i in range(1, len(CHANNELS) + 1)])
    ch_p = np.array([c[2] for c in CHANNELS])
    ch_p = ch_p / ch_p.sum()

    base = pd.DataFrame(
        {
            "order_id": order_id,
            "user_id": rng.integers(1, N_USERS + 1, total),
            "channel_id": rng.choice(ch_ids, total, p=ch_p),
            "created_at": created,
        }
    )

    # 明细（金额在 finish_items_and_orders 里按商品销售价补齐）
    n_items = rng.choice([1, 2, 3, 4], total, p=[0.55, 0.25, 0.13, 0.07])
    oids = np.repeat(order_id, n_items)
    pid = rng.integers(1, N_PRODUCTS + 1, len(oids))
    qty = rng.choice([1, 2, 3], len(oids), p=[0.75, 0.18, 0.07])

    items = pd.DataFrame(
        {
            "item_id": np.arange(1, len(oids) + 1),
            "order_id": oids,
            "product_id": pid,
            "quantity": qty,
        }
    )

    # 状态与金额
    status = rng.choice([1, 2, 3, 4, 5, 6], total, p=[0.03, 0.07, 0.10, 0.70, 0.05, 0.05])
    paid_at = created + pd.to_timedelta(rng.integers(1, 121, total), unit="m")
    paid_at = pd.Series(paid_at)
    paid_at[np.isin(status, [1, 5])] = pd.NaT

    orders = base.assign(
        order_status=status, paid_at=paid_at, updated_at=created + pd.to_timedelta(rng.integers(0, 240, total), unit="h")
    )
    return orders, items


def finish_items_and_orders(products: pd.DataFrame, orders: pd.DataFrame, items: pd.DataFrame):
    """用商品销售价补齐明细金额，再回算订单金额。"""
    sale = products.set_index("product_id")["sale_price"]
    unit = (sale.reindex(items["product_id"]).values * rng.uniform(0.80, 1.00, len(items))).round(2)
    items["unit_price"] = unit
    items["amount"] = (items["quantity"].values * unit).round(2)

    agg = items.groupby("order_id")["amount"].sum().reindex(orders["order_id"]).fillna(0).values
    orders["total_amount"] = np.round(agg, 2)
    orders["discount_amount"] = np.round(agg * rng.uniform(0.0, 0.15, len(orders)), 2)
    orders["pay_amount"] = np.round(orders["total_amount"] - orders["discount_amount"], 2)
    return items, orders


def gen_refunds(orders: pd.DataFrame) -> pd.DataFrame:
    done = orders.loc[orders["order_status"] == 4]
    n = int(len(done) * 0.05)
    picked = done.sample(n=n, random_state=SEED)

    created = pd.to_datetime(picked["paid_at"].values) + pd.to_timedelta(
        rng.integers(1, 15 * 24 * 60, n), unit="m"
    )
    return pd.DataFrame(
        {
            "refund_id": np.arange(1, n + 1),
            "order_id": picked["order_id"].values,
            "refund_amount": np.round(
                picked["pay_amount"].values * rng.uniform(0.3, 1.0, n), 2
            ),
            "refund_reason": rng.choice(REFUND_REASONS, n),
            "refund_status": rng.choice([1, 2, 3, 4], n, p=[0.05, 0.10, 0.05, 0.80]),
            "created_at": created,
            "updated_at": created + pd.to_timedelta(rng.integers(1, 72, n), unit="h"),
        }
    )


def gen_ad_spend(start: date, end: date) -> pd.DataFrame:
    dates = pd.date_range(start, end, freq="D")
    factors = daily_factor(dates)
    rows = []
    for idx, (name, _ctype, _share, base_cost) in enumerate(CHANNELS, start=1):
        if base_cost <= 0:
            continue
        for d, f, day in zip(dates, factors, dates):
            cost = round(base_cost * f * rng.uniform(0.7, 1.3), 2)
            impressions = int(cost / rng.uniform(18, 35) * 1000)
            clicks = int(impressions * rng.uniform(0.008, 0.03))
            rows.append(
                (idx, day.date(), f"{name}-日常投放", cost, impressions, clicks)
            )
    df = pd.DataFrame(rows, columns=["channel_id", "stat_date", "campaign_name", "cost", "impressions", "clicks"])
    df.insert(0, "spend_id", np.arange(1, len(df) + 1))
    return df


# --------------------------------------------------------------------------
# 刻意注入脏数据（第 4 周质量模块的素材）
# --------------------------------------------------------------------------
def inject_dirty(users, products, cats, orders, items, refunds, ads):
    """注入 11 类脏数据。

    注意：函数内对 DataFrame 的 .loc 赋值是"原地修改"，会影响调用方的对象；
    但 pd.concat 这类操作会返回新对象，必须显式返回给调用方，
    否则改动只存在于函数内（曾经就这么丢掉过 3 条孤儿明细）。
    因此这里统一把处理后的 7 个 DataFrame 一起返回。
    """
    issues = []

    # 1) 明细金额为负
    idx = items.sample(5, random_state=1).index
    items.loc[idx, "amount"] = -99.00
    issues.append("order_items：5 行金额为负数")

    # 2) 实付金额大于商品总额
    idx = orders.sample(3, random_state=2).index
    orders.loc[idx, "pay_amount"] = orders.loc[idx, "total_amount"] + 50
    issues.append("orders：3 行实付 > 商品总额")

    # 3) 用户城市为空
    idx = users.sample(10, random_state=3).index
    users.loc[idx, "city"] = None
    issues.append("users：10 行城市为空")

    # 4) 孤儿明细（明细存在但订单主表没有）
    orphan = items.sample(3, random_state=4).copy()
    orphan["item_id"] = np.arange(items["item_id"].max() + 1, items["item_id"].max() + 4)
    orphan["order_id"] = np.arange(900001, 900004)
    items = pd.concat([items, pd.DataFrame(orphan)], ignore_index=True)
    issues.append("order_items：3 行孤儿明细（订单号不存在）")

    # 5) 退款金额大于订单实付
    idx = refunds.sample(3, random_state=5).index
    refunds.loc[idx, "refund_amount"] = refunds.loc[idx, "refund_amount"] * 10
    issues.append("refunds：3 行退款金额 > 订单金额")

    # 6) 非法订单状态
    idx = orders.sample(5, random_state=6).index
    orders.loc[idx, "order_status"] = 9
    issues.append("orders：5 行状态为非法值 9")

    # 7) 成本价高于销售价
    idx = products.sample(3, random_state=7).index
    products.loc[idx, "cost_price"] = products.loc[idx, "sale_price"] * 1.5
    issues.append("products：3 行成本价 > 销售价")

    # 8) 异常早期时间
    idx = orders.sample(2, random_state=8).index
    orders.loc[idx, "created_at"] = pd.Timestamp("2019-06-01 10:00:00")
    issues.append("orders：2 行下单时间早于业务起始日")

    # 9) 曝光为 0 却有点击
    idx = ads.sample(2, random_state=9).index
    ads.loc[idx, "impressions"] = 0
    issues.append("ad_spend：2 行曝光为 0 但点击 > 0")

    # 10) 类目父节点不存在
    idx = cats.sample(1, random_state=10).index
    cats.loc[idx, "parent_id"] = 999
    issues.append("categories：1 行 parent_id 指向不存在的类目")

    # 11) 已完成订单没有支付时间
    idx = orders.loc[orders["order_status"] == 4].sample(3, random_state=11).index
    orders.loc[idx, "paid_at"] = pd.NaT
    issues.append("orders：3 行已完成订单缺少支付时间")

    return users, products, cats, orders, items, refunds, ads, issues


# --------------------------------------------------------------------------
def write(df: pd.DataFrame, table: str, engine) -> None:
    df.to_sql(table, engine, if_exists="append", index=False, chunksize=BATCH, method="multi")
    print(f"[ok] {table:<12} {len(df):>8,} 行")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="只生成不落库，输出预览 CSV")
    parser.add_argument("--reset", action="store_true", help="写入前先清空目标表")
    args = parser.parse_args()

    today = date.today()
    end = today - timedelta(days=1)
    start = end - timedelta(days=N_DAYS - 1)
    print(f"数据区间：{start} ~ {end}")

    cats = gen_categories()
    products = gen_products(cats, start)
    users = gen_users(start)
    channels = gen_channels()
    orders, items = gen_orders(start, end)
    items, orders = finish_items_and_orders(products, orders, items)
    refunds = gen_refunds(orders)
    ads = gen_ad_spend(start, end)

    users, products, cats, orders, items, refunds, ads, issues = inject_dirty(
        users, products, cats, orders, items, refunds, ads
    )

    tables = {
        "categories": cats,
        "products": products,
        "users": users,
        "channels": channels,
        "orders": orders,
        "order_items": items,
        "refunds": refunds,
        "ad_spend": ads,
    }

    total_rows = sum(len(df) for df in tables.values())
    print(f"待写入合计：{total_rows:,} 行\n")
    for name, df in tables.items():
        print(f"      {name:<12} {len(df):>8,} 行")
    print()

    if args.dry_run:
        out = ROOT_DIR / "data" / "preview"
        out.mkdir(parents=True, exist_ok=True)
        for name, df in tables.items():
            df.head(200).to_csv(out / f"{name}.csv", index=False, encoding="utf-8-sig")
        print(f"[dry-run] 预览文件已写入 {out}")
        print("[dry-run] 脏数据清单：")
        for i, issue in enumerate(issues, 1):
            print(f"  {i:>2}. {issue}")
        return

    engine = get_engine(src_db())
    if args.reset:
        with engine.begin() as conn:
            for name in tables:
                conn.execute(text(f"TRUNCATE TABLE `{name}`"))
        print("[ok] 已清空 8 张表\n")

    for name, df in tables.items():
        write(df, name, engine)

    print("\n[ok] 全部完成。下一步：python scripts/02_check_src.py")


if __name__ == "__main__":
    main()
