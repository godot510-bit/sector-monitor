"""주도섹터 모니터 — 앱·PDF·텔레그램이 같이 쓰는 분석 묶음"""
import re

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


# ───────────── 향후 주도 가능성 섹터 ─────────────
# 이미 1등인 섹터가 아니라 '막 힘이 붙는' 섹터를 찾는다.
OUTLOOK_W = {"accel": 0.25, "breadth_up": 0.25, "amt": 0.20, "rank_up": 0.15, "r1w": 0.15}
STOCK_PICK_W = {"r4w": 0.30, "amt": 0.25, "above20": 0.15, "aligned": 0.15, "r1w": 0.15}


def future_leaders(members, wc, wa, now, sm, top_n=5, n=5, per=5):
    """향후 주도 가능성 섹터 n개 (현재 TOP 제외) + 섹터별 예상 종목 per개

    가속도 = 4주 수익률 − 12주 수익률÷3 (최근 속도가 더 빠른가)
    확산 개선 = 20주선 위 종목 비율이 4주 전보다 얼마나 늘었나
    거래대금 증가 · 4주간 순위 개선 · 1주 수익률"""
    if len(wc) < 20:
        return pd.DataFrame(), {}
    p4 = sector_table(members, stock_metrics(wc, wa, 4))
    t = now.copy()
    t["accel"] = t["r4w"] - t["r12w"] / 3
    t["breadth_up"] = t["breadth"] - p4["breadth"].reindex(t.index)
    t["rank_up"] = p4["순위"].reindex(t.index) - t["순위"]
    pct = pd.DataFrame({c: t[c].rank(pct=True) for c in OUTLOOK_W})
    t["가능성"] = sum(pct[c].fillna(0.5) * w for c, w in OUTLOOK_W.items()) * 100
    t = t[t["순위"] > top_n].sort_values("가능성", ascending=False).head(n)

    def why(r):
        out = []
        if r["accel"] > 0:
            out.append("최근 상승 가속")
        if pd.notna(r["breadth_up"]) and r["breadth_up"] >= 10:
            out.append(f"20주선 위 +{r['breadth_up']:.0f}%p")
        if pd.notna(r["amt"]) and r["amt"] >= 1.3:
            out.append(f"거래대금 {r['amt']:.1f}배")
        if pd.notna(r["rank_up"]) and r["rank_up"] >= 3:
            out.append(f"4주간 순위 ▲{int(r['rank_up'])}")
        return " · ".join(out) or "고르게 개선"

    t["근거"] = t.apply(why, axis=1)
    picks = {}
    st = members.merge(sm, left_on="code", right_index=True, how="left")
    for sec in t.index:
        g = st[st["섹터"] == sec].copy()
        sc = pd.DataFrame({c: g[c].astype(float).rank(pct=True) for c in STOCK_PICK_W})
        g["예상점수"] = sum(sc[c].fillna(0.5) * w for c, w in STOCK_PICK_W.items()) * 100
        picks[sec] = g.sort_values("예상점수", ascending=False).head(per)
    return t, picks


# ───────────── 주간 순위 추이 (최근 13주) ─────────────
def rank_history(members, wc, wa, weeks=13, top=5):
    """주마다 주도섹터 TOP과 향후 주도 가능성 순위 → (lead, outlook)
    각 표: 행 = 주(날짜), 열 = 섹터, 값 = 순위(1~top). 그 주에 순위 밖이면 빈칸."""
    lead, outl = {}, {}
    for k in range(weeks - 1, -1, -1):
        if len(wc) - k < 30:
            continue
        wck, wak = (wc.iloc[:-k], wa.iloc[:-k]) if k else (wc, wa)
        smk = stock_metrics(wck, wak, 0)
        nowk = sector_table(members, smk)
        day = wck.index[-1]
        lead[day] = {s: int(r) for s, r in nowk["순위"].items() if r <= top}
        try:
            ol, _ = future_leaders(members, wck, wak, nowk, smk, top_n=top, n=top)
            outl[day] = {s: i for i, s in enumerate(ol.index, 1)}
        except Exception:
            outl[day] = {}
    to_df = lambda d: pd.DataFrame.from_dict(d, orient="index").sort_index()
    return to_df(lead), to_df(outl)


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

    outlook, outlook_stocks = future_leaders(members, wc, wa, now, sm, top_n=top_n)
    if quotes is not None:
        outlook_stocks = {k: v.drop(columns=[c for c in quotes.columns if c in v]).merge(
            quotes, left_on="code", right_index=True, how="left") for k, v in outlook_stocks.items()}
    try:
        lead_hist, outlook_hist = rank_history(members, wc, wa, weeks=13, top=top_n)
    except Exception:
        lead_hist, outlook_hist = pd.DataFrame(), pd.DataFrame()
    return {
        "lead_hist": lead_hist, "outlook_hist": outlook_hist,
        "outlook": outlook, "outlook_stocks": outlook_stocks,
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
    has_cap = listing["marcap"].notna().mean() > 0.5
    d = listing[listing["marcap"] >= min_cap] if has_cap else listing
    d = d[~d["code"].isin(set(covered_codes))]
    d = d[~d["name"].str.contains(r"스팩|리츠|우$|우B$|우\(전환\)$|[0-9]우$", regex=True, na=False)]
    return d


# 코스닥 '소속부' 같은 것은 업종이 아님
NOT_INDUSTRY = re.compile(r"(기업부|소속부|관리종목|투자주의|SPAC|스팩|^\s*$|^nan$)")


def clean_industry(industry):
    if industry is None or not len(industry):
        return pd.DataFrame(columns=["업종", "code"])
    d = industry.copy()
    d["업종"] = d["업종"].astype(str).str.strip()
    return d[~d["업종"].str.contains(NOT_INDUSTRY)]


def missing_stocks(universe, close, industry=None, combo=None, top=15, sector_close=None, min_corr=0.45):
    """분류 밖 급등 종목: 최근 5거래일 상승률 상위 + 들어갈 섹터 제안.

    제안섹터 = 최근 60거래일 동안 일간 등락이 가장 비슷하게 움직인 섹터 (상관계수).
    상관이 약하면(min_corr 미만) 같은 업종 종목이 많은 섹터로, 그것도 없으면 '새 섹터 후보'."""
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
    df["상관"] = np.nan
    df["근거"] = ""

    # 1) 주가가 같이 움직이는 섹터
    if sector_close is not None and combo is not None and len(combo):
        sr = sector_close.pct_change(fill_method=None).iloc[-60:]
        sec_ret = pd.DataFrame({s: sr[[x for x in g["code"] if x in sr.columns]].mean(axis=1)
                                for s, g in combo.groupby("섹터") if any(x in sr.columns for x in g["code"])})
        mr = c.pct_change(fill_method=None).reindex(sec_ret.index)
        for code in df.index:
            if code in mr and mr[code].notna().sum() >= 20:
                cr = sec_ret.corrwith(mr[code]).dropna()
                if len(cr):
                    df.loc[code, "상관"] = cr.max()
                    if cr.max() >= min_corr:
                        df.loc[code, "제안섹터"] = cr.idxmax()
                        df.loc[code, "근거"] = f"주가 동조 {cr.max():.2f}"

    # 2) 업종이 같은 종목이 많은 섹터 (소속부는 업종 아님 → 제외)
    ind_df = clean_industry(industry)
    if len(ind_df):
        ind = ind_df.drop_duplicates("code").set_index("code")["업종"]
        df["업종"] = ind.reindex(df.index).fillna("")
        if combo is not None and len(combo):
            m = combo.assign(업종=combo["code"].map(ind)).dropna(subset=["업종"])
            best = m.groupby("업종")["섹터"].agg(lambda s: s.value_counts().index[0])
            need = df["제안섹터"] == ""
            df.loc[need, "제안섹터"] = df.loc[need, "업종"].map(best).fillna("")
            df.loc[need & (df["제안섹터"] != ""), "근거"] = "같은 업종"
    df.loc[df["제안섹터"] == "", "근거"] = "새 섹터 후보"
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


# ───────────── 네이버 테마 → 섹터 자동 편입 ─────────────
def _n(s):
    return str(s).replace(" ", "").upper()


def theme_additions(themes, theme_map, sectors, cands, listing, per_day=5, min_cap=1000):
    """섹터와 연결된 네이버 테마의 종목 중 아직 그 섹터에 없는 종목 → [(섹터, 종목명, 테마)]

    theme_map: 섹터, 테마 키워드 (쉼표 구분, '-키워드'는 제외)
    하루에 섹터당 per_day개까지, 시총 큰 순 (시총 min_cap억 이상, 시총 정보가 있을 때)."""
    if themes is None or themes.empty or theme_map is None or theme_map.empty:
        return []
    lst = listing.drop_duplicates("code").set_index("code")
    has_cap = lst["marcap"].notna().mean() > 0.5
    tnames = themes["테마"].astype(str).unique()
    out = []
    for _, m in theme_map.iterrows():
        sec = str(m["섹터"]).strip()
        table = sectors if sec in set(sectors["섹터"]) else cands if sec in set(cands["섹터"]) else None
        if table is None:
            continue
        kws = [k.strip() for k in str(m["테마 키워드"]).split(",") if k.strip()]
        inc = [_n(k) for k in kws if not k.startswith("-")]
        exc = [_n(k[1:]) for k in kws if k.startswith("-")]
        hit = [t for t in tnames if any(k in _n(t) for k in inc) and not any(k in _n(t) for k in exc)]
        if not hit:
            continue
        have = {_n(x) for x in table.loc[table["섹터"] == sec, "종목명"]}
        cand = themes[themes["테마"].isin(hit)].drop_duplicates("code")
        cand = cand[cand["code"].isin(lst.index)]
        cand = cand.assign(종목명=cand["code"].map(lst["name"]), cap=cand["code"].map(lst["marcap"]))
        cand = cand[~cand["종목명"].map(_n).isin(have)]
        cand = cand[~cand["종목명"].str.contains(r"스팩|리츠|우$|우B$", regex=True, na=False)]
        if has_cap:
            cand = cand[cand["cap"] >= min_cap]
        cand = cand.sort_values("cap", ascending=False, na_position="last").head(per_day)
        out += [(sec, r["종목명"], r["테마"]) for _, r in cand.iterrows()]
    return out
