"""불타기(오르면 추가 매수)·분할 손절 백테스트 — 2026-12-23 사용자 제안 검토.
같은 신호(theme_timing_bt: 미국 대장주·후발주, 한국 테마 재현)로, 신호 날 종가에 시작해 최대 20거래일.
계획 금액 1(예: 300만원)을 기준으로 손익을 잰다 — 처음부터 다 사지 않는 방식은 덜 산 만큼 수익도·손실도 작다.
장중 고가가 추가 매수선에 닿으면 그 가격(갭이면 시가)에 추가, 저가가 손절선에 닿으면 그 가격(갭이면 시가)에 매도.
지수 대비: 매일 들고 있던 금액만큼 지수에 넣었다고 보고 그 수익을 뺀다. 비용: 매매마다 미국 0.05%, 한국 0.12%(매도세 포함 평균).
결과: docs/data/pyramid_bt.json"""
import gzip, json, sys
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, now_kst  # noqa: E402
from replay import yf_download  # noqa: E402
from us_themes import THEMES  # noqa: E402
from theme_timing_bt import us_events  # noqa: E402

MAXD = 20
# 이름: (처음 비중, [(추가 매수선(첫 진입가 대비), 추가 비중)], [(손절선(첫 진입가 대비), 그때 들고 있는 수량 중 팔 비율)], 추적)
PLANS = {
    "A 한 번에 다 사서 20일 보유": (1.0, [], [], None),
    "B 한 번에 사고 손절 -10% 전량": (1.0, [], [(-0.10, 1.0)], None),
    "C 지금 규칙 비슷(-7% 전량)": (1.0, [], [(-0.07, 1.0)], None),
    "D 분할 손절만(-7% 1/3 · -10% 남은 것의 절반 · -15% 나머지)": (1.0, [], [(-0.07, 1/3), (-0.10, 0.5), (-0.15, 1.0)], None),
    "E 분할 손절(-7% 30% · -10% 남은 것의 50% · -15% 나머지)": (1.0, [], [(-0.07, 0.3), (-0.10, 0.5), (-0.15, 1.0)], None),
    "F 불타기 반반(+5%에 절반 추가)": (0.5, [(0.05, 0.5)], [], None),
    "G 불타기 3분할(+5%·+10%에 1/3씩)": (1/3, [(0.05, 1/3), (0.10, 1/3)], [], None),
    "H 불타기 반반 + 분할 손절": (0.5, [(0.05, 0.5)], [(-0.07, 0.3), (-0.10, 0.5), (-0.15, 1.0)], None),
    "I 불타기 3분할 + 분할 손절": (1/3, [(0.05, 1/3), (0.10, 1/3)], [(-0.07, 0.3), (-0.10, 0.5), (-0.15, 1.0)], None),
    "J 불타기 3분할 + 분할 손절 + 고점 -10% 추적": (1/3, [(0.05, 1/3), (0.10, 1/3)], [(-0.07, 0.3), (-0.10, 0.5), (-0.15, 1.0)], 0.10),
    "K 불타기 3분할 + 추가 후 평균가 깨지면 정리": (1/3, [(0.05, 1/3), (0.10, 1/3)], [(-0.07, 0.3), (-0.10, 0.5), (-0.15, 1.0)], "avg"),
}


def run_plan(df, idf, i0, plan, cost):
    first, adds, cuts, trail = plan
    O, H, L, C = (df[k].values for k in ("Open", "High", "Low", "Close"))
    ii, ic = idf.index.values, idf["Close"].values
    b = C[i0]
    sh = first / b                      # 보유 주수(계획 금액 1 기준)
    spent = first * (1 + cost)
    cash = 0.0
    adds = list(adds)
    cuts = list(cuts)
    bought_sh = sh
    peak = b
    added = False
    bench = 0.0                         # 들고 있던 금액만큼 지수에 넣었을 때의 손익
    j = np.searchsorted(ii, df.index.values[i0], side="right") - 1
    last = min(len(df) - 1, i0 + MAXD)
    for i in range(i0 + 1, last + 1):
        o, h, l, c = O[i], H[i], L[i], C[i]
        hold_val = sh * C[i - 1]
        jn = np.searchsorted(ii, df.index.values[i], side="right") - 1
        if j >= 0 and jn > j:
            bench += hold_val * (ic[jn] / ic[j] - 1)
        j = jn
        # 손절(분할)
        while cuts and sh > 0 and l <= b * (1 + cuts[0][0]):
            lv, frac = cuts.pop(0)
            px = min(o, b * (1 + lv))
            q = sh * min(frac, 1.0)   # 지금 들고 있는 수량의 frac만큼
            cash += q * px * (1 - cost)
            sh -= q
        if sh <= 1e-12:
            break
        # 추가 매수(불타기)
        while adds and h >= b * (1 + adds[0][0]):
            lv, w = adds.pop(0)
            px = max(o, b * (1 + lv))
            sh += w / px
            bought_sh += w / px
            spent += w * (1 + cost)
            added = True
        peak = max(peak, h)
        if trail == "avg" and added:
            if c < (spent / (1 + cost)) / bought_sh:   # 추가 매수 후 평균 매입가 아래로 마감하면 정리
                cash += sh * c * (1 - cost)
                sh = 0
                break
        elif isinstance(trail, float) and c <= peak * (1 - trail):
            cash += sh * c * (1 - cost)
            sh = 0
            break
    if sh > 0:
        cash += sh * C[last] * (1 - cost)
    pnl = cash - spent                  # 계획 금액 1 대비 손익
    return pnl, pnl - bench, spent / (1 + cost)


def main():
    us_tk = sorted({e for e, _ in THEMES.values()} | {s for _, ms in THEMES.values() for s in ms} | {"SPY"})
    rows = [z for z in json.load(gzip.open(DATA / "replay_rows.json.gz")) if z["m"] in ("theme", "theme_cand")]
    kr_tk = sorted({z["t"] for z in rows})
    prices = yf_download(us_tk + kr_tk + ["^KS11", "^KQ11"], start="2015-06-01")
    ev = [e for e in us_events(prices) if e[3] != "미국 테마 ETF"]
    ev += [(z["t"], pd.Timestamp(z["d"]), "^KS11" if z["mk"] == "KOSPI" else "^KQ11", "한국 테마(재현)", z["y"]) for z in rows]
    res = {}
    for tk, d, ix, grp, yr in ev:
        df, idf = prices.get(tk), prices.get(ix)
        if df is None or idf is None or d not in df.index:
            continue
        i0 = df.index.get_loc(d)
        if i0 + 2 >= len(df) or not df["Close"].iloc[i0] > 0:
            continue
        cost = 0.0005 if ix == "SPY" else 0.0012
        for nm, plan in PLANS.items():
            r = run_plan(df, idf, i0, plan, cost)
            g = res.setdefault(grp, {}).setdefault(nm, {"pnl": [], "ex": [], "cap": [], "y": []})
            g["pnl"].append(r[0] * 100); g["ex"].append(r[1] * 100); g["cap"].append(r[2]); g["y"].append(yr)
    out = {"updated": now_kst().isoformat(timespec="minutes"),
           "note": "계획 금액 대비 %(지수 대비 초과). cap=실제로 사들인 평균 비중. old=2016~2023, new=2024~", "groups": {}}
    for grp, d in res.items():
        print("=====", grp)
        rows_o = []
        for nm, v in d.items():
            ex, pnl, cap, yy = (np.array(v[k]) for k in ("ex", "pnl", "cap", "y"))
            o, n = ex[yy < 2024], ex[yy >= 2024]
            r = {"plan": nm, "n": int(len(ex)), "ex": round(float(ex.mean()), 2), "med": round(float(np.median(ex)), 2),
                 "win": int(round((pnl > 0).mean() * 100)), "p5": round(float(np.percentile(pnl, 5)), 1),
                 "moe": round(float(1.96 * ex.std(ddof=1) / np.sqrt(len(ex))), 2), "cap": round(float(cap.mean()), 2),
                 "per_cap": round(float(ex.mean() / cap.mean()), 2),
                 "old": round(float(o.mean()), 2) if len(o) else None, "new": round(float(n.mean()), 2) if len(n) else None}
            rows_o.append(r)
            print(f"  {nm:40s} 지수대비 {r['ex']:+.2f}%(±{r['moe']}) 중간 {r['med']:+.2f} 수익확률 {r['win']}% 최악5% {r['p5']:+.1f}% "
                  f"투입 {r['cap']:.2f} 투입당 {r['per_cap']:+.2f} | 옛 {r['old']} 최근 {r['new']}")
        out["groups"][grp] = rows_o
    json.dump(out, open(DATA / "pyramid_bt.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
