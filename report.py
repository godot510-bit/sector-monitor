"""주도섹터 모니터 — 텔레그램 데일리 리포트 (GitHub Actions에서 매일 06:00 실행)

환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, (선택) APP_URL
로컬 미리보기: python report.py --dry
"""
import html
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests

import data
from sector_logic import (daily_sector_change, match_codes, sector_table, stock_metrics, to_weekly)

TOP = 3
WD = "월화수목금토일"


def pct(v, d=1):
    if pd.isna(v):
        return "-"
    mark = "🔺" if v > 0 else "🔻" if v < 0 else "▫️"
    return f"{mark}{v:+.{d}f}%"


def build_message():
    start = (date.today() - timedelta(days=540)).isoformat()
    listing = data.load_listing()
    sectors = pd.read_csv(Path(__file__).parent / "sectors.csv", dtype=str)
    members, _ = match_codes(sectors, listing)
    close, vol = data.load_prices(tuple(sorted(members["code"].unique())), start)
    close = close.dropna(how="all")

    # 마지막 거래일 기준 주봉 → 1주 = 최근 5거래일
    wc, wa = to_weekly(close, vol, anchor="LAST")
    sm = stock_metrics(wc, wa, 0)
    now = sector_table(members, sm)
    prev = sector_table(members, stock_metrics(wc, wa, 1))
    now["변화"] = prev["순위"].reindex(now.index) - now["순위"]
    now["전주순위"] = prev["순위"].reindex(now.index)
    now["1일"] = daily_sector_change(members, close).reindex(now.index)

    d0 = close.index[-1]
    L = [f"📊 <b>주도섹터 모니터</b>  {d0:%m/%d}({WD[d0.weekday()]}) 마감"]
    for nm, sym in (("코스피", "KS11"), ("코스닥", "KQ11")):
        s = data.load_index(sym, start)
        if len(s) > 1:
            L.append(f"{nm} {s.iloc[-1]:,.2f} {pct((s.iloc[-1] / s.iloc[-2] - 1) * 100, 2)}")

    L.append(f"\n🏆 <b>주도섹터 TOP {TOP}</b> (최근 1주 기준)")
    for sec, r in now.head(TOP).iterrows():
        p = r["전주순위"]
        tag = " 🆕신규" if pd.notna(p) and p > TOP else (f" (전주 {int(p)}위)" if pd.notna(p) else "")
        L.append(f"<b>{int(r['순위'])}. {html.escape(sec)}</b> {r['점수']:.0f}점{tag}")
        L.append(f"   1일 {pct(r['1일'])} · 1주 {pct(r['r1w'])} · 4주 {pct(r['r4w'])}")
        L.append(f"   20주선↑ {r['breadth']:.0f}% · 정배열 {r['aligned']:.0f}% · 거래대금 {r['amt']:.1f}배")
        top = (members[members["섹터"] == sec].merge(sm, left_on="code", right_index=True)
               .sort_values("r4w", ascending=False).head(3))
        L.append("   ⭐ " + ", ".join(f"{html.escape(x['종목명'])} {x['r4w']:+.0f}%" for _, x in top.iterrows()))

    L.append("\n🔥 <b>마감일 강했던 섹터</b>")
    for sec, v in now["1일"].sort_values(ascending=False).head(3).items():
        L.append(f"· {html.escape(sec)} {pct(v)}")

    L.append("\n📋 <b>전체 순위</b> (점수 · 1주 · 순위변화)")
    for sec, r in now.iterrows():
        ch = r["변화"]
        chs = "" if pd.isna(ch) or ch == 0 else (f" ▲{int(ch)}" if ch > 0 else f" ▼{int(-ch)}")
        L.append(f"{int(r['순위']):>2}. {html.escape(sec)} {r['점수']:.0f} · {r['r1w']:+.1f}%{chs}")

    up = now[(now["변화"] >= 4)].index.tolist()
    if up:
        L.append("\n🚀 <b>순위 급상승</b>: " + ", ".join(html.escape(s) for s in up))

    url = os.environ.get("APP_URL")
    if url:
        L.append(f'\n👉 <a href="{html.escape(url)}">앱에서 자세히 보기</a>')
    return "\n".join(L)


def send(text):
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    for i in range(0, len(text), 4000):   # 텔레그램 한 메시지 4096자 제한
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat, "text": text[i:i + 4000], "parse_mode": "HTML",
                                "disable_web_page_preview": "true"}, timeout=20)
        r.raise_for_status()


if __name__ == "__main__":
    msg = build_message()
    print(msg)
    if "--dry" not in sys.argv:
        send(msg)
