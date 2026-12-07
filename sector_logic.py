"""주도섹터 모니터 — 계산 로직 (스트림릿과 분리)"""
import numpy as np
import pandas as pd

# 점수 가중치 (합계 1.0)
WEIGHTS = {"r1w": 0.25, "r4w": 0.25, "r12w": 0.15, "breadth": 0.20, "amt": 0.15}


def norm(s):
    return str(s).replace(" ", "").upper()


def match_codes(sectors: pd.DataFrame, listing: pd.DataFrame):
    """섹터표(섹터, 종목명)를 상장목록과 이름으로 맞춰 코드를 붙인다."""
    lk = listing.assign(_k=listing["name"].map(norm)).drop_duplicates("_k").set_index("_k")
    rows, missing = [], []
    for _, r in sectors.iterrows():
        sec, nm = str(r["섹터"]).strip(), str(r["종목명"]).strip()
        if not sec or not nm or nm == "nan":
            continue
        k = norm(nm)
        if k in lk.index:
            x = lk.loc[k]
            rows.append({"섹터": sec, "종목명": x["name"], "code": x["code"],
                         "시장": x.get("market", ""), "시총": x.get("marcap", np.nan)})
        else:
            missing.append(f"{sec} · {nm}")
    return pd.DataFrame(rows), missing


def to_weekly(close: pd.DataFrame, volume: pd.DataFrame, drop_partial_after=None, anchor="FRI"):
    """일봉 → 주봉. anchor='FRI'는 금요일 마감 주봉, 'LAST'는 마지막 거래일 요일 기준(최근 5거래일 = 1주)."""
    if anchor == "LAST":
        anchor = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"][close.index[-1].weekday()]
    rule = f"W-{anchor}"
    wc = close.resample(rule).last()
    wa = (close * volume).resample(rule).sum()
    wc = wc.dropna(how="all")
    wa = wa.loc[wc.index]
    if drop_partial_after is not None and len(wc) and wc.index[-1] > pd.Timestamp(drop_partial_after):
        wc, wa = wc.iloc[:-1], wa.iloc[:-1]
    return wc, wa


def stock_metrics(wc: pd.DataFrame, wa: pd.DataFrame, k: int = 0) -> pd.DataFrame:
    """k주 전 시점 기준 종목별 지표."""
    if k:
        wc, wa = wc.iloc[:-k], wa.iloc[:-k]
    last = wc.iloc[-1]

    def ret(n):
        return (last / wc.iloc[-1 - n] - 1) * 100 if len(wc) > n else pd.Series(np.nan, index=wc.columns)

    ma13, ma20, ma26, ma52 = (wc.rolling(n, min_periods=n).mean().iloc[-1] for n in (13, 20, 26, 52))
    hi52 = wc.rolling(52, min_periods=20).max().iloc[-1]
    lo52 = wc.rolling(52, min_periods=20).min().iloc[-1]
    base_amt = wa.iloc[-11:-1].replace(0, np.nan).mean()
    return pd.DataFrame({
        "r1w": ret(1), "r4w": ret(4), "r12w": ret(12), "r26w": ret(26), "r52w": ret(52),
        "above20": (last > ma20).where(ma20.notna()),
        "aligned": ((last > ma13) & (ma13 > ma26) & (ma26 > ma52)).where(ma52.notna()),
        "dd52": (last / hi52 - 1) * 100,   # 52주 고점 대비 하락률 (0 이하)
        "up52": (last / lo52 - 1) * 100,   # 52주 저점 대비 상승률 (0 이상)
        "amt": wa.iloc[-1] / base_amt,
        "amt_now": wa.iloc[-1], "amt_base": base_amt,
    })


def _wmean(x: pd.Series, w: pd.Series) -> float:
    m = x.notna() & w.notna()
    return float((x[m] * w[m]).sum() / w[m].sum()) if m.any() and w[m].sum() > 0 else np.nan


def sector_table(members: pd.DataFrame, sm: pd.DataFrame) -> pd.DataFrame:
    """섹터 집계. members에 'w'(가중치, 보통 시총) 열이 있으면 수익률을 가중평균한다.
    거래대금배수는 섹터 전체 거래대금 합 ÷ 직전 10주 평균 합 (실제 돈의 흐름)."""
    df = members.merge(sm, left_on="code", right_index=True, how="inner")
    if "w" not in df:
        df["w"] = 1.0
    rows = {}
    for sec, g in df.groupby("섹터"):
        base = g["amt_base"].sum()
        rows[sec] = {
            "종목수": len(g),
            "r1w": _wmean(g["r1w"], g["w"]), "r4w": _wmean(g["r4w"], g["w"]), "r12w": _wmean(g["r12w"], g["w"]),
            "breadth": g["above20"].astype(float).mean() * 100,
            "aligned": g["aligned"].astype(float).mean() * 100,
            "dd52": _wmean(g["dd52"], g["w"]), "up52": _wmean(g["up52"], g["w"]),
            "amt": g["amt_now"].sum() / base if base > 0 else np.nan,
            "up1w": (g["r1w"] > 0).mean() * 100,
        }
    out = pd.DataFrame.from_dict(rows, orient="index")
    pct = pd.DataFrame({c: out[c].rank(pct=True) for c in WEIGHTS})
    out["점수"] = sum(pct[c].fillna(0.5) * w for c, w in WEIGHTS.items()) * 100
    out["순위"] = out["점수"].rank(ascending=False, method="min").astype(int)
    return out.sort_values("점수", ascending=False)


def weekly_sector_returns(members: pd.DataFrame, wc: pd.DataFrame, weeks: int = 12) -> pd.DataFrame:
    """섹터별 주간 수익률(가중) — 행: 주, 열: 섹터"""
    wr = wc.pct_change(fill_method=None).iloc[-weeks:] * 100
    cols = {}
    for sec, g in members.groupby("섹터"):
        g = g[g["code"].isin(wr.columns)]
        if len(g):
            w = g.set_index("code")["w"] if "w" in g else pd.Series(1.0, index=g["code"])
            x = wr[w.index]
            cols[sec] = (x * w).sum(axis=1, min_count=1) / x.notna().mul(w).sum(axis=1)
    return pd.DataFrame(cols)


def leader_history(members, wc, wa, weeks=8, top=3):
    """최근 n주 동안 매주 점수 상위 섹터"""
    rows = []
    for k in range(weeks - 1, -1, -1):
        if len(wc) - k < 15:
            continue
        t = sector_table(members, stock_metrics(wc, wa, k))
        rows.append({"주": wc.index[-1 - k].strftime("%m/%d"),
                     **{f"{i + 1}위": f"{s} ({t.loc[s, '점수']:.0f})" for i, s in enumerate(t.index[:top])}})
    return pd.DataFrame(rows)


def daily_sector_change(members: pd.DataFrame, close: pd.DataFrame) -> pd.Series:
    """마지막 거래일 섹터별 등락률(가중, %)"""
    dr = close.pct_change(fill_method=None).iloc[-1] * 100
    m = members.assign(d=members["code"].map(dr))
    if "w" not in m:
        m["w"] = 1.0
    return pd.Series({sec: _wmean(g["d"], g["w"]) for sec, g in m.groupby("섹터")})
