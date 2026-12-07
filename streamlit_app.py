"""주도섹터 모니터 — 섹터 분류 + 매주 주도섹터 발견"""
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

import data
from analysis import badge, compute, sector_stocks
from pdf_report import build_pdf
from sector_logic import match_codes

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
    st.caption("섹터 점수 = 1주 25% · 4주 25% · 12주 15% · 20주선 위 비율 20% · 거래대금 증가 15%  \n"
               "종목 강도 = 섹터 안에서 1주 30% · 4주 40% · 12주 20% · 거래대금 10%")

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
quotes["price"] = quotes["price"].fillna(close.ffill().iloc[-1].reindex(quotes.index))
quotes["chg"] = quotes["chg"].fillna((close.pct_change(fill_method=None).iloc[-1] * 100).reindex(quotes.index))
quotes["marcap"] = quotes["marcap"].fillna(listing.set_index("code")["marcap"].reindex(quotes.index) / 1e8)

res = compute(members, close, vol, quotes, anchor="FRI",
              drop_partial_after=date.today() if drop_partial else None, top_n=top_n)
if len(res["wc"]) < 15:
    st.error("주봉 데이터가 부족합니다."); st.stop()
now, base = res["now"], res["base"]

st.caption(f"기준 주: {base:%Y-%m-%d} (금) 마감" + ("" if base.date() <= date.today() else " · 진행 중")
           + f" · 현재가 {pd.Timestamp.now(tz='Asia/Seoul'):%H:%M} 기준")

idx = {}
cols = st.columns(2)
for col, (nm, sym) in zip(cols, [("코스피", "KS11"), ("코스닥", "KQ11")]):
    s = load_index(sym, start)
    if len(s) > 1:
        idx[nm] = (s.iloc[-1], (s.iloc[-1] / s.iloc[-2] - 1) * 100)
        col.metric(nm, f"{s.iloc[-1]:,.2f}", f"{idx[nm][1]:+.2f}%")


# ───────────────────────── 공용 그리기 ─────────────────────────
def c(v, fmt="{:+.1f}%"):
    if pd.isna(v):
        return "-"
    color = UP if v > 0 else DN if v < 0 else "inherit"
    return f'<span style="color:{color}">{fmt.format(v)}</span>'


def arrow(v):
    if pd.isna(v) or v == 0:
        return "–"
    return f'<span style="color:{UP}">▲{int(v)}</span>' if v > 0 else f'<span style="color:{DN}">▼{int(-v)}</span>'


def leaders_list():
    out = []
    for sec, r in now.head(top_n).iterrows():
        p = r["전주순위"]
        tag = "🆕 신규" if pd.notna(p) and p > top_n else (f"전주 {int(p)}위" if pd.notna(p) else "")
        best = sector_stocks(res, sec).sort_values("강도순위").head(2)
        lead = " · ".join(f"{badge(int(x['강도순위']))[:1]} {x['종목명']}" for _, x in best.iterrows())
        out.append((sec, r, tag, lead))
    return out


def momentum_fig(height, mobile=False):
    df = now.reset_index().rename(columns={"index": "섹터"})
    fig = px.scatter(df, x="r12w", y="r4w", size=df["점수"].clip(lower=5), color="r1w",
                     text="섹터", color_continuous_scale="RdBu_r", color_continuous_midpoint=0,
                     labels={"r12w": "12주(%)", "r4w": "4주(%)", "r1w": "1주(%)"})
    fig.add_hline(y=0, line_dash="dot"); fig.add_vline(x=0, line_dash="dot")
    fig.update_traces(textposition="top center", textfont_size=10 if mobile else 12)
    fig.update_layout(height=height, margin=dict(l=4, r=4, t=4, b=4),
                      coloraxis_showscale=not mobile, dragmode=False if mobile else "zoom")
    return fig


def heat_fig(weeks, mobile=False):
    from sector_logic import weekly_sector_returns
    wr = weekly_sector_returns(members, res["wc"], weeks)
    heat = wr[[s for s in now.index if s in wr.columns]].T
    heat.columns = [i.strftime("%m/%d") for i in heat.columns]
    fig = px.imshow(heat, color_continuous_scale="RdBu_r", color_continuous_midpoint=0,
                    text_auto=".0f" if mobile else ".1f", aspect="auto", labels=dict(color="주간 %"))
    fig.update_layout(height=max(360, (22 if mobile else 26) * len(heat)), margin=dict(l=4, r=4, t=4, b=4),
                      coloraxis_showscale=not mobile, font_size=10 if mobile else 12)
    if mobile:
        fig.update_layout(dragmode=False)
    return fig


CSS = """
<style>
.m-card{border:1px solid rgba(128,128,128,.25);border-radius:12px;padding:10px 12px;margin:6px 0}
.m-top{font-size:17px;font-weight:700}
.m-sub{font-size:13px;opacity:.85;margin-top:3px;line-height:1.5}
.m-row{display:flex;align-items:center;padding:7px 2px;border-bottom:1px solid rgba(128,128,128,.15);font-size:14px}
.m-row .rk{width:26px;font-weight:700}.m-row .nm{flex:1;font-weight:600}
.m-row .v{width:58px;text-align:right}.m-row .ch{width:34px;text-align:right;font-size:12px}
.m-st{border-bottom:1px solid rgba(128,128,128,.15);padding:8px 6px;border-radius:8px}
.m-st.g1{background:rgba(229,72,77,.12);border:1px solid rgba(229,72,77,.45);margin:3px 0}
.m-st.g2{background:rgba(245,166,35,.12);border:1px solid rgba(245,166,35,.45);margin:3px 0}
.m-st .l1{display:flex;justify-content:space-between;font-size:15px;font-weight:600}
.m-st .l2{font-size:12px;opacity:.85;margin-top:2px}
.m-h{font-size:16px;font-weight:700;margin:14px 0 4px}
/* 전체 섹터 순위: 한 화면 폭에 맞춤 */
.rk-t{width:100%;border-collapse:collapse;table-layout:fixed;font-size:13px}
.rk-t th,.rk-t td{padding:5px 4px;border-bottom:1px solid rgba(128,128,128,.18);text-align:right;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rk-t th{font-weight:600;opacity:.7;font-size:12px;border-bottom:1px solid rgba(128,128,128,.5)}
.rk-t td.l,.rk-t th.l{text-align:left}
.rk-t tr.top td{background:rgba(229,72,77,.08);font-weight:600}
.bar{display:inline-block;height:6px;border-radius:3px;background:#e5484d;vertical-align:middle;margin-left:4px;opacity:.7}
</style>"""
st.markdown(CSS, unsafe_allow_html=True)


def ranking_html():
    head = ('<table class="rk-t"><colgroup><col style="width:4%"><col style="width:15%"><col style="width:11%">'
            '<col style="width:6%"><col style="width:7%"><col style="width:7%"><col style="width:7%"><col style="width:8%">'
            '<col style="width:7%"><col style="width:7%"><col style="width:8%"><col style="width:7%"><col style="width:6%">'
            '</colgroup><tr><th>#</th><th class="l">섹터</th><th class="l">점수</th><th>변화</th><th>1일</th>'
            '<th>1주</th><th>4주</th><th>12주</th><th>20주↑</th><th>정배열</th><th>고점대비</th><th>거래대금</th>'
            '<th>종목</th></tr>')
    body = "".join(
        f'<tr class="{"top" if r["순위"] <= top_n else ""}"><td>{int(r["순위"])}</td><td class="l">{sec}</td>'
        f'<td class="l">{r["점수"]:.0f}<span class="bar" style="width:{r["점수"] * 0.45:.0f}%"></span></td>'
        f'<td>{arrow(r["변화"])}</td><td>{c(r["1일"])}</td><td>{c(r["r1w"])}</td><td>{c(r["r4w"])}</td>'
        f'<td>{c(r["r12w"])}</td><td>{r["breadth"]:.0f}%</td><td>{r["aligned"]:.0f}%</td>'
        f'<td>{c(r["dd52"], "{:.0f}%")}</td><td>{r["amt"]:.1f}배</td><td>{int(r["종목수"])}</td></tr>'
        for sec, r in now.iterrows())
    return head + body + "</table>"


def stock_cards(sec):
    d = sector_stocks(res, sec)
    out = []
    for _, r in d.iterrows():
        k = int(r["강도순위"])
        cls = {1: " g1", 2: " g2"}.get(k, "")
        bd = f'<span style="font-size:12px">{badge(k)}</span> ' if k <= 2 else ""
        mc = "-" if pd.isna(r["marcap"]) else f"{r['marcap']:,.0f}"
        out.append(
            f'<div class="m-st{cls}"><div class="l1"><span>{bd}{r["종목명"]}</span>'
            f'<span>{r["price"]:,.0f} {c(r["chg"], "{:+.2f}%")}</span></div>'
            f'<div class="l2">시총 {mc}억 · 1주 {c(r["r1w"])} · 4주 {c(r["r4w"])} · 12주 {c(r["r12w"])}<br>'
            f'고점대비 {c(r["dd52"], "{:.0f}%")} · 저점대비 {c(r["up52"], "{:+.0f}%")} · '
            f'거래대금 {r["amt"]:.1f}배'
            f'{" · 20주선↑" if r["above20"] == True else ""}{" · 정배열" if r["aligned"] == True else ""}</div></div>')
    return "".join(out)


tab_m, tab1, tab2, tab3, tab_pdf, tab4 = st.tabs(
    ["📱 모바일", "🏆 주도섹터", "🔎 섹터별 종목", "📈 주간 흐름", "📄 PDF", "✏️ 섹터 편집"])

# ───────────────────────── 📱 모바일 ─────────────────────────
with tab_m:
    ix = " · ".join(f"{k} {v[0]:,.0f} {c(v[1], '{:+.2f}%')}" for k, v in idx.items())
    st.markdown(f'<div class="m-sub">{ix}</div>', unsafe_allow_html=True)

    st.markdown(f'<div class="m-h">🏆 주도섹터 TOP {top_n}</div>', unsafe_allow_html=True)
    for sec, r, tag, lead in leaders_list():
        st.markdown(
            f'<div class="m-card"><div class="m-top">{int(r["순위"])}. {sec} '
            f'<span style="font-size:13px;opacity:.7">{r["점수"]:.0f}점 · {tag}</span></div>'
            f'<div class="m-sub">1주 {c(r["r1w"])} · 4주 {c(r["r4w"])} · 12주 {c(r["r12w"])}<br>'
            f'20주선 위 {r["breadth"]:.0f}% · 정배열 {r["aligned"]:.0f}% · 거래대금 {r["amt"]:.1f}배<br>'
            f'{lead}</div></div>', unsafe_allow_html=True)

    st.markdown('<div class="m-h">📋 전체 섹터 순위</div>'
                '<div class="m-row" style="opacity:.6;font-size:12px"><span class="rk">#</span>'
                '<span class="nm">섹터 · 점수</span><span class="v">1주</span><span class="v">4주</span>'
                '<span class="ch">변화</span></div>'
                + "".join(
                    f'<div class="m-row"><span class="rk">{int(r["순위"])}</span>'
                    f'<span class="nm">{sec} <span style="opacity:.6;font-weight:400">{r["점수"]:.0f}</span></span>'
                    f'<span class="v">{c(r["r1w"])}</span><span class="v">{c(r["r4w"])}</span>'
                    f'<span class="ch">{arrow(r["변화"])}</span></div>'
                    for sec, r in now.iterrows()), unsafe_allow_html=True)

    st.markdown('<div class="m-h">🧭 모멘텀 지도</div>', unsafe_allow_html=True)
    st.plotly_chart(momentum_fig(420, mobile=True), use_container_width=True, config={"displayModeBar": False})
    st.markdown('<div class="m-sub">↗ 오른쪽 위 주도 · ↖ 왼쪽 위 초입 후보 · ↘ 오른쪽 아래 식는 중</div>',
                unsafe_allow_html=True)

    st.markdown('<div class="m-h">🔁 주도섹터 변화 (최근 8주)</div>', unsafe_allow_html=True)
    lh = res["hist"]
    st.markdown("".join(
        f'<div class="m-row" style="font-size:13px"><span style="width:46px;opacity:.7">{r["주"]}</span>'
        f'<span class="nm" style="font-weight:500">'
        + " · ".join(str(r[f"{i + 1}위"]).split(" (")[0] for i in range(top_n) if f"{i + 1}위" in r)
        + "</span></div>" for _, r in lh.iloc[::-1].iterrows()), unsafe_allow_html=True)

    st.markdown('<div class="m-h">🌡️ 섹터별 주간 수익률 (8주)</div>', unsafe_allow_html=True)
    st.plotly_chart(heat_fig(8, mobile=True), use_container_width=True, config={"displayModeBar": False})

    st.markdown('<div class="m-h">🔎 섹터별 종목</div>', unsafe_allow_html=True)
    msec = st.selectbox("섹터 선택", now.index.tolist(), key="m_sec", label_visibility="collapsed")
    st.markdown(stock_cards(msec), unsafe_allow_html=True)

# ───────────────────────── 1. 주도섹터 ─────────────────────────
with tab1:
    st.subheader(f"이번 주 주도섹터 TOP {top_n}")
    for sec, r, tag, lead in leaders_list():
        st.markdown(
            f"**{int(r['순위'])}. {sec}** — {r['점수']:.0f}점 · {tag} · 강세 {lead}  \n"
            f"1주 {r['r1w']:+.1f}% · 4주 {r['r4w']:+.1f}% · 20주선 위 {r['breadth']:.0f}% · "
            f"정배열 {r['aligned']:.0f}% · 거래대금 {r['amt']:.1f}배")
    st.divider()
    st.subheader("전체 섹터 순위")
    st.markdown(ranking_html(), unsafe_allow_html=True)
    st.subheader("모멘텀 지도")
    st.plotly_chart(momentum_fig(520), use_container_width=True)
    st.caption("오른쪽 위 = 중기·단기 모두 강함(주도) · 왼쪽 위 = 바닥에서 막 돌아섬(초입 후보) · "
               "오른쪽 아래 = 강했다가 식는 중")

# ───────────────────────── 2. 섹터별 종목 ─────────────────────────
with tab2:
    sec = st.selectbox("섹터", now.index.tolist())
    d = sector_stocks(res, sec).copy()
    d["강도"] = d["강도순위"].map(badge)
    r = now.loc[sec]
    st.markdown(f"**{sec}** — {int(r['순위'])}위 · {r['점수']:.0f}점 · 1주 {r['r1w']:+.1f}% · "
                f"상승종목 비율 {r['up1w']:.0f}%")
    best = d.sort_values("강도순위").head(2)
    bc = st.columns(2)
    for col, (_, x) in zip(bc, best.iterrows()):
        col.metric(f"{badge(int(x['강도순위']))} {x['종목명']}", f"{x['price']:,.0f}원",
                   f"4주 {x['r4w']:+.1f}% · 1주 {x['r1w']:+.1f}%")
    st.dataframe(
        d[["강도", "종목명", "marcap", "price", "chg", "r1w", "r4w", "r12w", "dd52", "up52", "amt",
           "above20", "aligned"]],
        hide_index=True, use_container_width=True,
        column_config={
            "강도": st.column_config.TextColumn("강도", width="small"),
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
    st.caption("🥇🥈 = 섹터 안에서 가장 강한 종목 (1주 30% · 4주 40% · 12주 20% · 거래대금 10%) · "
               "시총·현재가·등락률은 1분마다 갱신 · 정배열 = 주가 > 13주선 > 26주선 > 52주선")

# ───────────────────────── 3. 주간 흐름 ─────────────────────────
with tab3:
    weeks = st.slider("기간(주)", 6, 26, 12)
    st.subheader("섹터별 주간 수익률 (동일가중)")
    st.plotly_chart(heat_fig(weeks), use_container_width=True)
    st.subheader("주별 주도섹터 변화")
    st.dataframe(res["hist"], hide_index=True, use_container_width=True)
    st.caption("같은 섹터가 2~3주 연속 상위에 남으면 주도섹터로 굳어지는 신호로 봅니다.")

# ───────────────────────── 📄 PDF ─────────────────────────
with tab_pdf:
    st.write("주도섹터 TOP · 전체 섹터 순위 · 모멘텀 지도 · 주도섹터 변화 · 섹터별 주간 수익률 · "
             "섹터별 종목(🥇🥈 표시)을 A4 PDF 한 파일로 만듭니다.")
    if st.button("PDF 만들기", type="primary"):
        with st.spinner("PDF 만드는 중…"):
            st.session_state.pdf = build_pdf(res, idx, note=f"현재가 {pd.Timestamp.now(tz='Asia/Seoul'):%H:%M}")
            st.session_state.pdf_name = f"주도섹터_{res['last_day']:%Y%m%d}.pdf"
    if st.session_state.get("pdf"):
        st.download_button("⬇️ PDF 받기", st.session_state.pdf, st.session_state.pdf_name,
                           "application/pdf", use_container_width=True)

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
