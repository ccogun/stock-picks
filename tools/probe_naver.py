import json, requests
H={"User-Agent":"Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36","Referer":"https://m.stock.naver.com/"}
def get(u):
    try:
        r=requests.get(u,headers=H,timeout=10); return r.status_code, r.text[:1500]
    except Exception as e: return -1,str(e)
for u in ["https://m.stock.naver.com/api/stock/003490/basic",
          "https://polling.finance.naver.com/api/realtime/domestic/stock/003490",
          "https://api.stock.naver.com/stock/AMD.O/basic",
          "https://api.stock.naver.com/stock/SOXX.O/basic",
          "https://api.stock.naver.com/stock/SOXL.K/basic",
          "https://api.stock.naver.com/stock/XYZ.N/basic",
          "https://polling.finance.naver.com/api/realtime/worldstock/stock/AMD.O",
          "https://m.stock.naver.com/front-api/search/autoComplete?query=SOXL&target=stock",
          "https://ac.stock.naver.com/ac?q=SOXL&target=stock"]:
    c,t=get(u); print("=====",u,c); print(t)
