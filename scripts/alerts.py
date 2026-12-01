"""가격 알림: docs/data/alerts.json 의 가격대에 닿았는지 매시간 확인.

alerts.json 형식:
{"alerts": [{"id": "soxl-1", "ticker": "SOXL", "name": "SOXL", "level": 30.0, "dir": "below"|"above",
             "note": "듬뿍아범 지지 가격대", "source": "...", "active": true,
             "hitAt": null, "hitPrice": null, "notified": false}]}
- 직전 확인 이후의 5분봉(프리·애프터 포함) 저가/고가로 판정 → 한 시간 사이에 잠깐 닿은 것도 잡는다.
- 닿으면 hitAt/hitPrice 기록, active=false. 알림 발송은 예약 작업(Claude)이 notified=false 인 항목을 보고 한다.
"""
from __future__ import annotations

import pandas as pd

from common import DATA, load_json, now_kst, save_json

FILE = DATA / "alerts.json"


LEVELS = DATA / "alert_levels.json"   # 알림 가격 정의(사람·Claude만 고침). alerts.json 은 진행 상태.


def main() -> None:
    j = load_json(FILE, {"alerts": []})
    # 정의 파일에 있는데 alerts.json 에서 빠진 가격 알림은 복구(동시 기록 충돌로 사라진 적이 있음)
    have = {a.get("id") for a in j.get("alerts", [])}
    for lv in load_json(LEVELS, {"levels": []}).get("levels", []):
        if lv.get("id") not in have and not lv.get("done"):
            j.setdefault("alerts", []).append({**lv, "active": True, "hitAt": None, "hitPrice": None, "notified": False})
            print(f"[alerts] 복구: {lv['id']}")
    act = [a for a in j.get("alerts", []) if a.get("active", True) and not a.get("hitAt")]
    if not act:
        return
    import yfinance as yf
    now = now_kst()
    since = pd.Timestamp(j.get("checkedAt") or (now - pd.Timedelta(hours=2)).isoformat())
    tickers = sorted({a["ticker"] for a in act})
    # 1) 네이버 실시간: 현재가(장전·장후 포함) + 정규장 중이면 오늘 고가·저가로 판정
    from naver import quote
    done = set()
    for t in tickers:
        v = quote(t)
        if not v:
            continue
        done.add(t)
        lo = min(v["p"], v["lo"]) if v["session"] == "regular" and v.get("lo") else v["p"]
        hi = max(v["p"], v["hi"]) if v["session"] == "regular" and v.get("hi") else v["p"]
        for a in act:
            if a["ticker"] != t:
                continue
            a["last"], a["lastAt"] = round(v["p"], 4), v.get("at")
            below = a.get("dir", "below") == "below"
            if (lo <= a["level"]) if below else (hi >= a["level"]):
                a.update(hitAt=now.isoformat(timespec="minutes"), hitPrice=round(float(a["level"]), 4),
                         active=False, notified=False)
                print(f"[alerts] 도달(네이버): {t} {a['level']} ({a.get('note', '')})")
    tickers = [t for t in tickers if t not in done]
    if not tickers:
        j["checkedAt"] = now.isoformat(timespec="minutes")
        save_json(FILE, j)
        return
    # 2) 네이버 실패분: 야후 5분봉
    raw = yf.download(tickers, period="2d", interval="5m", prepost=True, group_by="ticker",
                      auto_adjust=False, threads=False, progress=False)
    for t in tickers:
        try:
            df = (raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw).dropna(subset=["Close"])
        except Exception as e:  # noqa: BLE001
            print(f"[alerts] {t} 시세 실패: {e}")
            continue
        if df.empty:
            continue
        df.index = pd.to_datetime(df.index)
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        win = df[df.index > since.tz_convert(df.index.tz) - pd.Timedelta(minutes=10)]
        if win.empty:
            win = df.tail(1)
        last = float(df["Close"].iloc[-1])
        for a in act:
            if a["ticker"] != t:
                continue
            a["last"], a["lastAt"] = round(last, 4), df.index[-1].isoformat()
            lo, hi = float(win["Low"].min()), float(win["High"].max())
            hit = lo <= a["level"] if a.get("dir", "below") == "below" else hi >= a["level"]
            if hit:
                bar = win[win["Low"] <= a["level"]] if a.get("dir", "below") == "below" else win[win["High"] >= a["level"]]
                a.update(hitAt=bar.index[0].tz_convert("Asia/Seoul").isoformat(timespec="minutes"),
                         hitPrice=round(float(a["level"]), 4), active=False, notified=False)
                print(f"[alerts] 도달: {t} {a['level']} ({a.get('note', '')})")
    j["checkedAt"] = now.isoformat(timespec="minutes")
    save_json(FILE, j)


if __name__ == "__main__":
    main()
