"""从 ecom_src 增量抽取到 ecom_dw 的 ODS 层。

用法：
    python scripts/04_extract_ods.py                 # 按水位增量抽取
    python scripts/04_extract_ods.py --full          # 强制全量重抽（忽略水位）
    python scripts/04_extract_ods.py --reset         # 先清空 ODS 再抽
    python scripts/04_extract_ods.py --tables orders,refunds
    python scripts/04_extract_ods.py --dry-run       # 只打印将要执行的 SQL，不写库

核心机制：
    1) 水位表 etl_watermark 记录每张表上次抽到哪儿，下次从那里继续。
    2) 写入用 INSERT ... ON DUPLICATE KEY UPDATE，同一批重跑多少次结果都一样（幂等）。
    3) 按时间增量的表带 lookback 回刷窗口，防止迟到数据漏抽。
    4) 每次运行写一行 etl_job_log，失败也记，便于排查。
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import dw_db, get_engine, src_db  # noqa: E402
from etl_config import SPECS, TableSpec  # noqa: E402

BATCH = 2000
ETL_COLS = ["etl_batch_id", "etl_load_time", "etl_src"]


# --------------------------------------------------------------------------
# 工具
# --------------------------------------------------------------------------
def norm(value):
    """把 numpy / pandas 的标量转成 pymysql 能接受的 Python 类型。"""
    if value is None:
        return None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return None if np.isnan(value) else float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def read_watermark(dw, src_table: str) -> dict | None:
    with dw.connect() as conn:
        row = conn.execute(
            text("SELECT cursor_col, cursor_value FROM etl_watermark WHERE table_name = :t"),
            {"t": src_table},
        ).mappings().first()
    return dict(row) if row else None


def save_watermark(dw, spec: TableSpec, value, now: datetime) -> None:
    sql = text(
        """
        INSERT INTO etl_watermark (table_name, cursor_col, cursor_value, last_run_at, updated_at)
        VALUES (:t, :c, :v, :now, :now)
        ON DUPLICATE KEY UPDATE
            cursor_col = VALUES(cursor_col),
            cursor_value = VALUES(cursor_value),
            last_run_at = VALUES(last_run_at),
            updated_at = VALUES(updated_at)
        """
    )
    with dw.begin() as conn:
        conn.execute(sql, {"t": spec.src_table, "c": spec.cursor_col, "v": str(value), "now": now})


def start_job(dw, batch_id: str, spec: TableSpec, now: datetime) -> int:
    with dw.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO etl_job_log (batch_id, job_name, mode, start_time, status) "
                "VALUES (:b, :j, :m, :s, 'RUNNING')"
            ),
            {"b": batch_id, "j": spec.src_table, "m": spec.mode, "s": now},
        )
        return conn.execute(text("SELECT LAST_INSERT_ID()")).scalar_one()


def finish_job(dw, job_id: int, status: str, read: int, written: int, message: str = "") -> None:
    with dw.begin() as conn:
        conn.execute(
            text(
                "UPDATE etl_job_log SET end_time = :e, status = :st, "
                "rows_read = :r, rows_written = :w, message = :m WHERE job_id = :id"
            ),
            {
                "e": datetime.now(),
                "st": status,
                "r": read,
                "w": written,
                "m": message[:500],
                "id": job_id,
            },
        )


# --------------------------------------------------------------------------
# 抽取
# --------------------------------------------------------------------------
def build_query(spec: TableSpec, wm: dict | None, force_full: bool) -> tuple[str, dict]:
    """根据抽取模式和上次水位，生成查询语句。"""
    if force_full or spec.mode == "full" or wm is None:
        return f"SELECT * FROM `{spec.src_table}`", {}

    last_value = wm["cursor_value"]

    if spec.mode == "incr_time":
        cursor = pd.Timestamp(last_value) - pd.Timedelta(days=spec.lookback_days)
        return (
            f"SELECT * FROM `{spec.src_table}` WHERE `{spec.cursor_col}` >= :start "
            f"ORDER BY `{spec.cursor_col}`",
            {"start": cursor.to_pydatetime()},
        )

    # incr_id：严格大于，避免重复读同一行（即使重复也会被主键去重）
    return (
        f"SELECT * FROM `{spec.src_table}` WHERE `{spec.cursor_col}` > :start "
        f"ORDER BY `{spec.cursor_col}`",
        {"start": int(last_value)},
    )


def upsert(engine, table: str, cols: list[str], rows: list[tuple], pk_col: str) -> int:
    """INSERT ... ON DUPLICATE KEY UPDATE，主键冲突时覆盖非主键列。"""
    col_sql = ", ".join(f"`{c}`" for c in cols)
    placeholders = ", ".join(["%s"] * len(cols))
    updates = ", ".join(f"`{c}` = VALUES(`{c}`)" for c in cols if c != pk_col)
    sql = (
        f"INSERT INTO `{table}` ({col_sql}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {updates}"
    )

    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        for i in range(0, len(rows), BATCH):
            cur.executemany(sql, rows[i : i + BATCH])
        raw.commit()
    finally:
        raw.close()
    return len(rows)


def run_one(src, dw, spec: TableSpec, batch_id: str, force_full: bool, dry_run: bool) -> tuple[bool, int, int, str]:
    now = datetime.now()
    wm = read_watermark(dw, spec.src_table)
    sql, params = build_query(spec, wm, force_full)

    if dry_run:
        preview = sql if not params else f"{sql}  -- {params}"
        print(f"  [{spec.src_table}] {preview}")
        return True, 0, 0, "dry-run"

    job_id = start_job(dw, batch_id, spec, now)
    try:
        t0 = time.time()
        with src.connect() as conn:
            df = pd.read_sql(text(sql), conn, params=params)

        if df.empty:
            finish_job(dw, job_id, "SUCCESS", 0, 0, "无新增数据")
            print(f"  [{spec.src_table:<12}] 无新增数据")
            return True, 0, 0, "empty"

        # 补 ETL 审计列
        df["etl_batch_id"] = batch_id
        df["etl_load_time"] = now
        df["etl_src"] = "ecom_src"

        cols = list(df.columns)
        rows = [tuple(norm(v) for v in tup) for tup in df.itertuples(index=False, name=None)]
        written = upsert(dw, spec.ods_table, cols, rows, spec.pk_col)

        # 水位推进到本批游标最大值
        new_value = df[spec.cursor_col].max()
        save_watermark(dw, spec, new_value, now)

        cost = time.time() - t0
        finish_job(dw, job_id, "SUCCESS", len(df), written, f"{cost:.1f}s")
        print(
            f"  [{spec.src_table:<12}] 读取 {len(df):>7,} 行  "
            f"写入 {written:>7,} 行  {cost:>5.1f}s  水位 -> {new_value}"
        )
        return True, len(df), written, ""
    except Exception as exc:  # noqa: BLE001
        finish_job(dw, job_id, "FAILED", 0, 0, repr(exc))
        print(f"  [{spec.src_table:<12}] 失败：{exc}")
        return False, 0, 0, repr(exc)


# --------------------------------------------------------------------------
def summary(src, dw) -> None:
    print("\n" + "=" * 68)
    print(f"{'表':<16}{'源表行数':>12}{'ODS 行数':>12}{'差异':>10}")
    print("=" * 68)
    with src.connect() as sc, dw.connect() as dc:
        for spec in SPECS:
            a = sc.execute(text(f"SELECT COUNT(*) FROM `{spec.src_table}`")).scalar_one()
            b = dc.execute(text(f"SELECT COUNT(*) FROM `{spec.ods_table}`")).scalar_one()
            flag = "" if a == b else "  <-- 注意"
            print(f"{spec.src_table:<16}{a:>12,}{b:>12,}{a - b:>10,}{flag}")
    print("=" * 68)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true", help="忽略水位，强制全量重抽")
    parser.add_argument("--reset", action="store_true", help="抽取前清空 ODS 表和水位")
    parser.add_argument("--tables", default="", help="只抽指定表，逗号分隔")
    parser.add_argument("--dry-run", action="store_true", help="只打印 SQL，不写库")
    parser.add_argument("--no-summary", action="store_true", help="不打印汇总")
    args = parser.parse_args()

    targets = SPECS
    if args.tables:
        wanted = [t.strip() for t in args.tables.split(",") if t.strip()]
        targets = [s for s in SPECS if s.src_table in wanted]
        unknown = set(wanted) - {s.src_table for s in targets}
        if unknown:
            raise SystemExit(f"未知表名：{', '.join(sorted(unknown))}")

    src = get_engine(src_db())
    dw = get_engine(dw_db())

    if args.reset and not args.dry_run:
        with dw.begin() as conn:
            for spec in targets:
                conn.execute(text(f"TRUNCATE TABLE `{spec.ods_table}`"))
                conn.execute(
                    text("DELETE FROM etl_watermark WHERE table_name = :t"),
                    {"t": spec.src_table},
                )
        print("[ok] 已清空 ODS 表与水位")

    batch_id = datetime.now().strftime("%Y%m%d%H%M%S")
    print(f"批次 {batch_id}，共 {len(targets)} 个任务")
    if args.full:
        print("[!] --full：忽略水位，本次为全量重抽\n")

    t0 = time.time()
    failed = []
    for spec in targets:
        ok, _r, _w, _msg = run_one(src, dw, spec, batch_id, args.full, args.dry_run)
        if not ok:
            failed.append(spec.src_table)

    print(f"\n完成，耗时 {time.time() - t0:.1f}s")
    if not args.dry_run and not args.no_summary:
        summary(src, dw)

    if failed:
        print(f"\n[!] 失败任务：{', '.join(failed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
