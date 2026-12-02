"""시장별 감시 종목(유니버스) 목록. 일주일에 한 번 새로 받고, 실패하면 이전 목록을 쓴다."""
from __future__ import annotations

from datetime import datetime, timedelta
from io import StringIO

import pandas as pd
import requests

from common import DATA, KST, load_json, save_json

UNIVERSE_FILE = DATA / "universe.json"
UA = {"User-Agent": "Mozilla/5.0 (stock-picks bot; github actions)"}

# 목록을 못 받을 때 쓰는 최소 목록
FALLBACK = {
    "KOSPI": [["005930.KS", "삼성전자"], ["000660.KS", "SK하이닉스"], ["207940.KS", "삼성바이오로직스"],
              ["005380.KS", "현대차"], ["105560.KS", "KB금융"], ["015760.KS", "한국전력"],
              ["035420.KS", "NAVER"], ["012450.KS", "한화에어로스페이스"], ["068270.KS", "셀트리온"]],
    "KOSDAQ": [["196170.KQ", "알테오젠"], ["247540.KQ", "에코프로비엠"], ["086520.KQ", "에코프로"],
               ["141080.KQ", "리가켐바이오"], ["298380.KQ", "에이비엘바이오"], ["214450.KQ", "파마리서치"]],
    "SP500": [["AAPL", "Apple"], ["MSFT", "Microsoft"], ["AMZN", "Amazon"], ["JPM", "JPMorgan Chase"],
              ["XOM", "Exxon Mobil"], ["DHR", "Danaher"], ["KO", "Coca-Cola"], ["DIS", "Walt Disney"]],
    "NASDAQ": [["AAPL", "Apple"], ["MSFT", "Microsoft"], ["NVDA", "NVIDIA"], ["AMZN", "Amazon"],
               ["COST", "Costco"], ["PEP", "PepsiCo"], ["GILD", "Gilead"], ["AMAT", "Applied Materials"]],
}


def _wiki_tables(url: str) -> list[pd.DataFrame]:
    html = requests.get(url, headers=UA, timeout=30).text
    return pd.read_html(StringIO(html))


def _kr(market: str, top: int, suffix: str) -> list[list[str]]:
    import FinanceDataReader as fdr  # 설치는 requirements.txt
    df = fdr.StockListing(market)
    cap_col = "Marcap" if "Marcap" in df.columns else "MarCap"
    df = df.sort_values(cap_col, ascending=False)
    # 우선주·스팩·ETF 제외
    df = df[~df["Name"].str.contains("스팩|우$|우B$|우C$|리츠", regex=True, na=False)]
    return [[f"{c}{suffix}", n] for c, n in zip(df["Code"].head(top), df["Name"].head(top))]


def _sp500() -> list[list[str]]:
    t = _wiki_tables("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")[0]
    return [[str(s).replace(".", "-"), str(n)] for s, n in zip(t["Symbol"], t["Security"])]


def _nasdaq100() -> list[list[str]]:
    for t in _wiki_tables("https://en.wikipedia.org/wiki/Nasdaq-100"):
        if isinstance(t.columns, pd.MultiIndex):
            t.columns = [str(c[-1]) for c in t.columns]
        cols = {str(c).strip().lower(): c for c in t.columns}
        tk = cols.get("ticker") or cols.get("symbol")
        nm = cols.get("company") or cols.get("security") or cols.get("name")
        if tk is not None and nm is not None and len(t) >= 90:
            return [[str(s).strip().replace(".", "-"), str(n)] for s, n in zip(t[tk], t[nm])]
    # 예비: stockanalysis 목록
    t = _wiki_tables("https://stockanalysis.com/list/nasdaq-100-stocks/")[0]
    cols = {str(c).strip().lower(): c for c in t.columns}
    tk, nm = cols.get("symbol"), cols.get("company name") or cols.get("company")
    if tk is not None and nm is not None and len(t) >= 90:
        return [[str(s).strip().replace(".", "-"), str(n)] for s, n in zip(t[tk], t[nm])]
    raise RuntimeError("Nasdaq-100 table not found")


BUILDERS = {
    "KOSPI": lambda: _kr("KOSPI", 200, ".KS"),
    "KOSDAQ": lambda: _kr("KOSDAQ", 150, ".KQ"),
    "SP500": _sp500,
    "NASDAQ": _nasdaq100,
}


# 대표 ETF(고정 목록, 네이버에서 코드·이름 확인함 2026-12-02). 레버리지·인버스 제외.
ETF = {
    "ETF_KR": [[c + ".KS", n] for c, n in [
        ("069500", "KODEX 200"), ("229200", "KODEX 코스닥150"), ("091160", "KODEX 반도체"),
        ("395160", "KODEX AI반도체TOP2플러스"), ("139260", "TIGER 200 IT"), ("487240", "KODEX AI전력핵심설비"),
        ("305720", "KODEX 2차전지산업"), ("364980", "TIGER 2차전지TOP10"), ("466920", "SOL 조선TOP3플러스"),
        ("494670", "TIGER 조선TOP10"), ("449450", "PLUS K방산"), ("102970", "KODEX 증권"),
        ("091170", "KODEX 은행"), ("244580", "KODEX 바이오"), ("445290", "KODEX 로봇액티브"),
        ("228790", "TIGER 화장품"), ("117700", "KODEX 건설"), ("360750", "TIGER 미국S&P500"),
        ("133690", "TIGER 미국나스닥100")]],
    "ETF_US": [[t, n] for t, n in [
        ("SPY", "S&P500 ETF"), ("QQQ", "나스닥100 ETF"), ("DIA", "다우 ETF"), ("IWM", "러셀2000 ETF"),
        ("SOXX", "반도체 ETF(SOXX)"), ("SMH", "반도체 ETF(SMH)"), ("XLK", "기술 섹터 ETF"),
        ("XLE", "에너지 섹터 ETF"), ("XLF", "금융 섹터 ETF"), ("XLV", "헬스케어 섹터 ETF"),
        ("XLI", "산업재 섹터 ETF"), ("XLU", "유틸리티 섹터 ETF"), ("XLY", "경기소비재 섹터 ETF"),
        ("XLP", "필수소비재 섹터 ETF"), ("XLB", "소재 섹터 ETF"), ("XLC", "커뮤니케이션 섹터 ETF"),
        ("ITA", "항공우주·방산 ETF"), ("IBB", "바이오 ETF"), ("GLD", "금 ETF"), ("TLT", "미국 장기국채 ETF")]],
}


def get_universe(force: bool = False) -> dict[str, list[list[str]]]:
    cached = load_json(UNIVERSE_FILE, {})
    fresh = False
    if cached.get("updated"):
        age = datetime.now(KST) - datetime.fromisoformat(cached["updated"])
        fresh = age < timedelta(days=7)
    if fresh and not force and all(len(cached["markets"].get(m, [])) >= 20 for m in BUILDERS):
        return {**cached["markets"], **ETF}

    markets = {}
    for m, build in BUILDERS.items():
        if fresh and not force and len(cached["markets"].get(m, [])) >= 20:
            markets[m] = cached["markets"][m]
            continue
        try:
            lst = build()
            if len(lst) < 20:
                raise RuntimeError("too few")
            markets[m] = lst
        except Exception as e:  # noqa: BLE001
            print(f"[universe] {m} 목록 갱신 실패: {e}")
            markets[m] = cached.get("markets", {}).get(m) or FALLBACK[m]
    save_json(UNIVERSE_FILE, {"updated": datetime.now(KST).isoformat(timespec="seconds"),
                              "markets": markets})
    return {**markets, **ETF}


if __name__ == "__main__":
    u = get_universe(force=True)
    print({k: len(v) for k, v in u.items()})
