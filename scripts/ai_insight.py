"""经营解读：把结构化指标交给大模型，生成人话版日报。

核心原则（也是安全边界）：
    **数字由 SQL 算好，模型只负责"说"，不负责"算"。**
    这样既避免模型算错，也避免它编造不存在的数字。

没有配置 API Key 时自动降级为模板生成，保证离线也能跑通。

配置方式：
    $env:DEEPSEEK_API_KEY = "sk-xxxx"
"""
from __future__ import annotations

import json
import os
from datetime import date

import requests
from sqlalchemy import text

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"


def _endpoint() -> tuple[str, str]:
    """允许通过 .env 换成任意 OpenAI 兼容接口（智谱、硅基流动、OpenAI 等）。"""
    base = os.getenv("DEEPSEEK_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    model = os.getenv("DEEPSEEK_MODEL", DEFAULT_MODEL)
    return f"{base}/chat/completions", model

SYSTEM_PROMPT = (
    "你是电商公司的数据分析师，负责给运营负责人写每日经营简报。"
    "要求：1) 只使用用户提供的数字，绝对不要自己计算或编造任何数值；"
    "2) 输出 3 条结论 + 1 条建议，每条一行，用「- 」开头；"
    "3) 语言简洁，面向业务，不要出现技术术语；"
    "4) 如果某个指标看起来异常，指出可能原因，但要用'可能'而不是下结论；"
    "5) 直接输出最终结论，不要输出思考过程、不要复述输入数据。"
)


def _one(conn, sql: str, params: dict | None = None) -> dict | None:
    row = conn.execute(text(sql), params or {}).mappings().first()
    return dict(row) if row else None


def build_snapshot(engine, stat_date: str | None = None) -> dict:
    """汇总当日 + 近 7 天 + 结构维度的关键数字。"""
    with engine.connect() as conn:
        if stat_date is None:
            stat_date = conn.execute(text("SELECT MAX(stat_date) FROM ads_daily_gmv")).scalar_one()
            stat_date = str(stat_date)

        today = _one(
            conn,
            """
            SELECT stat_date, order_cnt, pay_user_cnt, gmv, avg_order_amt,
                   refund_amt, refund_rate, gmv_dod, gmv_wow
            FROM ads_daily_gmv WHERE stat_date = :d
            """,
            {"d": stat_date},
        )
        if today is None:
            raise SystemExit(f"ads_daily_gmv 里没有 {stat_date} 的数据，请先跑 08_build_ads.py")

        avg7 = conn.execute(
            text(
                "SELECT ROUND(AVG(gmv), 2) FROM ads_daily_gmv "
                "WHERE stat_date BETWEEN :d - INTERVAL 6 DAY AND :d"
            ),
            {"d": stat_date},
        ).scalar_one()

        top_cat = _one(
            conn,
            "SELECT parent_category_name, gmv FROM ads_category_daily "
            "WHERE stat_date = :d ORDER BY gmv DESC LIMIT 1",
            {"d": stat_date},
        )

        best_ch = _one(
            conn,
            "SELECT channel_name, gmv, ad_cost, roi FROM ads_channel_daily "
            "WHERE stat_date = :d AND ad_cost > 0 ORDER BY roi DESC LIMIT 1",
            {"d": stat_date},
        )

        worst_ch = _one(
            conn,
            "SELECT channel_name, roi FROM ads_channel_daily "
            "WHERE stat_date = :d AND ad_cost > 0 ORDER BY roi ASC LIMIT 1",
            {"d": stat_date},
        )

        dq = conn.execute(
            text(
                "SELECT COUNT(*) FROM dq_result WHERE severity = 'ERROR' AND passed = 0 "
                "AND batch_id = (SELECT MAX(batch_id) FROM dq_result)"
            )
        ).scalar_one()

        weather = conn.execute(
            text(
                "SELECT weather_type, ROUND(AVG(order_cnt), 1) AS avg_orders "
                "FROM ads_city_weather_daily "
                "WHERE stat_date >= :d - INTERVAL 30 DAY GROUP BY weather_type"
            ),
            {"d": stat_date},
        ).fetchall()

    snap = {
        "日期": str(stat_date),
        "GMV": float(today["gmv"]),
        "订单数": int(today["order_cnt"]),
        "支付用户数": int(today["pay_user_cnt"]),
        "客单价": float(today["avg_order_amt"]),
        "退款率": float(today["refund_rate"] or 0),
        "近7日均GMV": float(avg7 or 0),
        "GMV日环比": float(today["gmv_dod"]) if today["gmv_dod"] is not None else None,
        "GMV周同比": float(today["gmv_wow"]) if today["gmv_wow"] is not None else None,
        "TOP品类": top_cat["parent_category_name"] if top_cat else None,
        "TOP品类GMV": float(top_cat["gmv"]) if top_cat else None,
        "ROI最高渠道": best_ch["channel_name"] if best_ch else None,
        "该渠道ROI": float(best_ch["roi"]) if best_ch and best_ch["roi"] is not None else None,
        "ROI最低渠道": worst_ch["channel_name"] if worst_ch else None,
        "该渠道最低ROI": float(worst_ch["roi"]) if worst_ch and worst_ch["roi"] is not None else None,
        "阻断级质量问题数": int(dq),
        "近30天天气对比": {w[0]: float(w[1]) for w in weather},
    }
    return snap


def template_insight(snap: dict) -> str:
    """无 API Key 时的降级版本：纯规则模板，不依赖网络。"""
    lines = []
    gmv, avg7 = snap["GMV"], snap["近7日均GMV"]
    if avg7:
        diff = (gmv - avg7) / avg7
        trend = "高于" if diff >= 0 else "低于"
        lines.append(f"- 当日 GMV {gmv:,.0f}，{trend}近 7 日均值 {abs(diff):.1%}。")
    if snap["GMV周同比"] is not None:
        lines.append(
            f"- 周同比 {snap['GMV周同比']:+.1%}，订单 {snap['订单数']:,} 笔，客单价 {snap['客单价']:,.0f}。"
        )
    if snap["TOP品类"]:
        lines.append(f"- {snap['TOP品类']}是当日第一大品类，贡献 {snap['TOP品类GMV']:,.0f}。")
    if snap["ROI最高渠道"]:
        lines.append(
            f"- 建议向「{snap['ROI最高渠道']}」倾斜预算（ROI {snap['该渠道ROI']:.2f}），"
            f"{snap['ROI最低渠道'] or '低效渠道'} ROI 仅 {snap['该渠道最低ROI'] or 0:.2f}。"
        )
    if snap["阻断级质量问题数"]:
        lines.append(f"- 注意：有 {snap['阻断级质量问题数']} 条阻断级数据质量问题，相关指标需复核。")
    return "\n".join(lines[:5])


def call_llm(snap: dict, timeout: int = 60) -> str | None:
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key:
        return None

    url, model = _endpoint()
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(snap, ensure_ascii=False)},
        ],
        "temperature": 0.3,
        "max_tokens": 3000,
    }
    try:
        resp = requests.post(
            url,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
        resp.raise_for_status()
        msg = (resp.json().get("choices") or [{}])[0].get("message") or {}
        content = (msg.get("content") or "").strip()
        if not content:
            # 推理模型偶尔把结果全放在 reasoning_content 里，
            # 或者 max_tokens 太小导致正文还没开始就被截断
            content = (msg.get("reasoning_content") or "").strip()
        return content or None
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] 调用大模型失败，降级为模板：{exc}")
        return None


def generate(engine, stat_date: str | None = None, use_ai: bool = True) -> tuple[dict, str, str]:
    """返回 (快照, 解读文本, 来源)。来源为 'deepseek' 或 'template'。"""
    snap = build_snapshot(engine, stat_date)
    if use_ai:
        text_ = call_llm(snap)
        if text_:
            return snap, text_, "deepseek"
    return snap, template_insight(snap), "template"


def main() -> None:
    import argparse
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from db import dw_db, get_engine

    parser = argparse.ArgumentParser()
    parser.add_argument("--date", default=None, help="指定日期，默认最新")
    parser.add_argument("--no-ai", action="store_true", help="强制用模板，不调模型")
    args = parser.parse_args()

    snap, text_, source = generate(get_engine(dw_db()), args.date, use_ai=not args.no_ai)
    print(json.dumps(snap, ensure_ascii=False, indent=2))
    print(f"\n--- 经营解读（来源：{source}）---\n{text_}")


if __name__ == "__main__":
    main()
