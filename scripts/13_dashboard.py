"""经营看板（Streamlit）。

启动：
    .\\.venv\\Scripts\\python.exe -m streamlit run scripts/13_dashboard.py
    # 默认 http://localhost:8501

都是只读查询，改数据请走 04→07→08 流水线。
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st
from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import dw_db, get_engine  # noqa: E402

st.set_page_config(page_title="电商经营看板", page_icon="📊", layout="wide")

# 隐藏 Streamlit 自带的菜单、Deploy 按钮和页脚，截图更干净
st.markdown(
    """
    <style>
      #MainMenu {visibility: hidden;}
      .stDeployButton {display: none;}
      [data-testid="stAppDeployButton"] {display: none;}
      [data-testid="stToolbar"] {display: none;}
      footer {visibility: hidden;}
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_resource
def engine():
    return get_engine(dw_db())


@st.cache_data(ttl=300)
def load_daily(start: date, end: date) -> pd.DataFrame:
    sql = text(
        "SELECT stat_date, order_cnt, pay_user_cnt, gmv, avg_order_amt, refund_rate, gmv_dod, gmv_wow "
        "FROM ads_daily_gmv WHERE stat_date BETWEEN :s AND :e ORDER BY stat_date"
    )
    with engine().connect() as conn:
        return pd.read_sql(sql, conn, params={"s": start, "e": end})


@st.cache_data(ttl=300)
def load_channel(start: date, end: date) -> pd.DataFrame:
    sql = text(
        "SELECT channel_name, SUM(gmv) AS gmv, SUM(ad_cost) AS ad_cost, "
        "ROUND(SUM(gmv) / NULLIF(SUM(ad_cost), 0), 2) AS roi "
        "FROM ads_channel_daily WHERE stat_date BETWEEN :s AND :e "
        "GROUP BY channel_name ORDER BY gmv DESC"
    )
    with engine().connect() as conn:
        return pd.read_sql(sql, conn, params={"s": start, "e": end})


@st.cache_data(ttl=300)
def load_category(start: date, end: date) -> pd.DataFrame:
    sql = text(
        "SELECT parent_category_name, SUM(gmv) AS gmv, SUM(item_qty) AS qty "
        "FROM ads_category_daily WHERE stat_date BETWEEN :s AND :e "
        "GROUP BY parent_category_name ORDER BY gmv DESC"
    )
    with engine().connect() as conn:
        return pd.read_sql(sql, conn, params={"s": start, "e": end})


@st.cache_data(ttl=300)
def load_weather(start: date, end: date) -> pd.DataFrame:
    sql = text(
        "SELECT weather_type, COUNT(*) AS city_days, ROUND(AVG(order_cnt), 1) AS avg_orders "
        "FROM ads_city_weather_daily WHERE stat_date BETWEEN :s AND :e "
        "GROUP BY weather_type ORDER BY avg_orders DESC"
    )
    with engine().connect() as conn:
        return pd.read_sql(sql, conn, params={"s": start, "e": end})


@st.cache_data(ttl=300)
def load_quality() -> pd.DataFrame:
    sql = text(
        "SELECT rule_id, rule_name, severity, passed, failed_rows, total_rows, created_at "
        "FROM dq_result WHERE batch_id = (SELECT MAX(batch_id) FROM dq_result) ORDER BY passed, severity DESC"
    )
    with engine().connect() as conn:
        return pd.read_sql(sql, conn)


# ---------------- 页面 ----------------
st.title("📊 电商经营看板")
st.caption("数据源：业务库 + 气象 API + 竞品网页　｜　加工链路：ODS → DWD → ADS")

with engine().connect() as conn:
    bounds = conn.execute(text("SELECT MIN(stat_date), MAX(stat_date) FROM ads_daily_gmv")).one()

if not bounds or bounds[0] is None:
    st.error("ads_daily_gmv 是空的，请先执行流水线：python scripts/10_run_pipeline.py")
    st.stop()

min_d, max_d = bounds[0], bounds[1]

with st.sidebar:
    st.header("筛选")
    preset = st.radio("时间范围", ["近 30 天", "近 90 天", "全部"], index=1)
    if preset == "近 30 天":
        start = max_d - timedelta(days=29)
    elif preset == "近 90 天":
        start = max_d - timedelta(days=89)
    else:
        start = min_d
    st.write(f"当前区间：{start} ~ {max_d}")
    if st.button("刷新数据"):
        st.cache_data.clear()
        st.rerun()

df = load_daily(start, max_d)
if df.empty:
    st.warning("所选区间没有数据")
    st.stop()

last = df.iloc[-1]
prev_gmv = df["gmv"].iloc[-2] if len(df) > 1 else None

c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("GMV", f"£{last['gmv']:,.0f}",
          f"{last['gmv_dod']:+.1%}" if pd.notna(last["gmv_dod"]) else None)
c2.metric("订单数", f"{int(last['order_cnt']):,}")
c3.metric("客单价", f"£{last['avg_order_amt']:,.0f}")
c4.metric("退款率", f"{last['refund_rate']:.2%}")
c5.metric("区间 GMV", f"£{df['gmv'].sum():,.0f}")

st.divider()

tab1, tab2, tab3, tab4, tab5 = st.tabs(["📈 趋势", "📡 渠道", "🏷️ 品类", "🌦️ 天气", "✅ 数据质量"])

with tab1:
    st.subheader("GMV 日趋势")
    st.line_chart(df.set_index("stat_date")["gmv"], height=320)
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("订单量")
        st.bar_chart(df.set_index("stat_date")["order_cnt"], height=260)
    with col2:
        st.subheader("客单价")
        st.line_chart(df.set_index("stat_date")["avg_order_amt"], height=260)
    with st.expander("查看明细数据"):
        st.dataframe(df, use_container_width=True, hide_index=True)

with tab2:
    ch = load_channel(start, max_d)
    st.subheader("各渠道 GMV 与投放")
    st.bar_chart(ch.set_index("channel_name")["gmv"], height=300)
    st.subheader("ROI 对比（越大越划算）")
    roi = ch[ch["ad_cost"] > 0].sort_values("roi", ascending=False)
    st.bar_chart(roi.set_index("channel_name")["roi"], height=300)
    st.dataframe(ch, use_container_width=True, hide_index=True)

with tab3:
    cat = load_category(start, max_d)
    st.subheader("品类销售")
    st.bar_chart(cat.set_index("parent_category_name")["gmv"], height=340)
    st.dataframe(cat, use_container_width=True, hide_index=True)

with tab4:
    w = load_weather(start, max_d)
    st.subheader("不同天气下的日均订单（按城市-日）")
    st.bar_chart(w.set_index("weather_type")["avg_orders"], height=300)
    st.dataframe(w, use_container_width=True, hide_index=True)
    st.info(
        "说明：当前为模拟数据，订单生成未引入天气因素，因此未观察到显著差异。"
        "真实业务中这里需要更长时间窗口和回归分析，不能仅凭均值下结论。"
    )

with tab5:
    q = load_quality()
    if q.empty:
        st.warning("还没有质量检查结果，请先执行 scripts/09_dq_check.py")
    else:
        passed = int(q["passed"].sum())
        st.metric("规则通过率", f"{passed}/{len(q)}")
        q["结果"] = q["passed"].map({1: "✅ 通过", 0: "❌ 不通过"})
        st.dataframe(
            q[["rule_id", "rule_name", "severity", "结果", "failed_rows", "total_rows"]],
            use_container_width=True, hide_index=True,
        )
