"""임시: 미국 종목 소개 출처 비교(네이버 해외주식 vs 야후)"""
import json, requests, yfinance as yf
UA = {"User-Agent": "Mozilla/5.0"}
for t in ["FISV", "PAYX", "SHOP", "AAPL", "ULTA"]:
    print("=====", t)
    try:
        ac = requests.get("https://ac.stock.naver.com/ac", params={"q": t, "target": "stock"}, headers=UA, timeout=15).json()
        items = [i for i in ac.get("items", []) if i.get("code") == t or i.get("reutersCode", "").split(".")[0] == t]
        rc = (items[0].get("reutersCode") if items else None)
        print("naver ac:", json.dumps(items[:1], ensure_ascii=False)[:300])
    except Exception as e:
        rc = None; print("ac fail", e)
    if rc:
        for path in ["basic", "integration", "overview", "finance/annual"]:
            try:
                r = requests.get(f"https://api.stock.naver.com/stock/{rc}/{path}", headers=UA, timeout=15)
                txt = r.text
                i = max(txt.find("Overview"), txt.find("overview"), txt.find("summary"), txt.find("description"))
                print(path, r.status_code, len(txt), txt[:200].replace("\n", " "), "|...", txt[i:i+400] if i > 0 else "")
            except Exception as e:
                print(path, "fail", e)
    try:
        i = yf.Ticker(t).info or {}
        print("yahoo:", len(i), (i.get("longBusinessSummary") or "")[:200])
    except Exception as e:
        print("yahoo fail", e)
