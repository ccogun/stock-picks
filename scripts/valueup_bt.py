"""밸류업(기업가치 제고 계획) 공시 이벤트 백테스트 — 정책 테마가 돈이 되는지 확인.

데이터: 한국거래소 KIND '기업가치 제고 계획' 공시 전체(2024-05 ~ 현재), 주가는 yfinance(수정주가).
매매 가정: 공시 다음 거래일 시가 매수(알림 보고 사는 현실적 시점) → 1·5·20·60거래일 뒤 종가 매도,
          비용 왕복 0.23%. 지수 대비 = 같은 기간 코스피(유가)·코스닥 지수 등락 차이.
          참고로 '공시 당일 반응'(전일 종가 → 공시 다음날 시가)도 따로 계산(못 먹는 구간).
구분: 첫 공시 / 재공시(이행 점검·갱신), 시장, 연도, 공시 직전 20일 주가 흐름.
결과: docs/data/valueup_bt.json
"""
from __future__ import annotations

import math
import re
import statistics as st
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, KST, save_json  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
      "Referer": "https://kind.krx.co.kr/disclosure/details.do"}
COST = 0.0023
HOR = (1, 5, 20, 60)


def kind_events(word="기업가치 제고 계획", frm="2024-05-01"):
    s = requests.Session()
    s.headers.update(UA)
    s.get("https://kind.krx.co.kr/disclosure/details.do?method=searchDetailsMain", timeout=20)
    base = {"method": "searchDetailsSub", "currentPageSize": "100", "orderMode": "1", "orderStat": "D", "forward": "details_sub",
            "reportNm": word, "reportNmTemp": word, "fromDate": frm, "toDate": datetime.now(KST).strftime("%Y-%m-%d"), "bfrDsclsType": "on",
            **{f"{p}isclosureType{n}": "" for p in ("d", "pD") for n in ("01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "13", "14", "20")},
            **{k: "" for k in ("searchCodeType", "repIsuSrtCd", "allRepIsuSrtCd", "oldSearchCorpName", "disclosureType", "disTypevalue",
                                "reportCd", "searchCorpName", "business", "marketType", "settlementMonth", "securities", "submitOblgNm",
                                "enterprise", "reportNmPop")}}
    rows, page = [], 1
    while page < 60:
        r = s.post("https://kind.krx.co.kr/disclosure/details.do", data={**base, "pageIndex": str(page)}, timeout=30)
        trs = re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S)
        got = 0
        for tr in trs:
            m = re.search(r'<td class="txc">(\d{4}-\d{2}-\d{2} \d{2}:\d{2})</td>', tr)
            c = re.search(r"companysummary_open\('([0-9A-Z]{5})'\)[^>]*title='([^']+)'", tr)
            t = re.search(r"openDisclsViewer\('(\d+)'[^>]*title='([^']+)'", tr)
            mk = "KOSDAQ" if "코스닥" in tr else ("KOSPI" if "유가" in tr else None)
            if not (m and c and t and mk):
                continue
            rows.append({"at": m.group(1), "code": c.group(1) + "0", "name": c.group(2).strip(), "title": t.group(2), "rcp": t.group(1), "mk": mk})
            got += 1
        if got == 0:
            if page == 1:
                print("[vu] 첫 페이지 해석 실패:", r.status_code, len(r.text), r.text[r.text.find("<tbody"):][:600])
            break
        page += 1
    print(f"[vu] 공시 {len(rows)}건")
    return rows


def download(tickers, start="2024-03-01"):
    import yfinance as yf
    out = {}
    for i in range(0, len(tickers), 40):
        chunk = tickers[i:i + 40]
        try:
            raw = yf.download(chunk, start=start, interval="1d", group_by="ticker", auto_adjust=True, progress=False, threads=True)
        except Exception as e:  # noqa: BLE001
            print("[vu] 시세 실패", e)
            continue
        for t in chunk:
            try:
                df = (raw[t] if len(chunk) > 1 else raw)[["Open", "Close"]].dropna()
                df = df[df["Close"] > 0]
                if len(df) > 30:
                    df.index = pd.to_datetime(df.index).tz_localize(None)
                    out[t] = df
            except Exception:  # noqa: BLE001
                pass
    return out


def summ(xs):
    xs = [x for x in xs if x is not None and not math.isnan(x)]
    if len(xs) < 10:
        return None
    moe = 1.96 * st.stdev(xs) / math.sqrt(len(xs))
    return {"n": len(xs), "avg": round(st.mean(xs), 2), "med": round(st.median(xs), 2), "win": round(100 * sum(x > 0 for x in xs) / len(xs)), "moe": round(moe, 2)}


def main():
    ev = kind_events()
    ev.sort(key=lambda e: e["at"])
    seen = set()
    for e in ev:   # 회사별 첫 공시인지
        e["first"] = e["code"] not in seen and "예고" not in e["title"]
        seen.add(e["code"])
        e["ticker"] = e["code"] + (".KS" if e["mk"] == "KOSPI" else ".KQ")
    px = download(sorted({e["ticker"] for e in ev}) + ["^KS11", "^KQ11"])
    # 비교 기준 ②: 같은 시장 종목 동일가중 평균(코스피 지수는 2025~26년 대형 반도체주 쏠림이 커서 개별 종목과 비교하기 왜곡)
    ew = {}
    for mk, sfx in (("KOSPI", ".KS"), ("KOSDAQ", ".KQ")):
        rets = pd.DataFrame({t: d["Close"].pct_change(fill_method=None) for t, d in px.items() if t.endswith(sfx)})
        ew[mk] = (1 + rets.clip(-0.3, 0.3).mean(axis=1).fillna(0)).cumprod()
    out_rows = []
    for e in ev:
        df = px.get(e["ticker"])
        ix = px.get("^KS11" if e["mk"] == "KOSPI" else "^KQ11")
        if df is None or ix is None or "예고" in e["title"]:
            continue
        d = pd.Timestamp(e["at"][:10])
        after = df.index[df.index > d]   # 공시 다음 거래일(장중 공시도 보수적으로 다음날)
        before = df.index[df.index <= d]
        if not len(after) or len(before) < 21:
            continue
        i0 = df.index.get_loc(after[0])
        b = float(df["Open"].iloc[i0])
        prev = float(df["Close"].loc[before[-1]])
        ix0 = float(ix["Open"][ix.index >= after[0]].iloc[0]) if len(ix[ix.index >= after[0]]) else None
        r = {"at": e["at"], "name": e["name"], "mk": e["mk"], "first": e["first"], "y": e["at"][:4],
             "gap": round((b / prev - 1) * 100, 2),
             "pre20": round((prev / float(df["Close"].loc[before[-21]]) - 1) * 100, 2)}
        for h in HOR:
            j = i0 + h - 1
            if j >= len(df) or ix0 is None:
                r[f"r{h}"] = r[f"x{h}"] = r[f"e{h}"] = None
                continue
            dj = df.index[j]
            ixj = ix["Close"][ix.index <= dj]
            rr = float(df["Close"].iloc[j]) / b - 1 - COST
            r[f"r{h}"] = round(rr * 100, 2)
            r[f"x{h}"] = round((rr - (float(ixj.iloc[-1]) / ix0 - 1)) * 100, 2) if len(ixj) else None
            w = ew[e["mk"]]
            w0, wj = w[w.index < after[0]], w[w.index <= dj]
            r[f"e{h}"] = round((rr - (float(wj.iloc[-1]) / float(w0.iloc[-1]) - 1)) * 100, 2) if len(w0) and len(wj) else None
        out_rows.append(r)
    print(f"[vu] 계산 {len(out_rows)}건")

    def block(rs):
        return {"gap": summ([x["gap"] for x in rs]), **{f"d{h}": summ([x[f"x{h}"] for x in rs]) for h in HOR},
                **{f"ew{h}": summ([x[f"e{h}"] for x in rs]) for h in HOR},
                **{f"abs{h}": summ([x[f"r{h}"] for x in rs]) for h in HOR}}
    res = {"updated": datetime.now(KST).isoformat(timespec="minutes"), "events": len(ev), "used": len(out_rows),
           "note": "공시 다음 거래일 시가 매수 → N거래일 뒤 종가, 비용 0.23% 차감. d{N}=지수 대비, ew{N}=같은 시장 공시기업 동일가중 평균 대비 초과수익(%p), abs{N}=절대 수익(%), gap=공시 직후 시가 갭(못 먹는 구간).",
           "all": block(out_rows)}
    groups = defaultdict(list)
    for x in out_rows:
        groups["첫 공시" if x["first"] else "재공시(이행·갱신)"].append(x)
        groups[x["mk"]].append(x)
        groups[x["y"] + "년"].append(x)
        groups["직전 20일 하락 후" if x["pre20"] < 0 else "직전 20일 상승 후"].append(x)
        if x["first"]:
            groups["첫 공시·" + x["mk"]].append(x)
        groups[("2024" if x["y"] == "2024" else "2025~26") + "·" + ("상승 후" if x["pre20"] >= 0 else "하락 후")].append(x)
    res["groups"] = {k: block(v) for k, v in sorted(groups.items())}
    for k, v in [("전체", res["all"])] + list(res["groups"].items()):
        print(f"[vu] {k}: 갭 {(v['gap'] or {}).get('avg')} | " + " | ".join(
            f"{h}일 지수{(v[f'd{h}'] or {}).get('avg')} 동일가중{(v[f'ew{h}'] or {}).get('avg')}±{(v[f'ew{h}'] or {}).get('moe')} 중앙{(v[f'ew{h}'] or {}).get('med')} 승{(v[f'ew{h}'] or {}).get('win')}" for h in HOR))
    save_json(DATA / "valueup_bt.json", res)


if __name__ == "__main__":
    main()
