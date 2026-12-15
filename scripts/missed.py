"""놓친 종목 점검 — 장 마감 뒤(15:40~) 네이버 상승률 상위 종목(코스피·코스닥 각 20개)을 모아
앱이 잡았는지 표시: pick(종목까지 추천·후보 기록) / theme(앱이 띄운 테마에는 있었음) / miss(테마도 못 잡음).
결과: docs/data/missed.json (최근 40거래일). 앱 '학습' 탭 '놓친 종목 점검' 카드."""
import sys
from datetime import date, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, load_json, now_kst, save_json  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0"}
SKIP = ("스팩", "ETN", "KODEX", "TIGER", "RISE", "ACE", "KBSTAR", "SOL ", "PLUS ", "HANARO", "KOSEF", "ARIRANG", "1Q ", "TIME ")


def top(market: str, n: int = 20) -> list[dict]:
    r = requests.get(f"https://m.stock.naver.com/api/stocks/up/{market}", params={"page": 1, "pageSize": 60},
                     headers=UA, timeout=15).json()
    items = r.get("stocks") if isinstance(r, dict) else r
    out = []
    for it in items or []:
        nm, code = it.get("stockName") or it.get("itemname"), it.get("itemCode") or it.get("code")
        if not nm or not code or it.get("stockEndType", "stock") not in ("stock", None) or any(k in nm for k in SKIP):
            continue
        try:
            chg = float(str(it.get("fluctuationsRatio")).replace(",", ""))
        except (TypeError, ValueError):
            continue
        out.append({"code": code, "name": nm, "mk": market, "chg": round(chg, 2)})
    return sorted(out, key=lambda r: -r["chg"])[:n]   # 네이버 순서가 가끔 어긋나 등락률로 다시 정렬


def main() -> None:
    now = now_kst()
    if now.weekday() >= 5 or (now.hour, now.minute) < (15, 40):
        return
    day = now.strftime("%Y-%m-%d")
    rows = []
    for m in ("KOSPI", "KOSDAQ"):
        try:
            rows += top(m)
        except Exception as e:  # noqa: BLE001
            print("[missed] 네이버 실패", m, e)
    if not rows:
        return
    picks = load_json(DATA / "picks.json", {}).get("picks", [])
    since = (date.fromisoformat(day) - timedelta(days=14)).isoformat()
    by_code = {}
    for p in picks:   # 최근 2주 안 추천·후보(정식·학습용 모두)
        if p.get("currency") == "KRW" and p.get("recDate", "") >= since:
            by_code.setdefault(p["ticker"].split(".")[0], []).append(p)
    mem = load_json(DATA / "theme_members.json", {})
    recent = [mem[d] for d in sorted(mem)[-5:]]   # 최근 5거래일 띄운 테마
    for r in rows:
        ps = sorted(by_code.get(r["code"], []), key=lambda p: p["recDate"])
        th = next((name for dm in reversed(recent) for name, codes in dm.items() if r["code"] in codes), None)
        if ps:
            p = ps[-1]
            r.update(cls="pick", pick=p["id"], method=p["method"], recDate=p["recDate"], theme=p.get("theme") or th)
        elif th:
            r.update(cls="theme", theme=th)
        else:
            r["cls"] = "miss"
    out = load_json(DATA / "missed.json", {"days": {}})
    out["days"][day] = rows
    out["days"] = dict(sorted(out["days"].items())[-40:])
    out["updated"] = now.isoformat(timespec="minutes")
    save_json(DATA / "missed.json", out)
    c = {k: sum(r["cls"] == k for r in rows) for k in ("pick", "theme", "miss")}
    print(f"[missed] {day} 상승 상위 {len(rows)}개 — 종목까지 {c['pick']} · 테마만 {c['theme']} · 놓침 {c['miss']}")


if __name__ == "__main__":
    main()
