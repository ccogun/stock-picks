"""10분 시세: 진행 중 추천·내가 산 종목·지수의 최신 가격을 docs/data/quotes.json 에 저장 → 앱이 현재가·수익률에 덮어씀.

한국: 네이버(FinanceDataReader) 일봉의 오늘 값(장중엔 현재가), 미국: 야후 5분봉(프리·애프터 포함) 마지막 값.
"""
from __future__ import annotations

import pandas as pd

from common import DATA, MARKETS, load_json, now_kst, save_json

OUT = DATA / "quotes.json"


def main() -> None:
    picks = load_json(DATA / "picks.json", {}).get("picks", [])
    held = {h["ticker"] for h in load_json(DATA / "holdings.json", {}).get("items", [])}
    tickers = {p["ticker"] for p in picks if p.get("status") == "active"} | held
    tickers |= {cfg["index"] for cfg in MARKETS.values()}
    kr = sorted(t for t in tickers if t.endswith((".KS", ".KQ")) or t in ("^KS11", "^KQ11"))
    us = sorted(t for t in tickers if t not in kr)
    q: dict[str, dict] = {}

    if kr:
        from run import download_kr
        idx_map = {"^KS11": "KS11", "^KQ11": "KQ11"}
        import FinanceDataReader as fdr
        for t in [x for x in kr if x in idx_map]:
            try:
                df = fdr.DataReader(idx_map[t], (now_kst() - pd.Timedelta(days=10)).strftime("%Y-%m-%d"))
                q[t] = {"p": round(float(df["Close"].iloc[-1]), 4), "d": str(df.index[-1].date())}
            except Exception as e:  # noqa: BLE001
                print("[quotes] 지수 실패", t, e)
        data = download_kr([x for x in kr if x not in idx_map], "3mo")
        for t, df in data.items():
            q[t] = {"p": round(float(df["Close"].iloc[-1]), 4), "d": str(df.index[-1].date())}

    if us:
        import yfinance as yf
        raw = yf.download(us, period="2d", interval="5m", prepost=True, group_by="ticker",
                          auto_adjust=False, threads=False, progress=False)
        for t in us:
            try:
                df = (raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw).dropna(subset=["Close"])
                if len(df):
                    ts = pd.Timestamp(df.index[-1])
                    ts = ts.tz_localize("UTC") if ts.tz is None else ts
                    q[t] = {"p": round(float(df["Close"].iloc[-1]), 4),
                            "d": str(ts.tz_convert("America/New_York").date()),
                            "at": ts.tz_convert("Asia/Seoul").isoformat(timespec="minutes")}
            except Exception as e:  # noqa: BLE001
                print("[quotes] 실패", t, e)
    save_json(OUT, {"updated": now_kst().isoformat(timespec="minutes"), "q": q})
    print(f"[quotes] {len(q)}종목 갱신")


if __name__ == "__main__":
    main()
