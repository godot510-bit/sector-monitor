"""주도섹터 모니터 — 앱·PDF·텔레그램이 같이 쓰는 분석 묶음"""
import pandas as pd


from sector_logic import (daily_sector_change, leader_history, match_codes, sector_table, stock_metrics,
                          to_weekly, weekly_sector_returns)

# 섹터 안 종목 강도 점수 가중치
STOCK_W = {"r1w": 0.3, "r4w": 0.4, "r12w": 0.2, "amt": 0.1}


def build_universe(listing, upjong=None, custom=None, min_cap=1000, max_per=20, min_n=3, weighted=True):
    """분석 대상 종목표 (섹터, 종목명, code, marcap, w)

    upjong이 있으면 네이버 업종 분류, 없으면 custom(내 섹터표: 섹터, 종목명).
    min_cap(억) 미만 소형주 제외 · 업종마다 시총 상위 max_per개 · min_n개 미만 업종 제외.
    weighted=True면 w=시총(시총가중), False면 w=1(동일가중)."""
    missing = []
    lst = listing[["code", "name", "marcap"]]
    if upjong is not None and len(upjong):
        m = upjong.merge(lst, on="code").rename(columns={"name": "종목명"})
    else:
        m, missing = match_codes(custom, listing)
        if m.empty:
            return pd.DataFrame(columns=["섹터", "종목명", "code", "marcap", "w"]), missing
        m = m.drop(columns=[c for c in ("시장", "시총") if c in m]).merge(lst[["code", "marcap"]], on="code", how="left")
    if min_cap:
        m = m[(m["marcap"] >= min_cap) | m["marcap"].isna()]
    m = m.sort_values("marcap", ascending=False).groupby("섹터").head(max_per)
    cnt = m.groupby("섹터").size()
    need = min_n if upjong is not None and len(upjong) else 2
    m = m[m["섹터"].isin(cnt[cnt >= need].index)].copy()
    m["w"] = m["marcap"].fillna(m["marcap"].median()) if weighted else 1.0
    if weighted and m["w"].isna().all():
        m["w"] = 1.0
    return m[["섹터", "종목명", "code", "marcap", "w"]].reset_index(drop=True), missing


def stock_strength(stocks: pd.DataFrame) -> pd.DataFrame:
    """섹터 안에서 종목 강도 점수(0~100)와 순위(1=가장 강함)를 붙인다."""
    s = stocks.copy()
    g = s.groupby("섹터")
    s["강도점수"] = sum(g[c].rank(pct=True).fillna(0.5) * w for c, w in STOCK_W.items()) * 100
    s["강도순위"] = s.groupby("섹터")["강도점수"].rank(ascending=False, method="first").astype(int)
    return s


def compute(members, close, vol, quotes=None, anchor="FRI", drop_partial_after=None,
            hist_weeks=8, heat_weeks=12, top_n=3):
    wc, wa = to_weekly(close, vol, drop_partial_after=drop_partial_after, anchor=anchor)
    sm = stock_metrics(wc, wa, 0)
    now = sector_table(members, sm)
    prev = sector_table(members, stock_metrics(wc, wa, 1))
    now["전주순위"] = prev["순위"].reindex(now.index)
    now["변화"] = now["전주순위"] - now["순위"]
    now["1일"] = daily_sector_change(members, close).reindex(now.index)

    stocks = members.merge(sm, left_on="code", right_index=True, how="left")
    if quotes is not None:
        stocks = stocks.drop(columns=[c for c in quotes.columns if c in stocks]).merge(
            quotes, left_on="code", right_index=True, how="left")
    stocks = stock_strength(stocks)

    return {
        "wc": wc, "wa": wa, "sm": sm, "now": now, "stocks": stocks,
        "hist": leader_history(members, wc, wa, weeks=hist_weeks, top=top_n),
        "heat": weekly_sector_returns(members, wc, heat_weeks),
        "base": wc.index[-1], "last_day": close.index[-1], "top_n": top_n,
    }


def sector_stocks(res, sec):
    """섹터 종목표 — 강도 순위 순 (1위가 맨 위)"""
    d = res["stocks"][res["stocks"]["섹터"] == sec]
    return d.sort_values("강도순위")


def badge(rank):
    return {1: "🥇 1위", 2: "🥈 2위"}.get(rank, f"{rank}위")
