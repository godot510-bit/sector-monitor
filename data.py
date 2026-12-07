"""주도섹터 모니터 — 데이터 받기 (앱·텔레그램 리포트 공용, 스트림릿 의존 없음)"""
import re
from concurrent.futures import ThreadPoolExecutor

import FinanceDataReader as fdr
import numpy as np
import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Referer": "https://m.stock.naver.com/"}


def _num(x):
    try:
        return float(str(x).replace(",", "").replace("%", "").replace("+", ""))
    except Exception:
        return np.nan


def load_listing() -> pd.DataFrame:
    """상장목록 (code, name, marcap) — KRX가 막히면 KRX-DESC로"""
    try:
        df = fdr.StockListing("KRX").rename(columns={"Code": "code", "Name": "name", "Marcap": "marcap"})
    except Exception:
        df = fdr.StockListing("KRX-DESC").rename(columns={"Code": "code", "Name": "name"})
        df["marcap"] = np.nan
    return df[["code", "name", "marcap"]]


def load_prices(codes, start):
    """일봉 종가·거래량 (FinanceDataReader)"""
    def one(c):
        try:
            d = fdr.DataReader(c, start)
            return c, d[["Close", "Volume"]] if len(d) else None
        except Exception:
            return c, None

    with ThreadPoolExecutor(8) as ex:
        res = {c: d for c, d in ex.map(one, codes) if d is not None}
    close = pd.DataFrame({c: d["Close"] for c, d in res.items()})
    vol = pd.DataFrame({c: d["Volume"] for c, d in res.items()})
    return close, vol


def load_index(sym, start):
    try:
        return fdr.DataReader(sym, start)["Close"]
    except Exception:
        return pd.Series(dtype=float)


# ───────────── 실시간 시세 (네이버 증권) ─────────────
def _quotes_new(codes):
    out = {}
    for i in range(0, len(codes), 20):
        chunk = ",".join(codes[i:i + 20])
        r = requests.get(f"https://polling.finance.naver.com/api/realtime/domestic/stock/{chunk}",
                         headers=UA, timeout=10)
        r.raise_for_status()
        for d in r.json().get("datas", []):
            out[d["itemCode"]] = {"price": _num(d.get("closePrice")),
                                  "chg": _num(d.get("fluctuationsRatio"))}
    return out


def _quotes_old(codes):
    out = {}
    for i in range(0, len(codes), 20):
        q = ",".join(codes[i:i + 20])
        r = requests.get(f"https://polling.finance.naver.com/api/realtime?query=SERVICE_ITEM:{q}",
                         headers=UA, timeout=10)
        r.raise_for_status()
        for d in r.json()["result"]["areas"][0]["datas"]:
            out[d["cd"]] = {"price": _num(d.get("nv")),
                            "chg": _num(d.get("cr")) * (-1 if str(d.get("rf")) in ("4", "5") else 1)}
    return out


def parse_marcap_eok(s):
    """'1,034조 5,812억' → 억원 단위 숫자"""
    if s is None:
        return np.nan
    s = str(s).replace(",", "").replace(" ", "")
    jo = re.search(r"([\d.]+)조", s)
    eok = re.search(r"([\d.]+)억", s)
    if not jo and not eok:
        return np.nan
    return (float(jo.group(1)) * 10000 if jo else 0) + (float(eok.group(1)) if eok else 0)


def _marcap_one(code):
    try:
        r = requests.get(f"https://m.stock.naver.com/api/stock/{code}/integration", headers=UA, timeout=10)
        r.raise_for_status()
        for t in r.json().get("totalInfos", []):
            if t.get("code") == "marketValue" or t.get("key") == "시총":
                return code, parse_marcap_eok(t.get("value"))
    except Exception:
        pass
    return code, np.nan


def load_quotes(codes) -> pd.DataFrame:
    """현재가·등락률·시총(억) — index=code. 실패한 값은 NaN."""
    codes = list(codes)
    q = {}
    for fn in (_quotes_new, _quotes_old):
        try:
            q = fn(codes)
            if q:
                break
        except Exception:
            continue
    with ThreadPoolExecutor(8) as ex:
        mc = dict(ex.map(_marcap_one, codes))
    df = pd.DataFrame(index=codes)
    df["price"] = [q.get(c, {}).get("price", np.nan) for c in codes]
    df["chg"] = [q.get(c, {}).get("chg", np.nan) for c in codes]
    df["marcap"] = [mc.get(c, np.nan) for c in codes]
    return df
