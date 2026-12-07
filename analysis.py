"""주도섹터 모니터 — 앱·PDF·텔레그램이 같이 쓰는 분석 묶음"""
import pandas as pd

from sector_logic import (daily_sector_change, leader_history, sector_table, stock_metrics,
                          to_weekly, weekly_sector_returns)

# 섹터 안 종목 강도 점수 가중치
STOCK_W = {"r1w": 0.3, "r4w": 0.4, "r12w": 0.2, "amt": 0.1}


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
        stocks = stocks.merge(quotes, left_on="code", right_index=True, how="left")
    stocks = stock_strength(stocks)

    return {
        "wc": wc, "wa": wa, "sm": sm, "now": now, "stocks": stocks,
        "hist": leader_history(members, wc, wa, weeks=hist_weeks, top=top_n),
        "heat": weekly_sector_returns(members, wc, heat_weeks),
        "base": wc.index[-1], "last_day": close.index[-1], "top_n": top_n,
    }


def sector_stocks(res, sec):
    """섹터 종목표 — 시총 순"""
    d = res["stocks"][res["stocks"]["섹터"] == sec]
    key = "marcap" if "marcap" in d and d["marcap"].notna().any() else "강도점수"
    return d.sort_values(key, ascending=False)


def badge(rank):
    return {1: "🥇 1위", 2: "🥈 2위"}.get(rank, "")
