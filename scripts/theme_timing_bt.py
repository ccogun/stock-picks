"""테마 매수·매도 시점 백테스트 — 미국 테마(us_themes.py와 같은 규칙) + 한국 테마(과거 재현 replay_rows).
2026-12-23 사용자 요청: '국내 테마와 동일한 방식으로 백테스트, 수익이 극대화되는 매수·매도 시점'.

매수 시점: 신호 날 종가(C0) / 다음 날 시가(O1) / 다음 날 종가(C1, 하루 지켜보고)
매도 규칙: N일 보유 · 손절/목표 조합 · 고점 대비 추적 손절 · 규칙 v2(손절 -7%·1차 +14% 절반·추적)
대상(미국): 뜬 테마 ETF 자체 · 대장주(테마에서 가장 많이 오른 대표 종목) · 후발주(us_themes 조건)
대상(한국): 과거 재현의 테마 추천(theme·theme_cand) — 한국 대장주는 재현 자료에 없어 제외
성적: 지수 대비 초과수익(%p, 같은 기간 S&P500·코스피/코스닥), 비용 차감(미국 0.1%, 한국 0.23%).
기간을 나눠(2016~2023 / 2024~) 둘 다 좋은 규칙만 '안정적'으로 본다 — 한 기간만 좋으면 우연일 수 있음.
주의: 미국 테마 구성 종목은 지금 기준 대표 종목이라(생존 편향) 과거 성적이 실제보다 좋게 나올 수 있다.
결과: docs/data/theme_timing_bt.json"""
import gzip, json, sys
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, now_kst  # noqa: E402
from replay import sim as sim_v2, yf_download  # noqa: E402
from us_themes import THEMES, FOCUS  # noqa: E402

import os
LONG = os.environ.get("LONG") == "1"   # 보유 기간만 길게 늘려 보는 모드(1~120일, 신호 날 종가 매수)
ENTRIES = ("C0",) if LONG else ("C0", "O1", "C1")
EXITS = [("hold", n, None, None, None) for n in ((1, 3, 5, 10, 20, 30, 40, 60, 90, 120) if LONG else (1, 2, 3, 5, 10, 20))]
for md in (() if LONG else (5, 10, 20)):
    for s in (None, 0.05, 0.07, 0.10):
        for t in (None, 0.10, 0.14, 0.20, 0.30):
            if s is None and t is None:
                continue
            EXITS.append(("st", md, s, t, None))
    for tr in (0.05, 0.08, 0.12):
        EXITS.append(("trail", md, 0.07, None, tr))
    EXITS.append(("v2", md, None, None, None))


def ex_name(e):
    k, md, s, t, tr = e
    if k == "hold":
        return f"{md}일 보유"
    if k == "v2":
        return f"규칙 v2(-7%·+14% 절반·추적) 최대 {md}일"
    if k == "trail":
        return f"손절 -7% + 고점 대비 -{int(tr*100)}% 추적 최대 {md}일"
    return f"{'손절 -%d%%' % int(s*100) if s else '손절 없음'} · {'목표 +%d%%' % int(t*100) if t else '목표 없음'} 최대 {md}일"


def run_exit(df, i0, b, e):
    """i0(진입일) 다음 날부터 청산. (수익률, 청산 인덱스)"""
    k, md, s, t, tr = e
    H, L, O, C = df["High"].values, df["Low"].values, df["Open"].values, df["Close"].values
    last = min(len(df) - 1, i0 + md)
    if last <= i0:
        return None
    if k == "hold":
        return C[last] / b - 1, last
    if k == "v2":
        return sim_v2(df, i0, b, md)
    stop = b * (1 - s) if s else None
    tgt = b * (1 + t) if t else None
    pk = b
    for i in range(i0 + 1, last + 1):
        o, h, l, c = O[i], H[i], L[i], C[i]
        if stop and l <= stop:
            return min(o, stop) / b - 1, i
        if tgt and h >= tgt:
            return max(o, tgt) / b - 1, i
        if tr:
            pk = max(pk, h)
            if c <= pk * (1 - tr):
                return c / b - 1, i
    return C[last] / b - 1, last


def evaluate(events, prices, cost):
    """events: [(ticker, signal_date, index_ticker, group, year)] → {group: {entry|exit: [excess...]}}"""
    res = {}
    for tk, d, ix, grp, yr in events:
        df, idf = prices.get(tk), prices.get(ix)
        if df is None or idf is None or d not in df.index:
            continue
        i = df.index.get_loc(d)
        for en in ENTRIES:
            if en == "C0":
                i0, b = i, float(df["Close"].iloc[i])
            elif en == "O1":
                if i + 1 >= len(df):
                    continue
                i0, b = i, float(df["Open"].iloc[i + 1])   # 다음 날 시가에 사서 그날부터 청산 판단
            else:
                if i + 1 >= len(df):
                    continue
                i0, b = i + 1, float(df["Close"].iloc[i + 1])
            if not b > 0:
                continue
            ii = idf.index.values
            ic = idf["Close"].values
            j0 = np.searchsorted(ii, df.index.values[i0 if en != "O1" else i], side="right") - 1
            if j0 < 0:
                continue
            ia = float(ic[j0])
            for e in EXITS:
                if en == "O1":   # 시가 진입: 진입일 당일도 손절·목표 판단에 포함
                    r = run_exit(df, i, b, e)
                else:
                    r = run_exit(df, i0, b, e)
                if not r:
                    continue
                ret, xi = r
                jx = np.searchsorted(ii, df.index.values[xi], side="right") - 1
                ir = float(ic[jx]) / ia - 1
                key = f"{en}|{ex_name(e)}"
                g = res.setdefault(grp, {}).setdefault(key, {"all": [], "old": [], "new": []})
                v = (ret - cost - ir) * 100
                g["all"].append(v)
                g["old" if yr < 2024 else "new"].append(v)
    return res


def summarize(res):
    def st(a):
        a = np.array(a)
        if len(a) < 20:
            return None
        return {"n": int(len(a)), "avg": round(float(a.mean()), 2), "med": round(float(np.median(a)), 2),
                "win": int(round((a > 0).mean() * 100)), "moe": round(float(1.96 * a.std(ddof=1) / np.sqrt(len(a))), 2)}
    out = {}
    for grp, d in res.items():
        rows = []
        for key, v in d.items():
            a, o, nw = st(v["all"]), st(v["old"]), st(v["new"])
            if not a:
                continue
            en, ex = key.split("|", 1)
            rows.append({"entry": {"C0": "신호 날 종가", "O1": "다음 날 시가", "C1": "다음 날 종가"}[en], "exit": ex,
                         "all": a, "old": o, "new": nw,
                         "stable": bool(o and nw and o["avg"] > 0 and nw["avg"] > 0)})
        rows.sort(key=lambda r: -r["all"]["avg"])
        base = next((r for r in rows if r["entry"] == "신호 날 종가" and r["exit"].startswith("규칙 v2") and "최대 5일" in r["exit"]), None)
        out[grp] = {"top": rows[:12], "stable_top": [r for r in rows if r["stable"]][:8], "current": base, "count": len(rows)}
    return out


def us_events(prices):
    spy = prices["SPY"]["Close"].pct_change() * 100
    ev = []
    for name, (etf, mem) in THEMES.items():
        if etf not in prices:
            continue
        ec = prices[etf]["Close"].pct_change() * 100
        for d in ec.index[25:]:
            if d < pd.Timestamp("2016-06-01") or d not in spy.index:
                continue
            c1, rel = ec.loc[d], ec.loc[d] - spy.loc[d]
            if not ((c1 >= 1.0 and rel >= 1.0) or (FOCUS.get(name) and c1 >= 0.8 and rel > 0)):
                continue
            ev.append((etf, d, "SPY", "미국 테마 ETF", d.year))
            ch = []
            for s in mem:
                df = prices.get(s)
                if df is None or d not in df.index:
                    continue
                i = df.index.get_loc(d)
                if i < 60:
                    continue
                c = df["Close"]
                chg = (c.iloc[i] / c.iloc[i - 1] - 1) * 100
                vr = df["Volume"].iloc[i] / max(df["Volume"].iloc[i - 20:i].mean(), 1)
                dlt = c.iloc[i - 14:i + 1].diff()
                up, dn = dlt.clip(lower=0).mean(), (-dlt.clip(upper=0)).mean()
                r = 100 - 100 / (1 + up / dn) if dn > 0 else 100
                ch.append((s, chg, vr, r, c.iloc[i] > c.iloc[i - 19:i + 1].mean()))
            if not ch:
                continue
            lead = max(ch, key=lambda x: x[1])
            if lead[1] >= 2.0:
                ev.append((lead[0], d, "SPY", "미국 대장주", d.year))
            pool = [x for x in ch if x[0] != lead[0] and 0.3 * c1 <= x[1] < lead[1] * 0.7 and x[4] and x[2] >= 1.2 and x[3] < 75]
            if pool:
                ev.append((max(pool, key=lambda x: x[2])[0], d, "SPY", "미국 후발주", d.year))
    return ev


def main():
    us_tk = sorted({e for e, _ in THEMES.values()} | {s for _, ms in THEMES.values() for s in ms} | {"SPY"})
    rows = [z for z in json.load(gzip.open(DATA / "replay_rows.json.gz")) if z["m"] in ("theme", "theme_cand")]
    kr_tk = sorted({z["t"] for z in rows})
    prices = yf_download(us_tk + kr_tk + ["^KS11", "^KQ11"], start="2015-06-01")
    ev_us = us_events(prices)
    ev_kr = [(z["t"], pd.Timestamp(z["d"]), "^KS11" if z["mk"] == "KOSPI" else "^KQ11", "한국 테마(재현)", z["y"]) for z in rows]
    res = evaluate(ev_us, prices, 0.001)
    res.update(evaluate(ev_kr, prices, 0.0023))
    out = {"updated": now_kst().isoformat(timespec="minutes"),
           "note": "지수 대비 초과수익(%p), 비용 차감. stable = 2016~2023과 2024~ 둘 다 평균 플러스. "
                   "미국 구성 종목은 현재 대표 종목 기준이라 생존 편향이 있음.",
           "events": {g: sum(1 for e in ev_us + ev_kr if e[3] == g) for g in {e[3] for e in ev_us + ev_kr}},
           "groups": summarize(res)}
    json.dump(out, open(DATA / ("theme_hold_bt.json" if LONG else "theme_timing_bt.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if LONG:
        for g, d in res.items():
            print("##", g)
            for key, v in sorted(d.items(), key=lambda kv: int(kv[0].split("|")[1].split("일")[0])):
                a = np.array(v["all"]); o = np.array(v["old"]); nw = np.array(v["new"])
                print(f"  {key.split('|')[1]:8s} 평균 {a.mean():+6.2f} 중간 {np.median(a):+6.2f} 승 {(a > 0).mean()*100:4.0f}% ±{1.96*a.std(ddof=1)/np.sqrt(len(a)):.2f} n{len(a)} | 옛 {o.mean():+.2f} 최근 {nw.mean() if len(nw) else float('nan'):+.2f}")
        return
    print("이벤트", out["events"])
    for g, d in out["groups"].items():
        print("=====", g, "(조합", d["count"], ")")
        c = d["current"]
        if c:
            print(f"  [지금 규칙] {c['entry']} · {c['exit']}: 평균 {c['all']['avg']:+.2f} 중간 {c['all']['med']:+.2f} 승 {c['all']['win']}% n{c['all']['n']} ±{c['all']['moe']}"
                  f" | 옛 {(c['old'] or {}).get('avg')} 최근 {(c['new'] or {}).get('avg')}")
        for r in d["top"][:8]:
            print(f"  {r['entry']} · {r['exit']}: 평균 {r['all']['avg']:+.2f} 중간 {r['all']['med']:+.2f} 승 {r['all']['win']}% n{r['all']['n']} ±{r['all']['moe']}"
                  f" | 옛 {(r['old'] or {}).get('avg')} 최근 {(r['new'] or {}).get('avg')} {'★안정' if r['stable'] else ''}")
        print("  -- 안정적 상위")
        for r in d["stable_top"][:5]:
            print(f"  {r['entry']} · {r['exit']}: 평균 {r['all']['avg']:+.2f} 중간 {r['all']['med']:+.2f} 승 {r['all']['win']}% | 옛 {r['old']['avg']} 최근 {r['new']['avg']}")


if __name__ == "__main__":
    main()
