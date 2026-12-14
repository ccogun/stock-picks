"""테마 추천 평가 기간 비교 — 3·5·10·15·20거래일, 규칙 v2(손절 -7%, 1차 +14% 절반 익절, 이후 추적 손절) vs 그냥 보유.
자료: 과거 재현 백테스트의 테마 추천(replay_rows, 2016~) + 실제 앱 테마 추천(picks.json, 저장된 시세).
결과: docs/data/theme_horizon.json (지수 대비 초과수익 %p, 왕복 비용 0.23% 차감)"""
import gzip, json, sys
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, now_kst  # noqa: E402
from replay import sim, yf_download  # noqa: E402

NS = [3, 5, 10, 15, 20]
COST = 0.0023
IDX = {"KOSPI": "^KS11", "KOSDAQ": "^KQ11"}


def stats(a):
    a = np.array([x for x in a if x is not None and np.isfinite(x)])
    if not len(a):
        return None
    return {"n": int(len(a)), "avg": round(float(a.mean()), 2), "med": round(float(np.median(a)), 2),
            "win": int(round((a > 0).mean() * 100)), "moe": round(float(1.96 * a.std(ddof=1) / np.sqrt(len(a))), 2) if len(a) > 1 else None}


def one(df, ix, d, entry):
    """d일 종가 진입 → N거래일별 (규칙 v2 초과, 보유 초과, 최고 상승)"""
    if d not in df.index:
        return None
    i0 = df.index.get_loc(d)
    out = {}
    a = ix["Close"][ix.index <= d]
    if not len(a):
        return None
    for n in NS:
        if i0 + n >= len(df):
            return out or None
        r, xi = sim(df, i0, entry, n)
        xd = df.index[xi]
        b = ix["Close"][ix.index <= xd]
        ir = float(b.iloc[-1] / a.iloc[-1] - 1)
        hd = df.index[i0 + n]
        bh = ix["Close"][ix.index <= hd]
        ih = float(bh.iloc[-1] / a.iloc[-1] - 1)
        out[n] = {"rule": (r - COST - ir) * 100, "hold": (float(df["Close"].iloc[i0 + n]) / entry - 1 - COST - ih) * 100,
                  "peak": (float(df["High"].iloc[i0 + 1:i0 + n + 1].max()) / entry - 1) * 100}
    return out


def agg(res):
    o = {}
    for n in NS:
        rs = [r[n] for r in res if r and n in r]
        o[str(n)] = {"rule": stats([x["rule"] for x in rs]), "hold": stats([x["hold"] for x in rs]),
                     "peak_med": round(float(np.median([x["peak"] for x in rs])), 1) if rs else None}
    return o


def main():
    rows = [z for z in json.load(gzip.open(DATA / "replay_rows.json.gz")) if z["m"] in ("theme", "theme_cand")]
    tk = sorted({z["t"] for z in rows})
    prices = yf_download(tk + list(IDX.values()), start="2015-06-01")
    res = {"all": [], "theme": [], "theme_cand": [], "2016-23": [], "2024-26": [], "강세장": [], "약세장": []}
    for z in rows:
        df, ix = prices.get(z["t"]), prices.get(IDX.get(z["mk"], "^KQ11"))
        if df is None or ix is None:
            continue
        d = pd.Timestamp(z["d"])
        if d not in df.index:
            continue
        r = one(df, ix, d, float(df["Close"].loc[d]))
        if not r:
            continue
        res["all"].append(r); res[z["m"]].append(r)
        res["2024-26" if z["y"] >= 2024 else "2016-23"].append(r)
        res["강세장" if z.get("reg") in ("상승", "강세") else "약세장"].append(r)
    # 실제 앱 테마 추천
    live = []
    picks = json.load(open(DATA / "picks.json", encoding="utf-8"))["picks"]
    for p in picks:
        if p["method"] not in ("theme", "theme_cand"):
            continue
        f, fi = DATA / "prices" / (p["ticker"] + ".json"), DATA / "prices" / (IDX.get(p["market"], "^KQ11").replace("^", "IDX_") + ".json")
        if not f.exists() or not fi.exists():
            continue
        def ld(x):
            d = json.load(open(x, encoding="utf-8"))["d"]
            return pd.DataFrame(d, columns=["D", "Open", "High", "Low", "Close", "V"]).assign(D=lambda q: pd.to_datetime(q.D)).set_index("D")
        df, ix = ld(f), ld(fi)
        d = pd.Timestamp(p["recDate"])
        r = one(df, ix, d, float(p["recPrice"]))
        if r:
            live.append(r)
    out = {"updated": now_kst().isoformat(timespec="minutes"),
           "note": "지수 대비 초과수익(%p), 왕복 비용 0.23% 차감. rule=규칙 v2(손절 -7%·1차 +14% 절반 익절·추적 손절)로 N거래일까지, hold=그냥 N거래일 보유, peak_med=N일 안 최고 상승률 중간값(%).",
           "replay": {k: agg(v) for k, v in res.items()}, "live": agg(live), "live_n": len(live)}
    json.dump(out, open(DATA / "theme_horizon.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k in ("all", "theme", "theme_cand", "2024-26"):
        print(k, {n: (out["replay"][k][n]["rule"] or {}).get("avg") for n in map(str, NS)}, "hold", {n: (out["replay"][k][n]["hold"] or {}).get("avg") for n in map(str, NS)})
    print("live", len(live), {n: (out["live"][n]["rule"] or {}).get("avg") for n in map(str, NS)})


if __name__ == "__main__":
    main()
