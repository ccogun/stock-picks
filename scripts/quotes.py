"""10분 시세: 진행 중 추천·내가 산 종목·지수의 최신 가격을 docs/data/quotes.json 에 저장 → 앱이 현재가·수익률에 덮어씀.

종목: 네이버페이 증권 실시간 시세(한국·미국 공통, 장전·장후 거래 포함) — scripts/naver.py
지수와 네이버에서 못 받은 종목: 예전 방식(한국 FinanceDataReader, 미국 야후 5분봉)으로 대신.
"""
from __future__ import annotations

import pandas as pd

from common import DATA, MARKETS, load_json, now_kst, save_json

OUT = DATA / "quotes.json"


def main() -> None:
    picks = load_json(DATA / "picks.json", {}).get("picks", [])
    hj = load_json(DATA / "holdings.json", {})
    held = {h["ticker"] for h in hj.get("items", [])}
    # 매도 완료 종목도 현재가를 받아 '계속 들고 있었다면'과 비교(최근 90일 매도분)
    from datetime import timedelta
    cut = (now_kst() - timedelta(days=90)).strftime("%Y-%m-%d")
    held |= {v["ticker"] for v in (hj.get("history") or {}).values()
             if isinstance(v, dict) and v.get("ticker") and (v.get("sold") or {}).get("at", "") >= cut}
    tickers = {p["ticker"] for p in picks if p.get("status") == "active"} | held
    # 종료된 추천도 최근 30일분은 시세를 받아 '손절·종료 뒤 어떻게 됐나' 추적
    cut30 = (now_kst() - timedelta(days=30)).strftime("%Y-%m-%d")
    tickers |= {p["ticker"] for p in picks if p.get("status") == "closed"
                and (p.get("closedAt") or p.get("lastDate") or "") >= cut30}
    tickers |= {cfg["index"] for cfg in MARKETS.values()}
    kr = sorted(t for t in tickers if t.endswith((".KS", ".KQ")) or t in ("^KS11", "^KQ11"))
    us = sorted(t for t in tickers if t not in kr)
    q: dict[str, dict] = {}

    from naver import quotes as nq
    for t, v in nq([x for x in tickers if not x.startswith("^")]).items():
        q[t] = {"p": round(v["p"], 4), "d": (v.get("at") or now_kst().isoformat())[:10],
                "at": v.get("at"), "s": v.get("session"), "src": "naver",
                "c": round((v["p"] / v["prev"] - 1) * 100, 2) if v.get("prev") else None}   # 전일 대비 등락률
    print(f"[quotes] 네이버 {len(q)}종목")
    kr = [t for t in kr if t not in q]
    us = [t for t in us if t not in q]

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
