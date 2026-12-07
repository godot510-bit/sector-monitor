"""주도섹터 모니터 — 섹터 분류 + 매주 주도섹터 발견"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import FinanceDataReader as fdr
import pandas as pd
import plotly.express as px
import streamlit as st

from sector_logic import (leader_history, match_codes, sector_table, stock_metrics,
                          to_weekly, weekly_sector_returns)

st.set_page_config(page_title="주도섹터 모니터", page_icon="📊", layout="wide")
SECTOR_FILE = Path(__file__).parent / "sectors.csv"


# ───────────────────────── 데이터 ─────────────────────────
@st.cache_data(ttl=60 * 60 * 12, show_spinner=False)
def load_listing():
    try:
        df = fdr.StockListing("KRX")
        df = df.rename(columns={"Code": "code", "Name": "name", "Market": "market", "Marcap": "marcap"})
    except Exception:
        df = fdr.StockListing("KRX-DESC").rename(columns={"Code": "code", "Name": "name", "Market": "market"})
        df["marcap"] = float("nan")
    return df[["code", "name", "market", "marcap"]]


@st.cache_data(ttl=60 * 60 * 6, show_spinner=False)
def load_prices(codes: tuple, start: str):
    def one(c):
        try:
            d = fdr.DataReader(c, start)
            return c, d[["Close", "Volume"]] if len(d) else None
        except Exception:
            return c, None

    with ThreadPoolExecutor(8) as ex:
        res = {c: d for c, d in ex.map(one, codes) if d is not None}
    close = pd.DataFrame({c: d["Close"] for c, d in res.items()})
    vol = pd.DataFrame({c: d["Volume"] for c, d in res.items()})
    return close, vol


@st.cache_data(ttl=60 * 60 * 6, show_spinner=False)
def load_index(sym: str, start: str):
    try:
        return fdr.DataReader(sym, start)["Close"]
    except Exception:
        return pd.Series(dtype=float)


def default_sectors():
    return pd.read_csv(SECTOR_FILE, dtype=str)


if "sectors" not in st.session_state:
    st.session_state.sectors = default_sectors()

# ───────────────────────── 사이드바 ─────────────────────────
with st.sidebar:
    st.header("설정")
    drop_partial = st.toggle("진행 중인 이번 주 빼기", value=True,
                             help="켜면 지난주 금요일 마감 기준으로 봅니다 (주초 점검용).")
    top_n = st.slider("주도섹터로 볼 상위 개수", 2, 6, 3)
    if st.button("시세 새로 받기"):
        load_prices.clear(); load_index.clear(); load_listing.clear()
    st.caption("점수 = 1주 25% · 4주 25% · 12주 15% · 20주선 위 비율 20% · 거래대금 증가 15% "
               "(섹터 간 백분위 순위로 환산, 100점 만점)")

st.title("📊 주도섹터 모니터")

start = (date.today() - timedelta(days=540)).isoformat()
with st.spinner("상장목록 불러오는 중…"):
    listing = load_listing()
members, missing = match_codes(st.session_state.sectors, listing)
if members.empty:
    st.error("섹터표의 종목명을 상장목록에서 찾지 못했습니다. ‘섹터 편집’ 탭을 확인하세요.")
    st.stop()

with st.spinner(f"{members['code'].nunique()}개 종목 시세 받는 중… (첫 실행은 1분 정도)"):
    close, vol = load_prices(tuple(sorted(members["code"].unique())), start)

wc, wa = to_weekly(close, vol, drop_partial_after=date.today() if drop_partial else None)
if len(wc) < 15:
    st.error("주봉 데이터가 부족합니다."); st.stop()

now = sector_table(members, stock_metrics(wc, wa, 0))
prev = sector_table(members, stock_metrics(wc, wa, 1))
now["전주순위"] = prev["순위"].reindex(now.index)
now["변화"] = now["전주순위"] - now["순위"]

base = wc.index[-1]
st.caption(f"기준 주: {base:%Y-%m-%d} (금) 마감" + ("" if base.date() <= date.today() else " · 진행 중"))

# 지수
cols = st.columns(2)
for col, (nm, sym) in zip(cols, [("코스피", "KS11"), ("코스닥", "KQ11")]):
    s = load_index(sym, start)
    if len(s):
        ws = s.resample("W-FRI").last().loc[:base]
        col.metric(f"{nm} 1주", f"{ws.iloc[-1]:,.0f}", f"{(ws.iloc[-1] / ws.iloc[-2] - 1) * 100:+.2f}%")

tab1, tab2, tab3, tab4 = st.tabs(["🏆 주도섹터", "🔎 섹터별 종목", "📈 주간 흐름", "✏️ 섹터 편집"])

# ───────────────────────── 1. 주도섹터 ─────────────────────────
with tab1:
    leaders = now.head(top_n)
    st.subheader(f"이번 주 주도섹터 TOP {top_n}")
    for sec, r in leaders.iterrows():
        prev_rank = r["전주순위"]
        tag = "🆕 신규 진입" if pd.notna(prev_rank) and prev_rank > top_n else (
            f"전주 {int(prev_rank)}위" if pd.notna(prev_rank) else "")
        st.markdown(
            f"**{int(r['순위'])}. {sec}** — {r['점수']:.0f}점 · {tag}  \n"
            f"1주 {r['r1w']:+.1f}% · 4주 {r['r4w']:+.1f}% · 20주선 위 {r['breadth']:.0f}% · "
            f"정배열 {r['aligned']:.0f}% · 거래대금 {r['amt']:.1f}배")

    st.divider()
    st.subheader("전체 섹터 순위")
    show = now.reset_index().rename(columns={"index": "섹터"})
    show = show[["순위", "섹터", "점수", "변화", "r1w", "r4w", "r12w", "breadth", "aligned", "hi52", "amt", "종목수"]]
    st.dataframe(
        show, hide_index=True, use_container_width=True,
        column_config={
            "점수": st.column_config.ProgressColumn("점수", min_value=0, max_value=100, format="%.0f"),
            "변화": st.column_config.NumberColumn("순위변화", format="%+d"),
            "r1w": st.column_config.NumberColumn("1주", format="%.1f%%"),
            "r4w": st.column_config.NumberColumn("4주", format="%.1f%%"),
            "r12w": st.column_config.NumberColumn("12주", format="%.1f%%"),
            "breadth": st.column_config.NumberColumn("20주선 위", format="%.0f%%"),
            "aligned": st.column_config.NumberColumn("정배열", format="%.0f%%"),
            "hi52": st.column_config.NumberColumn("52주고점比", format="%.0f%%"),
            "amt": st.column_config.NumberColumn("거래대금배수", format="%.1f배"),
        })

    st.subheader("모멘텀 지도")
    fig = px.scatter(show, x="r12w", y="r4w", size=show["점수"].clip(lower=5), color="r1w",
                     text="섹터", color_continuous_scale="RdBu_r", color_continuous_midpoint=0,
                     labels={"r12w": "12주 수익률(%)", "r4w": "4주 수익률(%)", "r1w": "1주(%)"})
    fig.add_hline(y=0, line_dash="dot"); fig.add_vline(x=0, line_dash="dot")
    fig.update_traces(textposition="top center")
    fig.update_layout(height=520, margin=dict(l=10, r=10, t=10, b=10))
    st.plotly_chart(fig, use_container_width=True)
    st.caption("오른쪽 위 = 중기·단기 모두 강함(주도) · 왼쪽 위 = 바닥에서 막 돌아섬(초입 후보) · "
               "오른쪽 아래 = 강했다가 식는 중")

# ───────────────────────── 2. 섹터별 종목 ─────────────────────────
with tab2:
    sec = st.selectbox("섹터", now.index.tolist())
    sm = stock_metrics(wc, wa, 0)
    d = members[members["섹터"] == sec].merge(sm, left_on="code", right_index=True, how="left")
    d["시총(억)"] = (d["시총"] / 1e8).round(0)
    d = d.sort_values("시총(억)", ascending=False)
    r = now.loc[sec]
    st.markdown(f"**{sec}** — {int(r['순위'])}위 · {r['점수']:.0f}점 · 1주 {r['r1w']:+.1f}% · "
                f"상승종목 비율 {r['up1w']:.0f}%")
    st.dataframe(
        d[["종목명", "시장", "시총(억)", "r1w", "r4w", "r12w", "hi52", "amt", "above20", "aligned"]],
        hide_index=True, use_container_width=True,
        column_config={
            "시총(억)": st.column_config.NumberColumn(format="%d"),
            "r1w": st.column_config.NumberColumn("1주", format="%.1f%%"),
            "r4w": st.column_config.NumberColumn("4주", format="%.1f%%"),
            "r12w": st.column_config.NumberColumn("12주", format="%.1f%%"),
            "hi52": st.column_config.NumberColumn("52주고점比", format="%.0f%%"),
            "amt": st.column_config.NumberColumn("거래대금배수", format="%.1f배"),
            "above20": st.column_config.CheckboxColumn("20주선 위"),
            "aligned": st.column_config.CheckboxColumn("정배열"),
        })
    st.caption("정배열 = 주가 > 13주선 > 26주선 > 52주선 · 거래대금배수 = 이번 주 ÷ 직전 10주 평균")

# ───────────────────────── 3. 주간 흐름 ─────────────────────────
with tab3:
    weeks = st.slider("기간(주)", 6, 26, 12)
    wr = weekly_sector_returns(members, wc, weeks)
    order = now.index.tolist()
    heat = wr[[c for c in order if c in wr.columns]].T
    heat.columns = [i.strftime("%m/%d") for i in heat.columns]
    fig = px.imshow(heat, color_continuous_scale="RdBu_r", color_continuous_midpoint=0,
                    text_auto=".1f", aspect="auto", labels=dict(color="주간 %"))
    fig.update_layout(height=max(400, 26 * len(heat)), margin=dict(l=10, r=10, t=10, b=10))
    st.subheader("섹터별 주간 수익률 (동일가중)")
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("주별 주도섹터 변화")
    st.dataframe(leader_history(members, wc, wa, weeks=min(weeks, 12), top=top_n),
                 hide_index=True, use_container_width=True)
    st.caption("같은 섹터가 2~3주 연속 상위에 남으면 주도섹터로 굳어지는 신호로 봅니다.")

# ───────────────────────── 4. 섹터 편집 ─────────────────────────
with tab4:
    st.write("섹터와 종목명을 고치거나 행을 추가하세요. 종목명은 상장 이름 그대로 (띄어쓰기는 무시).")
    edited = st.data_editor(st.session_state.sectors, num_rows="dynamic",
                            use_container_width=True, height=480, key="editor")
    c1, c2, c3 = st.columns(3)
    if c1.button("적용", type="primary"):
        st.session_state.sectors = edited.dropna(how="all")
        st.rerun()
    if c2.button("기본값으로"):
        st.session_state.sectors = default_sectors(); st.rerun()
    c3.download_button("sectors.csv 받기", edited.to_csv(index=False).encode("utf-8-sig"),
                       "sectors.csv", "text/csv")
    st.caption("앱을 다시 켜도 유지하려면 받은 sectors.csv를 GitHub 저장소에 덮어 올리세요.")
    if missing:
        st.warning("상장목록에서 못 찾은 종목: " + ", ".join(missing))
