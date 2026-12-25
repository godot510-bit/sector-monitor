"""주도섹터 모니터 — 섹터 분류 + 매주 주도섹터 발견"""
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

import data
from sector_analysis import (badge, build_universe, compute, load_promoted, missing_stocks, missing_universe,
                      recent_promoted, sector_stocks, suggest_sectors)
from pdf_report import build_pdf, fig_bytes, heat_png, momentum_png

st.set_page_config(page_title="주도섹터 모니터", page_icon="📊", layout="wide")
SECTOR_FILE = Path(__file__).parent / "sectors.csv"
CAND_FILE = Path(__file__).parent / "candidates.csv"
RECENT = recent_promoted(load_promoted(Path(__file__).parent / "promoted.csv"))   # 최근 2주 편입 섹터
UP, DN = "#e5484d", "#3b82f6"   # 한국식: 상승 빨강, 하락 파랑

load_listing = st.cache_data(ttl=60 * 60 * 12, show_spinner=False)(data.load_listing)
load_upjong = st.cache_data(ttl=60 * 60 * 24, show_spinner=False)(data.load_sectors_auto)
load_prices = st.cache_data(ttl=60 * 60 * 6, show_spinner=False)(data.load_prices)
load_index = st.cache_data(ttl=60 * 60 * 6, show_spinner=False)(data.load_index)


@st.cache_data(ttl=300, show_spinner=False)   # 현재가·시총: 5분마다 갱신
def load_quotes():
    return data.load_listing().set_index("code")[["price", "chg", "marcap"]]


def default_sectors():
    return pd.read_csv(SECTOR_FILE, dtype=str)


def default_cands():
    try:
        return pd.read_csv(CAND_FILE, dtype=str)
    except Exception:
        return pd.DataFrame(columns=["섹터", "종목명"])


if "sectors" not in st.session_state:
    st.session_state.sectors = default_sectors()
if "cands" not in st.session_state:
    st.session_state.cands = default_cands()

# ───────────────────────── 사이드바 ─────────────────────────
with st.sidebar:
    st.header("설정")
    drop_partial = st.toggle("진행 중인 이번 주 빼기", value=True,
                             help="켜면 지난주 금요일 마감 기준으로 봅니다 (주초 점검용).")
    top_n = st.slider("주도섹터로 볼 상위 개수", 3, 8, 5)
    st.divider()
    mode = st.radio("섹터 분류", ["내 섹터표 (기본 20개)", "업종 자동 (네이버→KRX)"],
                    help="기본은 내 섹터표. 후보 섹터가 강해지면 ‘🧩 추가 제안’에 올라옵니다.")
    weighting = st.radio("계산 방식", ["동일가중", "시총가중"], horizontal=True,
                         help="동일가중 = 종목마다 같은 비중 · 시총가중 = 큰 종목이 더 크게 반영")
    min_cap = st.select_slider("최소 시총(억)", [0, 300, 500, 1000, 2000, 3000, 5000], value=0)
    max_per = st.slider("업종당 최대 종목 (시총 상위)", 5, 40, 20)
    if st.button("시세 새로 받기"):
        for f in (load_prices, load_index, load_listing, load_quotes, load_upjong):
            f.clear()
    st.caption("섹터 점수 = 1주 25% · 4주 25% · 12주 15% · 20주선 위 비율 20% · 거래대금 증가 15%  \n"
               "종목 강도 = 섹터 안에서 1주 30% · 4주 40% · 12주 20% · 거래대금 10%")

st.title("📊 주도섹터 모니터")

start = (date.today() - timedelta(days=540)).isoformat()
with st.spinner("상장목록 불러오는 중…"):
    listing = load_listing()
upjong, src = None, "내 섹터표"
if mode.startswith("업종"):
    with st.spinner("업종 분류 불러오는 중…"):
        upjong, src_auto, note = load_upjong()
    if upjong is None:
        st.warning(f"업종 분류를 불러오지 못해 내 섹터표로 봅니다. ({note})")
    else:
        src = src_auto
        if note:
            st.caption(f"ℹ️ {src}로 표시 중 · {note[:120]}")
members, missing = build_universe(listing, upjong, st.session_state.sectors, min_cap=min_cap,
                                  max_per=max_per, weighted=weighting == "시총가중")
if members.empty:
    st.error("분석할 종목이 없습니다. 최소 시총을 낮추거나 ‘섹터 편집’ 탭을 확인하세요.")
    st.stop()

custom = upjong is None
cand_members = pd.DataFrame()
if custom and len(st.session_state.cands):
    cand_members, _ = build_universe(listing, None, st.session_state.cands, min_cap=min_cap,
                                     max_per=max_per, weighted=weighting == "시총가중")
    cand_members = cand_members[~cand_members["섹터"].isin(set(members["섹터"]))]
codes = tuple(sorted(set(members["code"]) | set(cand_members.get("code", []))))
with st.spinner(f"{len(codes)}개 종목 시세 받는 중… (첫 실행은 1분 정도)"):
    close, vol = load_prices(codes, start)
    quotes = load_quotes().reindex(list(codes))

# 실시간 값이 비면 마지막 종가로 채움
quotes["price"] = quotes["price"].fillna(close.ffill().iloc[-1].reindex(quotes.index))
quotes["chg"] = quotes["chg"].fillna((close.pct_change(fill_method=None).iloc[-1] * 100).reindex(quotes.index))

res = compute(members, close, vol, quotes, anchor="FRI",
              drop_partial_after=date.today() if drop_partial else None, top_n=top_n)
res["recent"] = RECENT
sugg = suggest_sectors(members, cand_members, close, vol, anchor="FRI",
                       drop_partial_after=date.today() if drop_partial else None, top_n=top_n) \
    if custom and len(cand_members) else pd.DataFrame()
sugg_on = sugg[sugg["제안"]] if len(sugg) else sugg
if len(res["wc"]) < 15:
    st.error("주봉 데이터가 부족합니다."); st.stop()
now, base = res["now"], res["base"]

MANY = len(now) > 25   # 업종이 많으면 일부 화면은 상위만
st.caption(f"기준 주: {base:%Y-%m-%d} (금) 마감" + ("" if base.date() <= date.today() else " · 진행 중")
           + f" · {src} {len(now)}개 · 종목 {members['code'].nunique()}개"
           + f" · {weighting} · 시총 {min_cap:,}억↑ · 현재가 {pd.Timestamp.now(tz='Asia/Seoul'):%H:%M}")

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


def tag_new(sec):
    return (' <span style="font-size:11px;padding:1px 5px;border-radius:6px;background:rgba(245,166,35,.25)">'
            '🧩추가</span>') if sec in RECENT else ""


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
    df["라벨"] = df["섹터"].where(df["순위"] <= (10 if mobile else 15), "")
    fig = px.scatter(df, x="r12w", y="r4w", size=df["점수"].clip(lower=5), color="r1w",
                     text="라벨", hover_name="섹터", color_continuous_scale="RdBu_r", color_continuous_midpoint=0,
                     labels={"r12w": "12주(%)", "r4w": "4주(%)", "r1w": "1주(%)"})
    fig.add_hline(y=0, line_dash="dot"); fig.add_vline(x=0, line_dash="dot")
    fig.update_traces(textposition="top center", textfont_size=10 if mobile else 12)
    fig.update_layout(height=height, margin=dict(l=4, r=4, t=4, b=4),
                      coloraxis_showscale=not mobile, dragmode=False if mobile else "zoom")
    return fig


def heat_fig(weeks, mobile=False, limit=None):
    from sector_logic import weekly_sector_returns
    wr = weekly_sector_returns(members, res["wc"], weeks)
    order = now.index.tolist()[:limit] if limit else now.index.tolist()
    heat = wr[[s for s in order if s in wr.columns]].T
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


def ranking_html(limit=None):
    head = ('<table class="rk-t"><colgroup><col style="width:4%"><col style="width:15%"><col style="width:11%">'
            '<col style="width:6%"><col style="width:7%"><col style="width:7%"><col style="width:7%"><col style="width:8%">'
            '<col style="width:7%"><col style="width:7%"><col style="width:8%"><col style="width:7%"><col style="width:6%">'
            '</colgroup><tr><th>#</th><th class="l">섹터</th><th class="l">점수</th><th>변화</th><th>1일</th>'
            '<th>1주</th><th>4주</th><th>12주</th><th>20주↑</th><th>정배열</th><th>고점대비</th><th>거래대금</th>'
            '<th>종목</th></tr>')
    body = "".join(
        f'<tr class="{"top" if r["순위"] <= top_n else ""}"><td>{int(r["순위"])}</td><td class="l">{sec}{"🧩" if sec in RECENT else ""}</td>'
        f'<td class="l">{r["점수"]:.0f}<span class="bar" style="width:{r["점수"] * 0.45:.0f}%"></span></td>'
        f'<td>{arrow(r["변화"])}</td><td>{c(r["1일"])}</td><td>{c(r["r1w"])}</td><td>{c(r["r4w"])}</td>'
        f'<td>{c(r["r12w"])}</td><td>{r["breadth"]:.0f}%</td><td>{r["aligned"]:.0f}%</td>'
        f'<td>{c(r["dd52"], "{:.0f}%")}</td><td>{r["amt"]:.1f}배</td><td>{int(r["종목수"])}</td></tr>'
        for sec, r in (now.head(limit) if limit else now).iterrows())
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


def sugg_html():
    if not len(sugg_on):
        new = ", ".join(f"{k}({v[5:]})" for k, v in RECENT.items())
        return ('<div class="m-sub">지금은 새로 편입할 후보 섹터가 없습니다.'
                + (f' 최근 편입: {new}' if new else "") + '</div>')
    return "".join(
        f'<div class="m-card" style="border-color:rgba(245,166,35,.6)"><div class="m-top">🧩 {s} '
        f'<span style="font-size:13px;opacity:.75">{r["이유"]} · 통합 {int(r["순위"])}위/{int(r["통합수"])} · '
        f'다음 06시 리포트 때 자동 편입</span></div>'
        f'<div class="m-sub">1주 {c(r["r1w"])} · 4주 {c(r["r4w"])} · 20주선 위 {r["breadth"]:.0f}% · '
        f'거래대금 {r["amt"]:.1f}배<br>강세: {r["강세종목"]}</div></div>' for s, r in sugg_on.iterrows())


tab_m, tab_all, tab_rk, tab1, tab2, tab3, tab_sg, tab_pdf, tab4 = st.tabs(
    ["📱 모바일", "📰 브리핑", "📊 순위 추이", "🏆 주도섹터", "🔎 섹터별 종목", "📈 주간 흐름", "🧩 추가 제안",
     "📄 PDF", "✏️ 섹터 편집"])

# ───────────────────────── 📱 모바일 ─────────────────────────
with tab_m:
    ix = " · ".join(f"{k} {v[0]:,.0f} {c(v[1], '{:+.2f}%')}" for k, v in idx.items())
    st.markdown(f'<div class="m-sub">{ix}</div>', unsafe_allow_html=True)

    st.markdown(f'<div class="m-h">🏆 주도섹터 TOP {top_n}</div>', unsafe_allow_html=True)
    for sec, r, tag, lead in leaders_list():
        st.markdown(
            f'<div class="m-card"><div class="m-top">{int(r["순위"])}. {sec}{tag_new(sec)} '
            f'<span style="font-size:13px;opacity:.7">{r["점수"]:.0f}점 · {tag}</span></div>'
            f'<div class="m-sub">1주 {c(r["r1w"])} · 4주 {c(r["r4w"])} · 12주 {c(r["r12w"])}<br>'
            f'20주선 위 {r["breadth"]:.0f}% · 정배열 {r["aligned"]:.0f}% · 거래대금 {r["amt"]:.1f}배<br>'
            f'{lead}</div></div>', unsafe_allow_html=True)

    if custom:
        st.markdown('<div class="m-h">🧩 추가 제안 섹터</div>' + sugg_html(), unsafe_allow_html=True)

    def m_rows(df):
        return "".join(
            f'<div class="m-row"><span class="rk">{int(r["순위"])}</span>'
            f'<span class="nm">{sec}{tag_new(sec)} <span style="opacity:.6;font-weight:400">{r["점수"]:.0f}</span></span>'
            f'<span class="v">{c(r["r1w"])}</span><span class="v">{c(r["r4w"])}</span>'
            f'<span class="ch">{arrow(r["변화"])}</span></div>' for sec, r in df.iterrows())

    st.markdown('<div class="m-h">📋 섹터 순위 TOP 10</div>'
                '<div class="m-row" style="opacity:.6;font-size:12px"><span class="rk">#</span>'
                '<span class="nm">섹터 · 점수</span><span class="v">1주</span><span class="v">4주</span>'
                '<span class="ch">변화</span></div>' + m_rows(now.head(10)), unsafe_allow_html=True)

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

    st.markdown(f'<div class="m-h">🌡️ 섹터별 주간 수익률 (8주{", 상위 20" if MANY else ""})</div>',
                unsafe_allow_html=True)
    st.plotly_chart(heat_fig(8, mobile=True, limit=20), use_container_width=True, config={"displayModeBar": False})

    st.markdown('<div class="m-h">🔎 섹터별 종목</div>', unsafe_allow_html=True)
    msec = st.selectbox("섹터 선택", now.index.tolist(), key="m_sec", label_visibility="collapsed")
    st.markdown(stock_cards(msec), unsafe_allow_html=True)

# ───────────────────────── 📰 브리핑 (PDF 내용 그대로) ─────────────────────────
@st.cache_data(show_spinner=False)
def momentum_image(df):
    return fig_bytes(momentum_png(df))


@st.cache_data(show_spinner=False)
def heat_image(heat, order):
    return fig_bytes(heat_png(heat, list(order)))


def stock_table_html(sec):
    d = sector_stocks(res, sec)
    head = ('<table class="rk-t st-t"><colgroup><col style="width:8%"><col style="width:20%"><col style="width:12%">'
            '<col style="width:11%"><col style="width:9%"><col style="width:9%"><col style="width:9%">'
            '<col style="width:9%"><col style="width:7%"><col style="width:6%"></colgroup>'
            '<tr><th class="l">강도</th><th class="l">종목</th><th>시총(억)</th><th>현재가</th><th>등락</th>'
            '<th>1주</th><th>4주</th><th>12주</th><th>고점</th><th>거래</th></tr>')
    body = ""
    for _, r in d.iterrows():
        k = int(r["강도순위"])
        cls = {1: "g1", 2: "g2"}.get(k, "")
        mc = "-" if pd.isna(r["marcap"]) else f"{r['marcap']:,.0f}"
        pr = "-" if pd.isna(r["price"]) else f"{r['price']:,.0f}"
        body += (f'<tr class="{cls}"><td class="l">{ {1: "🥇", 2: "🥈"}.get(k, k) }</td><td class="l">{r["종목명"]}</td>'
                 f'<td>{mc}</td><td>{pr}</td><td>{c(r["chg"])}</td><td>{c(r["r1w"])}</td><td>{c(r["r4w"])}</td>'
                 f'<td>{c(r["r12w"])}</td><td>{c(r["dd52"], "{:.0f}%")}</td><td>{r["amt"]:.1f}배</td></tr>')
    return head + body + "</table>"


def _mini_table(head, rows, widths):
    cg = "".join(f'<col style="width:{w}%">' for w in widths)
    th = "".join(f'<th class="{"l" if i < 2 else ""}">{h}</th>' for i, h in enumerate(head))
    return (f'<table class="rk-t st-t" style="margin-top:6px"><colgroup>{cg}</colgroup><tr>{th}</tr>'
            + "".join(rows) + "</table>")


def _stock_line(icon, x, extra):
    pr = "" if pd.isna(x.get("price")) else f'{x["price"]:,.0f}원 '
    ch = "" if pd.isna(x.get("chg")) else c(x["chg"], "{:+.2f}%")
    return (f'<div class="m-st" style="padding:6px 2px"><div class="l1" style="font-size:14px">'
            f'<span>{icon} {x["종목명"]}</span><span>{pr}{ch}</span></div>'
            f'<div class="l2">{extra}</div></div>')


def top3_html(sec):
    """TOP 카드 안: 섹터 1·2·3위 종목 — 현재가 + 1·4·12·26·52주"""
    out = ""
    for _, x in sector_stocks(res, sec).head(3).iterrows():
        icon = {1: "🥇", 2: "🥈", 3: "🥉"}.get(int(x["강도순위"]), "")
        out += _stock_line(icon, x, " · ".join(f"{n} {c(x[k])}" for n, k in
                                              (("1주", "r1w"), ("4주", "r4w"), ("12주", "r12w"),
                                               ("26주", "r26w"), ("52주", "r52w"))))
    return f'<div style="margin-top:6px">{out}</div>'


def picks_html(d):
    """향후 주도 가능성 섹터의 예상 종목 5개"""
    if d is None or not len(d):
        return ""
    out = ""
    for i, (_, x) in enumerate(d.iterrows(), 1):
        flag = (" · 정배열" if x["aligned"] == True else " · 20주선↑" if x["above20"] == True else "")
        out += _stock_line(f"{i}.", x, f'1주 {c(x["r1w"])} · 4주 {c(x["r4w"])} · 12주 {c(x["r12w"])} · '
                                       f'거래대금 {x["amt"]:.1f}배{flag}')
    return f'<div style="margin-top:6px;font-size:12px;opacity:.75">예상 종목</div>{out}'


with tab_all:
    st.markdown(
        '<style>.st-t{font-size:12px}.st-t tr.g1 td{background:rgba(229,72,77,.13);font-weight:600}'
        '.st-t tr.g2 td{background:rgba(245,166,35,.13);font-weight:600}'
        '.st-t tr.sf td{border-top:1.5px solid rgba(128,128,128,.6)}'
        '.ov-h{font-size:17px;font-weight:700;margin:18px 0 6px;padding-bottom:4px;'
        'border-bottom:2px solid rgba(229,72,77,.6)}</style>', unsafe_allow_html=True)
    ix = " · ".join(f"{k} {v[0]:,.2f} {c(v[1], '{:+.2f}%')}" for k, v in idx.items())
    st.markdown(f'<div class="m-sub"><b>{res["last_day"]:%Y-%m-%d}</b> 마감 · 주봉 {base:%m/%d} · {ix}</div>',
                unsafe_allow_html=True)

    # 1. 주도섹터 TOP N
    st.markdown(f'<div class="ov-h">1. 이번 주 주도섹터 TOP {top_n}</div>', unsafe_allow_html=True)
    for sec, r, tag, lead in leaders_list():
        st.markdown(
            f'<div class="m-card"><div class="m-top">{int(r["순위"])}. {sec}{tag_new(sec)} '
            f'<span style="font-size:13px;opacity:.7">{r["점수"]:.0f}점 · {tag}</span></div>'
            f'<div class="m-sub">1일 {c(r["1일"])} · 1주 {c(r["r1w"])} · 4주 {c(r["r4w"])} · 12주 {c(r["r12w"])}<br>'
            f'20주선 위 {r["breadth"]:.0f}% · 정배열 {r["aligned"]:.0f}% · 거래대금 {r["amt"]:.1f}배</div>'
            + top3_html(sec) + '</div>', unsafe_allow_html=True)

    # 2. 전체 섹터 순위 10위까지
    st.markdown('<div class="ov-h">2. 전체 섹터 순위 (10위까지)</div>', unsafe_allow_html=True)
    st.markdown(ranking_html(10), unsafe_allow_html=True)

    # 3. 향후 주도 가능성 섹터
    ol = res.get("outlook", pd.DataFrame())
    st.markdown(f'<div class="ov-h">3. 향후 주도 가능성 섹터 {len(ol)}개</div>', unsafe_allow_html=True)
    if len(ol):
        for i, (sec, r) in enumerate(ol.iterrows(), 1):
            st.markdown(
                f'<div class="m-card" style="border-color:rgba(59,130,246,.5)"><div class="m-top">🔮 {i}. {sec} '
                f'<span style="font-size:13px;opacity:.7">가능성 {r["가능성"]:.0f}점 · 현재 {int(r["순위"])}위</span></div>'
                f'<div class="m-sub">근거: {r["근거"]}<br>1주 {c(r["r1w"])} · 4주 {c(r["r4w"])} · 12주 {c(r["r12w"])} · '
                f'20주선 위 {r["breadth"]:.0f}% · 거래대금 {r["amt"]:.1f}배</div>'
                + picks_html(res["outlook_stocks"].get(sec)) + '</div>', unsafe_allow_html=True)
        st.caption("현재 TOP을 뺀 섹터 중 ‘막 힘이 붙는’ 곳: 최근 상승 가속 25% · 20주선 위 비율 증가 25% · "
                   "거래대금 증가 20% · 4주간 순위 개선 15% · 1주 15%. 예상 종목 = 섹터 안에서 4주 30% · "
                   "거래대금 25% · 20주선 위 15% · 정배열 15% · 1주 15%")
    else:
        st.caption("데이터가 부족해 계산하지 못했습니다.")

    # 3. 모멘텀 지도
    st.markdown('<div class="ov-h">4. 모멘텀 지도</div>', unsafe_allow_html=True)
    st.image(momentum_image(now), use_container_width=True)
    st.caption("오른쪽 위 = 주도 · 왼쪽 위 = 초입 후보 · 오른쪽 아래 = 식는 중 · 원 크기 = 점수, 색 = 1주")

    # 4. 섹터별 세부 종목 1~3위 (섹터 10위까지)
    st.markdown('<div class="ov-h">5. 섹터별 세부 종목 1·2·3위 (섹터 10위까지)</div>', unsafe_allow_html=True)
    rows = ""
    for sec, r in now.head(10).iterrows():
        for j, (_, x) in enumerate(sector_stocks(res, sec).head(3).iterrows()):
            k = int(x["강도순위"])
            cls = ({1: "g1", 2: "g2"}.get(k, "") + (" sf" if j == 0 else "")).strip()
            name = (f'<b>{int(r["순위"])}. {sec}</b>' if j == 0 else "")
            pr = "-" if pd.isna(x["price"]) else f"{x['price']:,.0f}"
            mc = "-" if pd.isna(x["marcap"]) else f"{x['marcap']:,.0f}"
            rows += (f'<tr class="{cls}"><td class="l" style="white-space:normal">{name}</td>'
                     f'<td class="l">{ {1: "🥇", 2: "🥈", 3: "🥉"}.get(k, k) }</td><td class="l">{x["종목명"]}</td>'
                     f'<td>{mc}</td><td>{pr}</td><td>{c(x["chg"])}</td><td>{c(x["r1w"])}</td>'
                     f'<td>{c(x["r4w"])}</td><td>{c(x["dd52"], "{:.0f}%")}</td></tr>')
    st.markdown(
        '<table class="rk-t st-t"><colgroup><col style="width:20%"><col style="width:6%"><col style="width:20%">'
        '<col style="width:11%"><col style="width:10%"><col style="width:8%"><col style="width:8%">'
        '<col style="width:9%"><col style="width:8%"></colgroup>'
        '<tr><th class="l">섹터</th><th class="l"></th><th class="l">종목</th><th>시총(억)</th><th>현재가</th>'
        '<th>등락</th><th>1주</th><th>4주</th><th>고점</th></tr>' + rows + "</table>", unsafe_allow_html=True)
    st.caption("🥇🥈🥉 = 섹터 안 강도 1·2·3위 (1주 30% · 4주 40% · 12주 20% · 거래대금 10%) · 고점 = 52주 고점대비")

    # 5. 섹터별 주간 수익률
    n_heat = min(15, len(now))
    st.markdown(f'<div class="ov-h">6. 섹터별 주간 수익률 (상위 {n_heat}개 섹터)</div>', unsafe_allow_html=True)
    st.image(heat_image(res["heat"], tuple(now.index[:n_heat])), use_container_width=True)

    # 6. 주별 주도섹터 변화
    st.markdown('<div class="ov-h">7. 주별 주도섹터 변화</div>', unsafe_allow_html=True)
    lh = res["hist"].iloc[::-1]
    st.markdown(
        '<table class="rk-t" style="font-size:12px"><tr><th class="l" style="width:12%">주</th>'
        + "".join(f'<th class="l">{col}</th>' for col in lh.columns[1:]) + "</tr>"
        + "".join("<tr>" + f'<td class="l">{r["주"]}</td>'
                  + "".join(f'<td class="l">{str(r[col]).split(" (")[0]}</td>' for col in lh.columns[1:]) + "</tr>"
                  for _, r in lh.iterrows()) + "</table>", unsafe_allow_html=True)
    st.caption("같은 섹터가 2~3주 연속 상위에 남으면 주도섹터로 굳어지는 신호")

    if custom:
        st.markdown('<div class="ov-h">8. 추가 제안 섹터</div>' + sugg_html(), unsafe_allow_html=True)
        st.caption("후보 섹터를 기본 20개와 같은 잣대로 점수 매겨, TOP 진입권·10위권·급상승이면 제안합니다.")


# ───────────────────────── 📊 순위 추이 (최근 13주) ─────────────────────────
def bump_fig(hist, top, lead=None):
    """순위 추이: 현재 순위 안 = 순위별 색, 최근 4주 안 탈락 = 진한 회색, 그 전 = 옅은 회색"""
    import plotly.graph_objects as go
    from pdf_report import GRAY_OLD, GRAY_RECENT, RANK_COL, bump_groups, entered_top, streak
    fig = go.Figure()
    if hist is None or hist.empty:
        return fig
    xs = [f"{d:%m/%d}" for d in hist.index]
    last = len(xs) - 1
    cur, rec, old = bump_groups(hist)
    fig.add_vrect(x0=last - 3.5, x1=last + 0.5, fillcolor="#fff4e5", opacity=0.6, line_width=0, layer="below")
    for sec in old:
        y = hist[sec].tolist()
        on = [v == v for v in y]
        recent2m = any(on[-13:])   # 최근 3달(13주) 안에 순위에 있었으면 이름 표시
        text = [sec if recent2m and on[j] and (j == 0 or not on[j - 1]) else "" for j in range(len(y))]
        fig.add_trace(go.Scatter(x=xs, y=y, mode="lines+markers+text" if recent2m else "lines", text=text,
                                 textposition="top center", textfont=dict(size=10, color="#a8a8a8"),
                                 line=dict(color=GRAY_OLD, width=1.5), marker=dict(size=5, color=GRAY_OLD),
                                 connectgaps=False, hovertemplate=f"{sec}<br>%{{x}} · %{{y}}위<extra></extra>"))
    for sec in rec:
        y = hist[sec].tolist()
        j = max(i for i, v in enumerate(y) if v == v)
        mark = " ★TOP 진입" if lead is not None and entered_top(sec, hist, lead) else ""
        fig.add_trace(go.Scatter(x=xs, y=y, mode="lines+markers", line=dict(color=GRAY_RECENT, width=2),
                                 marker=dict(size=6, color=GRAY_RECENT), connectgaps=False,
                                 hovertemplate=f"{sec}<br>%{{x}} · %{{y}}위<extra></extra>"))
        fig.add_annotation(x=xs[j], y=y[j], text=f"{sec} ↓탈락{mark}", showarrow=False, xanchor="left",
                           yanchor="top", xshift=4, yshift=-4, font=dict(size=10, color="#777"))
    for sec in cur:
        y = hist[sec].tolist()
        r = int(y[-1])
        col = RANK_COL.get(r, "#444")
        n = streak(y)
        tag = "신규" if n == 1 else f"{n}주 연속"
        star = " ★" if lead is not None and entered_top(sec, hist, lead) else ""
        fig.add_trace(go.Scatter(x=xs, y=y, mode="lines+markers", line=dict(color=col, width=4),
                                 marker=dict(size=10, color=col, line=dict(color="white", width=1.5)),
                                 connectgaps=False, hovertemplate=f"{sec}<br>%{{x}} · %{{y}}위<extra></extra>"))
        fig.add_annotation(x=xs[-1], y=r, text=f"<b>{r}위 {sec}</b> ({tag}){star}", showarrow=False,
                           xanchor="left", xshift=10, font=dict(size=12, color=col))
    fig.update_yaxes(range=[top + 0.6, 0.4], tickvals=list(range(1, top + 1)),
                     ticktext=[f"{i}위" for i in range(1, top + 1)], gridcolor="rgba(128,128,128,.15)")
    fig.update_xaxes(type="category", showgrid=False)
    fig.update_layout(height=440, margin=dict(l=6, r=170, t=10, b=6), showlegend=False, dragmode=False,
                      hovermode="closest")
    return fig


with tab_rk:
    lh, oh = res.get("lead_hist"), res.get("outlook_hist")
    if lh is None or lh.empty:
        st.info("순위 추이를 그릴 데이터가 부족합니다.")
    else:
        st.markdown(f'<div class="ov-h">주도섹터 TOP {top_n} — 최근 {len(lh)}주 ({lh.index[0]:%m/%d} → '
                    f'{lh.index[-1]:%m/%d})</div>', unsafe_allow_html=True)
        st.plotly_chart(bump_fig(lh, top_n), use_container_width=True, config={"displayModeBar": False})
        st.caption("🔴1위 🟠2위 🔵3위 🟢4위 🟣5위 = 지금 TOP 안 · 진한 회색 = 최근 4주 안에 탈락 · "
                   "옅은 회색 = 그 전에 탈락 (이름 표시) · 주황 배경 = 최근 4주")
        st.markdown(f'<div class="ov-h">향후 주도 가능성 {top_n} — 최근 {len(oh)}주</div>', unsafe_allow_html=True)
        st.plotly_chart(bump_fig(oh, top_n, lead=lh), use_container_width=True, config={"displayModeBar": False})
        st.caption("색 = 지금 후보 · 회색 = 후보에서 빠짐 · ★TOP 진입 = 후보였다가 실제 TOP에 든 섹터 "
                   "(예측이 맞은 것)")
        with st.expander("주별 순위 표로 보기"):
            def table(h):
                rows = []
                for d, r in h.iterrows():
                    r = r.dropna().sort_values()
                    rows.append({"주": f"{d:%m/%d}", **{f"{int(v)}위": k for k, v in r.items()}})
                return pd.DataFrame(rows)
            st.dataframe(table(lh), hide_index=True, use_container_width=True)
            st.dataframe(table(oh), hide_index=True, use_container_width=True)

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
            "marcap": st.column_config.NumberColumn("시총(억)", format="localized"),
            "price": st.column_config.NumberColumn("현재가", format="localized"),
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
    st.subheader(f"섹터별 주간 수익률 ({weighting})")
    st.plotly_chart(heat_fig(weeks), use_container_width=True)
    st.subheader("주별 주도섹터 변화")
    st.dataframe(res["hist"], hide_index=True, use_container_width=True)
    st.caption("같은 섹터가 2~3주 연속 상위에 남으면 주도섹터로 굳어지는 신호로 봅니다.")

# ───────────────────────── 🧩 추가 제안 ─────────────────────────
@st.cache_data(ttl=60 * 60 * 6, show_spinner=False)
def find_missing(covered, min_cap_m):
    uni = missing_universe(load_listing(), covered, min_cap=min_cap_m)
    cl, _ = load_prices(tuple(sorted(uni["code"])), (date.today() - timedelta(days=60)).isoformat())
    ind = data.krx_industry()
    return uni, cl, ind


with tab_sg:
    if not custom:
        st.info("‘내 섹터표’ 모드에서 쓰는 기능입니다.")
    else:
        st.subheader("① 후보 섹터 점검")
        st.caption(f"기본 {len(now)}개 + 후보 {cand_members['섹터'].nunique() if len(cand_members) else 0}개를 "
                   "같은 잣대로 점수 매긴 통합 순위. 🧩 = 추가 제안 (TOP 진입권 · 10위권 · 급상승 ▲8 이상)")
        if len(sugg):
            sv = sugg.reset_index().rename(columns={"index": "후보 섹터"})
            sv["표시"] = sv["제안"].map({True: "🧩", False: ""})
            st.dataframe(
                sv[["표시", "후보 섹터", "순위", "점수", "변화", "r1w", "r4w", "breadth", "amt", "이유", "강세종목"]],
                hide_index=True, use_container_width=True,
                column_config={
                    "표시": st.column_config.TextColumn("", width="small"),
                    "순위": st.column_config.NumberColumn("통합순위"),
                    "점수": st.column_config.NumberColumn(format="%.0f"),
                    "변화": st.column_config.NumberColumn("순위변화", format="%+d"),
                    "r1w": st.column_config.NumberColumn("1주", format="%.1f%%"),
                    "r4w": st.column_config.NumberColumn("4주", format="%.1f%%"),
                    "breadth": st.column_config.NumberColumn("20주선 위", format="%.0f%%"),
                    "amt": st.column_config.NumberColumn("거래대금", format="%.1f배"),
                })
            pick = st.multiselect("기본 섹터표로 옮길 후보 섹터", sugg.index.tolist(), default=[])
            if st.button("선택한 섹터를 기본 섹터표에 추가") and pick:
                rows = st.session_state.cands[st.session_state.cands["섹터"].isin(pick)]
                st.session_state.sectors = pd.concat([st.session_state.sectors, rows], ignore_index=True)
                st.session_state.cands = st.session_state.cands[~st.session_state.cands["섹터"].isin(pick)]
                st.rerun()

        st.divider()
        st.subheader("② 분류 밖 급등 종목")
        st.caption("기본·후보 섹터 어디에도 없는 종목 중 최근 5거래일 상승률 상위. "
                   "최근 60거래일 주가가 가장 비슷하게 움직인 섹터를 제안합니다 (주가 동조 0.55 이상이면 "
                   "리포트 때 자동 편입). 코스닥 소속부(기술성장기업부 등)는 업종으로 쓰지 않습니다.")
        mc = st.select_slider("대상 최소 시총(억)", [1000, 2000, 3000, 5000, 10000], value=3000, key="mc_missing")
        if st.button("분류 밖 급등 종목 찾기", type="primary"):
            st.session_state.find_missing = True
        if st.session_state.get("find_missing"):
            covered = tuple(sorted(set(members["code"]) | set(cand_members.get("code", []))))
            with st.spinner("시장 전체에서 찾는 중… (1~2분)"):
                uni, cl, ind = find_missing(covered, mc)
            combo = pd.concat([members, cand_members], ignore_index=True)
            ms = missing_stocks(uni, cl, ind, combo, top=20, sector_close=close)
            if ms.empty:
                st.warning("시총 정보를 받지 못해 찾을 수 없습니다 (상장목록 출처 확인 필요).")
            else:
                st.dataframe(ms[["name", "marcap", "price", "chg", "r5d", "r20d", "제안섹터", "근거", "업종"]],
                             hide_index=True, use_container_width=True,
                             column_config={
                                 "name": "종목명",
                                 "marcap": st.column_config.NumberColumn("시총(억)", format="localized"),
                                 "price": st.column_config.NumberColumn("현재가", format="localized"),
                                 "chg": st.column_config.NumberColumn("1일", format="%+.1f%%"),
                                 "r5d": st.column_config.NumberColumn("5일", format="%+.1f%%"),
                                 "r20d": st.column_config.NumberColumn("20일", format="%+.1f%%"),
                             })
                add = st.multiselect("섹터표에 넣을 종목", ms["name"].tolist())
                secs = sorted(set(st.session_state.sectors["섹터"]))
                target = st.selectbox("넣을 섹터", secs + ["(새 섹터 이름 입력)"])
                if target == "(새 섹터 이름 입력)":
                    target = st.text_input("새 섹터 이름")
                if st.button("선택 종목 추가") and add and target:
                    new = pd.DataFrame({"섹터": target, "종목명": add})
                    st.session_state.sectors = pd.concat([st.session_state.sectors, new], ignore_index=True)
                    st.success(f"{target}에 {len(add)}개 추가 — ‘섹터 편집’에서 sectors.csv를 받아 GitHub에 올리세요.")

# ───────────────────────── 📄 PDF ─────────────────────────
with tab_pdf:
    st.write("‘📰 브리핑’ 탭과 같은 내용(주도섹터 TOP · 섹터 순위 10위 · 향후 주도 가능성 섹터 · 모멘텀 지도 · "
             "섹터별 1·2·3위 종목 · 주간 수익률 · 주별 주도섹터 변화 · 추가 제안)을 A4 PDF로 만들고, "
             "마지막 가로 페이지에 ‘📊 순위 추이’(최근 13주) 그래프를 넣습니다.")
    if st.button("PDF 만들기", type="primary"):
        with st.spinner("PDF 만드는 중…"):
            st.session_state.pdf = build_pdf(res, idx, note=f"{weighting} · 현재가 {pd.Timestamp.now(tz='Asia/Seoul'):%H:%M}",
                                             sugg=sugg_on if custom else None)
            st.session_state.pdf_name = f"주도섹터_{res['last_day']:%Y%m%d}.pdf"
    if st.session_state.get("pdf"):
        st.download_button("⬇️ PDF 받기", st.session_state.pdf, st.session_state.pdf_name,
                           "application/pdf", use_container_width=True)

# ───────────────────────── 4. 섹터 편집 ─────────────────────────
with tab4:
    st.write("‘내 섹터표’ 모드에서 쓰는 분류입니다. 섹터와 종목명을 고치거나 행을 추가하세요. "
             "종목명은 상장 이름 그대로 (띄어쓰기는 무시).")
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

    st.divider()
    st.subheader("후보 섹터표 (추가 제안 점검용)")
    edc = st.data_editor(st.session_state.cands, num_rows="dynamic", use_container_width=True,
                         height=360, key="cand_editor")
    d1, d2 = st.columns(2)
    if d1.button("후보 적용"):
        st.session_state.cands = edc.dropna(how="all"); st.rerun()
    d2.download_button("candidates.csv 받기", edc.to_csv(index=False).encode("utf-8-sig"),
                       "candidates.csv", "text/csv")
