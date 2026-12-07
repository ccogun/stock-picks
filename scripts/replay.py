"""앱 추천 방식 과거 재현 백테스트(2016~현재) — '지금 앱이 그날 있었다면 무엇을 추천했고 결과는 어땠나'.

단계(GitHub Actions에서 실행, .github/workflows/replay.yml)
  prep          : 시세·종목 목록·테마 구성·수급 이력을 모아 /tmp/replay/data.pkl 로 저장
  run --year Y  : Y년 거래일마다 앱의 실제 스크리닝 코드(run.screen, strategies.screen_strategies)와
                  테마 후발주 규칙(themes.py와 같은 조건), 종합(차트 신호 + 외국인·기관 동반 순매수)을 적용
  merge         : 연도별 결과를 합쳐 docs/data/replay.json

대상
  한국: 코스피200 + 코스닥150 구성 종목(지금 구성 기준 — 과거 탈락 종목이 빠지는 생존 편향 있음)
  미국: 그 당시 실제 S&P 500 구성 종목(생존 편향 축소)
  테마: 네이버 테마 전체 구성 종목의 그날 등락으로 '뜬 테마'를 매일 재계산(구성은 지금 기준 — 나중에 편입된 종목 편향 있음).
        후보는 코스피200·코스닥150 안에서만.
  종합(한국): 네이버 종목별 외국인·기관 순매매 이력(가능한 기간만)

매매 가정: 추천일 종가에 매수(장중 추천 근사), 앱 손익 규칙 v2(손절 -7%, +14%에 절반, 이후 최고가-2ATR 추적,
          +25.2%에 1/4), 테마는 최대 5거래일, 그 밖은 최대 60거래일. 같은 날 손절·익절 겹치면 손절 우선.
          비용 왕복 한국 0.23%·미국 0.10% 차감. 지수 대비 = 같은 보유 기간 지수 등락 차이.
          강건성 확인용으로 '다음날 시가 매수'도 같이 계산.
"""
from __future__ import annotations

import io
import json
import math
import os
import pickle
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, MARKETS, MAX_NEW_PER_DAY  # noqa: E402

WORK = Path(os.environ.get("REPLAY_DIR", "/tmp/replay"))
START = "2015-01-01"
COST = {"KR": 0.0023, "US": 0.0010}
UA = {"User-Agent": "Mozilla/5.0 (stock-picks replay)", "Referer": "https://finance.naver.com/"}


# ───────────────────────── prep ─────────────────────────
def yf_download(tickers, start=START):
    import yfinance as yf
    out = {}
    for i in range(0, len(tickers), 40):
        chunk = tickers[i:i + 40]
        for att in range(3):
            try:
                raw = yf.download(chunk, start=start, interval="1d", group_by="ticker", auto_adjust=True,
                                  progress=False, threads=True)
                break
            except Exception as e:  # noqa: BLE001
                print("[prep] yf 재시도", e)
                time.sleep(5)
        else:
            continue
        for t in chunk:
            try:
                df = (raw[t] if len(chunk) > 1 else raw)[["Open", "High", "Low", "Close", "Volume"]].dropna()
                df = df[df["Close"] > 0]
                if len(df) > 140:
                    df.index = pd.to_datetime(df.index).tz_localize(None)
                    out[t] = df.astype(float)
            except Exception:  # noqa: BLE001
                pass
        print(f"[prep] 시세 {min(i + 40, len(tickers))}/{len(tickers)} 확보 {len(out)}")
    return out


def index_members() -> dict[str, list[list[str]]]:
    """코스피200(1028)·코스닥150(2203) 구성 종목. pykrx → FDR → 시총 상위 근사 순."""
    res = {}
    for m, code, top in (("KOSPI", "1028", 200), ("KOSDAQ", "2203", 150)):
        sfx = ".KS" if m == "KOSPI" else ".KQ"
        got = None
        try:
            from pykrx import stock
            codes = stock.get_index_portfolio_deposit_file(code)
            if codes and len(codes) > top * 0.8:
                got = [[c + sfx, stock.get_market_ticker_name(c)] for c in codes]
                src = "pykrx"
        except Exception as e:  # noqa: BLE001
            print("[prep] pykrx 실패", m, e)
        if not got and m == "KOSPI":
            try:   # 네이버 코스피200 편입 종목(페이지당 10개)
                codes = []
                for pg in range(1, 25):
                    r = requests.get(f"https://finance.naver.com/sise/entryJongmok.naver?code=KPI200&page={pg}", headers=UA, timeout=10)
                    r.encoding = "euc-kr"
                    new = re.findall(r'code=(\d{6})"[^>]*>([^<]+)</a>', r.text)
                    if not new:
                        break
                    codes += [c for c in new if c[0] not in {x[0] for x in codes}]
                if len(codes) > 160:
                    got = [[c + sfx, n.strip()] for c, n in codes]
                    src = "naver"
            except Exception as e:  # noqa: BLE001
                print("[prep] 네이버 K200 실패", e)
        if not got:
            from universe import _kr
            got = _kr(m, top, sfx)
            src = f"시총 상위 {top}(근사)"
        res[m] = got
        res[m + "_src"] = src
        print(f"[prep] {m} 구성 {len(got)}개 ({src})")
    return res


def theme_members() -> list[dict]:
    from themes import fetch_theme_detail, fetch_theme_list
    allt = fetch_theme_list()
    out = []

    def one(t):
        try:
            d = fetch_theme_detail(t["no"])
            return {"no": t["no"], "name": t["name"], "stocks": d["stocks"]}
        except Exception:  # noqa: BLE001
            return None
    with ThreadPoolExecutor(6) as ex:
        for x in ex.map(one, allt):
            if x and x["stocks"]:
                out.append(x)
    print(f"[prep] 테마 {len(out)}개, 구성 종목 {len({s['code'] for t in out for s in t['stocks']})}개")
    return out


def flow_hist(code: str, pages: int) -> pd.DataFrame | None:
    """네이버 종목별 외국인·기관 순매매(일별) 이력."""
    rows = []
    for pg in range(1, pages + 1):
        try:
            r = requests.get(f"https://finance.naver.com/item/frgn.naver?code={code}&page={pg}", headers=UA, timeout=10)
            r.encoding = "euc-kr"
            tabs = pd.read_html(io.StringIO(r.text))
        except Exception:  # noqa: BLE001
            break
        t = next((t for t in tabs if t.shape[1] >= 7 and len(t) > 5), None)
        if t is None:
            break
        t = t.copy()
        t.columns = [" ".join(map(str, c)) if isinstance(c, tuple) else str(c) for c in t.columns]
        dc = t.columns[0]
        ic = next((c for c in t.columns if "기관" in c and "순매매" in c), None)
        fc = next((c for c in t.columns if "외국인" in c and "순매매" in c), None)
        if not (ic and fc):
            break
        t = t[t[dc].astype(str).str.match(r"\d{4}\.\d{2}\.\d{2}")]
        if t.empty:
            break
        for _, x in t.iterrows():
            try:
                rows.append((pd.Timestamp(str(x[dc]).replace(".", "-")),
                             float(str(x[fc]).replace(",", "").replace("+", "")),
                             float(str(x[ic]).replace(",", "").replace("+", ""))))
            except ValueError:
                pass
        if pd.Timestamp(str(t[dc].iloc[-1]).replace(".", "-")) < pd.Timestamp(START):
            break
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["D", "f", "i"]).drop_duplicates("D").set_index("D").sort_index()
    return df


def prep():
    WORK.mkdir(parents=True, exist_ok=True)
    mem = index_members()
    themes = theme_members()
    from themes import krx_markets
    mk = krx_markets()
    kr_uni = {t for m in ("KOSPI", "KOSDAQ") for t, _ in mem[m]}
    theme_t = set()
    for t in themes:
        for s in t["stocks"]:
            m = mk.get(s["code"]) or s.get("mk")
            if m in ("KOSPI", "KOSDAQ"):
                s["ticker"] = s["code"] + (".KS" if m == "KOSPI" else ".KQ")
                s["market"] = m
                theme_t.add(s["ticker"])
    # 미국: 그 당시 S&P 500 구성
    us_hist = None
    for br in ("main", "master"):
        try:
            txt = requests.get(f"https://raw.githubusercontent.com/hanshof/sp500_constituents/{br}/sp_500_historical_components.csv", timeout=60).text
            h = pd.read_csv(io.StringIO(txt))
            h.columns = ["date", "tickers"] + list(h.columns[2:])
            h["date"] = pd.to_datetime(h["date"])
            h = h[h["date"] >= "2015-06-01"].sort_values("date")
            us_hist = [(d, {x.strip().replace(".", "-") for x in str(s).split(",")}) for d, s in zip(h["date"], h["tickers"])]
            break
        except Exception as e:  # noqa: BLE001
            print("[prep] S&P 이력 실패", br, e)
    us_t = sorted(set().union(*[s for _, s in us_hist])) if us_hist else []
    names = {t: n for m in ("KOSPI", "KOSDAQ") for t, n in mem[m]}
    for t in themes:
        for s in t["stocks"]:
            if s.get("ticker"):
                names.setdefault(s["ticker"], s["name"])
    prices = yf_download(sorted(kr_uni | theme_t) + us_t + ["^KS11", "^KQ11", "^GSPC"])
    # 수급 이력(코스피200·코스닥150만, 최대 약 4년 = 50페이지)
    flows = {}
    pages = int(os.environ.get("FLOW_PAGES", "50"))

    def one(t):
        try:
            return t, flow_hist(t.split(".")[0], pages)
        except Exception:  # noqa: BLE001
            return t, None
    with ThreadPoolExecutor(8) as ex:
        for k, (t, df) in enumerate(ex.map(one, sorted(kr_uni))):
            if df is not None and len(df):
                flows[t] = df
            if k % 50 == 0:
                print(f"[prep] 수급 {k}/{len(kr_uni)} 확보 {len(flows)}")
    fl_from = min((d.index[0] for d in flows.values()), default=None)
    print(f"[prep] 수급 이력 {len(flows)}종목, 시작 {fl_from}")
    pickle.dump({"mem": mem, "themes": themes, "us_hist": us_hist, "prices": prices, "flows": flows, "names": names},
                open(WORK / "data.pkl", "wb"))
    print("[prep] 저장 완료", (WORK / "data.pkl").stat().st_size // 1_000_000, "MB")


# ───────────────────────── run ─────────────────────────
def sim(df: pd.DataFrame, i0: int, entry: float, maxd: int) -> tuple[float, int] | None:
    """i0일(진입일) 다음 날부터 규칙 v2로 대응. (수익률, 청산일 인덱스)"""
    if entry <= 0 or i0 + 1 >= len(df):
        return None
    H, L, O, C = df["High"].values, df["Low"].values, df["Open"].values, df["Close"].values
    tr = np.maximum(H[max(0, i0 - 14):i0 + 1] - L[max(0, i0 - 14):i0 + 1], 0)
    a = float(np.mean(tr)) if len(tr) else entry * 0.03
    b = entry
    stop, t1 = b * 0.93, b * 1.14
    t2 = b + (t1 - b) * 1.8
    pos, cash, hi, reached, t2done = 1.0, 0.0, b, False, False
    last = min(len(df) - 1, i0 + maxd)
    for i in range(i0 + 1, last + 1):
        o, h, l, c = O[i], H[i], L[i], C[i]
        cs = max(stop, hi - 2 * a) if reached else stop
        if l <= cs:
            cash += pos * min(o, cs) / b
            return cash - 1, i
        if not reached and h >= t1:
            cash += 0.5 * max(o, t1) / b
            pos -= 0.5
            reached = True
        if reached and not t2done and h >= t2:
            cash += 0.25 * max(o, t2) / b
            pos -= 0.25
            t2done = True
        hi = max(hi, h)
    return cash + pos * C[last] / b - 1, last


def run_year(year: int):
    import strategies as S
    from run import regime, rsi, screen
    from params import load_params
    D = pickle.load(open(WORK / "data.pkl", "rb"))
    prices, mem, themes, flows, names = D["prices"], D["mem"], D["themes"], D["flows"], D["names"]
    P = load_params()
    theme_max = max(1, int(P.get("theme_max", 3)))
    idx_of = {"KOSPI": "^KS11", "KOSDAQ": "^KQ11", "SP500": "^GSPC"}
    cal = prices["^KS11"].index
    us_cal = prices["^GSPC"].index
    days = {"KR": [d for d in cal if d.year == year], "US": [d for d in us_cal if d.year == year]}
    pos_of = {t: {d: i for i, d in enumerate(df.index)} for t, df in prices.items()}
    rows = []
    kr_set = {t for m in ("KOSPI", "KOSDAQ") for t, _ in mem[m]}
    # 수급 5일 합(전날까지 확정분 — 장중 추천 시 앱이 쓰는 자료와 같음)
    f5 = {t: (df["f"].rolling(5).sum().shift(1), df["i"].rolling(5).sum().shift(1)) for t, df in flows.items()}

    def flow_tag(t, d):
        if t not in f5:
            return None
        fs, is_ = f5[t]
        fs, is_ = fs[fs.index <= d], is_[is_.index <= d]
        if not len(fs) or (d - fs.index[-1]).days > 7 or pd.isna(fs.iloc[-1]):
            return None
        f, i = fs.iloc[-1], is_.iloc[-1]
        return "동반 순매수" if f > 0 and i > 0 else ("동반 순매도" if f < 0 and i < 0 else "한쪽 순매수")

    def slice_(t, d, n=300):
        df = prices.get(t)
        if df is None:
            return None
        i = pos_of[t].get(d)
        if i is None or i < 140:
            return None
        return df.iloc[max(0, i - n + 1):i + 1]

    def record(t, mk, method, sig, d, extra=None):
        df = prices[t]
        i0 = pos_of[t][d]
        ix = prices[idx_of[mk]]
        reg = MARKETS[mk]["region"]
        maxd = 5 if method in ("theme", "theme_cand") else 60
        out = {"t": t, "n": names.get(t, t), "mk": mk, "m": method, "s": sig, "d": str(d.date()), "y": year}
        for key, (ent, ei) in (("c", (float(df["Close"].iloc[i0]), i0)),
                               ("o", (float(df["Open"].iloc[i0 + 1]) if i0 + 1 < len(df) else 0, i0 + 1))):
            r = sim(df, ei, ent, maxd)
            if r is None:
                return
            ret_, xi = r
            xd = df.index[xi]
            a = ix["Close"][ix.index <= df.index[ei]]
            b = ix["Close"][ix.index <= xd]
            ir = float(b.iloc[-1] / a.iloc[-1] - 1) if len(a) and len(b) else 0.0
            out[key] = round((ret_ - COST[reg]) * 100, 2)
            out[key + "x"] = round((ret_ - COST[reg] - ir) * 100, 2)
            if key == "c":
                out["hd"] = int(xi - ei)
        # 자동 점검(gate) 재현: 급등 직후·과열
        c = df["Close"].iloc[:i0 + 1]
        day, prev = float(c.iloc[-1] / c.iloc[-2] - 1), float(c.iloc[-2] / c.iloc[-3] - 1)
        r_ = float(rsi(c.tail(60)).iloc[-1])
        g = "pass"
        if max(day, prev) >= 0.08 and method not in ("theme", "theme_cand"):
            g = "fail"
        if r_ >= 80:
            g = "fail"
        elif r_ >= 75 and g == "pass":
            g = "warn"
        out["g"] = g
        out["rsi"] = round(r_, 1)
        if extra:
            out.update(extra)
        rows.append(out)

    active: dict[str, pd.Timestamp] = {}   # 같은 종목 중복 추천 방지(보유 중이면 건너뜀, 근사: 20거래일)

    def free(t, d, gap=20):
        last = active.get(t)
        return last is None or len(prices["^KS11" if t.endswith((".KS", ".KQ")) else "^GSPC"].loc[last:d]) > gap

    for region in ("KR", "US"):
        mks = ("KOSPI", "KOSDAQ") if region == "KR" else ("SP500",)
        for di, d in enumerate(days[region]):
            for mk in mks:
                if mk == "SP500":
                    if not D["us_hist"]:
                        continue
                    k = max(0, np.searchsorted([x[0] for x in D["us_hist"]], d, side="right") - 1)
                    uni = [[t, names.get(t, t)] for t in sorted(D["us_hist"][k][1]) if t in prices]
                else:
                    uni = mem[mk]
                idx = slice_(idx_of[mk], d, 300)
                if idx is None:
                    continue
                data = {t: x for t, _ in uni if (x := slice_(t, d)) is not None}
                data[idx_of[mk]] = idx
                S.IDX_CACHE[mk] = idx
                reg = regime(idx)
                tech = {}
                # 차트
                try:
                    cands = screen(mk, uni, data, idx, reg, 1.0)
                except Exception as e:  # noqa: BLE001
                    print("[run] screen 실패", d, mk, e)
                    cands = []
                if region == "KR":
                    for c in cands:
                        c["flow"] = flow_tag(c["ticker"], d)
                    cands = [c for c in cands if c["flow"] != "동반 순매도"]
                n = 0
                for c in cands:
                    tech.setdefault(c["ticker"], []).append("breakout" if c["breakout"] else "pullback")
                    if n < MAX_NEW_PER_DAY and free(c["ticker"] + ":chart", d):
                        record(c["ticker"], mk, "chart", "breakout" if c["breakout"] else "pullback", d,
                               {"reg": reg["regime"], "rs": round(c["rs_pct"])})
                        active[c["ticker"] + ":chart"] = d
                        n += 1
                # 전통 전략
                try:
                    st = S.screen_strategies(mk, uni, data, reg, P, {})
                except Exception as e:  # noqa: BLE001
                    print("[run] strategies 실패", d, mk, e)
                    st = []
                if region == "KR":
                    st = [o for o in st if flow_tag(o["ticker"], d) != "동반 순매도"]
                n = 0
                for o in st:
                    if o["signal"] in ("zone", "trendline", "reversal", "macd", "bollinger"):
                        tech.setdefault(o["ticker"], []).append(o["signal"])
                    if n < MAX_NEW_PER_DAY and free(o["ticker"] + ":strategy", d):
                        record(o["ticker"], mk, "strategy", o["signal"], d, {"reg": reg["regime"], "rs": round(o["rs_pct"])})
                        active[o["ticker"] + ":strategy"] = d
                        n += 1
                # 종합(한국): 기술 신호 + 외국인·기관 5일 동반 순매수
                if region == "KR":
                    n = 0
                    for t, sigs in sorted(tech.items(), key=lambda kv: -len(kv[1])):
                        if n >= MAX_NEW_PER_DAY:
                            break
                        if flow_tag(t, d) == "동반 순매수" and free(t + ":combined", d):
                            record(t, mk, "combined", "+".join(sorted(set(sigs))), d, {"reg": reg["regime"]})
                            active[t + ":combined"] = d
                            n += 1
            # 테마(한국, 하루 한 번)
            if region == "KR":
                try:
                    theme_day(d, themes, prices, pos_of, kr_set, flow_tag, record, free, active, theme_max,
                              regime(slice_("^KS11", d))["regime"])
                except Exception as e:  # noqa: BLE001
                    print("[run] 테마 실패", d, e)
            if di % 20 == 0:
                print(f"[run] {year} {region} {d.date()} 누적 {len(rows)}건", flush=True)
    WORK.mkdir(parents=True, exist_ok=True)
    json.dump(rows, open(WORK / f"rows_{year}.json", "w"), ensure_ascii=False)
    print(f"[run] {year} 완료 {len(rows)}건")


def theme_day(d, themes, prices, pos_of, kr_set, flow_tag, record, free, active, theme_max, kreg=None):
    """themes.py 와 같은 규칙: 뜬 테마(평균 +2% 이상·상승 종목 우세) 상위 6개 → 대장주보다 덜 오른 후발주."""
    from run import atr, rsi
    stats = []
    for t in themes:
        ch, ch3, up, dn = [], [], 0, 0
        for s in t["stocks"]:
            tk = s.get("ticker")
            i = pos_of.get(tk, {}).get(d) if tk else None
            if i is None or i < 4:
                continue
            c = prices[tk]["Close"].values
            r1 = (c[i] / c[i - 1] - 1) * 100
            ch.append(r1)
            ch3.append((c[i] / c[i - 3] - 1) * 100)
            up += r1 > 0
            dn += r1 < 0
        if len(ch) < 4:
            continue
        x = {"t": t, "chg": float(np.mean(ch)), "chg3": float(np.mean(ch3)), "up": up, "down": dn}
        x["score"] = x["chg"] + 0.5 * x["chg3"]
        stats.append(x)
    hot = [x for x in stats if x["chg"] >= 2.0 and x["up"] >= max(2 * x["down"], 3)]
    hot = sorted(hot, key=lambda x: -x["score"])[:6]
    cands = []
    for x in hot:
        t = x["t"]
        mv = []
        for s in t["stocks"]:
            tk = s.get("ticker")
            i = pos_of.get(tk, {}).get(d) if tk else None
            if i is None or i < 61:
                continue
            c = prices[tk]["Close"].values
            mv.append(((c[i] / c[i - 1] - 1) * 100, tk, s))
        mv.sort(key=lambda z: -z[0])
        if not mv:
            continue
        lead = mv[0][0]
        top3 = [z[1] for z in mv[:3]]
        lr = [prices[tk]["Close"].pct_change().iloc[pos_of[tk][d] - 60:pos_of[tk][d]].reset_index(drop=True) for tk in top3]
        lead_r = pd.concat(lr, axis=1).mean(axis=1) if lr else None
        for chg, tk, s in mv:
            if tk not in kr_set:
                continue   # 후보는 코스피200·코스닥150 안에서만
            df = prices[tk]
            i = pos_of[tk][d]
            w = df.iloc[max(0, i - 260):i + 1]
            if len(w) < 60:
                continue
            c = float(w["Close"].iloc[-1])
            ma20 = w["Close"].rolling(20).mean()
            r = float(rsi(w["Close"]).iloc[-1])
            avg_val = float((w["Close"] * w["Volume"]).iloc[-21:-1].mean())
            vr = float(w["Volume"].iloc[-1]) / (float(w["Volume"].iloc[-21:-1].mean()) or 1)
            m = s["market"]
            if not (0 < chg < 15 and chg <= lead - 5 and c > ma20.iloc[-1] > ma20.iloc[-6]
                    and r < 75 and avg_val >= MARKETS[m]["min_value"] * 0.5):
                continue
            if vr < 1.5 or chg < 0.4 * max(x["chg"], 0):
                continue
            corr = None
            if lead_r is not None and tk not in top3:
                mine = df["Close"].pct_change().iloc[i - 60:i].reset_index(drop=True)
                jj = pd.concat([mine, lead_r], axis=1).dropna()
                corr = float(jj.iloc[:, 0].corr(jj.iloc[:, 1])) if len(jj) >= 40 else None
                if corr is None or corr < 0.3:
                    continue
            tag = flow_tag(tk, d)
            if tag == "동반 순매도":
                continue
            cands.append({"x": x, "tk": tk, "m": m, "chg": chg, "vr": vr, "corr": corr,
                          "score": x["score"] * 2 + min(vr, 4) * 3 + (5 if tag == "동반 순매수" else 0) + (corr or 0) * 6})
    cands.sort(key=lambda z: -z["score"])
    used, n = set(), 0
    for z in cands:   # ① 정식 테마 추천: 이틀 이상 이어진 테마, 테마당 1종목, 하루 theme_max
        if n >= theme_max:
            break
        tn = z["x"]["t"]["name"]
        if tn in used or z["x"]["chg3"] <= 0 or not free(z["tk"] + ":theme", d, 5):
            continue
        record(z["tk"], z["m"], "theme", tn, d, {"tchg": round(z["x"]["chg"], 1), "corr": z["corr"], "reg": kreg})
        active[z["tk"] + ":theme"] = d
        used.add(tn)
        n += 1
    for x in hot:   # ② 테마별 후보(학습용)
        tn = x["t"]["name"]
        if tn in used:
            continue
        z = next((z for z in cands if z["x"] is x and free(z["tk"] + ":theme", d, 5)), None)
        if z:
            record(z["tk"], z["m"], "theme_cand", tn, d, {"tchg": round(x["chg"], 1), "corr": z["corr"], "reg": kreg})
            active[z["tk"] + ":theme"] = d


# ───────────────────────── merge ─────────────────────────
def summ(rs, key="c"):
    v = [r[key] for r in rs if r.get(key) is not None]
    x = [r[key + "x"] for r in rs if r.get(key + "x") is not None]
    if not v:
        return None
    n = len(v)
    days = {}
    for r in rs:
        days.setdefault(r["d"], []).append(r[key + "x"])
    dm = [np.mean(z) for z in days.values()]
    # 같은 날 추천끼리 같이 움직이는 점을 반영한 95% 오차범위(날짜 묶음 기준)
    moe = 1.96 * float(np.std(dm, ddof=1)) / math.sqrt(len(dm)) if len(dm) > 1 else None
    half = sorted(rs, key=lambda r: r["d"])
    a, b = half[:n // 2], half[n // 2:]
    return {"n": n, "days": len(dm), "avg": round(float(np.mean(v)), 2), "win": round(float(np.mean([z > 0 for z in v]) * 100)),
            "ex": round(float(np.mean(x)), 2), "exWin": round(float(np.mean([z > 0 for z in x]) * 100)),
            "moe": round(moe, 2) if moe else None,
            "exEarly": round(float(np.mean([r[key + "x"] for r in a])), 2) if a else None,
            "exLate": round(float(np.mean([r[key + "x"] for r in b])), 2) if b else None,
            "hold": round(float(np.mean([r.get("hd", 0) for r in rs])), 1)}


def merge():
    rows = []
    for f in sorted(WORK.glob("rows_*.json")):
        rows += json.load(open(f))
    print(f"[merge] {len(rows)}건")
    reg_of = lambda r: "KR" if r["mk"] in ("KOSPI", "KOSDAQ") else "US"   # noqa: E731
    out = {"updated": pd.Timestamp.now(tz="Asia/Seoul").isoformat(timespec="minutes"), "n": len(rows),
           "note": "앱의 실제 스크리닝 코드를 과거 거래일마다 적용. 추천일 종가 매수, 규칙 v2(손절 -7%·+14% 절반·추적), 비용 차감. "
                   "ex = 같은 기간 지수 대비(%p). moe = 95% 오차범위(같은 날 추천 묶음 기준). 한국은 지금 코스피200·코스닥150 구성, 테마는 지금 구성 기준(편향 있음).",
           "by": {}, "years": {}, "regime": {}, "signals": {}, "gate": {}, "open": {}}
    groups = {}
    for r in rows:
        groups.setdefault((reg_of(r), r["m"]), []).append(r)
    for (rg, m), rs in sorted(groups.items()):
        k = f"{rg}·{m}"
        out["by"][k] = summ(rs)
        out["open"][k] = summ(rs, "o")
        out["years"][k] = {str(y): summ([r for r in rs if r["y"] == y]) for y in sorted({r["y"] for r in rs})}
        out["regime"][k] = {g: summ([r for r in rs if r.get("reg") == g]) for g in ("상승", "조정", "하락")}
        out["gate"][k] = {g: summ([r for r in rs if r.get("g") == g]) for g in ("pass", "warn", "fail")}
        sig = {}
        for r in rs:
            sig.setdefault(r["s"] if m not in ("theme", "theme_cand") else "테마", []).append(r)
        out["signals"][k] = {s: summ(v) for s, v in sig.items() if len(v) >= 30}
    for k, v in out["by"].items():
        print(f"[merge] {k}: {v}")
        print(f"         다음날 시가 매수: {out['open'][k]}")
        print(f"         국면: { {g: (x['ex'], x['n']) if x else None for g, x in out['regime'][k].items()} }")
        print(f"         점검: { {g: (x['ex'], x['n']) if x else None for g, x in out['gate'][k].items()} }")
        print(f"         연도: { {y: (x['ex'], x['n']) if x else None for y, x in out['years'][k].items()} }")
        print(f"         신호: { {s: (x['ex'], x['n']) for s, x in out['signals'][k].items()} }")
    json.dump(out, open(DATA / "replay.json", "w"), ensure_ascii=False, indent=1)
    # 행 단위 원자료(분석용, 압축 저장)
    import gzip
    with gzip.open(DATA / "replay_rows.json.gz", "wt", encoding="utf-8") as g:
        json.dump(rows, g, ensure_ascii=False)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "prep":
        prep()
    elif cmd == "run":
        run_year(int(sys.argv[2]))
    elif cmd == "merge":
        merge()
