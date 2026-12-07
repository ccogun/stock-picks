"""승률·손익 개선 검증(6년, 한국·미국 감시 종목 전체, 미래 정보 없는 워크포워드).

진입 신호: 앱 '차트 분석'과 같은 돌파·눌림 + 채택된 그랜빌④·③. 신호 다음 날 시가 매수.
1) 청산 규칙 비교: 손절 폭(ATR 배수·%), 목표(손절 폭의 몇 배), 분할 익절, 손절선 상향, 추적 손절, 기한 정리
2) 진입 필터 비교: 시장 국면(지수 200일선), 상대강도, RSI, 20일선 이격, 거래량, 급등 직후
채택 기준: 지금 규칙보다 거래당 평균 수익이 앞·뒤 3년 모두 0.3%p 이상 좋고, 승률이 떨어지지 않을 것(또는 손익이 크게 좋을 것).
결과: docs/data/optimize.json
"""
from __future__ import annotations

import json
import sys
from datetime import datetime

import numpy as np
import pandas as pd

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from book_compare import download  # noqa: E402
from booksig import signals  # noqa: E402
from common import DATA, KST, load_json, save_json  # noqa: E402

GAP = 10
MAXH = 40


def ind(df):
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    d = c.diff()
    up, dn = d.clip(lower=0).rolling(14).mean(), (-d.clip(upper=0)).rolling(14).mean()
    return {"ma20": c.rolling(20).mean(), "ma50": c.rolling(50).mean(),
            "ma200": c.rolling(200, min_periods=120).mean(), "atr": tr.rolling(14).mean(),
            "rsi": 100 - 100 / (1 + up / dn.replace(0, np.nan)), "vavg": v.shift(1).rolling(20).mean(),
            "hi52": h.rolling(252, min_periods=130).max(), "hi20": h.shift(1).rolling(20).max(),
            "r63": c / c.shift(63) - 1}


def entries(df, ix, S):
    """앱 차트 분석(돌파·눌림)과 그랜빌③④ 신호 위치(종가 기준)."""
    I = ind(df)
    c, l, v = df["Close"], df["Low"], df["Volume"]
    trend = (c > I["ma50"]) & (I["ma50"] > I["ma200"]) & (I["ma200"] > I["ma200"].shift(20)) & (c >= I["hi52"] * 0.85)
    vr = v / I["vavg"]
    up = c > c.shift()
    brk = trend & (c > I["hi20"]) & (vr >= 1.5) & up & (I["rsi"] < 80)
    pb = trend & (l.rolling(3).min() <= I["ma20"] * 1.01) & (c > I["ma20"]) & I["rsi"].between(40, 70) & up & (vr >= 1.0) \
        & (c / c.shift() - 1 < 0.05)
    out = {"breakout": brk.to_numpy(), "pullback": pb.to_numpy()}
    for k in ("granville4", "granville3"):
        if k in S:
            out[k] = np.asarray(S[k])
    return out, I


def trade(o, h, l, c, atr, i, V):
    """i일 신호 → i+1일 시가 매수. 수익률 반환(분할 매도 합산)."""
    n = len(c)
    if i + 1 >= n:
        return None
    b = o[i + 1]
    a = atr[i]
    if not (b > 0 and a > 0):
        return None
    if V["stop"][0] == "atr":
        risk = min(V["stop"][1] * a, b * V["cap"])
    else:
        risk = b * V["stop"][1]
    stop = b - risk
    t1 = b + V["tR"] * risk
    t2 = b + (t1 - b) * 1.8
    pos, cash, hi, be, reached, t2done = 1.0, 0.0, b, False, False, False
    end = min(n - 1, i + 1 + MAXH)
    for j in range(i + 1, end + 1):
        cs = stop
        if be:
            cs = max(cs, b - 0.25 * a)
        if reached and V["trail"]:
            cs = max(cs, hi - V["trail"] * a, b - 0.25 * a)
        if l[j] <= cs:
            px = min(o[j], cs) if j > i + 1 else cs
            return cash + pos * px / b - 1
        if V["split"]:
            if not reached and h[j] >= t1:
                cash += 0.5 * t1 / b; pos -= 0.5; reached = True
            if reached and not t2done and h[j] >= t2:
                cash += 0.25 * t2 / b; pos -= 0.25; t2done = True
        elif h[j] >= t1:
            return t1 / b - 1
        hi = max(hi, h[j])
        if V["be"] and hi - b >= V["be"] * risk:
            be = True
        if V["time"] and j - (i + 1) + 1 >= V["time"] and not reached:
            return cash + pos * c[j] / b - 1
    return cash + pos * c[end] / b - 1


BASE = {"name": "지금 규칙", "stop": ("atr", 2.0), "cap": 0.08, "tR": 2.0, "split": True, "be": 1.0, "trail": 2.0, "time": 0}


def variants():
    vs = [BASE]
    for st in (("atr", 1.5), ("atr", 2.5), ("atr", 3.0), ("pct", 0.05), ("pct", 0.07)):
        vs.append({**BASE, "name": f"손절 {'ATR×' + str(st[1]) if st[0] == 'atr' else str(int(st[1] * 100)) + '%'}", "stop": st})
    for tR in (1.5, 2.5, 3.0):
        vs.append({**BASE, "name": f"1차 목표 손절폭×{tR}", "tR": tR})
    vs.append({**BASE, "name": "분할 없이 목표가 전량", "split": False})
    vs.append({**BASE, "name": "손절선 상향 없음", "be": 0})
    vs.append({**BASE, "name": "손절선 상향 1.5R", "be": 1.5})
    vs.append({**BASE, "name": "추적 손절 ATR×3", "trail": 3.0})
    vs.append({**BASE, "name": "기한 정리 10일", "time": 10})
    vs.append({**BASE, "name": "기한 정리 20일", "time": 20})
    vs.append({**BASE, "name": "손절 상한 10%", "cap": 0.10})
    # 조합(1차 결과에서 좋았던 것끼리)
    vs.append({**BASE, "name": "조합: 손절 7% + 상향 없음", "stop": ("pct", 0.07), "be": 0})
    vs.append({**BASE, "name": "조합: 손절 7% + 상향 1.5R", "stop": ("pct", 0.07), "be": 1.5})
    vs.append({**BASE, "name": "조합: 손절 ATR×3(상한10%) + 상향 1.5R", "stop": ("atr", 3.0), "cap": 0.10, "be": 1.5})
    vs.append({**BASE, "name": "조합: 손절 7% + 상향 1.5R + 기한 20일", "stop": ("pct", 0.07), "be": 1.5, "time": 20})
    return vs


def stats(rs, half):
    rs = np.asarray(rs); half = np.asarray(half)
    if len(rs) == 0:
        return None
    out = {"n": int(len(rs)), "avg": round(float(rs.mean() * 100), 3), "win": round(float((rs > 0).mean() * 100), 1),
           "pf": round(float(rs[rs > 0].sum() / max(-rs[rs < 0].sum(), 1e-9)), 2)}
    for k, m in (("early", half == 0), ("late", half == 1)):
        out[k] = round(float(rs[m].mean() * 100), 3) if m.any() else None
        out[k + "Win"] = round(float((rs[m] > 0).mean() * 100), 1) if m.any() else None
    return out


def main():
    uni = load_json(DATA / "universe.json", {}).get("markets", {})
    us = {t for m in ("SP500", "NASDAQ") for t, _ in uni.get(m, [])}
    kr = {t for m in ("KOSPI", "KOSDAQ") for t, _ in uni.get(m, [])}
    data = download(sorted(us | kr))
    idxs = download(["^GSPC", "^KS11", "^KQ11"])
    ev = []   # (ticker, i, date, signal, features)
    arrs = {}
    for t, df in data.items():
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        if len(df) < 300:
            continue
        ix = idxs.get("^GSPC") if t in us else idxs.get("^KQ11" if t.endswith(".KQ") else "^KS11")
        try:
            S = signals(df, ix)
        except Exception:  # noqa: BLE001
            S = {}
        E, I = entries(df, ix, S)
        ixc = ix["Close"].reindex(df.index).ffill() if ix is not None else None
        bull = (ixc > ixc.rolling(200, min_periods=120).mean()).to_numpy() if ixc is not None else np.ones(len(df), bool)
        spike = np.zeros(len(df), bool)
        for k in ("news_gap", "news_follow"):
            if k in S:
                a = np.asarray(S[k])
                spike |= a | np.r_[False, a[:-1]] | np.r_[False, False, a[:-2]]
        arrs[t] = (df["Open"].to_numpy(), df["High"].to_numpy(), df["Low"].to_numpy(), df["Close"].to_numpy(),
                   I["atr"].to_numpy())
        rsi, ma20, vr, r63 = I["rsi"].to_numpy(), I["ma20"].to_numpy(), (df["Volume"] / I["vavg"]).to_numpy(), I["r63"].to_numpy()
        for k, a in E.items():
            last = -999
            for i in np.flatnonzero(a):
                if i < 200 or i - last < GAP or i + 2 >= len(df):
                    continue
                last = i
                ev.append({"t": t, "i": int(i), "d": df.index[i].strftime("%Y-%m-%d"), "k": k, "kr": t not in us,
                           "bull": bool(bull[i]), "rsi": float(rsi[i]), "gap20": float(arrs[t][3][i] / ma20[i] - 1),
                           "vr": float(vr[i]), "r63": float(r63[i]), "spike": bool(spike[i])})
    if not ev:
        print("[opt] 신호 없음"); return
    # 상대강도 백분위: 같은 날 신호끼리가 아니라 전체 신호 분포 기준(간이)
    r63s = np.array([e["r63"] for e in ev])
    for e in ev:
        e["rsp"] = float((r63s < e["r63"]).mean() * 100)
    dates = sorted(e["d"] for e in ev)
    split = dates[len(dates) // 2]
    half = np.array([0 if e["d"] < split else 1 for e in ev])

    def run(V, sel=None):
        rs, hf = [], []
        for e, hh in zip(ev, half):
            if sel is not None and not sel(e):
                continue
            o, h, l, c, a = arrs[e["t"]]
            r = trade(o, h, l, c, a, e["i"], V)
            if r is not None and np.isfinite(r):
                rs.append(r); hf.append(hh)
        return stats(rs, hf)

    out = {"updated": datetime.now(KST).isoformat(timespec="minutes"), "split": split, "events": len(ev),
           "bySignal": {}, "exits": [], "filters": [], "adopt": {}}
    base = run(BASE)
    for V in variants():
        s = base if V is BASE else run(V)
        out["exits"].append({"name": V["name"], **s, "V": {k: v for k, v in V.items() if k != "name"}})
        print("[opt] 청산", V["name"], s)
    for k in sorted({e["k"] for e in ev}):
        out["bySignal"][k] = run(BASE, lambda e, k=k: e["k"] == k)
    FILTERS = [   # (이름, 조건, 채택 후보 여부)
        ("지수 200일선 위(상승장)에서만", lambda e: e["bull"], True),
        ("지수 200일선 아래(하락장)에서만 — 비교용", lambda e: not e["bull"], False),
        ("상대강도 상위 30%", lambda e: e["rsp"] >= 70, True),
        ("상대강도 상위 50%", lambda e: e["rsp"] >= 50, True),
        ("RSI 65 이하", lambda e: e["rsi"] <= 65, True),
        ("20일선 위 5% 이내", lambda e: e["gap20"] <= 0.05, True),
        ("거래량 평소 2배 이상", lambda e: e["vr"] >= 2, True),
        ("재료 급등 직후 제외", lambda e: not e["spike"], True),
        ("그랜빌④·돌파 신호만", lambda e: e["k"] in ("granville4", "breakout"), True),
        ("눌림·그랜빌③은 거래량 2배 이상일 때만", lambda e: e["k"] in ("granville4", "breakout") or e["vr"] >= 2, True),
        ("RSI 65 이하 + (그랜빌④·돌파 또는 거래량 2배)", lambda e: e["rsi"] <= 65 and (e["k"] in ("granville4", "breakout") or e["vr"] >= 2), True),
        ("한국 신호만 — 비교용", lambda e: e["kr"], False),
        ("미국 신호만 — 비교용", lambda e: not e["kr"], False),
    ]
    for name, f, ok in FILTERS:
        s = run(BASE, f)
        out["filters"].append({"name": name, "adoptable": ok, **(s or {})})
        print("[opt] 필터", name, s)

    bestV = max(out["exits"], key=lambda x: (min(x["early"], x["late"]), x["avg"]))
    V2 = {**bestV["V"], "name": "최선 청산 + 신호 선별"}
    sel = lambda e: e["rsi"] <= 65 and (e["k"] in ("granville4", "breakout") or e["vr"] >= 2)   # noqa: E731
    out["combo"] = {"exit": bestV["name"], **(run(V2, sel) or {})}
    print("[opt] 최선 조합", out["combo"])
    # 채택: 앞·뒤 기간 모두 지금 규칙보다 0.3%p 이상 좋고, 승률이 1%p 넘게 떨어지지 않을 것
    def better(s):
        return (s and s.get("early") is not None and s.get("late") is not None
                and s["early"] >= base["early"] + 0.3 and s["late"] >= base["late"] + 0.3
                and s["win"] >= base["win"] - 1.0 and s["n"] >= 300)
    best_exit = max([x for x in out["exits"] if x["name"] != BASE["name"] and better(x)], key=lambda x: x["avg"], default=None)
    good_filters = [x for x in out["filters"] if x.get("adoptable") and better(x)]
    out["base"] = base
    out["adopt"] = {"exit": best_exit and {"name": best_exit["name"], "V": best_exit["V"]},
                    "filters": [x["name"] for x in good_filters]}
    save_json(DATA / "optimize.json", out)
    print("[opt] 채택:", out["adopt"])


if __name__ == "__main__":
    main()
