"""生成每日经营日报（Excel），可直接发给运营。

用法：
    python scripts/12_daily_report.py                # 最新一天
    python scripts/12_daily_report.py --date 2026-12-08
    python scripts/12_daily_report.py --no-ai        # 不调大模型

产物：reports/daily_report_<日期>.xlsx（7 个 sheet）
    概览 / 经营解读 / 近30天趋势 / 渠道 / 品类 / 天气 / 数据质量
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_insight import generate  # noqa: E402
from db import ROOT_DIR, dw_db, get_engine  # noqa: E402

REPORT_DIR = ROOT_DIR / "reports"
HEADER_FILL = PatternFill("solid", fgColor="4472C4")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=11)
TITLE_FONT = Font(bold=True, size=14)
THIN = Side(style="thin", color="D9D9D9")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def add_df_sheet(wb: Workbook, title: str, df: pd.DataFrame, number_formats: dict[str, str] | None = None) -> None:
    ws = wb.create_sheet(title)
    number_formats = number_formats or {}

    for j, col in enumerate(df.columns, start=1):
        cell = ws.cell(row=1, column=j, value=str(col))
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BORDER

    for i, row in enumerate(df.itertuples(index=False), start=2):
        for j, value in enumerate(row, start=1):
            cell = ws.cell(row=i, column=j, value=value)
            cell.border = BORDER
            fmt = number_formats.get(df.columns[j - 1])
            if fmt and value is not None:
                cell.number_format = fmt

    for j, col in enumerate(df.columns, start=1):
        width = max(len(str(col)) * 2, 12)
        if len(df):
            width = max(width, min(30, int(df[col].astype(str).str.len().max()) * 1.6 + 4))
        ws.column_dimensions[get_column_letter(j)].width = width

    ws.freeze_panes = "A2"


def add_kpi_sheet(wb: Workbook, snap: dict, source: str) -> None:
    ws = wb.active
    ws.title = "概览"

    ws["A1"] = f"经营日报 · {snap['日期']}"
    ws["A1"].font = TITLE_FONT
    ws.merge_cells("A1:D1")

    rows = [
        ("GMV", snap["GMV"], "#,##0.00"),
        ("订单数", snap["订单数"], "#,##0"),
        ("支付用户数", snap["支付用户数"], "#,##0"),
        ("客单价", snap["客单价"], "#,##0.00"),
        ("退款率", snap["退款率"], "0.00%"),
        ("GMV 日环比", snap["GMV日环比"], "0.00%"),
        ("GMV 周同比", snap["GMV周同比"], "0.00%"),
        ("近 7 日均 GMV", snap["近7日均GMV"], "#,##0.00"),
        ("TOP 品类", f"{snap['TOP品类']}（{snap['TOP品类GMV']:,.0f}）", None),
        ("ROI 最高渠道", f"{snap['ROI最高渠道']}（{snap['该渠道ROI'] or 0:.2f}）", None),
        ("阻断级质量问题", snap["阻断级质量问题数"], "0"),
    ]

    ws["A3"], ws["B3"] = "指标", "数值"
    for cell in (ws["A3"], ws["B3"]):
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.border = BORDER

    for i, (name, value, fmt) in enumerate(rows, start=4):
        ws.cell(row=i, column=1, value=name).border = BORDER
        c = ws.cell(row=i, column=2, value=value if value is not None else "-")
        c.border = BORDER
        if fmt and value is not None:
            c.number_format = fmt

    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 34
    ws.cell(row=len(rows) + 6, column=1, value=f"解读来源：{source}").font = Font(italic=True, size=9, color="808080")


def add_text_sheet(wb: Workbook, title: str, heading: str, lines: list[str]) -> None:
    ws = wb.create_sheet(title)
    ws["A1"] = heading
    ws["A1"].font = TITLE_FONT
    ws.column_dimensions["A"].width = 100
    for i, line in enumerate(lines, start=3):
        cell = ws.cell(row=i, column=1, value=line)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[i].height = 30


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=None)
    parser.add_argument("--no-ai", action="store_true")
    args = parser.parse_args()

    engine = get_engine(dw_db())

    snap, insight, source = generate(engine, args.date, use_ai=not args.no_ai)
    d = snap["日期"]
    print(f"生成 {d} 的日报（解读来源：{source}）")

    with engine.connect() as conn:
        trend = pd.read_sql(
            text(
                "SELECT stat_date AS 日期, order_cnt AS 订单数, gmv AS GMV, avg_order_amt AS 客单价, "
                "refund_rate AS 退款率, gmv_dod AS 日环比, gmv_wow AS 周同比 "
                "FROM ads_daily_gmv WHERE stat_date BETWEEN :d - INTERVAL 29 DAY AND :d ORDER BY stat_date"
            ),
            conn, params={"d": d},
        )
        channel = pd.read_sql(
            text(
                "SELECT channel_name AS 渠道, channel_type AS 类型, SUM(order_cnt) AS 订单数, "
                "SUM(gmv) AS GMV, SUM(ad_cost) AS 投放花费, "
                "ROUND(SUM(gmv) / NULLIF(SUM(ad_cost), 0), 2) AS ROI "
                "FROM ads_channel_daily WHERE stat_date BETWEEN :d - INTERVAL 6 DAY AND :d "
                "GROUP BY channel_name, channel_type ORDER BY GMV DESC"
            ),
            conn, params={"d": d},
        )
        category = pd.read_sql(
            text(
                "SELECT parent_category_name AS 一级品类, SUM(item_qty) AS 件数, SUM(gmv) AS 商品金额, "
                "SUM(order_cnt) AS 订单数 "
                "FROM ads_category_daily WHERE stat_date BETWEEN :d - INTERVAL 6 DAY AND :d "
                "GROUP BY parent_category_name ORDER BY 商品金额 DESC LIMIT 10"
            ),
            conn, params={"d": d},
        )
        weather = pd.read_sql(
            text(
                "SELECT weather_type AS 天气, COUNT(*) AS 城市天数, ROUND(AVG(order_cnt), 1) AS 日均订单 "
                "FROM ads_city_weather_daily WHERE stat_date BETWEEN :d - INTERVAL 29 DAY AND :d "
                "GROUP BY weather_type ORDER BY 日均订单 DESC"
            ),
            conn, params={"d": d},
        )
        quality = pd.read_sql(
            text(
                "SELECT rule_id AS 规则编号, rule_name AS 规则名称, severity AS 级别, "
                "CASE WHEN passed = 1 THEN '通过' ELSE '不通过' END AS 结果, "
                "failed_rows AS 异常行数, target_table AS 目标表 "
                "FROM dq_result WHERE batch_id = (SELECT MAX(batch_id) FROM dq_result) "
                "ORDER BY passed, severity DESC"
            ),
            conn,
        )

    wb = Workbook()
    add_kpi_sheet(wb, snap, source)
    add_text_sheet(wb, "经营解读", "今日经营解读", insight.splitlines())

    add_df_sheet(wb, "近30天趋势", trend,
                 {"GMV": "#,##0.00", "客单价": "#,##0.00", "退款率": "0.00%", "日环比": "0.00%", "周同比": "0.00%"})
    add_df_sheet(wb, "渠道", channel, {"GMV": "#,##0.00", "投放花费": "#,##0.00", "ROI": "0.00"})
    add_df_sheet(wb, "品类", category, {"商品金额": "#,##0.00"})
    add_df_sheet(wb, "天气", weather)
    add_df_sheet(wb, "数据质量", quality)

    REPORT_DIR.mkdir(exist_ok=True)
    path = REPORT_DIR / f"daily_report_{d}.xlsx"
    wb.save(path)

    print(f"[ok] 已生成 {path}")
    print(f"     sheet：{', '.join(wb.sheetnames)}")
    print(f"     数据窗口：{trend['日期'].min()} ~ {trend['日期'].max()}，共 {len(trend)} 天")


if __name__ == "__main__":
    main()
