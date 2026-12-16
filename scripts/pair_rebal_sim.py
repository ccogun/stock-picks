"""롱·인버스 동시 보유 + 매일 10% 옮기기 시뮬레이션 (사용자 제안 전략)
원금 4천만원: 롱 1천만 + 인버스 1천만 매수, 나머지 2천만은 현금(이자 0으로 가정).
오른 날: 롱 평가액의 10%를 팔아 인버스에 추가 / 내린 날: 인버스 평가액의 10%를 팔아 롱에 추가.
실제 ETF 종가(1배: KODEX 200·KODEX 인버스, 2배: KODEX 레버리지·KODEX 200선물인버스2X), 매매마다 0.03% 비용.
결과: docs/data/pair_rebal_sim.json"""
import json, sys
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, now_kst  # noqa: E402
from replay import yf_download  # noqa: E402

COST = 0.0003
PAIRS = {1: ("069500.KS", "114800.KS"), 2: ("122630.KS", "252670.KS")}
PERIODS = [("전체", "2016-09-01", None), ("2018 하락장", "2018-01-01", "2018-12-31"), ("2019~2020.2 횡보", "2019-01-01", "2020-02-14"),
           ("2020.3 폭락·반등", "2020-02-17", "2020-12-31"), ("2022 하락장", "2022-01-01", "2022-12-31"),
           ("2023 횡보", "2023-01-01", "2023-12-31"), ("2024~ 상승장", "2024-01-01", None)]


def sim(c, start, end, frac=0.10):
    c = c[(c.index >= start) & ((c.index <= end) if end else True)]
    L, S = c.columns
    pl, ps = c[L].iloc[0], c[S].iloc[0]
    ql, qs = 1e7 / pl, 1e7 / ps               # 보유 수량
    cash, fees, trades = 2e7, 0.0, 0
    vals = []
    prev = c.iloc[0]
    for d, row in c.iloc[1:].iterrows():
        up = row[L] > prev[L]
        if up and ql > 0:
            amt = ql * row[L] * frac; ql -= amt / row[L]; qs += amt * (1 - 2 * COST) / row[S]
        elif not up and qs > 0:
            amt = qs * row[S] * frac; qs -= amt / row[S]; ql += amt * (1 - 2 * COST) / row[L]
        fees += amt * 2 * COST; trades += 1
        vals.append((d, ql * row[L] + qs * row[S] + cash, ql * row[L], qs * row[S]))
        prev = row
    v = pd.DataFrame(vals, columns=["d", "tot", "long", "short"]).set_index("d")
    tot = v["tot"]
    # 비교: 4천만 전부 1배 롱(KODEX 200) 보유, 2천만 롱+2천만 현금, 롱·인버스 1천씩 그냥 보유
    k = c[L] if L == "069500.KS" else None
    return v, tot, fees, trades


def main():
    px = yf_download([t for p in PAIRS.values() for t in p], start="2016-08-01")
    out = {"updated": now_kst().isoformat(timespec="minutes"), "rows": [],
           "note": "원금 4천만원(롱 1천·인버스 1천·현금 2천, 현금 이자 0). 매일 종가에 10% 옮김, 매매당 0.03% 비용."}
    k200 = px["069500.KS"]["Close"]
    for lev, (L, S) in PAIRS.items():
        c = pd.DataFrame({L: px[L]["Close"], S: px[S]["Close"]}).dropna()
        for nm, st, en in PERIODS:
            v, tot, fees, trades = sim(c, st, en)
            cc = c[(c.index >= st) & ((c.index <= en) if en else True)]
            kk = k200[(k200.index >= cc.index[0]) & (k200.index <= cc.index[-1])]
            hold_pair = 1e7 * cc[L] / cc[L].iloc[0] + 1e7 * cc[S] / cc[S].iloc[0] + 2e7
            row = {"lev": lev, "per": nm, "from": str(cc.index[0].date()), "to": str(cc.index[-1].date()),
                   "end": round(tot.iloc[-1] / 1e4), "ret": round((tot.iloc[-1] / 4e7 - 1) * 100, 1),
                   "mdd": round(float((tot / tot.cummax() - 1).min() * 100), 1),
                   "fees": round(fees / 1e4), "trades": trades,
                   "longEnd": round(v["long"].iloc[-1] / 1e4), "shortEnd": round(v["short"].iloc[-1] / 1e4),
                   "holdPair": round((hold_pair.iloc[-1] / 4e7 - 1) * 100, 1),
                   "k200_all": round((kk.iloc[-1] / kk.iloc[0] - 1) * 100, 1),
                   "k200_half": round((kk.iloc[-1] / kk.iloc[0] - 1) * 50, 1)}
            out["rows"].append(row)
            print(f"{lev}배 {nm:14s} 결과 {row['end']:6,}만({row['ret']:+6.1f}%) MDD{row['mdd']:6.1f}% 비용{row['fees']:5,}만 "
                  f"롱{row['longEnd']:5,}/숏{row['shortEnd']:5,} | 그냥 둘다보유 {row['holdPair']:+6.1f}% | 4천 전부 KODEX200 {row['k200_all']:+6.1f}% · 2천만 {row['k200_half']:+6.1f}%")
    json.dump(out, open(DATA / "pair_rebal_sim.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
