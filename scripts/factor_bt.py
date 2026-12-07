"""월간 팩터 포트폴리오 백테스트(약 10년, 한국·미국 감시 종목) — 지수를 이기는지 확인.

매월 말 점수 상위 N종목을 같은 비중으로 사서 한 달 보유, 다음 달 말 교체. 비용(교체분 × 편도 비용) 차감.
점수는 그 시점까지의 가격만 사용(미래 정보 없음).
비교 대상: 지수(코스피 / S&P 500), 감시 종목 전체를 같은 비중으로 산 경우(동일가중 — '작은 종목 효과'와 구분용).

한계(결과 해석 때 꼭 감안):
- 생존 편향: 지금 감시 목록(현재 살아있는 종목) 기준이라 과거에 상장폐지·탈락한 종목이 빠져 성적이 부풀려짐.
  동일가중 비교군도 같은 편향을 가지므로 '동일가중 대비' 초과수익이 더 공정한 지표.
- 재무(퀄리티·실적) 팩터는 무료로 '그 당시 시점' 데이터를 구할 수 없어 가격 기반 팩터만 검증.
결과: docs/data/factor_bt.json
"""
from __future__ import annotations

import sys
from datetime import datetime

import numpy as np
import pandas as pd

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from common import DATA, KST, load_json, save_json  # noqa: E402

START = "2015-01-01"
COST = {"KR": 0.0025, "US": 0.0010}   # 편도(한국: 매도세 0.18%의 절반 근사 + 수수료 + 체결 손해)
NS = (10, 20, 30)


def download(tickers):
    import yfinance as yf
    out = {}
    for i in range(0, len(tickers), 25):
        chunk = tickers[i:i + 25]
        raw = yf.download(chunk, start=START, interval="1d", group_by="ticker", auto_adjust=True,
                          progress=False, threads=True)
        for t in chunk:
            try:
                df = (raw[t] if len(chunk) > 1 else raw)[["Close", "High", "Volume"]].dropna()
                if len(df) > 260:
                    out[t] = df
            except Exception as e:  # noqa: BLE001
                print(f"[fbt] {t} 실패: {e}")
    return out


def metrics(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 12:
        return {}
    eq = (1 + r).cumprod()
    yrs = len(r) / 12
    dd = (eq / eq.cummax() - 1).min()
    return {"cagr": round((eq.iloc[-1] ** (1 / yrs) - 1) * 100, 2), "total": round((eq.iloc[-1] - 1) * 100, 1),
            "mdd": round(dd * 100, 1), "vol": round(r.std() * np.sqrt(12) * 100, 1),
            "sharpe": round(r.mean() / r.std() * np.sqrt(12), 2) if r.std() else None}


def region_bt(reg, tickers, data, idx, members=None):
    C = pd.DataFrame({t: data[t]["Close"] for t in tickers if t in data}).sort_index()
    H = pd.DataFrame({t: data[t]["High"] for t in tickers if t in data}).reindex(C.index)
    V = pd.DataFrame({t: data[t]["Volume"] for t in tickers if t in data}).reindex(C.index)
    C = C.ffill(limit=5)
    ix = idx["Close"].reindex(C.index).ffill()
    ret_d = C.pct_change(fill_method=None)
    me = C.groupby(C.index.to_period("M")).tail(1).index     # 월말 거래일
    me = me[me >= C.index[0] + pd.Timedelta(days=380)]
    # 팩터(월말 시점)
    mom12 = C.shift(21) / C.shift(252) - 1        # 최근 1달 뺀 12개월
    mom6 = C.shift(21) / C.shift(126) - 1
    hi52 = C / H.rolling(252, min_periods=200).max()
    vol = ret_d.rolling(252, min_periods=200).std()
    ma200 = C.rolling(200).mean()
    tv = (C * V).rolling(60, min_periods=40).mean()   # 거래대금(유동성)
    ix200 = ix.rolling(200).mean()

    def rank(s):
        return s.rank(pct=True)

    strategies = {
        "모멘텀(12-1개월)": lambda d: mom12.loc[d],
        "모멘텀(6-1개월)": lambda d: mom6.loc[d],
        "52주 최고가 근접": lambda d: hi52.loc[d],
        "저변동성": lambda d: -vol.loc[d],
        "모멘텀+저변동성": lambda d: rank(mom12.loc[d]) + rank(-vol.loc[d]),
        "모멘텀+52주고가": lambda d: rank(mom12.loc[d]) + rank(hi52.loc[d]),
        "모멘텀+52주고가+저변동성": lambda d: rank(mom12.loc[d]) + rank(hi52.loc[d]) + rank(-vol.loc[d]),
    }
    res = {}
    months = list(me)
    nxt = {months[i]: months[i + 1] for i in range(len(months) - 1)}
    # 비교군
    bench, ew = [], []
    for d in months[:-1]:
        e = nxt[d]
        bench.append((e, ix.loc[e] / ix.loc[d] - 1))
        okb = C.loc[d].notna() & tv.loc[d].notna()
        if members is not None:
            okb = okb & C.columns.isin(list(members(d)))
        r = (C.loc[e] / C.loc[d] - 1)[okb]
        ew.append((e, r.mean()))
    bench = pd.Series(dict(bench))
    ew = pd.Series(dict(ew))
    for name, fn in strategies.items():
        for N in NS:
            for regime in (False, True):
                rs, prev, beat = [], set(), 0
                for d in months[:-1]:
                    e = nxt[d]
                    s = fn(d)
                    ok = C.loc[d].notna() & tv.loc[d].notna() & (C.loc[d] > ma200.loc[d] if "저변동성" != name else True)
                    if members is not None:
                        ok = ok & C.columns.isin(list(members(d)))
                    liq = tv.loc[d][ok]
                    ok = ok & (tv.loc[d] >= liq.quantile(0.2))           # 거래대금 하위 20% 제외
                    s = s[ok].dropna()
                    if regime and ix.loc[d] < ix200.loc[d]:              # 지수 200일선 아래면 현금(수익 0)
                        hold = set()
                        r = 0.0
                    else:
                        hold = set(s.nlargest(N).index)
                        r = float((C.loc[e, list(hold)] / C.loc[d, list(hold)] - 1).fillna(-0.0).mean()) if hold else 0.0
                    turn = (len(hold - prev) + len(prev - hold)) / max(N, 1)  # 편도 교체 비율 합
                    r -= turn * COST[reg]
                    rs.append((e, r))
                    prev = hold
                r = pd.Series(dict(rs))
                key = f"{name} · {N}종목" + (" · 하락장 현금" if regime else "")
                m = metrics(r)
                ex_i, ex_e = r - bench, r - ew
                half = r.index[len(r) // 2]
                m.update({
                    "exIdx": round((m["cagr"] - metrics(bench)["cagr"]), 2),
                    "exEw": round((m["cagr"] - metrics(ew)["cagr"]), 2),
                    "beatPct": round(float((ex_i > 0).mean() * 100)),
                    "early": round(float(ex_i[r.index < half].mean() * 1200), 2),
                    "late": round(float(ex_i[r.index >= half].mean() * 1200), 2),
                    "earlyEw": round(float(ex_e[r.index < half].mean() * 1200), 2),
                    "lateEw": round(float(ex_e[r.index >= half].mean() * 1200), 2),
                    "years": {str(y): round(float(((1 + g).prod() - (1 + bench[g.index]).prod()) * 100), 1)
                              for y, g in r.groupby(r.index.year)},
                    "turnover": None})
                res[key] = m
    by_year_b = {str(y): round(float(((1 + g).prod() - 1) * 100), 1) for y, g in bench.groupby(bench.index.year)}
    return {"from": str(months[0].date()), "to": str(months[-1].date()), "months": len(months) - 1,
            "stocks": int(C.shape[1]), "index": metrics(bench), "ew": metrics(ew), "indexYears": by_year_b,
            "strategies": res}


def main():
    uni = load_json(DATA / "universe.json", {}).get("markets", {})
    regs = {"KR": sorted({t for m in ("KOSPI", "KOSDAQ") for t, _ in uni.get(m, [])}),
            "US": sorted({t for m in ("SP500", "NASDAQ") for t, _ in uni.get(m, [])})}
    data = download(regs["KR"] + regs["US"])
    idxs = download(["^KS11", "^GSPC"])
    out = {"updated": datetime.now(KST).isoformat(timespec="minutes"),
           "note": "매월 말 상위 N종목 동일비중, 한 달 보유, 비용 차감. 지금 감시 목록 기준이라 생존 편향 있음 — 동일가중 대비 초과수익이 더 공정.",
           "regions": {}}
    for reg, idx_t in (("KR", "^KS11"), ("US", "^GSPC")):
        if idx_t not in idxs:
            continue
        r = region_bt(reg, regs[reg], data, idxs[idx_t])
        out["regions"][reg] = r
        top = sorted(r["strategies"].items(), key=lambda kv: -min(kv[1]["earlyEw"], kv[1]["lateEw"]))[:8]
        print(f"[fbt] {reg} {r['from']}~{r['to']} {r['stocks']}종목 지수 {r['index']} 동일가중 {r['ew']}")
        for k, v in top:
            print(f"  {k}: CAGR {v['cagr']} 지수대비 {v['exIdx']} 동일가중대비 {v['exEw']} MDD {v['mdd']} "
                  f"앞/뒤(동일가중대비) {v['earlyEw']}/{v['lateEw']} 월승률 {v['beatPct']}%")
    # 미국: 그 당시 실제 S&P 500 구성 종목으로 다시(생존 편향 줄인 검증)
    try:
        import io
        import urllib.request
        txt = None
        for br in ("main", "master"):
            try:
                txt = urllib.request.urlopen(f"https://raw.githubusercontent.com/hanshof/sp500_constituents/{br}/sp_500_historical_components.csv", timeout=60).read().decode()
                break
            except Exception:  # noqa: BLE001
                pass
        hist = pd.read_csv(io.StringIO(txt))
        hist.columns = ["date", "tickers"] + list(hist.columns[2:])
        hist["date"] = pd.to_datetime(hist["date"])
        hist = hist[hist["date"] >= "2014-06-01"].sort_values("date")
        hist["set"] = hist["tickers"].map(lambda x: {t.strip().replace(".", "-") for t in str(x).split(",")})
        allt = sorted(set().union(*hist["set"]))
        pdata = download(allt)
        dates, sets = list(hist["date"]), list(hist["set"])

        def members(d):
            i = max(0, np.searchsorted(dates, d, side="right") - 1)
            return sets[i]
        cov = round(len(pdata) / len(allt) * 100)
        r = region_bt("US", allt, pdata, idxs["^GSPC"], members)
        r["coverage"] = f"그 당시 S&P 500 종목 {len(allt)}개 중 시세 확보 {len(pdata)}개({cov}%) — 상장폐지 종목 일부 빠짐"
        out["regions"]["US_PIT"] = r
        top = sorted(r["strategies"].items(), key=lambda kv: -min(kv[1]["earlyEw"], kv[1]["lateEw"]))[:10]
        print(f"[fbt] US_PIT {r['coverage']} 지수 {r['index']} 동일가중 {r['ew']}")
        for k, v in top:
            print(f"  {k}: CAGR {v['cagr']} 지수대비 {v['exIdx']} 동일가중대비 {v['exEw']} MDD {v['mdd']} "
                  f"앞/뒤(동일가중대비) {v['earlyEw']}/{v['lateEw']} 월승률 {v['beatPct']}% 연도 {v['years']}")
    except Exception as e:  # noqa: BLE001
        print("[fbt] US_PIT 실패", e)
    save_json(DATA / "factor_bt.json", out)


if __name__ == "__main__":
    main()
