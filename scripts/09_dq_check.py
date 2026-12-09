"""执行数据质量检查，生成报告并告警。

用法：
    python scripts/09_dq_check.py
    python scripts/09_dq_check.py --rule DQ012        # 只跑一条
    python scripts/09_dq_check.py --no-alert          # 不发告警
    python scripts/09_dq_check.py --json              # 额外输出 JSON 摘要

产物：
    ecom_dw.dq_result           每条规则的执行结果（可回溯历史）
    reports/dq_report_<批次>.md  人看的报告
    logs/alerts.log              告警记录（未配置 webhook 时）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import ROOT_DIR, dw_db, get_engine, split_sql  # noqa: E402
from dq_rules import RULES, Rule  # noqa: E402

SCHEMA_FILE = ROOT_DIR / "sql" / "04_quality_schema.sql"
REPORT_DIR = ROOT_DIR / "reports"
LOG_DIR = ROOT_DIR / "logs"


# --------------------------------------------------------------------------
def run_rule(engine, rule: Rule, batch: str, now: datetime) -> dict:
    started = time.perf_counter()
    try:
        with engine.connect() as conn:
            row = conn.execute(text(rule.sql)).one()
        total_rows = int(row[0] or 0)
        failed_rows = int(row[1] or 0)
        metric = float(row[2]) if row[2] is not None else None
        passed = failed_rows <= rule.max_failed
        error = ""
    except Exception as exc:  # noqa: BLE001
        total_rows = failed_rows = 0
        metric = None
        passed = False
        error = f"规则执行异常：{exc!r}"[:300]

    exec_ms = int((time.perf_counter() - started) * 1000)
    result = {
        "batch_id": batch,
        "rule_id": rule.rule_id,
        "rule_name": rule.name,
        "category": rule.category,
        "severity": rule.severity,
        "target_table": rule.target_table,
        "total_rows": total_rows,
        "failed_rows": failed_rows,
        "metric_value": metric,
        "threshold": rule.max_failed,
        "passed": 1 if passed else 0,
        "detail": error or rule.note,
        "exec_ms": exec_ms,
        "created_at": now,
    }

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO dq_result (batch_id, rule_id, rule_name, category, severity, target_table, "
                "total_rows, failed_rows, metric_value, threshold, passed, detail, exec_ms, created_at) "
                "VALUES (:batch_id,:rule_id,:rule_name,:category,:severity,:target_table,"
                ":total_rows,:failed_rows,:metric_value,:threshold,:passed,:detail,:exec_ms,:created_at)"
            ),
            result,
        )
    return result


def send_alert(title: str, content: str) -> str:
    """有 webhook 就推企业微信/钉钉，没有就落本地日志。"""
    webhook = os.getenv("DQ_ALERT_WEBHOOK", "").strip()
    if webhook:
        try:
            resp = requests.post(
                webhook,
                json={"msgtype": "text", "text": {"content": f"{title}\n{content}"}},
                timeout=10,
            )
            return f"webhook 已发送（HTTP {resp.status_code}）"
        except Exception as exc:  # noqa: BLE001
            return f"webhook 发送失败：{exc}"

    LOG_DIR.mkdir(exist_ok=True)
    path = LOG_DIR / "alerts.log"
    with path.open("a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {title}\n{content}\n{'-' * 60}\n")
    return f"未配置 webhook，已写入 {path}"


def write_report(batch: str, results: list[dict], alerts: list[dict]) -> Path:
    REPORT_DIR.mkdir(exist_ok=True)
    path = REPORT_DIR / f"dq_report_{batch}.md"

    passed = sum(r["passed"] for r in results)
    lines = [
        f"# 数据质量报告 {batch}",
        "",
        f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
        f"- 规则总数：{len(results)}，通过 {passed}，不通过 {len(results) - passed}",
        f"- 阻断级（ERROR）不通过：{len(alerts)} 条",
        "",
        "| 规则 | 名称 | 类别 | 级别 | 结果 | 总行数 | 异常行数 | 耗时 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        flag = "✅ 通过" if r["passed"] else ("❌ 不通过" if r["severity"] == "ERROR" else "⚠️ 提示")
        lines.append(
            f"| {r['rule_id']} | {r['rule_name']} | {r['category']} | {r['severity']} | {flag} "
            f"| {r['total_rows']:,} | {r['failed_rows']:,} | {r['exec_ms']}ms |"
        )

    if alerts:
        lines += ["", "## 需要处理的问题", ""]
        for a in alerts:
            lines.append(f"- **{a['rule_id']} {a['rule_name']}**：{a['failed_rows']} 行异常。{a['detail'] or ''}")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# --------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rule", default="", help="只跑指定规则编号")
    parser.add_argument("--no-alert", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    engine = get_engine(dw_db())

    # 建表（幂等）
    statements = split_sql(SCHEMA_FILE.read_text(encoding="utf-8"))
    with engine.begin() as conn:
        for stmt in statements:
            conn.execute(text(stmt))

    rules = RULES
    if args.rule:
        rules = [r for r in RULES if r.rule_id.upper() == args.rule.upper()]
        if not rules:
            raise SystemExit(f"未找到规则 {args.rule}")

    batch = datetime.now().strftime("%Y%m%d%H%M%S")
    now = datetime.now()
    print(f"质量检查批次 {batch}，共 {len(rules)} 条规则\n")

    results = []
    for rule in rules:
        r = run_rule(engine, rule, batch, now)
        results.append(r)
        mark = "PASS" if r["passed"] else ("FAIL" if r["severity"] == "ERROR" else "WARN")
        print(
            f"  [{mark:>4}] {r['rule_id']} {r['rule_name']:<22} "
            f"异常 {r['failed_rows']:>4}/{r['total_rows']:>8,} 行  {r['exec_ms']:>4}ms"
        )

    failed_error = [r for r in results if not r["passed"] and r["severity"] == "ERROR"]
    warn = [r for r in results if not r["passed"] and r["severity"] == "WARN"]

    print(
        f"\n通过 {sum(r['passed'] for r in results)}/{len(results)}，"
        f"阻断级失败 {len(failed_error)}，提示级 {len(warn)}"
    )

    # 告警
    if failed_error and not args.no_alert:
        title = f"[数据质量告警] {batch} 有 {len(failed_error)} 条阻断级规则未通过"
        body = "\n".join(
            f"- {r['rule_id']} {r['rule_name']}：{r['failed_rows']} 行异常" for r in failed_error
        )
        print(f"\n{send_alert(title, body)}")

    path = write_report(batch, results, failed_error)
    print(f"报告已生成：{path}")

    if args.json:
        print(json.dumps({"batch": batch, "failed": len(failed_error),
                          "results": [{k: v for k, v in r.items() if k != "created_at"} for r in results]},
                         ensure_ascii=False, default=str))

    sys.exit(1 if failed_error else 0)


if __name__ == "__main__":
    main()
