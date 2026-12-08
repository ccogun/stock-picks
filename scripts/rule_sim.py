"""'규칙대로 매매했다면' 성적표: 모든 추천을 추천가에 1,000만원씩 샀다고 가정하고
앱의 손절·익절 규칙(내 종목 대응과 같은 규칙)대로 대응했을 때의 손익. docs/data/rule_sim.json

규칙(일봉 기준 간이 재현)
- 손절가 = 추천 손절가(최대 -8%), 손절 폭 R
- 1차 목표 = max(추천 목표가, 추천가 + 2R) → 절반 매도, 2차 목표 = 추천가 + (1차-추천가)×1.8 → 1/4 매도
- 최고가가 R만큼 오르면 손절선을 추천가 - 0.25ATR로, 1차 목표 뒤에는 최고가 - 2ATR 추적 손절
- 같은 날 손절가·익절가가 겹치면 손절이 먼저(보수적), 갭 하락이면 시가에 손절
- 비용(세금·수수료) 미반영, 미국 종목도 환율 변화 없이 같은 비율
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from common import DATA, load_json, now_kst, save_json
from quality import GOOD_W, V2_STOP, V2_T1, WEAK_W, is_v2, quality

AMT = 10_000_000
COST = {"KR": 0.0023, "US": 0.0010}   # 왕복 대략 비용(한국: 세금 0.15%+수수료, 미국: 수수료) — 참고용 차감


def bars(t):
    d = json.load(open(DATA / "prices" / (t.replace("^", "IDX_") + ".json"), encoding="utf-8"))["d"]
    return pd.DataFrame(d, columns=["D", "O", "H", "L", "C", "V"]).set_index("D")


def atr(df, i):
    w = df.iloc[max(0, i - 14):i + 1]
    tr = np.maximum(w.H - w.L, np.maximum(abs(w.H - w.C.shift()), abs(w.L - w.C.shift())))
    return float(tr.mean())


def sim(p, v2=None, df=None):
    df = bars(p["ticker"]) if df is None else df
    v2 = is_v2(p["recDate"]) if v2 is None else v2
    b = float(p["recPrice"])
    idx = list(df.index)
    after = [i for i, d in enumerate(idx) if d > p["recDate"]]
    stop = max(float(p["stop"]) if p.get("stop") else b * 0.92, b * 0.92)
    R = b - stop
    t1 = max(float(p["target"]) if p.get("target") else 0, b + 2 * R)
    if v2:   # 새 규칙: 손절 -7% 고정, 1차 +14%, 손절선 매수가로 올리지 않음
        stop, t1 = b * (1 - V2_STOP), b * (1 + V2_T1)
        R = b - stop
    t2 = b + (t1 - b) * 1.8
    pos, cash, hi, be, reached, t2done, last_ev = 1.0, 0.0, b, False, False, False, "보유 중"
    i0 = idx.index(p["recDate"]) if p["recDate"] in idx else (after[0] - 1 if after else len(idx) - 1)
    a = atr(df, max(i0, 1))
    path = {}
    for i in after:
        o, h, l, c = (float(df.iloc[i][k]) for k in "OHLC")
        cs = max(stop, b - 0.25 * a) if be else stop
        if reached:
            cs = max(cs, hi - 2 * a, b - 0.25 * a)
        if l <= cs:
            cash += pos * min(o, cs) / b
            last_ev = "추적 손절" if reached else ("본전 정리" if be else "손절")
            pos = 0
            path[idx[i]] = cash
            break
        if not reached and h >= t1:
            cash += 0.5 * t1 / b; pos -= 0.5; reached = True; last_ev = "1차 익절 후 보유"
        if reached and not t2done and h >= t2:
            cash += 0.25 * t2 / b; pos -= 0.25; t2done = True; last_ev = "2차 익절 후 보유"
        hi = max(hi, h)
        if hi - b >= R and not v2:
            be = True
        path[idx[i]] = cash + pos * c / b
    val = cash + pos * float(df.C.iloc[-1]) / b
    sim.path = path
    return val - 1, pos > 0, last_ev


def main():
    picks = load_json(DATA / "picks.json", {}).get("picks", [])
    rows = []
    for p in picks:
        if p.get("invalid") or p.get("entry") == "pending" or not p.get("recPrice"):
            continue
        try:
            df = bars(p["ticker"])
            r, open_, ev = sim(p, df=df)
            path = sim.path
            r2, _, _ = sim(p, v2=True, df=df)
            r1, _, _ = sim(p, v2=False, df=df)
            q = quality(df, p["recDate"])
        except Exception:  # noqa: BLE001
            continue
        reg = "KR" if p["market"] in ("KOSPI", "KOSDAQ", "ETF_KR") else "US"
        rows.append({"id": p["id"], "m": p["method"], "reg": reg, "name": p["name"], "r": r, "path": path, "rd": p["recDate"], "ri": p.get("recIndex"), "mk": p["market"], "r1": r1, "r2": r2, "q": (q or {}).get("good"),
                     "net": r - COST[reg], "open": open_, "ev": ev, "bench": p.get("benchRet")})
    if not rows:
        return

    def summ(rs):
        n = len(rs)
        return {"n": n, "pnl": round(sum(x["r"] for x in rs) * AMT), "pnlNet": round(sum(x["net"] for x in rs) * AMT),
                "avg": round(sum(x["r"] for x in rs) / n * 100, 2), "win": round(sum(1 for x in rs if x["r"] > 0) / n * 100),
                "open": sum(1 for x in rs if x["open"]),
                "bench": round(np.nanmean([x["bench"] for x in rs if x["bench"] is not None] or [np.nan]), 2)}

    out = {"updated": now_kst().isoformat(timespec="minutes"), "amt": AMT, "all": summ(rows),
           "byMethod": {m: summ([x for x in rows if x["m"] == m]) for m in sorted({x["m"] for x in rows})},
           "byRegion": {g: summ([x for x in rows if x["reg"] == g]) for g in ("KR", "US") if any(x["reg"] == g for x in rows)},
           "exits": pd.Series([x["ev"] for x in rows]).value_counts().to_dict(),
           "best": [{"name": x["name"], "m": x["m"], "r": round(x["r"] * 100, 1)} for x in sorted(rows, key=lambda x: -x["r"])[:5]],
           "worst": [{"name": x["name"], "m": x["m"], "r": round(x["r"] * 100, 1)} for x in sorted(rows, key=lambda x: x["r"])[:5]]}
    # 방식별 권장 비중: 성적이 좋은 방식은 더 크게, 나쁜 방식은 작게. 표본이 적으면 전체 평균 쪽으로 당겨서(과신 방지)
    K = 40
    allavg = out["all"]["avg"]
    w = {}
    for m, v in out["byMethod"].items():
        est = (v["n"] * v["avg"] + K * allavg) / (v["n"] + K)
        w[m] = float(min(1.5, max(0.5, round(1 + (est - allavg) / 3, 1))))
    w["swing"] = 0.0   # 숨김 모의 기록
    out["weights"] = w
    out["weightNote"] = "1,000만원 기준 배수. 표본이 적을수록 1배 쪽으로 당겨 계산(최소 0.5배·최대 1.5배)."
    # 누적 손익 곡선: 추천마다 1,000만원 vs 같은 날 같은 돈을 그 시장 지수에 넣었다면
    from common import MARKETS
    ic = {}
    for t in {MARKETS[x["mk"]]["index"] for x in rows}:
        try:
            ic[t] = bars(t)["C"].astype(float)
        except Exception:  # noqa: BLE001
            pass
    days = sorted({d for x in rows for d in x["path"]})
    curve = {g: [] for g in ("all", "KR", "US")}
    for d in days:
        acc = {g: [0.0, 0.0, 0] for g in curve}
        for x in rows:
            if x["rd"] >= d or not x["ri"]:
                continue
            ser = ic.get(MARKETS[x["mk"]]["index"])
            if ser is None:
                continue
            pv = [v for k, v in x["path"].items() if k <= d]
            iv = ser[ser.index <= d]
            if not pv or not len(iv):
                continue
            pr, ir = pv[-1] - 1, float(iv.iloc[-1]) / float(x["ri"]) - 1
            for g in ("all", x["reg"]):
                acc[g][0] += pr; acc[g][1] += ir; acc[g][2] += 1
        for g, (pr, ir, n) in acc.items():
            if n:
                curve[g].append([d, round(pr * AMT), round(ir * AMT), n])
    out["curve"] = curve
    print("[rule_sim] curve", {g: v[-1] if v else None for g, v in curve.items()})
    # 같은 추천을 옛 규칙/새 규칙(손절 7%·본전 상향 없음)으로 각각 돌린 비교 + 신호 품질별 성적
    def cmp(rs):
        n = len(rs) or 1
        return {"n": len(rs), "old": round(sum(x["r1"] for x in rs) / n * 100, 2), "new": round(sum(x["r2"] for x in rs) / n * 100, 2),
                "oldWin": round(sum(1 for x in rs if x["r1"] > 0) / n * 100), "newWin": round(sum(1 for x in rs if x["r2"] > 0) / n * 100)}
    out["v2"] = {"all": cmp(rows), "good": cmp([x for x in rows if x["q"]]), "weak": cmp([x for x in rows if x["q"] is False]),
                 "note": "같은 추천을 옛 손절 규칙 vs 새 규칙(손절 -7% 고정·1차 +14%·본전 상향 없음)으로 계산. 좋은 신호 = RSI≤65 + (돌파·급락회귀·거래량 2배)"}
    # 종목별 권장 비중 = 방식 비중 × 신호 품질(좋음 1.2 / 보통 0.8)
    # 종목별 권장 비중: 방식 비중 × (한국 차트 돌파 신호면 1.3배 — 사용자 결정 12/8, 재현 백테스트 근거)
    from common import BREAKOUT_W, is_kr_breakout
    byid = {p["id"]: p for p in picks}
    out["pickW"] = {x["id"]: float(min(1.5, max(0.5, round(max(w.get(x["m"], 1.0), 1.0) * BREAKOUT_W, 1))))
                    for x in rows if x["open"] and is_kr_breakout(byid.get(x["id"], {}))}
    out["pickQ"] = {x["id"]: x["q"] for x in rows if x["q"] is not None}
    save_json(DATA / "rule_sim.json", out)
    a = out["all"]
    print("[rule_sim] v2", out["v2"])
    print(f"[rule_sim] {a['n']}건 손익 {a['pnl']:,}원({a['avg']:+.2f}%) 승률 {a['win']}%")


if __name__ == "__main__":
    main()
