import requests
for u in ["https://polling.finance.naver.com/api/realtime/domestic/stock/003490",
          "https://polling.finance.naver.com/api/realtime/worldstock/stock/AMD.O",
          "https://m.stock.naver.com/api/stock/003490/basic",
          "https://api.stock.naver.com/stock/AMD.O/basic"]:
    r=requests.get(u,headers={"Origin":"https://ccogun.github.io","User-Agent":"Mozilla/5.0"},timeout=10)
    print(u, r.status_code, {k:v for k,v in r.headers.items() if k.lower().startswith("access-control") or k.lower() in ("cache-control","content-type")})
    o=requests.options(u,headers={"Origin":"https://ccogun.github.io","Access-Control-Request-Method":"GET"},timeout=10)
    print("  OPTIONS", o.status_code, {k:v for k,v in o.headers.items() if k.lower().startswith("access-control")})
