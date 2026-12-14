"""주도섹터 모니터 — 데이터 받기 (앱·텔레그램 리포트 공용, 스트림릿 의존 없음)

- 네이버 증권 시가총액 순위: 전 종목 코드·이름·현재가·등락률·시총(억)
- 네이버 증권 업종별 시세: 업종 분류(79개)와 소속 종목
- FinanceDataReader: 일봉 종가·거래량, 지수
"""
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import FinanceDataReader as fdr
import numpy as np
import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Referer": "https://finance.naver.com/"}
NAVER = "https://finance.naver.com"
TAG = re.compile(r"<[^>]+>")
ITEM = re.compile(r'/item/main\.naver\?code=(\d{6})"[^>]*>([^<]+)</a>')


def _num(x):
    try:
        return float(str(x).replace(",", "").replace("%", "").replace("+", "").strip())
    except Exception:
        return np.nan


def _get(url):
    r = requests.get(url, headers=UA, timeout=15)
    r.raise_for_status()
    return r.content.decode("euc-kr", errors="replace")


def _brief(html):
    t = TAG.sub(" ", html)
    return f"응답 {len(html):,}자 · {' '.join(t.split())[:80]}"


def _section(html, cls):
    """본문 표만 잘라냄 (옆의 '인기 검색 종목' 링크 섞임 방지)"""
    i = html.find(f'class="{cls}"')
    if i < 0:
        return html
    j = html.find("</table>", i)
    return html[i:j if j > 0 else None]


# ───────────── 네이버: 시가총액 순위 (전 종목) ─────────────
def parse_market_sum(html):
    rows = []
    sec = _section(html, "type_2")
    if not ITEM.search(sec):
        sec = html
    for tr in sec.split("<tr")[1:]:
        m = ITEM.search(tr)
        if not m:
            continue
        nums = [TAG.sub("", x).strip() for x in re.findall(r'<td class="number"[^>]*>(.*?)</td>', tr, re.S)]
        if len(nums) < 5:
            continue
        rows.append({"code": m.group(1), "name": m.group(2).strip(),
                     "price": _num(nums[0]), "chg": _num(nums[2]), "marcap": _num(nums[4])})
    return rows


def naver_market_sum():
    """코스피·코스닥 전 종목 (code, name, market, price, chg, marcap[억])"""
    def pages(sosok):
        out, seen = [], set()
        for page in range(1, 80):
            html = _get(f"{NAVER}/sise/sise_market_sum.naver?sosok={sosok}&page={page}")
            rows = [r for r in parse_market_sum(html) if r["code"] not in seen]
            if not rows:
                if page == 1:
                    raise RuntimeError("네이버 시가총액 페이지를 읽지 못함 — " + _brief(html))
                break
            seen.update(r["code"] for r in rows)
            out += rows
        return out

    with ThreadPoolExecutor(2) as ex:
        kospi, kosdaq = ex.map(pages, (0, 1))
    df = pd.DataFrame([{**r, "market": "KOSPI"} for r in kospi] + [{**r, "market": "KOSDAQ"} for r in kosdaq])
    if df.empty:
        raise RuntimeError("네이버 시가총액 목록이 비어 있음")
    return df.drop_duplicates("code")


# ───────────── 네이버: 업종 분류 ─────────────
UPJ = re.compile(r'sise_group_detail\.naver\?type=upjong&(?:amp;)?no=(\d+)["\'][^>]*>(.*?)</a>', re.S)


def parse_upjong_list(html):
    found = UPJ.findall(_section(html, "type_1")) or UPJ.findall(html)
    out, seen = [], set()
    for no, nm in found:
        nm = TAG.sub("", nm).strip()
        if nm and no not in seen:
            seen.add(no); out.append((no, nm))
    return out


def parse_upjong_detail(html):
    return [code for code, _ in ITEM.findall(_section(html, "type_5"))]


def _short(s):
    s = re.sub(r"\s*제조업$", "", str(s).strip())
    return re.sub(r"업$", "", s)


def krx_sectors():
    """거래소(KRX) 업종 분류 (섹터, code) — 해외 서버에서도 됨"""
    df = fdr.StockListing("KRX-DESC").rename(columns={"Code": "code"})
    df = df[df["Sector"].notna() & (df["Sector"].astype(str).str.strip() != "")]
    return pd.DataFrame({"섹터": df["Sector"].map(_short), "code": df["code"]}).drop_duplicates()


def krx_industry():
    """code → 업종명 (분류 밖 종목의 섹터 제안용) — 실패하면 저장된 사본"""
    try:
        df = krx_sectors().rename(columns={"섹터": "업종"})
        if len(df) > 500:
            _save(df, INDUSTRY_CACHE)
        return df
    except Exception:
        cache = _read_cache(INDUSTRY_CACHE)
        if cache is not None and len(cache):
            cache["code"] = cache["code"].str.zfill(6)
            return cache[["업종", "code"]]
        return pd.DataFrame(columns=["업종", "code"])


def load_sectors_auto():
    """(업종표, 출처, 메모) — 네이버 업종 → KRX 업종 순으로 시도"""
    try:
        return naver_upjong(), "네이버 업종", ""
    except Exception as e:
        note = f"네이버 실패: {e}"
    try:
        return krx_sectors(), "KRX 업종", note
    except Exception as e:
        return None, "", note + f" / KRX 실패: {e}"


def naver_upjong():
    """업종(섹터) ↔ 종목코드 (섹터, code)"""
    html = _get(f"{NAVER}/sise/sise_group.naver?type=upjong")
    groups = parse_upjong_list(html)
    if not groups:
        raise RuntimeError("네이버 업종 목록이 비어 있음 — " + _brief(html))

    def one(g):
        no, nm = g
        try:
            return [(nm, c) for c in parse_upjong_detail(_get(f"{NAVER}/sise/sise_group_detail.naver?type=upjong&no={no}"))]
        except Exception:
            return []

    with ThreadPoolExecutor(8) as ex:
        rows = [r for part in ex.map(one, groups) for r in part]
    if not rows:
        raise RuntimeError("네이버 업종 종목이 비어 있음")
    return pd.DataFrame(rows, columns=["섹터", "code"]).drop_duplicates()


# ───────────── 상장목록 (네이버 → FDR 순으로 시도) ─────────────
LISTING_NOTE = {"source": "", "note": ""}
HERE = Path(__file__).parent
LISTING_CACHE = HERE / "listing_cache.csv"     # 종목 목록 사본 (받기 실패 시 사용)
INDUSTRY_CACHE = HERE / "industry_cache.csv"   # 종목별 업종 사본


def _save(df, path):
    try:
        df.to_csv(path, index=False, encoding="utf-8")
    except Exception:
        pass


def _read_cache(path):
    try:
        return pd.read_csv(path, dtype={"code": str})
    except Exception:
        return None


def load_listing() -> pd.DataFrame:
    """code, name, market, price, chg, marcap(억) — 네이버 → KRX → KRX-DESC → 저장된 사본 순"""
    try:
        df = _load_listing_live()
        if len(df) > 500:
            _save(df, LISTING_CACHE)
        return df
    except Exception as e:
        cache = _read_cache(LISTING_CACHE)
        if cache is None or cache.empty:
            raise RuntimeError(f"종목 목록을 받지 못했고 사본(listing_cache.csv)도 없음: {e}")
        LISTING_NOTE.update(source="사본(listing_cache.csv)",
                            note=LISTING_NOTE.get("note", "") + f" / 실시간 목록 실패: {e}")
        cache["code"] = cache["code"].str.zfill(6)
        for col in ("price", "chg", "marcap"):
            cache[col] = pd.to_numeric(cache.get(col), errors="coerce")
        cache["price"] = cache["chg"] = np.nan   # 옛 값은 쓰지 않음 (시세에서 다시 계산)
        return cache[["code", "name", "market", "price", "chg", "marcap"]]


def _load_listing_live() -> pd.DataFrame:
    try:
        df = naver_market_sum()
        LISTING_NOTE.update(source="네이버", note="")
        return df
    except Exception as e:
        LISTING_NOTE.update(note=f"네이버 실패: {e}")
    def pick(df, names):
        for n in names:
            if n in df.columns:
                return df[n]
        return np.nan

    try:
        raw = fdr.StockListing("KRX")
        df = pd.DataFrame({
            "code": pick(raw, ["Code", "Symbol"]), "name": pick(raw, ["Name"]),
            "market": pick(raw, ["Market"]), "price": pick(raw, ["Close", "Price"]),
            "chg": pick(raw, ["ChagesRatio", "ChangesRatio", "ChangeRatio", "ChgRatio", "Chg"]),
            "marcap": pd.to_numeric(pick(raw, ["Marcap", "MarketCap"]), errors="coerce") / 1e8,
        })
        LISTING_NOTE["source"] = "KRX"
    except Exception:
        raw = fdr.StockListing("KRX-DESC")
        df = pd.DataFrame({"code": pick(raw, ["Code", "Symbol"]), "name": pick(raw, ["Name"]),
                           "market": pick(raw, ["Market"])})
        df["price"] = df["chg"] = df["marcap"] = np.nan
        LISTING_NOTE["source"] = "KRX-DESC"
    for col in ("price", "chg", "marcap"):   # 칸이 없거나 글자로 들어와도 숫자로
        if col not in df:
            df[col] = np.nan
        df[col] = pd.to_numeric(df[col].astype(str).str.replace(",", "").str.replace("%", ""), errors="coerce")
    return df[["code", "name", "market", "price", "chg", "marcap"]]


def load_prices(codes, start, workers=16):
    """일봉 종가·거래량 (FinanceDataReader)"""
    def one(c):
        try:
            d = fdr.DataReader(c, start)
            return c, d[["Close", "Volume"]] if len(d) else None
        except Exception:
            return c, None

    with ThreadPoolExecutor(workers) as ex:
        res = {c: d for c, d in ex.map(one, codes) if d is not None}
    close = pd.DataFrame({c: d["Close"] for c, d in res.items()})
    vol = pd.DataFrame({c: d["Volume"] for c, d in res.items()})
    return close, vol


def load_index(sym, start):
    try:
        return fdr.DataReader(sym, start)["Close"]
    except Exception:
        return pd.Series(dtype=float)


# ───────────── 네이버 테마 (섹터 자동 편입용) ─────────────
THEME_CACHE = HERE / "theme_cache.csv"
THEME_NOTE = {"source": "", "note": ""}


def _dict_lists(obj):
    """JSON 안의 '딕셔너리 목록'을 모두 찾아냄 (응답 구조가 바뀌어도 동작하게)"""
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            yield obj
        for x in obj:
            yield from _dict_lists(x)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _dict_lists(v)


def _pick(d, keys):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def _themes_json():
    hdr = {**UA, "Referer": "https://m.stock.naver.com/"}
    groups = []
    for page in range(1, 10):
        r = requests.get(f"https://m.stock.naver.com/api/stocks/theme?page={page}&pageSize=100", headers=hdr, timeout=15)
        r.raise_for_status()
        new = 0
        for lst in _dict_lists(r.json()):
            for it in lst:
                no, nm = _pick(it, ["no", "themeNo", "groupNo", "id"]), _pick(it, ["name", "themeName", "groupName"])
                if no and nm and (no, nm) not in groups:
                    groups.append((str(no), str(nm))); new += 1
        if new == 0:
            break
    if not groups:
        raise RuntimeError("테마 목록(JSON)이 비어 있음")

    def one(g):
        no, nm = g
        try:
            r = requests.get(f"https://m.stock.naver.com/api/stocks/theme/{no}?page=1&pageSize=100", headers=hdr, timeout=15)
            out = []
            for lst in _dict_lists(r.json()):
                for it in lst:
                    code = str(_pick(it, ["itemCode", "code", "reutersCode"]) or "")[:6]
                    if re.fullmatch(r"\d{6}", code):
                        out.append((nm, code, _pick(it, ["stockName", "itemName", "name"]) or ""))
            return out
        except Exception:
            return []

    with ThreadPoolExecutor(8) as ex:
        rows = [r for part in ex.map(one, groups) for r in part]
    return rows


THEME_LINK = re.compile(r'sise_group_detail\.naver\?type=theme&(?:amp;)?no=(\d+)["\'][^>]*>(.*?)</a>', re.S)


def _themes_html():
    groups, seen = [], set()
    for page in range(1, 15):
        found = THEME_LINK.findall(_get(f"{NAVER}/sise/theme.naver?&page={page}"))
        new = [(no, TAG.sub("", nm).strip()) for no, nm in found if no not in seen]
        if not new:
            break
        for no, nm in new:
            seen.add(no); groups.append((no, nm))
    if not groups:
        raise RuntimeError("테마 목록(HTML)이 비어 있음")

    def one(g):
        no, nm = g
        try:
            html = _section(_get(f"{NAVER}/sise/sise_group_detail.naver?type=theme&no={no}"), "type_5")
            return [(nm, code, name.strip()) for code, name in ITEM.findall(html)]
        except Exception:
            return []

    with ThreadPoolExecutor(8) as ex:
        return [r for part in ex.map(one, groups) for r in part]


def load_themes():
    """(테마, code, name) — 네이버 새 데이터 → 옛 페이지 → 저장된 사본 순"""
    notes = []
    for label, fn in (("네이버 새 데이터", _themes_json), ("네이버 옛 페이지", _themes_html)):
        try:
            rows = fn()
            if len(rows) > 300:
                df = pd.DataFrame(rows, columns=["테마", "code", "name"]).drop_duplicates(["테마", "code"])
                _save(df, THEME_CACHE)
                THEME_NOTE.update(source=label, note="; ".join(notes))
                return df
            notes.append(f"{label}: {len(rows)}개뿐")
        except Exception as e:
            notes.append(f"{label}: {e}")
    cache = _read_cache(THEME_CACHE)
    THEME_NOTE.update(source="사본(theme_cache.csv)" if cache is not None else "없음", note="; ".join(notes))
    if cache is None:
        return pd.DataFrame(columns=["테마", "code", "name"])
    cache["code"] = cache["code"].str.zfill(6)
    return cache
