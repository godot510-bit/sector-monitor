"""주도섹터 모니터 — 섹터 분류 + 매주 주도섹터 발견"""
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

import data
from sector_logic import (daily_sector_change, leader_history, match_codes, sector_table,
                          stock_metrics, to_weekly, weekly_sector_returns)

st.set_page_config(page_title="주도섹터 모니터", page_icon="📊", layout="wide")
SECTOR_FILE = Path(__file__).parent / "sectors.csv"
UP, DN = "#e5484d", "#3b82f6"   # 한국식: 상승 빨강, 하락 파랑

load_listing = st.cache_data(ttl=60 * 60 * 12, show_spinner=False)(data.load_listing)
load_prices = st.cache_data(ttl=60 * 60 * 6, show_spinner=False)(data.load_prices)
load_index = st.cache_data(ttl=60 * 60 * 6, show_spinner=False)(data.load_index)
load_quotes = st.cache_data(ttl=60, show_spinner=False)(data.load_quotes)   # 실시간: 1분마다 갱신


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
        for f in (load_prices, load_index, load_listing, load_quotes):
            f.clear()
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

codes = tuple(sorted(members["code"].unique()))
with st.spinner(f"{len(codes)}개 종목 시세 받는 중… (첫 실행은 1분 정도)"):
    close, vol = load_prices(codes, start)
    quotes = load_quotes(codes)

# 실시간 값이 비면 마지막 종가로 채움
last_close = close.ffill().iloc[-1]
last_chg = close.pct_change(fill_method=None).iloc[-1] * 100
quotes["price"] = quotes["price"].fillna(last_close.reindex(quotes.index))
quotes["chg"] = quotes["chg"].fillna(last_chg.reindex(quotes.index))
quotes["marcap"] = quotes["marcap"].fillna(listing.set_index("code")["marcap"].reindex(quotes.index) / 1e8)

wc, wa = to_weekly(close, vol, drop_partial_after=date.today() if drop_partial else None)
if len(wc) < 15:
    st.error("주봉 데이터가 부족합니다."); st.stop()

sm = stock_metrics(wc, wa, 0)
now = sector_table(members, sm)
prev = sector_table(members, stock_metrics(wc, wa, 1))
now["전주순위"] = prev["순위"].reindex(now.index)
now["변화"] = now["전주순위"] - now["순위"]
now["1일"] = daily_sector_change(members, close).reindex(now.index)

base = wc.index[-1]
st.caption(f"기준 주: {base:%Y-%m-%d} (금) 마감" + ("" if base.date() <= date.today() else " · 진행 중")
           + f" · 현재가 {pd.Timestamp.now(tz='Asia/Seoul'):%H:%M} 기준")

idx = {}
cols = st.columns(2)
for col, (nm, sym) in zip(cols, [("코스피", "KS11"), ("코스닥", "KQ11")]):
    s = load_index(sym, start)
    if len(s) > 1:
        idx[nm] = (s.iloc[-1], (s.iloc[-1] / s.iloc[-2] - 1) * 100)
        col.metric(nm, f"{s.iloc[-1]:,.2f}", f"{idx[nm][1]:+.2f}%")


def stock_frame(sec):
    d = members[members["섹터"] == sec].merge(sm, left_on="code", right_index=True, how="left")
    d = d.merge(quotes, left_on="code", right_index=True, how="left")
    return d.sort_values("marcap", ascending=False)


def leaders_list():
    out = []
    for sec, r in now.head(top_n).iterrows():
        p = r["전주순위"]
        tag = "🆕 신규" if pd.notna(p) and p > top_n else (f"전주 {int(p)}위" if pd.notna(p) else "")
        out.append((sec, r, tag))
    return out


def momentum_fig(df, height, mobile=False):
    fig = px.scatter(df, x="r12w", y="r4w", size=df["점수"].clip(lower=5), color="r1w",
                     text="섹터", color_continuous_scale="RdBu_r", color_continuous_midpoint=0,
                     labels={"r12w": "12주(%)", "r4w": "4주(%)", "r1w": "1주(%)"})
    fig.add_hline(y=0, line_dash="dot"); fig.add_vline(x=0, line_dash="dot")
    fig.update_traces(textposition="top center", textfont_size=10 if mobile else 12)
    fig.update_layout(height=height, margin=dict(l=4, r=4, t=4, b=4),
                      coloraxis_showscale=not mobile, dragmode=False if mobile else "zoom")
    return fig


def heat_fig(weeks, mobile=False):
    wr = weekly_sector_returns(members, wc, weeks)
    heat = wr[[c for c in now.index if c in wr.columns]].T
    heat.columns = [i.strftime("%m/%d") for i in heat.columns]
    fig = px.imshow(heat, color_continuous_scale="RdBu_r", color_continuous_midpoint=0,
                    text_auto=".0f" if mobile else ".1f", aspect="auto", labels=dict(color="주간 %"))
    fig.update_layout(height=max(360, (22 if mobile else 26) * len(heat)), margin=dict(l=4, r=4, t=4, b=4),
                      coloraxis_showscale=not mobile, font_size=10 if mobile else 12)
    if mobile:
        fig.update_layout(dragmode=False)
    return fig


tab_m, tab1, tab2, tab3, tab4 = st.tabs(["📱 모바일", "🏆 주도섹터", "🔎 섹터별 종목", "📈 주간 흐름", "✏️ 섹터 편집"])

# ───────────────────────── 📱 모바일 ─────────────────────────
MCSS = """
<style>
.m-card{border:1px solid rgba(128,128,128,.25);border-radius:12px;padding:10px 12px;margin:6px 0}
.m-top{font-size:17px;font-weight:700}
.m-sub{font-size:13px;opacity:.8;margin-top:3px;line-height:1.5}
.m-row{display:flex;align-items:center;padding:7px 2px;border-bottom:1px solid rgba(128,128,128,.15);font-size:14px}
.m-row .rk{width:26px;font-weight:700}.m-row .nm{flex:1;font-weight:600}
.m-row .v{width:58px;text-align:right}.m-row .ch{width:34px;text-align:right;font-size:12px}
.m-st{border-bottom:1px solid rgba(128,128,128,.15);padding:8px 2px}
.m-st .l1{display:flex;justify-content:space-between;font-size:15px;font-weight:600}
.m-st .l2{font-size:12px;opacity:.85;margin-top:2px}
.m-h{font-size:16px;font-weight:700;margin:14px 0 4px}
</style>"""


def c(v, fmt="{:+.1f}%"):
    if pd.isna(v):
        return "-"
    color = UP if v > 0 else DN if v < 0 else "inherit"
    return f'<span style="color:{color}">{fmt.format(v)}</span>'


def arrow(v):
    if pd.isna(v) or v == 0:
        return "–"
    return f'<span style="color:{UP}">▲{int(v)}</span>' if v > 0 else f'<span style="color:{DN}">▼{int(-v)}</span>'


with tab_m:
    st.markdown(MCSS, unsafe_allow_html=True)
    ix = " · ".join(f"{k} {v[0]:,.0f} {c(v[1], '{:+.2f}%')}" for k, v in idx.items())
    st.markdown(f'<div class="m-sub">{ix}</div>', unsafe_allow_html=True)

    st.markdown(f'<div class="m-h">🏆 주도섹터 TOP {top_n}</div>', unsafe_allow_html=True)
    for sec, r, tag in leaders_list():
        st.markdown(
            f'<div class="m-card"><div class="m-top">{int(r["순위"])}. {sec} '
            f'<span style="font-size:13px;opacity:.7">{r["점수"]:.0f}점 · {tag}</span></div>'
            f'<div class="m-sub">1주 {c(r["r1w"])} · 4주 {c(r["r4w"])} · 12주 {c(r["r12w"])}<br>'
            f'20주선 위 {r["breadth"]:.0f}% · 정배열 {r["aligned"]:.0f}% · 거래대금 {r["amt"]:.1f}배</div></div>',
            unsafe_allow_html=True)

    st.markdown('<div class="m-h">📋 전체 섹터 순위</div>'
                '<div class="m-row" style="opacity:.6;font-size:12px"><span class="rk">#</span>'
                '<span class="nm">섹터 · 점수</span><span class="v">1주</span><span class="v">4주</span>'
                '<span class="ch">변화</span></div>', unsafe_allow_html=True)
    rows = "".join(
        f'<div class="m-row"><span class="rk">{int(r["순위"])}</span>'
        f'<span class="nm">{sec} <span style="opacity:.6;font-weight:400">{r["점수"]:.0f}</span></span>'
        f'<span class="v">{c(r["r1w"])}</span><span class="v">{c(r["r4w"])}</span>'
        f'<span class="ch">{arrow(r["변화"])}</span></div>'
        for sec, r in now.iterrows())
    st.markdown(rows, unsafe_allow_html=True)

    st.markdown('<div class="m-h">🧭 모멘텀 지도</div>', unsafe_allow_html=True)
    st.plotly_chart(momentum_fig(now.reset_index().rename(columns={"index": "섹터"}), 420, mobile=True),
                    use_container_width=True, config={"displayModeBar": False, "staticPlot": False})
    st.markdown('<div class="m-sub">↗ 오른쪽 위 주도 · ↖ 왼쪽 위 초입 후보 · ↘ 오른쪽 아래 식는 중</div>',
                unsafe_allow_html=True)

    st.markdown('<div class="m-h">🔁 주도섹터 변화 (최근 8주)</div>', unsafe_allow_html=True)
    lh = leader_history(members, wc, wa, weeks=8, top=top_n)
    hist = "".join(
        f'<div class="m-row" style="font-size:13px"><span style="width:46px;opacity:.7">{r["주"]}</span>'
        f'<span class="nm" style="font-weight:500">'
        + " · ".join(str(r[f"{i + 1}위"]).split(" (")[0] for i in range(top_n) if f"{i + 1}위" in r)
        + "</span></div>"
        for _, r in lh.iloc[::-1].iterrows())
    st.markdown(hist, unsafe_allow_html=True)

    st.markdown('<div class="m-h">🌡️ 섹터별 주간 수익률 (8주)</div>', unsafe_allow_html=True)
    st.plotly_chart(heat_fig(8, mobile=True), use_container_width=True, config={"displayModeBar": False})

    st.markdown('<div class="m-h">🔎 섹터별 종목</div>', unsafe_allow_html=True)
    msec = st.selectbox("섹터 선택", now.index.tolist(), key="m_sec", label_visibility="collapsed")
    d = stock_frame(msec)
    cards = "".join(
        f'<div class="m-st"><div class="l1"><span>{r["종목명"]}</span>'
        f'<span>{r["price"]:,.0f} {c(r["chg"], "{:+.2f}%")}</span></div>'
        f'<div class="l2">시총 {r["marcap"]:,.0f}억 · 1주 {c(r["r1w"])} · 4주 {c(r["r4w"])} · 12주 {c(r["r12w"])}<br>'
        f'고점대비 {c(r["dd52"], "{:.0f}%")} · 저점대비 {c(r["up52"], "{:+.0f}%")} · 거래대금 {r["amt"]:.1f}배'
        f'{" · 20주선↑" if r["above20"] == True else ""}{" · 정배열" if r["aligned"] == True else ""}</div></div>'
        for _, r in d.iterrows())
    st.markdown(cards.replace("nan억", "-억").replace("nan배", "-배"), unsafe_allow_html=True)

# ───────────────────────── 1. 주도섹터 ─────────────────────────
with tab1:
    st.subheader(f"이번 주 주도섹터 TOP {top_n}")
    for sec, r, tag in leaders_list():
        st.markdown(
            f"**{int(r['순위'])}. {sec}** — {r['점수']:.0f}점 · {tag}  \n"
            f"1주 {r['r1w']:+.1f}% · 4주 {r['r4w']:+.1f}% · 20주선 위 {r['breadth']:.0f}% · "
            f"정배열 {r['aligned']:.0f}% · 거래대금 {r['amt']:.1f}배")

    st.divider()
    st.subheader("전체 섹터 순위")
    show = now.reset_index().rename(columns={"index": "섹터"})
    show = show[["순위", "섹터", "점수", "변화", "1일", "r1w", "r4w", "r12w", "breadth", "aligned",
                 "dd52", "up52", "amt", "종목수"]]
    st.dataframe(
        show, hide_index=True, use_container_width=True,
        column_config={
            "점수": st.column_config.ProgressColumn("점수", min_value=0, max_value=100, format="%.0f"),
            "변화": st.column_config.NumberColumn("순위변화", format="%+d"),
            "1일": st.column_config.NumberColumn("1일", format="%.1f%%"),
            "r1w": st.column_config.NumberColumn("1주", format="%.1f%%"),
            "r4w": st.column_config.NumberColumn("4주", format="%.1f%%"),
            "r12w": st.column_config.NumberColumn("12주", format="%.1f%%"),
            "breadth": st.column_config.NumberColumn("20주선 위", format="%.0f%%"),
            "aligned": st.column_config.NumberColumn("정배열", format="%.0f%%"),
            "dd52": st.column_config.NumberColumn("고점대비", format="%.0f%%"),
            "up52": st.column_config.NumberColumn("저점대비", format="%+.0f%%"),
            "amt": st.column_config.NumberColumn("거래대금배수", format="%.1f배"),
        })

    st.subheader("모멘텀 지도")
    st.plotly_chart(momentum_fig(show, 520), use_container_width=True)
    st.caption("오른쪽 위 = 중기·단기 모두 강함(주도) · 왼쪽 위 = 바닥에서 막 돌아섬(초입 후보) · "
               "오른쪽 아래 = 강했다가 식는 중")

# ───────────────────────── 2. 섹터별 종목 ─────────────────────────
with tab2:
    sec = st.selectbox("섹터", now.index.tolist())
    d = stock_frame(sec)
    r = now.loc[sec]
    st.markdown(f"**{sec}** — {int(r['순위'])}위 · {r['점수']:.0f}점 · 1주 {r['r1w']:+.1f}% · "
                f"상승종목 비율 {r['up1w']:.0f}%")
    st.dataframe(
        d[["종목명", "marcap", "price", "chg", "r1w", "r4w", "r12w", "dd52", "up52", "amt", "above20", "aligned"]],
        hide_index=True, use_container_width=True,
        column_config={
            "marcap": st.column_config.NumberColumn("시총(억)", format="%d"),
            "price": st.column_config.NumberColumn("현재가", format="%d"),
            "chg": st.column_config.NumberColumn("등락률", format="%+.2f%%"),
            "r1w": st.column_config.NumberColumn("1주", format="%.1f%%"),
            "r4w": st.column_config.NumberColumn("4주", format="%.1f%%"),
            "r12w": st.column_config.NumberColumn("12주", format="%.1f%%"),
            "dd52": st.column_config.NumberColumn("52주 고점대비", format="%.0f%%"),
            "up52": st.column_config.NumberColumn("52주 저점대비", format="%+.0f%%"),
            "amt": st.column_config.NumberColumn("거래대금배수", format="%.1f배"),
            "above20": st.column_config.CheckboxColumn("20주선 위"),
            "aligned": st.column_config.CheckboxColumn("정배열"),
        })
    st.caption("시총·현재가·등락률은 1분마다 갱신 · 고점대비 = 52주 최고가에서 몇 % 내려왔나 · "
               "저점대비 = 52주 최저가에서 몇 % 올라왔나 · 정배열 = 주가 > 13주선 > 26주선 > 52주선")

# ───────────────────────── 3. 주간 흐름 ─────────────────────────
with tab3:
    weeks = st.slider("기간(주)", 6, 26, 12)
    st.subheader("섹터별 주간 수익률 (동일가중)")
    st.plotly_chart(heat_fig(weeks), use_container_width=True)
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
    st.caption("앱을 다시 켜도 유지하려면 받은 sectors.csv를 GitHub 저장소에 덮어 올리세요. "
               "텔레그램 리포트도 저장소의 sectors.csv를 씁니다.")
    if missing:
        st.warning("상장목록에서 못 찾은 종목: " + ", ".join(missing))
