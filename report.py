"""주도섹터 모니터 — 텔레그램 데일리 리포트 + PDF (GitHub Actions에서 월~금 16:30 실행)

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
from sector_analysis import (build_universe, compute, load_promoted, missing_stocks, missing_universe,
                      promote_sectors, recent_promoted, sector_stocks, suggest_sectors, theme_additions)

HERE = Path(__file__).parent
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
    cand_path = Path(__file__).parent / "candidates.csv"
    cands = pd.read_csv(cand_path, dtype=str) if cand_path.exists() else pd.DataFrame(columns=["섹터", "종목명"])

    # 네이버 테마 → 섹터 자동 편입 (theme_map.csv의 키워드로 연결)
    theme_added = []
    if os.environ.get("AUTO_PROMOTE", "1") == "1" and (HERE / "theme_map.csv").exists():
        try:
            themes = data.load_themes()
            print("테마 출처:", data.THEME_NOTE)
            theme_added = theme_additions(themes, pd.read_csv(HERE / "theme_map.csv", dtype=str),
                                          sectors, cands, listing, per_day=int(os.environ.get("THEME_PER_DAY", 5)))
        except Exception as e:
            print("테마 편입 실패:", e)
        if theme_added:
            base_set = set(sectors["섹터"])
            for sec, nm, th in theme_added:
                row = pd.DataFrame({"섹터": [sec], "종목명": [nm]})
                if sec in base_set:
                    sectors = pd.concat([sectors, row], ignore_index=True)
                else:
                    cands = pd.concat([cands, row], ignore_index=True)
            sectors.to_csv(HERE / "sectors.csv", index=False)
            cands.to_csv(HERE / "candidates.csv", index=False)
            log_path = HERE / "added_stocks.csv"
            try:
                log0 = pd.read_csv(log_path, dtype=str)
            except Exception:
                log0 = pd.DataFrame(columns=["종목명", "섹터", "편입일", "근거"])
            log0 = pd.concat([log0, pd.DataFrame({"종목명": [n for _, n, _ in theme_added],
                                                  "섹터": [s for s, _, _ in theme_added],
                                                  "편입일": str(date.today()),
                                                  "근거": [f"네이버 테마: {t}" for _, _, t in theme_added]})],
                             ignore_index=True)
            log0.to_csv(log_path, index=False)
            print("테마 편입:", theme_added)
    print("상장목록 출처:", data.LISTING_NOTE)
    upjong, src = None, "내 섹터표"
    if os.environ.get("SECTOR_MODE", "custom") != "custom":
        upjong, src, note = data.load_sectors_auto()
        print("업종 분류:", src or "없음(내 섹터표 사용)", note)
        src = src or "내 섹터표"
    min_cap = int(os.environ.get("MIN_CAP", 0))
    weighted = os.environ.get("WEIGHTING", "equal") == "marcap"
    members, _ = build_universe(listing, upjong, sectors, min_cap=min_cap, weighted=weighted)
    custom = upjong is None
    cand_members = pd.DataFrame()
    if custom and len(cands):
        cand_members, _ = build_universe(listing, None, cands, min_cap=min_cap, weighted=weighted)
        cand_members = cand_members[~cand_members["섹터"].isin(set(members["섹터"]))]
    codes = tuple(sorted(set(members["code"]) | set(cand_members.get("code", []))))
    close, vol = data.load_prices(codes, start)
    close = close.dropna(how="all")
    vol = vol.reindex(close.index)

    quotes = listing.set_index("code")[["price", "chg", "marcap"]].reindex(list(codes))
    quotes["price"] = quotes["price"].fillna(close.ffill().iloc[-1].reindex(quotes.index))
    quotes["chg"] = quotes["chg"].fillna((close.pct_change(fill_method=None).iloc[-1] * 100).reindex(quotes.index))

    # 마지막 거래일 기준 주봉 → 1주 = 최근 5거래일
    # 추가 제안 → 기본 섹터 자동 편입 (sectors.csv · candidates.csv · promoted.csv 갱신)
    sugg = suggest_sectors(members, cand_members, close, vol, anchor="LAST", top_n=TOP) \
        if len(cand_members) else pd.DataFrame()
    sugg_on = sugg[sugg["제안"]] if len(sugg) else sugg
    promoted = load_promoted(HERE / "promoted.csv")
    newly = []
    if custom and len(sugg_on) and os.environ.get("AUTO_PROMOTE", "1") == "1":
        newly = list(sugg_on.index)
        sectors, cands, promoted = promote_sectors(newly, sectors, cands, promoted,
                                                   sugg_on["이유"].to_dict(), date.today())
        sectors.to_csv(HERE / "sectors.csv", index=False)
        cands.to_csv(HERE / "candidates.csv", index=False)
        promoted.to_csv(HERE / "promoted.csv", index=False)
        members = pd.concat([members, cand_members[cand_members["섹터"].isin(newly)]], ignore_index=True)
        print("자동 편입:", newly)
    recent = recent_promoted(promoted)

    res = compute(members, close, vol, quotes, anchor="LAST", top_n=TOP)
    now = res["now"]
    res["recent"] = recent

    # 분류 밖 급등 종목 (시총 3,000억 이상)
    missing = pd.DataFrame()
    try:
        uni = missing_universe(listing, set(codes), min_cap=int(os.environ.get("MISSING_CAP", 3000)))
        if len(uni):
            mcl, _ = data.load_prices(tuple(sorted(uni["code"])), (date.today() - timedelta(days=60)).isoformat())
            missing = missing_stocks(uni, mcl, data.krx_industry(), pd.concat([members, cand_members]),
                                     top=10, sector_close=close)
    except Exception as e:
        print("분류 밖 종목 찾기 실패:", e)

    # 분류 밖 급등 종목 → 주가가 같이 움직이는 섹터에 자동 편입 (상관 0.55 이상)
    added = []
    if custom and len(missing) and os.environ.get("AUTO_PROMOTE", "1") == "1":
        log_path = HERE / "added_stocks.csv"
        try:
            log = pd.read_csv(log_path, dtype=str)
        except Exception:
            log = pd.DataFrame(columns=["종목명", "섹터", "편입일", "근거"])
        for _, x in missing.iterrows():
            sec = x["제안섹터"]
            if (not sec or pd.isna(x["상관"]) or x["상관"] < 0.55 or x["r5d"] <= 0
                    or not str(x["근거"]).startswith("주가 동조")):
                continue
            row = pd.DataFrame({"섹터": [sec], "종목명": [x["name"]]})
            if sec in set(sectors["섹터"]) and x["name"] not in set(sectors["종목명"]):
                sectors = pd.concat([sectors, row], ignore_index=True)
            elif sec in set(cands["섹터"]) and x["name"] not in set(cands["종목명"]):
                cands = pd.concat([cands, row], ignore_index=True)
            else:
                continue
            added.append((x["name"], sec))
            log = pd.concat([log, pd.DataFrame({"종목명": [x["name"]], "섹터": [sec], "편입일": [str(date.today())],
                                                "근거": [x["근거"]]})], ignore_index=True)
        if added:
            sectors.to_csv(HERE / "sectors.csv", index=False)
            cands.to_csv(HERE / "candidates.csv", index=False)
            log.to_csv(log_path, index=False)
            print("종목 자동 편입:", added)

    idx = {}
    for nm, sym in (("코스피", "KS11"), ("코스닥", "KQ11")):
        s = data.load_index(sym, start)
        if len(s) > 1:
            idx[nm] = (s.iloc[-1], (s.iloc[-1] / s.iloc[-2] - 1) * 100)

    d0 = res["last_day"]
    global LAST_DAY
    LAST_DAY = f"{d0:%Y-%m-%d}"
    L = [f"📊 <b>주도섹터 모니터</b>  {d0:%m/%d}({WD[d0.weekday()]}) 마감 · {src}"]
    for nm, (v, ch) in idx.items():
        L.append(f"{nm} {v:,.2f} {pct(ch, 2)}")

    L.append(f"\n🏆 <b>주도섹터 TOP {TOP}</b> (최근 5거래일 기준)")
    for sec, r in now.head(TOP).iterrows():
        p = r["전주순위"]
        tag = " 🆕신규" if pd.notna(p) and p > TOP else (f" (전주 {int(p)}위)" if pd.notna(p) else "")
        star = " 🧩" if sec in recent else ""
        L.append(f"<b>{int(r['순위'])}. {html.escape(sec)}</b>{star} {r['점수']:.0f}점{tag}")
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

    nshow = len(now) if len(now) <= 25 else 20
    L.append(f"\n📋 <b>{'전체 섹터 순위' if nshow == len(now) else f'섹터 순위 TOP {nshow} / {len(now)}개'}</b> (점수 · 1주 · 순위변화)")
    for sec, r in now.head(nshow).iterrows():
        ch = r["변화"]
        chs = "" if pd.isna(ch) or ch == 0 else (f" ▲{int(ch)}" if ch > 0 else f" ▼{int(-ch)}")
        star = " 🧩" if sec in recent else ""
        L.append(f"{int(r['순위']):>2}. {html.escape(sec)}{star} {r['점수']:.0f} · {r['r1w']:+.1f}%{chs}")

    ol = res.get("outlook")
    if ol is not None and len(ol):
        L.append("\n🔮 <b>향후 주도 가능성 섹터</b>")
        for i, (sec, r) in enumerate(ol.iterrows(), 1):
            picks = res["outlook_stocks"].get(sec)
            names = ", ".join(html.escape(x) for x in picks["종목명"].head(5)) if picks is not None else ""
            L.append(f"{i}. <b>{html.escape(sec)}</b> (현재 {int(r['순위'])}위) · {html.escape(r['근거'])}")
            if names:
                L.append(f"   예상: {names}")

    up = now[(now["변화"] >= 5)].index.tolist()
    if up:
        L.append("\n🚀 <b>순위 급상승</b>: " + ", ".join(html.escape(s) for s in up))

    if custom:
        L.append("\n🧩 <b>추가 제안 섹터</b>" + (" → 기본 섹터로 자동 편입" if newly else ""))
        if len(sugg_on):
            for s, r in sugg_on.iterrows():
                L.append(f"· <b>{html.escape(s)}</b> {r['이유']} (통합 {int(r['순위'])}위) · 1주 {r['r1w']:+.1f}% · 4주 {r['r4w']:+.1f}%")
                L.append(f"   {html.escape(r['강세종목'])}")
            L.append(f"   ✅ 기본 섹터 {len(now)}개로 늘었습니다")
        else:
            L.append("· 이번엔 새로 편입할 후보가 없습니다")
        if recent:
            L.append("   🧩 표시 = 최근 2주 안에 편입된 섹터")

    if theme_added:
        L.append("\n🏷️ <b>네이버 테마로 섹터 편입</b>")
        by = {}
        for sec, nm, _ in theme_added:
            by.setdefault(sec, []).append(nm)
        for sec, names in by.items():
            L.append(f"· {html.escape(sec)}: " + ", ".join(html.escape(n) for n in names))

    if len(missing):
        L.append("\n🔍 <b>분류 밖 급등 종목</b> (5일)")
        done = dict(added)
        for _, x in missing.head(7).iterrows():
            if x["name"] in done:
                tip = f" → <b>{html.escape(done[x['name']])}</b> 편입 ✅"
            elif x["제안섹터"]:
                tip = f" → {html.escape(x['제안섹터'])}? ({html.escape(x['근거'])})"
            else:
                tip = " · 새 섹터 후보"
            L.append(f"· {html.escape(x['name'])} {x['r5d']:+.1f}%{tip}")

    L.append("\n📄 전체 내용은 첨부 PDF")
    url = os.environ.get("APP_URL")
    if url:
        L.append(f'👉 <a href="{html.escape(url)}">앱에서 자세히 보기</a>')

    try:
        pdf = build_pdf(res, idx, sugg=sugg_on if custom else None, missing=missing if len(missing) else None)
    except Exception as e:   # PDF가 실패해도 메시지는 보냄
        print("PDF 실패:", e)
        pdf = None
    return "\n".join(L), pdf, f"주도섹터_{d0:%Y%m%d}.pdf"


def send(text, pdf, fname):
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    api = f"https://api.telegram.org/bot{token}"
    for i in range(0, len(text), 4000):   # 텔레그램 한 메시지 4096자 제한
        r = requests.post(f"{api}/sendMessage",
                          data={"chat_id": chat, "text": text[i:i + 4000], "parse_mode": "HTML",
                                "disable_web_page_preview": "true"}, timeout=30)
        r.raise_for_status()
    if pdf:
        r = requests.post(f"{api}/sendDocument", data={"chat_id": chat},
                          files={"document": (fname, pdf, "application/pdf")}, timeout=60)
        r.raise_for_status()


SENT_FILE = HERE / "last_sent.txt"
LAST_DAY = None


def today_kst():
    return pd.Timestamp.now(tz="Asia/Seoul").strftime("%Y-%m-%d")


def latest_trading_day():
    """코스피 지수의 마지막 날짜 = 가장 최근 장이 열린 날 (가벼운 확인용)"""
    try:
        s = data.load_index("KS11", (date.today() - timedelta(days=20)).isoformat()).dropna()
        return f"{s.index[-1]:%Y-%m-%d}" if len(s) else None
    except Exception:
        return None


if __name__ == "__main__":
    # 발송 규칙 (예약 실행)
    #   저녁 16~22시: '오늘 장 마감' 데이터로 보냄 (16:31 첫 시도, 못 보내면 22시 전까지 재시도)
    #   다음 날 아침 4~9시: 전날 못 보냈으면 전날 장 마감분을 보냄
    #   그 밖의 시간(장중·밤 10시 이후·새벽)에는 보내지 않음 · 같은 장 날짜는 한 번만 보냄
    #   수동 실행(Run workflow)은 언제든 보냄
    scheduled = os.environ.get("SKIP_IF_SENT") == "1"
    sent_day = SENT_FILE.read_text().strip() if SENT_FILE.exists() else ""
    if scheduled:
        now = pd.Timestamp.now(tz="Asia/Seoul")
        evening, morning = 16 <= now.hour < 22, 4 <= now.hour < 9
        if not (evening or morning):
            print(f"지금 {now:%H:%M} — 발송 시간(16~22시, 다음 날 4~9시)이 아니라 건너뜀")
            sys.exit(0)
        day = latest_trading_day()
        if evening and day and day != today_kst():
            print(f"오늘({today_kst()}) 장 마감 데이터가 아직 없음 (마지막 {day}) — 다음 시도 때 다시")
            sys.exit(0)
        if day and day == sent_day:
            print(f"{day} 장 마감분은 이미 보냄 — 건너뜀")
            sys.exit(0)
    msg, pdf, fname = build()
    if scheduled:
        if evening and LAST_DAY != today_kst():
            print(f"마지막 시세 날짜 {LAST_DAY} — 오늘 장 마감 데이터가 아직 없어 건너뜀")
            sys.exit(0)
        if LAST_DAY == sent_day:
            print(f"{LAST_DAY} 장 마감분은 이미 보냄 — 건너뜀")
            sys.exit(0)
        if morning:
            msg = msg.replace("마감", "마감 (어제 못 보낸 분)", 1)
    print(msg)
    if "--dry" in sys.argv:
        if pdf:
            Path(fname).write_bytes(pdf)
        print(f"\nPDF 저장: {fname}")
    else:
        send(msg, pdf, fname)
        SENT_FILE.write_text(LAST_DAY or today_kst())   # 보낸 '장 날짜'를 기록
