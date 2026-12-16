"""지수 방향 맞히기 백테스트 — '오를 것 같으면 지수 ETF, 내릴 것 같으면 인버스' 전략 검토.
실제 ETF 가격(분배금 반영)으로 계산하므로 레버리지·인버스의 장기 보유 손실(음의 복리)이 그대로 들어간다.
1배: KODEX 200(069500) / KODEX 인버스(114800), 2배: KODEX 레버리지(122630) / KODEX 200선물인버스2X(252670)
신호는 그날 종가까지(또는 아침에 확인 가능한 미국 전날 장)만 쓴다. 갈아탈 때마다 비용 0.05%.
결과: docs/data/index_dir_bt.json"""
import json, sys
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, now_kst  # noqa: E402
from replay import yf_download  # noqa: E402

COST = 0.0005
T = {"k200": "069500.KS", "inv": "114800.KS", "lev": "122630.KS", "inv2": "252670.KS", "spx": "^GSPC", "ndx": "^IXIC"}


def main():
    px = yf_download(list(T.values()), start="2016-09-01")
    C = pd.DataFrame({k: px[v]["Close"] for k, v in T.items() if v in px and k not in ("spx", "ndx")}).dropna()
    O = pd.DataFrame({k: px[v]["Open"] for k, v in T.items() if v in px and k not in ("spx", "ndx")}).reindex(C.index)
    us = pd.DataFrame({k: px[T[k]]["Close"] for k in ("spx", "ndx")}).pct_change()
    # 한국 날짜 d의 아침에 알 수 있는 미국 장 = d보다 앞선 마지막 미국 거래일
    us_prev = us.reindex(C.index, method=None)
    us_prev = us.shift(0).reindex(pd.date_range(us.index.min(), C.index.max())).ffill().shift(1).reindex(C.index)
    r = C.pct_change()            # 종가→종가
    oc = C / O - 1                # 시가→종가
    k = C["k200"]   # 코스피200 지수 대신 KODEX 200 가격(거의 같음)
    sig = {}  # +1 상승 예상(롱), -1 하락 예상(인버스), 0 현금 — 값은 '다음 날' 포지션(전날 종가에 결정)
    d1 = k.pct_change()
    sig["모멘텀(오늘 오르면 내일 롱)"] = np.sign(d1)
    sig["역추세(오늘 오르면 내일 인버스)"] = -np.sign(d1)
    for n in (5, 20, 60, 120):
        sig[f"추세 {n}일선(위 롱·아래 인버스)"] = np.where(k > k.rolling(n).mean(), 1, -1)
    sig["추세 20·60일선 둘 다(엇갈리면 현금)"] = np.where((k > k.rolling(20).mean()) & (k > k.rolling(60).mean()), 1,
                                              np.where((k < k.rolling(20).mean()) & (k < k.rolling(60).mean()), -1, 0))
    for n in (20, 60, 120):
        sig[f"추세 {n}일선(위 롱·아래 현금)"] = np.where(k > k.rolling(n).mean(), 1, 0)
    # 상태 기계: 나갈 때와 들어올 때 기준을 다르게(더 빨리 재진입) / 여유 구간
    def state(exit_fn, enter_fn):
        pos, st = [], 1
        for i in range(len(k)):
            if st == 1 and exit_fn(i):
                st = 0
            elif st == 0 and enter_fn(i):
                st = 1
            pos.append(st)
        return pos
    m20, m60, m120 = k.rolling(20).mean(), k.rolling(60).mean(), k.rolling(120).mean()
    hi20 = k.rolling(20).max()
    lo = k.rolling(60).min()
    v = lambda x, i: x.iloc[i] if pd.notna(x.iloc[i]) else None
    for b in (0.01, 0.02):
        sig[f"60일선 여유 ±{int(b*100)}%(현금)"] = state(lambda i: v(m60, i) and k.iloc[i] < m60.iloc[i] * (1 - b),
                                                     lambda i: v(m60, i) and k.iloc[i] > m60.iloc[i] * (1 + b))
    sig["빠른 재진입: 60일선 아래 매도 → 20일선 위 매수"] = state(lambda i: v(m60, i) and k.iloc[i] < m60.iloc[i],
                                                         lambda i: v(m20, i) and k.iloc[i] > m20.iloc[i])
    sig["빠른 재진입: 60일선 아래 매도 → 20일선 위+5일선>20일선"] = state(
        lambda i: v(m60, i) and k.iloc[i] < m60.iloc[i],
        lambda i: v(m20, i) and k.iloc[i] > m20.iloc[i] and k.rolling(5).mean().iloc[i] > m20.iloc[i])
    sig["빠른 재진입: 60일선 아래 매도 → 60일 저점서 +8% 반등"] = state(lambda i: v(m60, i) and k.iloc[i] < m60.iloc[i],
                                                          lambda i: (v(m60, i) and k.iloc[i] > m60.iloc[i]) or (v(lo, i) and k.iloc[i] > lo.iloc[i] * 1.08))
    sig["빠른 재진입: 60일선 아래 매도 → 20일 신고가"] = state(lambda i: v(m60, i) and k.iloc[i] < m60.iloc[i],
                                                     lambda i: (v(m60, i) and k.iloc[i] > m60.iloc[i]) or (v(hi20, i) and k.iloc[i] >= hi20.iloc[i]))
    sig["120일선 아래 매도 → 20일선 위 매수"] = state(lambda i: v(m120, i) and k.iloc[i] < m120.iloc[i],
                                                lambda i: v(m20, i) and k.iloc[i] > m20.iloc[i])
    sig = {a: pd.Series(b, index=C.index).shift(1) for a, b in sig.items()}   # 전날 결정 → 오늘 보유
    # 아침 미국 신호: 미국 전날 상승이면 시가 롱, 하락이면 시가 인버스, 종가 청산(시가→종가)
    morning = {"미국 S&P 전날 방향(시가 진입·종가 청산)": np.sign(us_prev["spx"]),
               "미국 나스닥 전날 방향(시가 진입·종가 청산)": np.sign(us_prev["ndx"])}

    def run(pos, lev, intraday=False, start=None):
        L, S = ("k200", "inv") if lev == 1 else ("lev", "inv2")
        ret = (oc if intraday else r)
        p = pos.fillna(0)
        dr = np.where(p > 0, ret[L], np.where(p < 0, ret[S], 0.0))
        dr = pd.Series(dr, index=C.index).fillna(0)
        trade = (p != p.shift(1)).astype(float) if not intraday else (p != 0).astype(float) * 2
        dr = dr - trade * COST
        hit_base = np.sign(k.pct_change() if not intraday else (C["k200"] / O["k200"] - 1))
        m = (p != 0)
        if start:
            sel = dr.index >= start
            dr, p, m, hit_base, trade = dr[sel], p[sel], m[sel], hit_base[sel], trade[sel]
        eq = (1 + dr).cumprod()
        yrs = len(dr) / 245
        hit = float((np.sign(p[m]) == hit_base[m]).mean() * 100) if m.sum() else None
        return {"cagr": round((eq.iloc[-1] ** (1 / yrs) - 1) * 100, 1), "tot": round((eq.iloc[-1] - 1) * 100, 1),
                "mdd": round(float((eq / eq.cummax() - 1).min() * 100), 1), "hit": round(hit, 1) if hit else None,
                "inmkt": round(float(m.mean() * 100)), "trades_y": round(float(trade.sum() / yrs))}

    out = {"updated": now_kst().isoformat(timespec="minutes"), "from": str(C.index[0].date()), "to": str(C.index[-1].date()),
           "note": "실제 ETF 가격 기준, 갈아탈 때 0.05% 비용. hit=포지션을 잡은 날 방향 적중률(%), inmkt=시장 참여 비율(%), trades_y=연간 매매 횟수",
           "rows": []}
    base = {"그냥 보유(1배 KODEX 200)": pd.Series(1, index=C.index), }
    for per, st in (("전체", None), ("2024~", "2024-01-01")):
        for nm, pos in base.items():
            out["rows"].append({"per": per, "name": nm, "lev": 1, **run(pos, 1, start=st)})
        out["rows"].append({"per": per, "name": "그냥 보유(2배 레버리지)", "lev": 2, **run(pd.Series(1, index=C.index), 2, start=st)})
        for nm, pos in sig.items():
            for lv in (1, 2):
                out["rows"].append({"per": per, "name": nm, "lev": lv, **run(pos, lv, start=st)})
        for nm, s in morning.items():
            for lv in (1, 2):
                out["rows"].append({"per": per, "name": nm, "lev": lv, **run(pd.Series(s, index=C.index), lv, intraday=True, start=st)})
    json.dump(out, open(DATA / "index_dir_bt.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for x in out["rows"]:
        print(f"{x['per']:5s} {x['lev']}배 {x['name'][:28]:30s} 연{x['cagr']:6.1f}% 누적{x['tot']:7.1f}% MDD{x['mdd']:6.1f}% 적중{x['hit']} 참여{x['inmkt']}% 매매{x['trades_y']}/년")


if __name__ == "__main__":
    main()
