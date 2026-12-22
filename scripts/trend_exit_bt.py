"""'추세가 꺾이면 팔기' + '아무 날이나 사서 들기'와 비교 — 2026-12-23 사용자 요청.
같은 신호(theme_timing_bt: 미국 대장주·후발주, 한국 테마 재현)를 신호 날 종가에 산다.
매도 규칙: N일 보유 / 20일선·60일선 아래 마감 시 매도(+손절 -10%, 최대 120일).
비교군: 같은 종목을 '아무 날'(신호가 없는 무작위 날짜)에 똑같이 산 경우. 신호 효과 = 신호 - 무작위.
→ 무작위도 비슷하게 좋으면 '테마 신호'가 아니라 '그 종목을 오래 들고 있어서'(생존 편향 포함) 좋은 것.
결과: docs/data/trend_exit_bt.json"""
import gzip, json, sys
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, now_kst  # noqa: E402
from replay import yf_download  # noqa: E402
from us_themes import THEMES  # noqa: E402
from theme_timing_bt import us_events  # noqa: E402

EXITS = [("hold", 20), ("hold", 60), ("hold", 120), ("ma", 20), ("ma", 60), ("ma2060", 0)]
NAME = {("hold", 20): "20일 보유", ("hold", 60): "60일 보유", ("hold", 120): "120일 보유",
        ("ma", 20): "20일선 아래 마감 시 매도(손절 -10%, 최대 120일)", ("ma", 60): "60일선 아래 마감 시 매도(손절 -10%, 최대 120일)",
        ("ma2060", 0): "20일선 아래 2일 연속 마감 시 매도(손절 -10%, 최대 120일)"}
CACHE = {}


def arrays(tk, df):
    if tk not in CACHE:
        c = df["Close"]
        CACHE[tk] = (df["Low"].values, c.values, c.rolling(20).mean().values, c.rolling(60).mean().values, df.index.values)
    return CACHE[tk]


def run_exit(tk, df, i0, e):
    L, C, m20, m60, _ = arrays(tk, df)
    b = C[i0]
    k, n = e
    if k == "hold":
        last = min(len(C) - 1, i0 + n)
        return (C[last] / b - 1, last, last - i0) if last > i0 else None
    last = min(len(C) - 1, i0 + 120)
    if last <= i0:
        return None
    below = 0
    for i in range(i0 + 1, last + 1):
        if L[i] <= b * 0.90:
            return (min(df["Open"].values[i], b * 0.90) / b - 1, i, i - i0)
        if k == "ma":
            m = m20[i] if n == 20 else m60[i]
            if m == m and C[i] < m:
                return (C[i] / b - 1, i, i - i0)
        else:
            below = below + 1 if (m20[i] == m20[i] and C[i] < m20[i]) else 0
            if below >= 2:
                return (C[i] / b - 1, i, i - i0)
    return (C[last] / b - 1, last, last - i0)


def main():
    rng = np.random.default_rng(42)
    us_tk = sorted({e for e, _ in THEMES.values()} | {s for _, ms in THEMES.values() for s in ms} | {"SPY"})
    rows = [z for z in json.load(gzip.open(DATA / "replay_rows.json.gz")) if z["m"] in ("theme", "theme_cand")]
    kr_tk = sorted({z["t"] for z in rows})
    prices = yf_download(us_tk + kr_tk + ["^KS11", "^KQ11"], start="2015-06-01")
    ev = [e for e in us_events(prices) if e[3] != "미국 테마 ETF"]
    ev += [(z["t"], pd.Timestamp(z["d"]), "^KS11" if z["mk"] == "KOSPI" else "^KQ11", "한국 테마(재현)", z["y"]) for z in rows]
    res = {}
    sig_days = {}
    for tk, d, ix, grp, yr in ev:
        sig_days.setdefault(tk, set()).add(d)
    for tk, d, ix, grp, yr in ev:
        df, idf = prices.get(tk), prices.get(ix)
        if df is None or idf is None or d not in df.index:
            continue
        i0 = df.index.get_loc(d)
        # 무작위 비교: 같은 종목, 같은 기간(2016.6~) 중 신호가 없던 날 하나
        cand = np.where((df.index >= pd.Timestamp("2016-06-01")) & (np.arange(len(df)) >= 60) & (np.arange(len(df)) < len(df) - 2))[0]
        cand = [j for j in rng.choice(cand, size=min(len(cand), 8), replace=False) if df.index[j] not in sig_days[tk]] if len(cand) else []
        ii, ic = idf.index.values, idf["Close"].values
        for kind, j0 in (("신호", i0), ("무작위", cand[0] if cand else None)):
            if j0 is None or j0 + 2 >= len(df):
                continue
            a = np.searchsorted(ii, df.index.values[j0], side="right") - 1
            if a < 0:
                continue
            cost = 0.001 if ix == "SPY" else 0.0023
            for e in EXITS:
                r = run_exit(tk, df, j0, e)
                if not r:
                    continue
                ret, xi, hd = r
                bx = np.searchsorted(ii, df.index.values[xi], side="right") - 1
                ex = (ret - cost - (ic[bx] / ic[a] - 1)) * 100
                g = res.setdefault(grp, {}).setdefault(NAME[e], {}).setdefault(kind, {"ex": [], "hd": [], "y": []})
                g["ex"].append(ex); g["hd"].append(hd); g["y"].append(int(df.index[j0].year))
    out = {"updated": now_kst().isoformat(timespec="minutes"),
           "note": "지수 대비 초과수익(%p), 비용 차감. 무작위 = 같은 종목을 신호 없는 아무 날에 산 경우. edge = 신호 - 무작위", "groups": {}}
    for grp, d in res.items():
        print("=====", grp)
        out["groups"][grp] = []
        for nm, kk in d.items():
            s, r = kk.get("신호"), kk.get("무작위")
            if not s or not r:
                continue
            S, R = np.array(s["ex"]), np.array(r["ex"])
            row = {"exit": nm, "n": len(S), "sig": round(float(S.mean()), 2), "sig_med": round(float(np.median(S)), 2),
                   "sig_win": int(round((S > 0).mean() * 100)), "rand": round(float(R.mean()), 2), "rand_med": round(float(np.median(R)), 2),
                   "edge": round(float(S.mean() - R.mean()), 2),
                   "edge_moe": round(float(1.96 * np.sqrt(S.var(ddof=1) / len(S) + R.var(ddof=1) / len(R))), 2),
                   "hold": round(float(np.mean(s["hd"])), 1)}
            Y = np.array(s["y"]); YR = np.array(r["y"])
            row["edge_old"] = round(float(S[Y < 2024].mean() - R[YR < 2024].mean()), 2) if (Y < 2024).any() and (YR < 2024).any() else None
            row["edge_new"] = round(float(S[Y >= 2024].mean() - R[YR >= 2024].mean()), 2) if (Y >= 2024).any() and (YR >= 2024).any() else None
            out["groups"][grp].append(row)
            print(f"  {nm:42s} 신호 {row['sig']:+6.2f}(중간 {row['sig_med']:+.2f}, 승 {row['sig_win']}%) 무작위 {row['rand']:+6.2f}(중간 {row['rand_med']:+.2f}) "
                  f"→ 신호 효과 {row['edge']:+.2f}±{row['edge_moe']} (옛 {row['edge_old']} 최근 {row['edge_new']}) 평균 보유 {row['hold']}일")
    json.dump(out, open(DATA / "trend_exit_bt.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
