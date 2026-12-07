"""네이버페이 증권 실시간 시세(한국·미국 공통).

- 한국: polling.finance.naver.com/api/realtime/domestic/stock/{6자리}
  정규장 현재가, 넥스트레이드(NXT) 장전·장후 거래 중이면 그 가격(overMarketPriceInfo)을 쓴다.
- 미국: polling.finance.naver.com/api/realtime/worldstock/stock/{로이터코드}
  네이버 표기상 지연 없음(delayTime 0). 프리마켓·애프터마켓 중이면 그 가격을 쓴다.
  로이터코드(AMD.O, SOXL.K 등)는 네이버 검색으로 찾아 docs/data/naver_codes.json 에 저장해 둔다.
실패하면 None → 호출한 쪽이 기존 방식(야후·FinanceDataReader)으로 대신한다.
"""
from __future__ import annotations

import time

import requests

from common import DATA, load_json, save_json

H = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36",
     "Referer": "https://m.stock.naver.com/"}
CODES = DATA / "naver_codes.json"
_codes: dict | None = None


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except Exception:  # noqa: BLE001
        return None


def is_kr(t: str) -> bool:
    return t.endswith((".KS", ".KQ"))


def reuters(t: str) -> str | None:
    """미국 종목 → 네이버 로이터코드."""
    global _codes
    if _codes is None:
        _codes = load_json(CODES, {})
    if t in _codes:
        return _codes[t]
    sym = t.replace("-", ".")
    try:
        r = requests.get("https://ac.stock.naver.com/ac", params={"q": sym, "target": "stock"}, headers=H, timeout=8)
        items = r.json().get("items", [])
        hit = next((i for i in items if i.get("nationCode") == "USA" and i.get("code", "").upper() == sym.upper()), None)
        code = hit.get("reutersCode") if hit else None
    except Exception:  # noqa: BLE001
        code = None
    if code:
        _codes[t] = code
        save_json(CODES, _codes)
    return code


def quote(t: str) -> dict | None:
    """{"p": 현재가(장전·장후 포함), "hi": 정규장 고가, "lo": 정규장 저가, "prev": 전일 종가,
        "session": regular|pre|after|closed, "at": 거래 시각} 또는 None."""
    if is_kr(t):
        url = f"https://polling.finance.naver.com/api/realtime/domestic/stock/{t[:6]}"
    else:
        code = reuters(t)
        if not code:
            return None
        url = f"https://polling.finance.naver.com/api/realtime/worldstock/stock/{code}"
    for i in range(2):
        try:
            d = requests.get(url, headers=H, timeout=8).json()["datas"][0]
            break
        except Exception:  # noqa: BLE001
            if i:
                return None
            time.sleep(1)
    p = _num(d.get("closePriceRaw") or d.get("closePrice"))
    if p is None:
        return None
    chg = _num(d.get("compareToPreviousClosePriceRaw") or d.get("compareToPreviousClosePrice")) or 0
    out = {"p": p, "prev": round(p - chg, 4), "hi": _num(d.get("highPriceRaw") or d.get("highPrice")),
           "lo": _num(d.get("lowPriceRaw") or d.get("lowPrice")), "at": d.get("localTradedAt"),
           "session": "regular" if d.get("marketStatus") == "OPEN" else "closed"}
    om = d.get("overMarketPriceInfo") or {}
    # 정규장(KRX·미국 본장)이 열려 있으면 정규장 가격·세션 사용. 한국은 장중에도 넥스트레이드(NXT)가 함께 열려
    # overMarket이 OPEN으로 오는데, 이걸 시간외로 보면 장중 손절 확정·알림이 막힘(12/7 일진전기)
    if out["session"] != "regular" and om.get("overMarketStatus") == "OPEN" and _num(om.get("overPriceRaw") or om.get("overPrice")):
        out["p"] = _num(om.get("overPriceRaw") or om.get("overPrice"))
        out["session"] = "pre" if "PRE" in str(om.get("tradingSessionType", "")).upper() else "after"
        out["at"] = om.get("localTradedAt") or out["at"]
    return out


def quotes(tickers) -> dict:
    res = {}
    for t in tickers:
        q = quote(t)
        if q:
            res[t] = q
        time.sleep(0.15)
    return res
