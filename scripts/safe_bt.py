"""'잃지 않는 투자' 기준 백테스트 — 2026-12-23 사용자 요청.
평가 기준: 평균 수익이 아니라 승률(절대 수익>0), 손실 거래 평균 크기, 최악 1% 손실, 최장 연속 손실.
같은 신호(미국 후발주, 한국 테마 재현)를 신호 날 종가 매수.
조합: 1차 익절(+3/5/7/10%에 절반) × 손절(-5/-7/-10%, 분할 -7%절반·-10%나머지) × 최대 보유(5/10/20일) × 1차 익절 후 본전 손절(있음/없음).
같은 날 손절·익절이 모두 닿으면 손절 먼저(보수적). 비용 차감(미국 0.1%, 한국 0.23%).
비교: 같은 종목을 신호 없는 아무 날에 같은 규칙으로 샀을 때(무작위).
결과: docs/data/safe_bt.json"""
import gzip, json, sys
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, now_kst  # noqa: E402
from replay import yf_download  # noqa: E402
from us_themes import THEMES  # noqa: E402
from theme_timing_bt import us_events  # noqa: E402

TGT = (0.03, 0.05, 0.07, 0.10)
STOP = ("-5", "-7", "-10", "split")
MAXH = (5, 10, 20)
BE = (False, True)
A = {}


def arr(tk, df):
    if tk not in A:
        A[tk] = (df["Open"].values, df["High"].values, df["Low"].values, df["Close"].values)
    return A[tk]


def sim(o, h, l, c, i0, t, st, mh, be):
    b = c[i0]
    last = min(len(c) - 1, i0 + mh)
    if last <= i0:
        return None
    left, got, hit = 1.0, 0.0, False
    stage = 0  # split 손절 단계
    for i in range(i0 + 1, last + 1):
        # 손절선
        if hit and be:
            lv = [(b, left)]
        elif st == "split":
            lv = [(b * 0.93, left * 0.5 if stage == 0 else 0), (b * 0.90, None)]
        else:
            lv = [(b * (1 + int(st) / 100), left)]
        for p, w in lv:
            if l[i] <= p:
                fill = min(o[i], p)
                if w is None or w >= left - 1e-9:
                    return got + left * (fill / b - 1)
                if w > 0:
                    got += w * (fill / b - 1); left -= w; stage = 1
        if not hit and h[i] >= b * (1 + t):
            w = left * 0.5
            got += w * (max(o[i], b * (1 + t)) / b - 1); left -= w; hit = True
    return got + left * (c[last] / b - 1)


def stats(x, dates):
    x = np.array(x); order = np.argsort(np.array(dates))
    streak = mx = 0
    for v in x[order]:
        streak = streak + 1 if v < 0 else 0; mx = max(mx, streak)
    loss = x[x < 0]
    return {"n": len(x), "win": round(float((x > 0).mean() * 100), 1), "avg": round(float(x.mean()), 2),
            "med": round(float(np.median(x)), 2), "avg_loss": round(float(loss.mean()), 2) if len(loss) else 0.0,
            "worst1": round(float(np.percentile(x, 1)), 2), "worst": round(float(x.min()), 2), "streak": int(mx),
            "moe": round(float(1.96 * x.std(ddof=1) / np.sqrt(len(x))), 2)}


def main():
    rng = np.random.default_rng(7)
    us_tk = sorted({e for e, _ in THEMES.values()} | {s for _, ms in THEMES.values() for s in ms} | {"SPY"})
    rows = [z for z in json.load(gzip.open(DATA / "replay_rows.json.gz")) if z["m"] in ("theme", "theme_cand")]
    kr_tk = sorted({z["t"] for z in rows})
    prices = yf_download(us_tk + kr_tk, start="2015-06-01")
    ev = [(tk, d, grp) for tk, d, ix, grp, yr in us_events(prices) if grp == "미국 후발주"]
    ev += [(z["t"], pd.Timestamp(z["d"]), "한국 테마(재현)") for z in rows]
    sig_days = {}
    for tk, d, g in ev:
        sig_days.setdefault(tk, set()).add(d)
    starts = []
    for tk, d, g in ev:
        df = prices.get(tk)
        if df is None or d not in df.index:
            continue
        i0 = df.index.get_loc(d)
        cand = np.where((df.index >= pd.Timestamp("2016-06-01")) & (np.arange(len(df)) >= 60) & (np.arange(len(df)) < len(df) - 2))[0]
        rj = None
        if len(cand):
            for j in rng.choice(cand, size=min(8, len(cand)), replace=False):
                if df.index[j] not in sig_days[tk]:
                    rj = int(j); break
        starts.append((tk, df, g, i0, rj, 0.001 if g.startswith("미국") else 0.0023))
    res = {}
    for t in TGT:
        for st in STOP:
            for mh in MAXH:
                for be in BE:
                    key = f"+{int(t*100)}%절반|손절{st if st != 'split' else '분할(-7절반,-10)'}|최대{mh}일|{'본전손절' if be else '-'}"
                    for tk, df, g, i0, rj, cost in starts:
                        o, h, l, c = arr(tk, df)
                        for kind, j in (("sig", i0), ("rnd", rj)):
                            if j is None:
                                continue
                            r = sim(o, h, l, c, j, t, st, mh, be)
                            if r is None:
                                continue
                            d = res.setdefault(g, {}).setdefault(key, {"sig": [], "sd": [], "rnd": [], "rd": []})
                            d[kind].append((r - cost) * 100); d["sd" if kind == "sig" else "rd"].append(df.index.values[j])
    out = {"updated": now_kst().isoformat(timespec="minutes"),
           "note": "절대 수익률(%, 비용 차감). win=수익 거래 비율, avg_loss=손실 거래 평균, worst1=하위 1%, streak=최장 연속 손실(날짜순). rnd=같은 종목 아무 날 매수",
           "groups": {}}
    for g, dd in res.items():
        rows_out = []
        for key, d in dd.items():
            s = stats(d["sig"], d["sd"]); r = stats(d["rnd"], d["rd"])
            rows_out.append({"rule": key, **s, "rnd_win": r["win"], "rnd_avg": r["avg"], "edge": round(s["avg"] - r["avg"], 2)})
        # 기준: 평균 >= 0 인 것 중 승률 높고, 손실 작은 순
        ok = [x for x in rows_out if x["avg"] >= 0]
        ok.sort(key=lambda x: (-x["win"], x["avg_loss"] * -1))
        out["groups"][g] = sorted(rows_out, key=lambda x: -x["win"])
        print("=====", g, f"(조합 {len(rows_out)}개, 평균≥0 {len(ok)}개)")
        print("-- 승률 상위(평균 ≥ 0 조건)")
        for x in ok[:12]:
            print(f"  {x['rule']:40s} 승 {x['win']:4.1f}% 평균 {x['avg']:+.2f}±{x['moe']} 중간 {x['med']:+.2f} 손실평균 {x['avg_loss']:+.2f} 하위1% {x['worst1']:+.1f} 최악 {x['worst']:+.1f} 연패 {x['streak']} | 무작위 승 {x['rnd_win']} 평균 {x['rnd_avg']:+.2f} 신호효과 {x['edge']:+.2f}")
        print("-- 승률 상위(조건 없음)")
        for x in out["groups"][g][:5]:
            print(f"  {x['rule']:40s} 승 {x['win']:4.1f}% 평균 {x['avg']:+.2f} 손실평균 {x['avg_loss']:+.2f} 하위1% {x['worst1']:+.1f} 연패 {x['streak']}")
        for ref in ("+10%절반|손절-7|최대5일|-", "+10%절반|손절-10|최대20일|-"):
            x = next((y for y in rows_out if y["rule"] == ref), None)
            if x:
                print(f"  [비교] {ref:33s} 승 {x['win']:4.1f}% 평균 {x['avg']:+.2f} 손실평균 {x['avg_loss']:+.2f} 하위1% {x['worst1']:+.1f} 연패 {x['streak']}")
    json.dump(out, open(DATA / "safe_bt.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
