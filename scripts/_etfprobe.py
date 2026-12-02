import requests, json
H={"User-Agent":"Mozilla/5.0","Referer":"https://m.stock.naver.com/"}
codes="069500 102110 229200 091160 091230 305720 305540 091170 091180 143860 244580 449450 466920 494670 487240 102970 117700 117680 117460 360750 133690 139260 228790 364980 381170 395160".split()
for c in codes:
    try:
        d=requests.get(f"https://polling.finance.naver.com/api/realtime/domestic/stock/{c}",headers=H,timeout=8).json()["datas"][0]
        print(c, d.get("stockName") or d.get("itemName") or d.get("nm"), d.get("closePrice"), d.get("accumulatedTradingValue"))
    except Exception as e: print(c,"ERR",e)
for q in ["조선","방산","원자력","전력","AI","로봇","2차전지","반도체","금융지주","증권"]:
    try:
        r=requests.get("https://ac.stock.naver.com/ac",params={"q":"KODEX "+q,"target":"stock"},headers=H,timeout=8).json()
        print(q, [(i.get("code"),i.get("name")) for i in r.get("items",[])[:6]])
    except Exception as e: print(q,"ERR",e)
