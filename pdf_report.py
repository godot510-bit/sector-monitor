"""주도섹터 모니터 — PDF 리포트 (reportlab + matplotlib)

한글 글꼴: 나눔고딕(fonts-nanum). 스트림릿은 packages.txt, GitHub Actions는 apt로 설치.
"""
import io
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle  # noqa: E402
from reportlab.lib.units import mm  # noqa: E402
from reportlab.pdfbase import pdfmetrics  # noqa: E402
from reportlab.pdfbase.ttfonts import TTFont  # noqa: E402
from reportlab.lib.pagesizes import landscape  # noqa: E402
from reportlab.platypus import (BaseDocTemplate, Frame, NextPageTemplate, PageTemplate,  # noqa: E402
                                Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate,  # noqa: E402
                                Spacer, Table, TableStyle)

from sector_analysis import sector_stocks  # noqa: E402

UP, DN = colors.HexColor("#d93036"), colors.HexColor("#2563eb")
GOLD, SILVER = colors.HexColor("#fde7e7"), colors.HexColor("#fff2dc")
GRID = colors.HexColor("#d0d0d0")
HEAD = colors.HexColor("#f1f3f5")

FONT_CANDIDATES = [
    ("/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf", None),
    ("C:/Windows/Fonts/malgun.ttf", "C:/Windows/Fonts/malgunbd.ttf", None),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", None, 0),
]
_FONT = None


def _fonts():
    """(본문, 굵게) 글꼴 이름 — 한 번만 등록"""
    global _FONT
    if _FONT:
        return _FONT
    for reg, bold, idx in FONT_CANDIDATES:
        if os.path.exists(reg):
            kw = {"subfontIndex": idx} if idx is not None else {}
            pdfmetrics.registerFont(TTFont("KR", reg, **kw))
            if bold and os.path.exists(bold):
                pdfmetrics.registerFont(TTFont("KRB", bold))
            else:
                pdfmetrics.registerFont(TTFont("KRB", reg, **kw))
            font_manager.fontManager.addfont(reg)
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=reg).get_name()
            plt.rcParams["axes.unicode_minus"] = False
            _FONT = ("KR", "KRB")
            return _FONT
    _FONT = ("Helvetica", "Helvetica-Bold")   # 한글 글꼴이 없으면 글자가 깨짐
    return _FONT


def _styles():
    f, fb = _fonts()
    return {
        "title": ParagraphStyle("t", fontName=fb, fontSize=17, leading=22, spaceAfter=2),
        "sub": ParagraphStyle("s", fontName=f, fontSize=9, leading=13, textColor=colors.HexColor("#555555")),
        "h": ParagraphStyle("h", fontName=fb, fontSize=12.5, leading=17, spaceBefore=10, spaceAfter=5),
        "h2": ParagraphStyle("h2", fontName=fb, fontSize=10.5, leading=14, spaceBefore=8, spaceAfter=3),
        "body": ParagraphStyle("b", fontName=f, fontSize=9, leading=13.5),
        "cell": ParagraphStyle("c", fontName=fb, fontSize=8, leading=10),
        "small": ParagraphStyle("sm", fontName=f, fontSize=7.5, leading=10, textColor=colors.HexColor("#666666")),
    }


def _p(v, fmt="{:+.1f}%"):
    return "-" if pd.isna(v) else fmt.format(v)


def _clr(v):
    if pd.isna(v) or v == 0:
        return '<font color="#333333">'
    return '<font color="#d93036">' if v > 0 else '<font color="#2563eb">'


def _cp(v, fmt="{:+.1f}%"):
    return f"{_clr(v)}{_p(v, fmt)}</font>"


def _table(rows, widths, num_cols=(), color_cols=(), font_size=8, row_bg=None):
    f, fb = _fonts()
    t = Table(rows, colWidths=widths, repeatRows=1)
    st = [
        ("FONTNAME", (0, 0), (-1, -1), f), ("FONTNAME", (0, 0), (-1, 0), fb),
        ("FONTSIZE", (0, 0), (-1, -1), font_size),
        ("BACKGROUND", (0, 0), (-1, 0), HEAD),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#999999")),
        ("LINEBELOW", (0, 1), (-1, -1), 0.25, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    for c in num_cols:
        st.append(("ALIGN", (c, 0), (c, -1), "RIGHT"))
    for r in range(1, len(rows)):
        for c in color_cols:
            txt = str(rows[r][c])
            if txt.startswith("+") or txt.startswith("▲"):
                st.append(("TEXTCOLOR", (c, r), (c, r), UP))
            elif txt.startswith("-") and txt != "-" or txt.startswith("▼"):
                st.append(("TEXTCOLOR", (c, r), (c, r), DN))
        if row_bg and row_bg.get(r):
            st.append(("BACKGROUND", (0, r), (-1, r), row_bg[r]))
    t.setStyle(TableStyle(st))
    return t


def _img(fig, width_mm):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=170, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    w, h = fig.get_size_inches()
    return Image(buf, width=width_mm * mm, height=width_mm * mm * h / w)


def fig_bytes(fig, dpi=150) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def momentum_png(now):
    _fonts()
    fig, ax = plt.subplots(figsize=(7.2, 5.0))
    x, y, c = now["r12w"], now["r4w"], now["r1w"]
    lim = max(abs(c.min()), abs(c.max()), 1)
    sc = ax.scatter(x, y, s=now["점수"].clip(lower=5) * 6, c=c, cmap="RdBu_r", vmin=-lim, vmax=lim,
                    edgecolors="#444444", linewidths=0.5, alpha=0.9)
    for sec, r in now[now["순위"] <= 15].iterrows():
        ax.annotate(sec, (r["r12w"], r["r4w"]), fontsize=8, ha="center", va="bottom",
                    xytext=(0, 6), textcoords="offset points")
    ax.axhline(0, ls=":", c="#888888", lw=0.8); ax.axvline(0, ls=":", c="#888888", lw=0.8)
    ax.set_xlabel("12주 수익률(%)", fontsize=9); ax.set_ylabel("4주 수익률(%)", fontsize=9)
    ax.tick_params(labelsize=8)
    cb = fig.colorbar(sc, ax=ax, shrink=0.8); cb.set_label("1주(%)", fontsize=8); cb.ax.tick_params(labelsize=7)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    return fig


def heat_png(heat, order):
    _fonts()
    h = heat[[s for s in order if s in heat.columns]].T
    fig, ax = plt.subplots(figsize=(7.2, 0.27 * len(h) + 0.9))
    lim = max(np.nanmax(np.abs(h.values)), 1)
    ax.imshow(h.values, cmap="RdBu_r", vmin=-lim, vmax=lim, aspect="auto")
    ax.set_yticks(range(len(h))); ax.set_yticklabels(h.index, fontsize=8)
    ax.set_xticks(range(h.shape[1])); ax.set_xticklabels([d.strftime("%m/%d") for d in h.columns], fontsize=7.5)
    ax.xaxis.tick_top()
    for i in range(h.shape[0]):
        for j in range(h.shape[1]):
            v = h.values[i, j]
            if not np.isnan(v):
                ax.text(j, i, f"{v:.1f}", ha="center", va="center", fontsize=6.5,
                        color="white" if abs(v) > lim * 0.6 else "#222222")
    for s in ax.spines.values():
        s.set_visible(False)
    return fig


PALETTE = ["#e5484d", "#3b82f6", "#f5a623", "#30a46c", "#8e4ec6", "#0091ff", "#e93d82", "#12a594",
           "#ad7f58", "#6e56cf", "#ff8b3e", "#3e63dd", "#7d8a00", "#d6409f", "#0d74ce", "#9a6700",
           "#2b9a66", "#c2298a", "#5b5bd6", "#a35829"]


RANK_COL = {1: "#d62728", 2: "#ff7f0e", 3: "#1f77b4", 4: "#2ca02c", 5: "#9467bd"}
GRAY_RECENT, GRAY_OLD = "#9e9e9e", "#d4d4d4"


def bump_groups(hist, recent_weeks=4):
    """현재 순위 안(cur) · 최근 4주 안에 탈락(rec) · 그 전에 탈락(old)"""
    cur, rec, old = [], [], []
    for sec in hist.columns:
        y = hist[sec].astype(float).values
        if not np.isnan(y[-1]):
            cur.append(sec)
        elif np.any(~np.isnan(y[-recent_weeks:])):
            rec.append(sec)
        else:
            old.append(sec)
    return sorted(cur, key=lambda s: hist[s].iloc[-1]), rec, old


def streak(y):
    n = 0
    for v in reversed(list(y)):
        if v != v:   # NaN
            break
        n += 1
    return n


def entered_top(sec, hist, lead):
    """향후 후보로 처음 나온 뒤, 실제 TOP 안에 든 적이 있는가"""
    if lead is None or lead.empty or sec not in lead.columns:
        return False
    first = hist[sec].first_valid_index()
    return bool(lead.loc[lead.index >= first, sec].notna().any())


def bump_png(hist, top=5, title="", lead=None, recent_weeks=4, label_weeks=13):
    """주간 순위 추이: 현재 순위 안 = 순위별 색(1위 빨강·2위 주황…), 최근 4주 안 탈락 = 진한 회색, 그 전 = 옅은 회색"""
    _fonts()
    fig, ax = plt.subplots(figsize=(12, 4.0))
    if hist is None or hist.empty:
        ax.text(0.5, 0.5, "데이터 없음", ha="center", va="center", transform=ax.transAxes)
        ax.axis("off")
        return fig
    x = np.arange(len(hist))
    last = len(hist) - 1
    ax.axvspan(last - recent_weeks + 0.5, last + 0.5, color="#fff4e5", zorder=0)
    ax.text(last - recent_weeks / 2 + 0.5, top + 0.5, "최근 4주", ha="center", fontsize=8, color="#b26a00")
    cur, rec, old = bump_groups(hist, recent_weeks)
    for sec in old:
        y = hist[sec].astype(float).values
        ax.plot(x, y, "-", color=GRAY_OLD, lw=1.2, zorder=1)
        # 최근 3달(13주) 안에 순위에 있었던 섹터는 처음처럼 구간마다 이름 표시
        on = ~np.isnan(y)
        if on[-label_weeks:].any():
            ax.plot(x, y, "o", color=GRAY_OLD, ms=4, zorder=1)
            for j in range(len(y)):
                if on[j] and (j == 0 or not on[j - 1]):
                    ax.annotate(sec, (x[j], y[j]), xytext=(-4, 6), textcoords="offset points",
                                fontsize=7, color="#a8a8a8", ha="left" if j == 0 else "right")
    for sec in rec:
        y = hist[sec].astype(float).values
        ax.plot(x, y, "-o", color=GRAY_RECENT, lw=1.8, ms=4, zorder=2)
        j = max(i for i in range(len(y)) if not np.isnan(y[i]))
        ax.annotate(f"{sec} ↓탈락", (x[j], y[j]), xytext=(5, -10), textcoords="offset points",
                    fontsize=7.5, color="#777777")
    for sec in cur:
        y = hist[sec].astype(float).values
        r = int(y[-1])
        col = RANK_COL.get(r, "#444444")
        ax.plot(x, y, "-o", color=col, lw=3.2, ms=7.5, markeredgecolor="white", markeredgewidth=1.2, zorder=4)
        n = streak(y)
        tag = "신규" if n == 1 else f"{n}주 연속"
        star = " ★TOP 진입" if lead is not None and entered_top(sec, hist, lead) else ""
        ax.annotate(f"{r}위 {sec}  ({tag}){star}", (x[-1], y[-1]), xytext=(10, -3), textcoords="offset points",
                    fontsize=9.5, color=col, fontweight="bold")
    if lead is not None:   # 후보였다가 TOP에 들어간 뒤 후보에서 빠진 섹터도 표시
        for sec in rec:
            if entered_top(sec, hist, lead):
                y = hist[sec].astype(float).values
                j = max(i for i in range(len(y)) if not np.isnan(y[i]))
                ax.annotate("★TOP 진입", (x[j], y[j]), xytext=(5, 4), textcoords="offset points",
                            fontsize=7.5, color="#d62728", fontweight="bold")
    ax.set_ylim(top + 0.7, 0.4)
    ax.set_yticks(range(1, top + 1))
    ax.set_yticklabels([f"{i}위" for i in range(1, top + 1)], fontsize=9)
    ax.set_xticks(x)
    ax.set_xticklabels([f"{d:%m/%d}" for d in hist.index], fontsize=8.5)
    ax.set_xlim(-0.5, last + 3.4)
    ax.grid(axis="y", color="#eeeeee", lw=0.8)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    if title:
        ax.set_title(title, fontsize=11, loc="left", fontweight="bold")
    return fig


def build_pdf(res, idx=None, note="", sugg=None, missing=None) -> bytes:
    S = _styles()
    now, top_n = res["now"], res["top_n"]
    recent = res.get("recent", {})
    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm,
                          topMargin=12 * mm, bottomMargin=12 * mm,
                          title=res.get("title", "주도섹터 모니터"), author="주도섹터 모니터")
    LW, LH = landscape(A4)
    W = (A4[0] - 24 * mm) / mm   # 본문 폭(mm)
    E = []

    E.append(Paragraph(res.get("title", "주도섹터 모니터"), S["title"]))
    PF = res.get("price_fmt", "{:,.0f}")
    sub = f"{res['last_day']:%Y-%m-%d} 마감 · 주봉 기준 {res['base']:%m/%d}"
    if idx:
        sub += " · " + " · ".join(f"{k} {v[0]:,.2f} ({v[1]:+.2f}%)" for k, v in idx.items())
    if note:
        sub += f" · {note}"
    E.append(Paragraph(sub, S["sub"]))

    # 1. TOP N
    E.append(Paragraph(f"1. 주도섹터 TOP {top_n}", S["h"]))
    for sec, r in now.head(top_n).iterrows():
        p = r["전주순위"]
        tag = "신규 진입" if pd.notna(p) and p > top_n else (f"전주 {int(p)}위" if pd.notna(p) else "")
        best = sector_stocks(res, sec).sort_values("강도순위").head(2)
        lead = " · ".join(f"<b>{'①②'[int(x['강도순위']) - 1]} {x['종목명']}</b> 4주 {_cp(x['r4w'])}"
                          for _, x in best.iterrows())
        E.append(Paragraph(
            f"<b>{int(r['순위'])}. {sec}</b>{' <font color=\'#e8a33d\'>[추가]</font>' if sec in recent else ''}  "
            f"<font color='#666666'>{r['점수']:.0f}점 · {tag}</font><br/>"
            f"1일 {_cp(r['1일'])} · 1주 {_cp(r['r1w'])} · 4주 {_cp(r['r4w'])} · 12주 {_cp(r['r12w'])} · "
            f"20주선 위 {r['breadth']:.0f}% · 정배열 {r['aligned']:.0f}% · 거래대금 {r['amt']:.1f}배", S["body"]))
        t3 = sector_stocks(res, sec).head(3)
        rows = [["강도", "종목", "1주", "4주", "12주", "26주", "52주"]]
        bg = {}
        for _, x in t3.iterrows():
            k = int(x["강도순위"])
            rows.append([f"{k}위", x["종목명"]] + [_p(x[c]) for c in ("r1w", "r4w", "r12w", "r26w", "r52w")])
            if k in (1, 2):
                bg[len(rows) - 1] = GOLD if k == 1 else SILVER
        tw = [10, 34, 16, 16, 16, 16, 16]
        E.append(Spacer(1, 2))
        E.append(_table(rows, [w * W * 0.8 / sum(tw) * mm for w in tw], num_cols=range(2, 7),
                        color_cols=(2, 3, 4, 5, 6), font_size=7.5, row_bg=bg))
        E.append(Spacer(1, 6))

    # 2. 섹터 순위 TOP 10
    E.append(Paragraph("2. 전체 섹터 순위 (10위까지)", S["h"]))
    rows = [["#", "섹터", "점수", "변화", "1일", "1주", "4주", "12주", "20주↑", "정배열", "고점대비", "거래대금"]]
    for sec, r in now.head(10).iterrows():
        ch = r["변화"]
        rows.append([int(r["순위"]), sec + (" (추가)" if sec in recent else ""), f"{r['점수']:.0f}",
                     "" if pd.isna(ch) or ch == 0 else (f"▲{int(ch)}" if ch > 0 else f"▼{int(-ch)}"),
                     _p(r["1일"]), _p(r["r1w"]), _p(r["r4w"]), _p(r["r12w"]),
                     f"{r['breadth']:.0f}%", f"{r['aligned']:.0f}%", _p(r["dd52"], "{:.0f}%"), f"{r['amt']:.1f}배"])
    wd = [7, 30, 11, 11, 14, 14, 14, 15, 13, 13, 16, 15]
    wd = [w * W / sum(wd) * mm for w in wd]
    bg = {i: GOLD for i in range(1, top_n + 1)}
    E.append(_table(rows, wd, num_cols=range(2, 12), color_cols=(3, 4, 5, 6, 7, 10), row_bg=bg))

    # 3. 향후 주도 가능성 섹터
    ol = res.get("outlook")
    if ol is not None and len(ol):
        E.append(PageBreak())
        E.append(Paragraph(f"3. 향후 주도 가능성 섹터 {len(ol)}개", S["h"]))
        E.append(Paragraph("현재 TOP을 뺀 섹터 중 '막 힘이 붙는' 곳 — 최근 상승 가속 25% · 20주선 위 비율 증가 25% · "
                           "거래대금 증가 20% · 4주간 순위 개선 15% · 1주 15%", S["small"]))
        pw = [6, 30, 16, 13, 13, 14, 14, 14]
        for i, (sec, r) in enumerate(ol.iterrows(), 1):
            E.append(Paragraph(
                f"<b>{i}. {sec}</b>  <font color='#666666' size='8.5'>가능성 {r['가능성']:.0f}점 · 현재 {int(r['순위'])}위 · "
                f"근거: {r['근거']}</font><br/><font size='8.5'>1주 {_cp(r['r1w'])} · 4주 {_cp(r['r4w'])} · "
                f"12주 {_cp(r['r12w'])} · 20주선 위 {r['breadth']:.0f}% · 거래대금 {r['amt']:.1f}배</font>", S["body"]))
            d = res["outlook_stocks"].get(sec)
            if d is not None and len(d):
                rows = [["", "예상 종목", "현재가", "1주", "4주", "12주", "거래대금", "추세"]]
                for j, (_, x) in enumerate(d.iterrows(), 1):
                    rows.append([j, x["종목명"], _p(x.get("price"), PF), _p(x["r1w"]), _p(x["r4w"]),
                                 _p(x["r12w"]), _p(x["amt"], "{:.1f}배"),
                                 "정배열" if x["aligned"] == True else ("20주↑" if x["above20"] == True else "")])
                E.append(Spacer(1, 2))
                E.append(_table(rows, [w * W * 0.9 / sum(pw) * mm for w in pw], num_cols=range(2, 7),
                                color_cols=(3, 4, 5), font_size=7.5))
            E.append(Spacer(1, 6))

    # 4. 모멘텀 지도
    E.append(PageBreak())
    E.append(Paragraph("4. 모멘텀 지도", S["h"]))
    E.append(_img(momentum_png(now), W * 0.92))
    E.append(Paragraph("오른쪽 위 = 주도 · 왼쪽 위 = 바닥에서 돌아선 초입 후보 · 오른쪽 아래 = 식는 중 · "
                       "원 크기 = 점수, 색 = 1주 수익률 · 이름은 상위 15개만", S["small"]))

    # 4. 섹터별 세부 종목 1~3위 (상위 10개 섹터)
    E.append(PageBreak())
    E.append(Paragraph("5. 섹터별 세부 종목 1·2·3위 (섹터 10위까지)", S["h"]))
    E.append(Paragraph("강도 = 섹터 안에서 1주 30% · 4주 40% · 12주 20% · 거래대금 10% 순위 점수. "
                       "<font color='#d93036'>■</font> 1위  <font color='#e8a33d'>■</font> 2위", S["small"]))
    E.append(Spacer(1, 3))
    head = ["섹터", "강도", "종목명", "시총(억)", "현재가", "등락", "1주", "4주", "12주", "고점대비", "거래대금"]
    sw = [28, 8, 25, 15, 13, 12, 12, 12, 13, 13, 12]
    sw = [w * W / sum(sw) * mm for w in sw]
    rows, bg, spans = [head], {}, []
    for sec, r in now.head(10).iterrows():
        d = sector_stocks(res, sec).head(3)
        first = len(rows)
        for j, (_, x) in enumerate(d.iterrows()):
            k = int(x["강도순위"])
            rows.append([
                Paragraph(f"<b>{int(r['순위'])}. {sec}</b>", S["cell"]) if j == 0 else "", f"{k}위", x["종목명"],
                _p(x.get("marcap"), "{:,.0f}"), _p(x.get("price"), PF), _p(x.get("chg"), "{:+.1f}%"),
                _p(x["r1w"]), _p(x["r4w"]), _p(x["r12w"]), _p(x["dd52"], "{:.0f}%"), _p(x["amt"], "{:.1f}배")])
            if k in (1, 2):
                bg[len(rows) - 1] = GOLD if k == 1 else SILVER
        if len(rows) - 1 > first:
            spans.append((first, len(rows) - 1))
    t = _table(rows, sw, num_cols=range(3, 11), color_cols=(5, 6, 7, 8, 9), font_size=8, row_bg=bg)
    extra = []
    for r0, r1 in spans:
        extra += [("SPAN", (0, r0), (0, r1)), ("VALIGN", (0, r0), (0, r1), "MIDDLE"),
                  ("BACKGROUND", (0, r0), (0, r1), colors.white), ("FONTNAME", (0, r0), (0, r1), _fonts()[1]),
                  ("LINEABOVE", (0, r0), (-1, r0), 0.8, colors.HexColor("#888888"))]
    t.setStyle(TableStyle(extra))
    E.append(t)

    # 5. 섹터별 주간 수익률
    E.append(PageBreak())
    n_heat = min(15, len(now))
    E.append(Paragraph(f"6. 섹터별 주간 수익률 (%, 상위 {n_heat}개 섹터)", S["h"]))
    E.append(_img(heat_png(res["heat"], now.index.tolist()[:n_heat]), W))

    # 6. 주별 주도섹터 변화
    hist = res["hist"]
    if len(hist):
        E.append(Paragraph("7. 주별 주도섹터 변화", S["h"]))
        hr = [list(hist.columns)] + hist.iloc[::-1].astype(str).values.tolist()
        hw = [14] + [(W - 14) / (len(hist.columns) - 1)] * (len(hist.columns) - 1)
        E.append(_table(hr, [w * mm for w in hw], font_size=7.5))
        E.append(Paragraph("같은 섹터가 2~3주 연속 상위에 남으면 주도섹터로 굳어지는 신호", S["small"]))

    # 7. 추가 제안 섹터 / 분류 밖 급등 종목
    if sugg is not None:
        E.append(Paragraph("8. 추가 제안 섹터 (기본 섹터로 자동 편입)", S["h"]))
        if len(sugg):
            rows = [["후보 섹터", "이유", "통합순위", "1주", "4주", "20주↑", "거래대금", "강세 종목"]]
            for sec, r in sugg.iterrows():
                rows.append([sec, r["이유"], f"{int(r['순위'])}/{int(r['통합수'])}", _p(r["r1w"]), _p(r["r4w"]),
                             f"{r['breadth']:.0f}%", f"{r['amt']:.1f}배", Paragraph(str(r["강세종목"]), S["small"])])
            ww = [22, 22, 15, 13, 13, 12, 14, 55]
            E.append(_table(rows, [w * W / sum(ww) * mm for w in ww], num_cols=range(2, 7), color_cols=(3, 4)))
        else:
            E.append(Paragraph("이번 주는 기본 섹터를 넘어서는 후보 섹터가 없습니다.", S["body"]))
    if missing is not None and len(missing):
        E.append(Paragraph("9. 분류 밖 급등 종목 (최근 5거래일)", S["h"]))
        rows = [["종목명", "시총(억)", "현재가", "1일", "5일", "20일", "거래소 업종", "제안 섹터"]]
        for _, x in missing.iterrows():
            rows.append([x["name"], _p(x["marcap"], "{:,.0f}"), _p(x["price"], PF), _p(x["chg"]),
                         _p(x["r5d"]), _p(x["r20d"]), Paragraph(str(x["업종"]), S["small"]), x["제안섹터"]])
        ww = [24, 15, 13, 11, 11, 11, 40, 22]
        E.append(_table(rows, [w * W / sum(ww) * mm for w in ww], num_cols=range(1, 6), color_cols=(3, 4, 5)))

    # 마지막: 가로 페이지 — 주간 순위 추이 (최근 13주)
    lh, oh = res.get("lead_hist"), res.get("outlook_hist")
    if lh is not None and len(lh):
        E.append(NextPageTemplate("land"))
        E.append(PageBreak())
        LWmm = (LW - 24 * mm) / mm
        E.append(Paragraph(f"주간 순위 추이 — 최근 {len(lh)}주 ({lh.index[0]:%m/%d} → {lh.index[-1]:%m/%d})", S["h"]))
        E.append(_img(bump_png(lh, top_n, f"주도섹터 TOP {top_n}"), LWmm * 0.86))
        if oh is not None and len(oh):
            E.append(_img(bump_png(oh, top_n, f"향후 주도 가능성 {top_n}", lead=lh), LWmm * 0.86))
        E.append(Paragraph("색 = 지금 순위 안(1위 빨강 · 2위 주황 · 3위 파랑 · 4위 초록 · 5위 보라) · "
                           "진한 회색 = 최근 4주 안에 탈락 · 옅은 회색 = 그 전에 탈락(이름 표시) · "
                           "★TOP 진입 = 향후 후보였다가 실제 TOP에 든 섹터", S["small"]))

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont(_fonts()[0], 7)
        canvas.setFillColor(colors.HexColor("#888888"))
        canvas.drawRightString(canvas._pagesize[0] - 12 * mm, 7 * mm, f"주도섹터 모니터 · {doc_.page}")
        canvas.restoreState()

    doc.addPageTemplates([
        PageTemplate(id="port", pagesize=A4, onPage=footer,
                     frames=[Frame(12 * mm, 12 * mm, A4[0] - 24 * mm, A4[1] - 24 * mm, id="fp")]),
        PageTemplate(id="land", pagesize=(LW, LH), onPage=footer,
                     frames=[Frame(12 * mm, 10 * mm, LW - 24 * mm, LH - 20 * mm, id="fl")]),
    ])
    doc.build(E)
    return buf.getvalue()
