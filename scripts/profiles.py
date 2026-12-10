"""종목 소개(섹터·산업·사업 내용): docs/data/profiles.json

한국: 네이버 기업정보(WiseReport) 기업개요 — 거래소 업종, WICS 산업, 사업 요약(한국어)
미국: 야후 — sector·industry(한국어로 옮김), 사업 요약(영문 → 예약 작업이 ko 한 줄을 채움)
추천된 적 있는 종목만, 30일 캐시, 한 번에 최대 40종목.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import requests

from common import DATA, load_json, now_kst, save_json

OUT = DATA / "profiles.json"
PER_RUN = 80
UA = {"User-Agent": "Mozilla/5.0 (stock-picks bot)"}
SECTOR_KO = {"Technology": "정보기술", "Healthcare": "헬스케어", "Financial Services": "금융", "Consumer Cyclical": "경기소비재",
             "Consumer Defensive": "필수소비재", "Industrials": "산업재", "Energy": "에너지", "Basic Materials": "소재",
             "Communication Services": "커뮤니케이션", "Utilities": "유틸리티", "Real Estate": "부동산"}


def _clean(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip()


def kr_profile(code: str) -> dict | None:
    r = requests.get(f"https://navercomp.wisereport.co.kr/v2/company/c1010001.aspx?cmp_cd={code}", headers=UA, timeout=20)
    r.encoding = "utf-8"
    h = r.text
    out = {}
    m = re.search(r"(KSE|KOSPI|KOSDAQ)\s*:\s*([^<\n]+?)\s*(?:<|\n)", h)
    if m:
        out["sector"] = m.group(2).strip()
    m = re.search(r"WICS\s*:\s*([^<\n]+?)\s*(?:<|\n)", h)
    if m:
        out["industry"] = m.group(1).strip()
    lis = re.findall(r'<li class="dot_cmp"[^>]*>(.*?)</li>', h, re.S)   # data-cd 속성이 붙음
    if lis:
        out["summary"] = " ".join(_clean(x) for x in lis[:3])[:400]
    elif not load_json(DATA / "profiles_debug.json", {}).get("full"):
        save_json(DATA / "profiles_debug.json", {"code": code, "full": True, "html": h})
    return out or None


def us_profile(t: str) -> dict | None:
    import yfinance as yf
    i = yf.Ticker(t).info or {}
    if not i:
        return None
    s = i.get("longBusinessSummary") or ""
    first = re.split(r"(?<=\.)\s", s)
    return {"sector": SECTOR_KO.get(i.get("sector"), i.get("sector")), "industry": i.get("industry"),
            "summaryEn": " ".join(first[:2])[:400]}


def main() -> None:
    picks = load_json(DATA / "picks.json", {}).get("picks", [])
    cache = load_json(OUT, {})
    now = now_kst()
    want = []
    for t in dict.fromkeys(p["ticker"] for p in sorted(picks, key=lambda p: p["recAt"], reverse=True)):
        c = cache.get(t)
        empty = c and not (c.get("summary") or c.get("summaryEn") or c.get("ko"))
        if not c or (empty and now - datetime.fromisoformat(c["at"]) > timedelta(hours=6)):
            want.insert(0, t)                 # 아직 없거나 소개가 빈 종목 먼저(6시간마다 재시도)
        elif now - datetime.fromisoformat(c["at"]) > timedelta(days=30):
            want.append(t)
    done = 0
    for t in want[:PER_RUN]:
        try:
            code = t.split(".")[0]
            prof = kr_profile(code) if t.endswith((".KS", ".KQ")) else us_profile(t)
        except Exception as e:  # noqa: BLE001
            print("[profiles] 실패", t, e)
            continue
        if prof:
            old = cache.get(t, {})
            for k in ("sector", "industry", "summary", "summaryEn"):
                if not prof.get(k) and old.get(k):
                    prof[k] = old[k]            # 이번에 못 받은 칸은 이전 값 유지
            if old.get("ko") and not prof.get("summary"):
                prof["ko"] = old["ko"]          # 예약 작업이 채운 한국어 소개 유지
            cache[t] = {**prof, "at": now.isoformat(timespec="minutes")}
            done += 1
    save_json(OUT, cache)
    print(f"[profiles] {done}종목 갱신 (대기 {max(len(want) - PER_RUN, 0)})")


if __name__ == "__main__":
    main()
