"""종목 목록 사본 만들기 — 내 PC(국내 인터넷)에서 한 번 실행

    python make_listing.py

결과: listing_cache.csv (전 종목 코드·이름·시총), industry_cache.csv (종목별 업종), theme_cache.csv (네이버 테마)
두 파일을 GitHub sector-monitor 저장소에 올리면, 해외 서버에서 목록 받기가 막혀도 리포트가 나갑니다.
추가 설치 필요 없음 (파이썬 기본 기능만 사용). 진행 기록은 make_listing_log.txt에 남습니다.
"""
import csv
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Referer": "https://m.stock.naver.com/", "Accept": "*/*"}
TAG = re.compile(r"<[^>]+>")
ITEM = re.compile(r'/item/main\.naver\?code=(\d{6})"[^>]*>([^<]+)</a>')
LOG = []


def log(msg):
    print(msg)
    LOG.append(str(msg))


def get(url, enc=None):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        raw, final = r.read(), r.geturl()
    for e in ([enc] if enc else []) + ["utf-8", "euc-kr", "cp949"]:
        try:
            text = raw.decode(e)
            break
        except Exception:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    LOG.append(f"[GET] {url}\n  → {final} · {len(raw):,}바이트\n  앞부분: {' '.join(TAG.sub(' ', text[:600]).split())[:300]}")
    return text


def num(x):
    try:
        return float(str(x).replace(",", "").replace("%", "").replace("+", "").strip())
    except Exception:
        return ""


def write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


# ───────────── 방법 1: 네이버 옛 시가총액 페이지 ─────────────
def naver_old():
    out, seen = [], set()
    for sosok, mk in ((0, "KOSPI"), (1, "KOSDAQ")):
        for page in range(1, 80):
            html = get(f"https://finance.naver.com/sise/sise_market_sum.naver?sosok={sosok}&page={page}", "euc-kr")
            rows = 0
            for tr in html.split("<tr")[1:]:
                m = ITEM.search(tr)
                if not m or m.group(1) in seen:
                    continue
                nums = [TAG.sub("", x).strip() for x in re.findall(r'<td class="number"[^>]*>(.*?)</td>', tr, re.S)]
                if len(nums) >= 5:
                    out.append([m.group(1), m.group(2).strip(), mk, num(nums[0]), num(nums[2]), num(nums[4])])
                    seen.add(m.group(1)); rows += 1
            if rows == 0:
                break
            print(f"  {mk} {page}쪽 … 누적 {len(out)}개", end="\r")
    print()
    return out


# ───────────── 방법 2: 네이버 새 모바일 데이터(JSON) ─────────────
def _find(d, keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return ""


def naver_json():
    out, seen = [], set()
    for mk in ("KOSPI", "KOSDAQ"):
        for page in range(1, 60):
            txt = get(f"https://m.stock.naver.com/api/stocks/marketValue/{mk}?page={page}&pageSize=100")
            data = json.loads(txt)
            items = data.get("stocks") if isinstance(data, dict) else data
            if not items:
                break
            new = 0
            for it in items:
                code = str(_find(it, ["itemCode", "reutersCode", "code", "symbolCode"]))[:6]
                if not re.fullmatch(r"\d{6}", code) or code in seen:
                    continue
                cap = num(_find(it, ["marketValue", "marketCap"]))
                out.append([code, _find(it, ["stockName", "name", "itemName"]), mk,
                            num(_find(it, ["closePrice", "nowPrice", "price"])),
                            num(_find(it, ["fluctuationsRatio", "changeRate"])), cap])
                seen.add(code); new += 1
            if new == 0:
                break
            print(f"  {mk} {page}쪽 … 누적 {len(out)}개", end="\r")
    print()
    return out


# ───────────── 방법 3: 거래소 KIND 상장회사 목록 (업종 포함, 시총 없음) ─────────────
def kind():
    html = get("https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13", "euc-kr")
    rows = [re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S) for tr in html.split("<tr")[1:]]
    rows = [[TAG.sub("", c).strip() for c in r] for r in rows if r]
    head = rows[0]
    ci = {h: i for i, h in enumerate(head)}
    i_name, i_code = ci.get("회사명", 0), ci.get("종목코드", 2)
    i_ind, i_mk = ci.get("업종"), ci.get("시장구분")
    out, ind = [], []
    for r in rows[1:]:
        if len(r) <= i_code:
            continue
        code = r[i_code].zfill(6)
        if not re.fullmatch(r"\d{6}", code):
            continue
        mk = r[i_mk] if i_mk is not None and i_mk < len(r) else ""
        out.append([code, r[i_name], mk, "", "", ""])
        if i_ind is not None and i_ind < len(r) and r[i_ind]:
            ind.append([re.sub(r"\s*제조업$", "", r[i_ind]), code])
    return out, ind


# ───────────── 업종: 네이버 업종 페이지 ─────────────
UPJ = re.compile(r'sise_group_detail\.naver\?type=upjong&(?:amp;)?no=(\d+)["\'][^>]*>(.*?)</a>', re.S)


def naver_upjong():
    groups, seen = [], set()
    for no, nm in UPJ.findall(get("https://finance.naver.com/sise/sise_group.naver?type=upjong", "euc-kr")):
        nm = TAG.sub("", nm).strip()
        if nm and no not in seen:
            seen.add(no); groups.append((no, nm))

    def one(g):
        no, nm = g
        try:
            html = get(f"https://finance.naver.com/sise/sise_group_detail.naver?type=upjong&no={no}", "euc-kr")
            return [(nm, c) for c, _ in ITEM.findall(html)]
        except Exception:
            return []

    with ThreadPoolExecutor(8) as ex:
        ind = [r for part in ex.map(one, groups) for r in part]
    seen_c, uniq = set(), []
    for nm, c in ind:
        if c not in seen_c:
            seen_c.add(c); uniq.append([nm, c])
    return uniq


# ───────────── 테마: 네이버 새 데이터(JSON) → 옛 페이지 ─────────────
def _dict_lists(obj):
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            yield obj
        for x in obj:
            yield from _dict_lists(x)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _dict_lists(v)


def themes_json():
    groups = []
    for page in range(1, 10):
        data = json.loads(get(f"https://m.stock.naver.com/api/stocks/theme?page={page}&pageSize=100"))
        new = 0
        for lst in _dict_lists(data):
            for it in lst:
                no, nm = _find(it, ["no", "themeNo", "groupNo", "id"]), _find(it, ["name", "themeName", "groupName"])
                if no and nm and (str(no), str(nm)) not in groups:
                    groups.append((str(no), str(nm))); new += 1
        if new == 0:
            break

    def one(g):
        no, nm = g
        try:
            data = json.loads(get(f"https://m.stock.naver.com/api/stocks/theme/{no}?page=1&pageSize=100"))
            out = []
            for lst in _dict_lists(data):
                for it in lst:
                    code = str(_find(it, ["itemCode", "code", "reutersCode"]))[:6]
                    if re.fullmatch(r"\d{6}", code):
                        out.append([nm, code, _find(it, ["stockName", "itemName", "name"])])
            return out
        except Exception:
            return []

    with ThreadPoolExecutor(8) as ex:
        return [r for part in ex.map(one, groups) for r in part]


THEME_LINK = re.compile(r'sise_group_detail\.naver\?type=theme&(?:amp;)?no=(\d+)["\'][^>]*>(.*?)</a>', re.S)


def themes_html():
    groups, seen = [], set()
    for page in range(1, 15):
        new = [(no, TAG.sub("", nm).strip()) for no, nm in
               THEME_LINK.findall(get(f"https://finance.naver.com/sise/theme.naver?&page={page}", "euc-kr"))
               if no not in seen]
        if not new:
            break
        for no, nm in new:
            seen.add(no); groups.append((no, nm))

    def one(g):
        no, nm = g
        try:
            html = get(f"https://finance.naver.com/sise/sise_group_detail.naver?type=theme&no={no}", "euc-kr")
            return [[nm, c, n.strip()] for c, n in ITEM.findall(html)]
        except Exception:
            return []

    with ThreadPoolExecutor(8) as ex:
        return [r for part in ex.map(one, groups) for r in part]


def main():
    listing, industry = [], []
    for name, fn in (("네이버 옛 페이지", naver_old), ("네이버 새 데이터", naver_json)):
        log(f"\n1) 전 종목 목록 — {name} 시도…")
        try:
            listing = fn()
            log(f"   {len(listing):,}개")
        except Exception as e:
            log(f"   실패: {e}")
        if len(listing) >= 500:
            break

    log("\n2) 거래소 KIND 목록 시도 (업종 포함)…")
    try:
        k_list, k_ind = kind()
        log(f"   종목 {len(k_list):,}개 · 업종 {len(k_ind):,}개")
        if len(listing) < 500:
            listing = k_list
        industry = k_ind
    except Exception as e:
        log(f"   실패: {e}")

    if len(industry) < 500:
        log("\n3) 네이버 업종 분류 시도…")
        try:
            industry = naver_upjong()
            log(f"   {len(industry):,}개")
        except Exception as e:
            log(f"   실패: {e}")

    themes = []
    for name, fn in (("네이버 새 데이터", themes_json), ("네이버 옛 페이지", themes_html)):
        log(f"\n4) 네이버 테마 — {name} 시도…")
        try:
            themes = fn()
            log(f"   {len(themes):,}개")
        except Exception as e:
            log(f"   실패: {e}")
        if len(themes) > 300:
            write_csv("theme_cache.csv", ["테마", "code", "name"], themes)
            log(f"→ theme_cache.csv 저장 ({len(themes):,}개)")
            break

    if len(listing) >= 500:
        write_csv("listing_cache.csv", ["code", "name", "market", "price", "chg", "marcap"], listing)
        log(f"\n→ listing_cache.csv 저장 ({len(listing):,}개)")
    if len(industry) >= 500:
        write_csv("industry_cache.csv", ["업종", "code"], industry)
        log(f"→ industry_cache.csv 저장 ({len(industry):,}개)")

    with open("make_listing_log.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(LOG))
    if len(listing) >= 500:
        log("\n완료! listing_cache.csv (와 industry_cache.csv)를 GitHub sector-monitor 저장소에 올리세요.")
    else:
        log("\n목록을 받지 못했습니다. 같은 폴더의 make_listing_log.txt 파일을 Claude에게 보내 주세요.")


if __name__ == "__main__":
    main()
