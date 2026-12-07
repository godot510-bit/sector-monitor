"""주도섹터 모니터 — 앱·PDF·텔레그램이 같이 쓰는 분석 묶음"""
import numpy as np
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


# ───────────── 추가 제안: 후보 섹터 · 분류 밖 급등 종목 ─────────────
def suggest_sectors(base, cand, close, vol, anchor="FRI", drop_partial_after=None, top_n=5):
    """후보 섹터를 기본 섹터와 같은 잣대로 점수 매겨, 순위권에 들면 '추가 제안'.
    반환: 후보 섹터 표 (통합순위, 점수, 1주, 4주, 변화, 이유, 강세종목, 제안)"""
    if cand is None or cand.empty:
        return pd.DataFrame()
    combo = pd.concat([base, cand], ignore_index=True)
    wc, wa = to_weekly(close, vol, drop_partial_after=drop_partial_after, anchor=anchor)
    sm = stock_metrics(wc, wa, 0)
    t = sector_table(combo, sm)
    p = sector_table(combo, stock_metrics(wc, wa, 1))
    t["전주순위"] = p["순위"].reindex(t.index)
    t["변화"] = t["전주순위"] - t["순위"]
    stocks = stock_strength(combo.merge(sm, left_on="code", right_index=True, how="left"))
    out = t[t.index.isin(set(cand["섹터"]))].copy()

    def reason(r):
        if r["순위"] <= top_n:
            return f"TOP{top_n} 진입권"
        if r["순위"] <= 10 and pd.notna(r["변화"]) and r["변화"] >= 5:
            return f"급상승 ▲{int(r['변화'])}"
        return ""

    out["이유"] = out.apply(reason, axis=1)
    out["제안"] = out["이유"] != ""
    out.loc[out[out["제안"]].index[5:], "제안"] = False   # 많아도 5개까지
    out["강세종목"] = [
        ", ".join(f"{x['종목명']} {x['r1w']:+.1f}%" for _, x in
                  stocks[stocks["섹터"] == s].sort_values("강도순위").head(2).iterrows())
        for s in out.index]
    out["통합수"] = len(t)
    return out


def missing_universe(listing, covered_codes, min_cap=3000):
    """분류(기본+후보)에 없는 시총 min_cap억 이상 보통주"""
    d = listing[listing["marcap"] >= min_cap]
    d = d[~d["code"].isin(set(covered_codes))]
    d = d[~d["name"].str.contains(r"스팩|리츠|우$|우B$|우\(전환\)$|[0-9]우$", regex=True, na=False)]
    return d


def missing_stocks(universe, close, industry=None, combo=None, top=15):
    """분류 밖 급등 종목: 최근 5거래일 상승률 상위. industry(code→업종)로 들어갈 섹터를 제안."""
    cols = [c for c in universe["code"] if c in close.columns]
    if not cols:
        return pd.DataFrame()
    c = close[cols].ffill()
    df = universe.set_index("code").loc[cols, ["name", "marcap", "price", "chg"]].copy()
    df["r5d"] = (c.iloc[-1] / c.iloc[-6] - 1) * 100 if len(c) > 6 else np.nan
    df["r20d"] = (c.iloc[-1] / c.iloc[-21] - 1) * 100 if len(c) > 21 else np.nan
    df = df.sort_values("r5d", ascending=False).head(top)
    df["업종"] = ""
    df["제안섹터"] = ""
    if industry is not None and len(industry):
        ind = industry.drop_duplicates("code").set_index("code")["업종"]
        df["업종"] = ind.reindex(df.index).fillna("")
        if combo is not None and len(combo):
            m = combo.assign(업종=combo["code"].map(ind)).dropna(subset=["업종"])
            best = m.groupby("업종")["섹터"].agg(lambda s: s.value_counts().index[0])
            df["제안섹터"] = df["업종"].map(best).fillna("")
    return df.reset_index().rename(columns={"index": "code"})


# ───────────── 추가 제안 → 기본 섹터 자동 편입 ─────────────
PROMOTED_COLS = ["섹터", "편입일", "이유"]


def load_promoted(path):
    try:
        return pd.read_csv(path, dtype=str)
    except Exception:
        return pd.DataFrame(columns=PROMOTED_COLS)


def recent_promoted(promoted, days=14, today=None):
    """최근 days일 안에 편입된 섹터 → {섹터: 편입일}"""
    if promoted is None or promoted.empty:
        return {}
    today = pd.Timestamp(today or pd.Timestamp.now(tz="Asia/Seoul").date())
    d = promoted.assign(_d=pd.to_datetime(promoted["편입일"], errors="coerce"))
    d = d[d["_d"] >= today - pd.Timedelta(days=days)]
    return dict(zip(d["섹터"], d["편입일"]))


def promote_sectors(names, sectors, cands, promoted, reasons, today):
    """후보 섹터(names)를 기본 섹터표로 옮긴다 → (sectors, cands, promoted)"""
    names = [n for n in names if n in set(cands["섹터"]) and n not in set(sectors["섹터"])]
    if not names:
        return sectors, cands, promoted
    rows = cands[cands["섹터"].isin(names)]
    sectors = pd.concat([sectors, rows], ignore_index=True)
    cands = cands[~cands["섹터"].isin(names)].reset_index(drop=True)
    promoted = pd.concat([promoted, pd.DataFrame(
        {"섹터": names, "편입일": str(today), "이유": [reasons.get(n, "") for n in names]})], ignore_index=True)
    return sectors, cands, promoted
