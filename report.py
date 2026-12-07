"""주도섹터 모니터 — 텔레그램 데일리 리포트 + PDF (GitHub Actions에서 매일 06:00 실행)

환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, (선택) APP_URL
로컬 미리보기: python report.py --dry   (메시지 출력 + PDF 파일 저장, 전송 안 함)
"""
import html
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests

import data
from analysis import build_universe, compute, sector_stocks
from pdf_report import build_pdf

TOP = 5
WD = "월화수목금토일"


def pct(v, d=1):
    if pd.isna(v):
        return "-"
    mark = "🔺" if v > 0 else "🔻" if v < 0 else "▫️"
    return f"{mark}{v:+.{d}f}%"


def build():
    start = (date.today() - timedelta(days=540)).isoformat()
    listing = data.load_listing()
    sectors = pd.read_csv(Path(__file__).parent / "sectors.csv", dtype=str)
    print("상장목록 출처:", data.LISTING_NOTE)
    upjong, src = None, "내 섹터표"
    if os.environ.get("SECTOR_MODE", "auto") != "custom":
        upjong, src, note = data.load_sectors_auto()
        print("업종 분류:", src or "없음(내 섹터표 사용)", note)
        src = src or "내 섹터표"
    members, _ = build_universe(listing, upjong, sectors, min_cap=int(os.environ.get("MIN_CAP", 1000)))
    codes = tuple(sorted(members["code"].unique()))
    close, vol = data.load_prices(codes, start)
    close = close.dropna(how="all")
    vol = vol.reindex(close.index)

    quotes = listing.set_index("code")[["price", "chg", "marcap"]].reindex(list(codes))
    quotes["price"] = quotes["price"].fillna(close.ffill().iloc[-1].reindex(quotes.index))
    quotes["chg"] = quotes["chg"].fillna((close.pct_change(fill_method=None).iloc[-1] * 100).reindex(quotes.index))

    # 마지막 거래일 기준 주봉 → 1주 = 최근 5거래일
    res = compute(members, close, vol, quotes, anchor="LAST", top_n=TOP)
    now = res["now"]

    idx = {}
    for nm, sym in (("코스피", "KS11"), ("코스닥", "KQ11")):
        s = data.load_index(sym, start)
        if len(s) > 1:
            idx[nm] = (s.iloc[-1], (s.iloc[-1] / s.iloc[-2] - 1) * 100)

    d0 = res["last_day"]
    L = [f"📊 <b>주도섹터 모니터</b>  {d0:%m/%d}({WD[d0.weekday()]}) 마감 · {src}"]
    for nm, (v, ch) in idx.items():
        L.append(f"{nm} {v:,.2f} {pct(ch, 2)}")

    L.append(f"\n🏆 <b>주도섹터 TOP {TOP}</b> (최근 5거래일 기준)")
    for sec, r in now.head(TOP).iterrows():
        p = r["전주순위"]
        tag = " 🆕신규" if pd.notna(p) and p > TOP else (f" (전주 {int(p)}위)" if pd.notna(p) else "")
        L.append(f"<b>{int(r['순위'])}. {html.escape(sec)}</b> {r['점수']:.0f}점{tag}")
        L.append(f"   1일 {pct(r['1일'])} · 1주 {pct(r['r1w'])} · 4주 {pct(r['r4w'])}")
        L.append(f"   20주선↑ {r['breadth']:.0f}% · 정배열 {r['aligned']:.0f}% · 거래대금 {r['amt']:.1f}배")
        best = sector_stocks(res, sec).sort_values("강도순위").head(2)
        for _, x in best.iterrows():
            medal = "🥇" if x["강도순위"] == 1 else "🥈"
            price = f"{x['price']:,.0f}원 · " if pd.notna(x["price"]) else ""
            L.append(f"   {medal} {html.escape(x['종목명'])} {price}1주 {x['r1w']:+.1f}% · 4주 {x['r4w']:+.1f}%")

    L.append("\n🔥 <b>마감일 강했던 섹터</b>")
    for sec, v in now["1일"].sort_values(ascending=False).head(3).items():
        L.append(f"· {html.escape(sec)} {pct(v)}")

    L.append(f"\n📋 <b>섹터 순위 TOP 20</b> / {len(now)}개 (점수 · 1주 · 순위변화)")
    for sec, r in now.head(20).iterrows():
        ch = r["변화"]
        chs = "" if pd.isna(ch) or ch == 0 else (f" ▲{int(ch)}" if ch > 0 else f" ▼{int(-ch)}")
        L.append(f"{int(r['순위']):>2}. {html.escape(sec)} {r['점수']:.0f} · {r['r1w']:+.1f}%{chs}")

    up = now[(now["변화"] >= 10) & (now["순위"] <= 20)].index.tolist()
    if up:
        L.append("\n🚀 <b>순위 급상승</b>: " + ", ".join(html.escape(s) for s in up))

    L.append("\n📄 전체 내용은 첨부 PDF")
    url = os.environ.get("APP_URL")
    if url:
        L.append(f'👉 <a href="{html.escape(url)}">앱에서 자세히 보기</a>')

    pdf = build_pdf(res, idx)
    return "\n".join(L), pdf, f"주도섹터_{d0:%Y%m%d}.pdf"


def send(text, pdf, fname):
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    api = f"https://api.telegram.org/bot{token}"
    for i in range(0, len(text), 4000):   # 텔레그램 한 메시지 4096자 제한
        r = requests.post(f"{api}/sendMessage",
                          data={"chat_id": chat, "text": text[i:i + 4000], "parse_mode": "HTML",
                                "disable_web_page_preview": "true"}, timeout=30)
        r.raise_for_status()
    r = requests.post(f"{api}/sendDocument", data={"chat_id": chat},
                      files={"document": (fname, pdf, "application/pdf")}, timeout=60)
    r.raise_for_status()


if __name__ == "__main__":
    msg, pdf, fname = build()
    print(msg)
    if "--dry" in sys.argv:
        Path(fname).write_bytes(pdf)
        print(f"\nPDF 저장: {fname}")
    else:
        send(msg, pdf, fname)
