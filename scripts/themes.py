"""이슈 테마 감시·추천 (한국).

- 네이버 금융 테마 순위(전 테마)를 읽어 오늘·3일 강한 테마를 고른다. 정치·선거·전쟁·계절·문화·질병·정책·
  산업 등 테마 종류에 제한이 없다(이름으로 분류만 한다).
- 예약 작업(Claude)이 쓰는 두 파일을 함께 쓴다.
  docs/data/theme_notes.json  {테마명: {"date","why","kind"}}  — 오늘 오른 이유(뉴스 재료)
  docs/data/theme_watch.json  [{"match","why","kind","until"}]  — 곧 이슈가 될 테마(선거일·계절·행사 등)
- 추천 규칙: 강한 테마(또는 예정 이슈 테마) 안에서 '아직 덜 오른' 후발주만. 상한가·급등 대장주 추격 금지.
  당일 +15% 미만, 대장주보다 5%p 이상 덜 오름, 20일선 위 상승 추세, RSI 75 미만, 거래대금 기준 통과,
  외국인·기관 동반 순매도 아님, 적자·고부채 아님. 하루 최대 theme_max 종목(학습으로 0~3 조정, 0이면 모의 기록).
결과: docs/data/themes.json
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pandas as pd
import requests

from common import DATA, MARKETS, fmt_price, load_json, now_kst, save_json

THEMES_FILE = DATA / "themes.json"
NOTES_FILE = DATA / "theme_notes.json"
WATCH_FILE = DATA / "theme_watch.json"
FOCUS_FILE = DATA / "theme_focus.json"   # 사용자 집중 테마(소프트웨어·보안·로봇)
KRX_FILE = DATA / "krx_list.json"
UA = {"User-Agent": "Mozilla/5.0 (stock-picks bot)", "Referer": "https://finance.naver.com/"}
BASE = "https://finance.naver.com"

KIND_WORDS = [
    ("산업·기술", "우주 위성 누리호 스페이스X 반도체 2차전지 로봇 AI 인공지능"),
    ("정치·선거", "정치 선거 대선 총선 지방선거 대통령 남북 대북 개헌 통일 인맥"),
    ("전쟁·지정학", "방위 방산 전쟁 우크라이나 러시아 재건 이스라엘 중동 국방 군사 드론 사이버 보안 테러 북한"),
    ("계절·날씨", "겨울 여름 난방 에어컨 냉방 폭염 장마 황사 미세먼지 독감 감기 빙과 김장 제설 날씨 한파 가뭄 홍수 태풍 "
                 "비료 농업 사료 수산 수능"),
    ("질병·보건", "백신 코로나 전염병 마스크 치료제 진단 엠폭스 원숭이두창 바이러스 독감 비만"),
    ("문화·소비", "엔터 콘텐츠 드라마 영화 게임 웹툰 음원 여행 항공 카지노 화장품 면세 캐릭터 아이돌 스포츠 올림픽 "
                 "월드컵 의류 식품 음식료 주류 편의점 반려동물 K- 항공사 저가항공"),
    ("정책·제도", "정부 정책 규제 원전 부동산 건설 출산 육아 지역화폐 탄소 밸류업 지배구조 공매도 금리 "
                 "증권 은행 보험 SOC 철도"),
]


def kind_of(name: str) -> str:
    for kind, words in KIND_WORDS:
        if any(w in name for w in words.split()):
            return kind
    return "산업·기술"


def _get(url: str) -> str:
    r = requests.get(url, headers=UA, timeout=20)
    r.encoding = "euc-kr"
    return r.text


def _json(url: str):
    r = requests.get(url, headers={**UA, "Referer": "https://m.stock.naver.com/"}, timeout=20)
    r.raise_for_status()
    return r.json()


def _list_in(j) -> list[dict]:
    """응답에서 가장 큰 dict 목록을 찾는다(키 이름이 바뀌어도 동작하도록)."""
    if isinstance(j, list):
        return [x for x in j if isinstance(x, dict)]
    best = []
    if isinstance(j, dict):
        for v in j.values():
            cand = _list_in(v) if isinstance(v, (dict, list)) else []
            if len(cand) > len(best):
                best = cand
    return best


def _pick(d: dict, *keys, default=None):
    low = {k.lower(): v for k, v in d.items()}
    for k in keys:
        if k.lower() in low and low[k.lower()] not in (None, ""):
            return low[k.lower()]
    return default


def _f(v) -> float:
    try:
        return float(str(v).replace(",", "").replace("%", "").replace("+", ""))
    except (TypeError, ValueError):
        return 0.0


def fetch_theme_list(max_pages: int = 5) -> list[dict]:
    """네이버 모바일 JSON: /api/stocks/theme?page=N&pageSize=100"""
    out, seen, sample = [], set(), None
    for page in range(1, max_pages + 1):
        items = _list_in(_json(f"https://m.stock.naver.com/api/stocks/theme?page={page}&pageSize=100"))
        sample = sample or (items[:2] if items else None)
        new = 0
        for it in items:
            no = str(_pick(it, "no", "themeNo", "groupNo", "id", "code", default=""))
            name = _pick(it, "name", "themeName", "groupName")
            if not no or not name or no in seen:
                continue
            seen.add(no)
            out.append({"no": no, "name": str(name).strip(),
                        "chg": _f(_pick(it, "changeRate", "fluctuationsRatio", "fluctuationRate", "rate", default=0)),
                        "chg3": _f(_pick(it, "changeRate3Days", "threeDaysChangeRate", "recent3DaysChangeRate",
                                         "threeDayRate", default=0)),
                        "up": int(_f(_pick(it, "riseCount", "upCount", "risingCount", "increaseCount", default=0))),
                        "flat": int(_f(_pick(it, "steadyCount", "unchangedCount", "flatCount", default=0))),
                        "down": int(_f(_pick(it, "fallCount", "downCount", "fallingCount", "decreaseCount", default=0)))})
            new += 1
        if not new or len(items) < 100:
            break
    save_json(DATA / "themes_debug.json", {"listSample": sample})
    return out


def fetch_theme_detail(no: str) -> dict:
    j = _json(f"https://m.stock.naver.com/api/stocks/theme/{no}?page=1&pageSize=100")
    items = _list_in(j)
    stocks = []
    for it in items:
        code = str(_pick(it, "itemCode", "stockCode", "code", "reutersCode", default=""))[:6]
        if not re.fullmatch(r"\d{6}", code):
            continue
        ex = _pick(it, "stockExchangeType", "stockExchangeName", "marketType", default="")
        ex = str(ex.get("nameEng") or ex.get("code") or ex.get("name") if isinstance(ex, dict) else ex).upper()
        mk = "KOSDAQ" if ("KOSDAQ" in ex or ex in ("KQ", "코스닥")) else ("KOSPI" if ("KOSPI" in ex or ex in ("KS", "코스피")) else None)
        stocks.append({"code": code, "name": str(_pick(it, "stockName", "itemName", "name", default=code)),
                       "chg": _f(_pick(it, "fluctuationsRatio", "changeRate", default=0)), "mk": mk,
                       "why": str(_pick(it, "themeReason", "reason", "description", "info", default=""))[:120]})
    desc = ""
    if isinstance(j, dict):
        reasons = j.get("themeItemInfoMap") or {}
        for st in stocks:
            r = reasons.get(st["code"]) if isinstance(reasons, dict) else None
            if r and not st["why"]:
                st["why"] = re.sub(r"\s+", " ", str(r.get("description") or r.get("reason") or r.get("info") or ""
                                                  if isinstance(r, dict) else r)).strip()[:120]
        d = j.get("themeDescription") or (j.get("groupInfo") or {})
        desc = str(d if isinstance(d, str) else _pick(d, "description", "desc", "themeDescription", default=""))
    dbg = load_json(DATA / "themes_debug.json", {})
    if "detailSample" not in dbg:
        dbg["detailSample"] = {"keys": list(j.keys()) if isinstance(j, dict) else None, "items": items[:2]}
        save_json(DATA / "themes_debug.json", dbg)
    return {"stocks": stocks, "desc": desc[:200]}


def krx_markets() -> dict[str, str]:
    """종목코드 → 'KOSPI'|'KOSDAQ' (7일 캐시)"""
    c = load_json(KRX_FILE, {})
    if c.get("at") and now_kst() - datetime.fromisoformat(c["at"]) < timedelta(days=7) and len(c.get("m", {})) > 1000:
        return c["m"]
    try:
        import FinanceDataReader as fdr
        df = fdr.StockListing("KRX")
        m = {}
        for code, mk in zip(df["Code"], df["Market"]):
            mk = str(mk).upper()
            if mk.startswith("KOSDAQ"):
                m[str(code)] = "KOSDAQ"
            elif mk == "KOSPI":
                m[str(code)] = "KOSPI"
        if len(m) > 1000:
            save_json(KRX_FILE, {"at": now_kst().isoformat(timespec="minutes"), "m": m})
            return m
    except Exception as e:  # noqa: BLE001
        print("[themes] KRX 목록 실패:", e)
    return c.get("m", {})


def _active_watch(now) -> list[dict]:
    today = now.strftime("%Y-%m-%d")
    return [w for w in load_json(WATCH_FILE, []) if isinstance(w, dict) and w.get("match")
            and (not w.get("until") or w["until"] >= today)]


def build(now) -> tuple[list[dict], dict]:
    """강한 테마 + 예정 이슈 테마 선정, 테마별 종목 목록까지. (themes, 종목코드→시장)"""
    allt = fetch_theme_list()
    if not allt:
        return [], {}
    notes = load_json(NOTES_FILE, {})
    watch = _active_watch(now)
    for t in allt:
        t["kind"] = (notes.get(t["name"]) or {}).get("kind") or kind_of(t["name"])
        t["score"] = round(t["chg"] + 0.5 * t["chg3"], 2)
        w = next((w for w in watch if w["match"] in t["name"]), None)
        if w:
            t["watch"] = {"why": w.get("why", ""), "until": w.get("until"), "kind": w.get("kind")}
            if w.get("kind"):
                t["kind"] = w["kind"]
    groups = load_json(FOCUS_FILE, {}).get("groups", [])
    for t in allt:
        g = next((g["group"] for g in groups if any(m in t["name"] for m in g.get("match", []))), None)
        if g:
            t["focus"] = g
    pre = [t for t in allt if t["chg"] >= 2.0 and (t["up"] + t["down"] == 0 or t["up"] >= max(2 * t["down"], 3))]
    pre = sorted(pre, key=lambda t: -t["score"])[:12]
    with ThreadPoolExecutor(6) as ex:
        for t, d in zip(pre, ex.map(lambda t: fetch_theme_detail(t["no"]), pre)):
            t.update(d)
    # 한 종목 급등이 평균을 끌어올린 테마는 제외(사용자 요청 12/9):
    # +1% 이상 오른 종목 2개 이상, 그리고 1등 종목을 빼도 나머지 평균 +1% 이상일 때만 강한 테마
    def broad(t):
        ch = sorted((s["chg"] for s in t.get("stocks", [])), reverse=True)
        if not ch:  # 종목 목록을 못 받았으면 기존 기준(평균·상승 종목 수)만 적용
            return True
        if len(ch) < 2:
            return False
        return sum(c >= 1.0 for c in ch) >= 2 and sum(ch[1:]) / len(ch[1:]) >= 1.0
    hot = [t for t in pre if broad(t)][:6]
    thin = [t["name"] for t in pre if t not in hot and t.get("stocks")]
    if thin:
        print("[themes] 한 종목 쏠림으로 강한 테마 제외:", ", ".join(thin))
    # 집중 테마는 +2% 못 미쳐도 오르는 쪽(평균 +0.8%↑, 상승 종목 우세)이면 함께 살펴봄(그룹별 상위 2개)
    foc = []
    for g in groups:
        cand = sorted([t for t in allt if t.get("focus") == g["group"] and t not in hot and t["chg"] >= 0.8
                       and t["up"] >= max(t["down"], 2)], key=lambda t: -t["score"])[:2]
        foc += cand
    for t in hot + foc:
        t["focusHot"] = bool(t.get("focus"))
    sel = hot + foc + [t for t in allt if t.get("watch") and t not in hot and t not in foc][:6]
    rest = [t for t in sel if "stocks" not in t]
    with ThreadPoolExecutor(6) as ex:
        for t, d in zip(rest, ex.map(lambda t: fetch_theme_detail(t["no"]), rest)):
            t.update(d)
    for t in sel:
        t["hot"] = t in hot
        n = notes.get(t["name"]) or {}
        if n.get("why"):
            t["why"], t["whyDate"] = n["why"], n.get("date")
    return sel, krx_markets()


def run(picks: list[dict], now, idx_data: dict, mkt_info: dict, regular: bool, frac: float) -> list[str]:
    from fundamentals import refresh as refresh_fund
    from flows import flow_tag, refresh as refresh_flows
    from combined import unsafe
    from params import load_params
    from run import atr, download_kr, entry_from, market_date, rsi, write_prices

    try:
        sel, mk_of = build(now)
    except Exception as e:  # noqa: BLE001
        print("[themes] 테마 수집 실패:", e)
        return []
    tick = {}
    for t in sel:
        for s in t.get("stocks", []):
            m = mk_of.get(s["code"]) or s.get("mk")
            if m:
                s["market"] = m
                s["ticker"] = s["code"] + (".KS" if m == "KOSPI" else ".KQ")
                tick[s["ticker"]] = m
    data = download_kr(list(tick), "1y") if tick else {}
    for t in sel:
        for s in t.get("stocks", []):
            df = data.get(s.get("ticker"))
            if df is not None and len(df) > 2:
                s["chg"] = round((float(df["Close"].iloc[-1]) / float(df["Close"].iloc[-2]) - 1) * 100, 2)
        r3 = [(float(df["Close"].iloc[-1]) / float(df["Close"].iloc[-4]) - 1) * 100
              for s in t.get("stocks", []) if (df := data.get(s.get("ticker"))) is not None and len(df) > 4]
        if r3:
            t["chg3"] = round(sum(r3) / len(r3), 2)
            t["score"] = round(t["chg"] + 0.5 * t["chg3"], 2)
        t["codes"] = {s["code"] for s in t.get("stocks", [])}
        st = sorted([s for s in t.get("stocks", []) if s.get("chg") is not None], key=lambda s: -s["chg"])
        t["top"] = [{k: s.get(k) for k in ("name", "ticker", "market", "chg")} for s in st[:6]]
        t["count"] = len(t.get("stocks", []))
        if st:
            t["leaders"] = [{"name": s["name"], "chg": s["chg"]} for s in st[:2]]

    P = load_params()
    theme_max = int(P.get("theme_max", 3))
    paper = theme_max <= 0
    limit = 1 if paper else theme_max
    added = []
    cands = []
    if regular and frac >= 0.08:
        flows = refresh_flows(list(tick))
        fund = refresh_fund(list(tick))
        for t in sel:
            lead = t["leaders"][0]["chg"] if t.get("leaders") else 0
            # 오늘 테마를 끄는 종목들(상위 3개)의 최근 60일 일간 수익률 평균 — 후보가 이들과 같이 움직여 왔는지 확인용
            lead_r = [data[x["ticker"]]["Close"].pct_change().iloc[-61:-1] for x in (t.get("top") or [])[:3]
                      if x.get("ticker") in data and data[x["ticker"]] is not None and len(data[x["ticker"]]) >= 62]
            lead_r = pd.concat(lead_r, axis=1).mean(axis=1) if lead_r else None
            for s in t.get("stocks", []):
                df = data.get(s.get("ticker"))
                if df is None or len(df) < 60:
                    continue
                m = s["market"]
                c, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
                chg = (c / prev - 1) * 100
                ma20 = df["Close"].rolling(20).mean()
                r = float(rsi(df["Close"]).iloc[-1])
                avg_val = float((df["Close"] * df["Volume"]).iloc[-21:-1].mean())
                vr = float(df["Volume"].iloc[-1]) / (float(df["Volume"].iloc[-21:-1].mean()) * max(frac, 0.05) or 1)
                lo_chg = -3 if t.get("watch") and not t.get("hot") else 0
                if not (lo_chg < chg < 15 and chg <= lead - 5 and c > ma20.iloc[-1] > ma20.iloc[-6]
                        and r < 75 and avg_val >= MARKETS[m]["min_value"] * 0.5):
                    continue
                # 진짜 후발주인지: ① 오늘 테마 자금이 들어옴(거래량 1.5배↑, 테마 평균 등락의 40% 이상)
                # ② 평소 대장주들과 같이 움직임(60일 일간 수익률 상관 0.3 이상) — 이름만 테마에 걸친 대형주 제외(12/7 한국금융지주)
                if not t.get("watch") and (vr < 1.5 or chg < 0.4 * max(t.get("chg") or 0, 0)):
                    continue
                corr = None
                if lead_r is not None:
                    mine = df["Close"].pct_change().iloc[-61:-1]
                    jj = pd.concat([mine, lead_r], axis=1).dropna()
                    corr = float(jj.iloc[:, 0].corr(jj.iloc[:, 1])) if len(jj) >= 40 else None
                    if s["ticker"] not in {x.get("ticker") for x in (t.get("top") or [])[:3]} and (corr is None or corr < 0.3):
                        continue
                tag = flow_tag(flows.get(s["ticker"]))
                if tag == "동반 순매도" or unsafe(fund.get(s["ticker"])):
                    continue
                a = float(atr(df).iloc[-1])
                stop = min(max(c - 1.5 * a, c * 0.93), c * 0.97)   # 손절 -3% ~ -7%
                cands.append({"t": t, "s": s, "c": c, "chg": chg, "rsi": r, "vr": vr, "flow": tag, "stop": stop, "corr": corr,
                              "target": c + 2 * (c - stop), "df": df,
                              "score": t["score"] * 2 + min(vr, 4) * 3 + (5 if tag == "동반 순매수" else 0)
                              + (6 if t.get("watch") else 0) + (8 if t.get("focus") else 0) + (corr or 0) * 6})
        cands.sort(key=lambda x: -x["score"])
        notes = load_json(NOTES_FILE, {})
        active = {p["ticker"] for p in picks if p["status"] == "active"}
        used_theme = {(p.get("features") or {}).get("theme") for p in picks if p["method"] == "theme"
                      and p["recDate"] == market_date("KOSPI", now)}
        n = sum(1 for p in picks if p["method"] == "theme" and p["recDate"] == market_date("KOSPI", now))
        today_kr = market_date("KOSPI", now)

        def make(x, method, label):
            t, s, m = x["t"], x["s"], x["s"]["market"]
            cur = MARKETS[m]["currency"]
            ld = " · ".join(f"{l['name']} {l['chg']:+.1f}%" for l in t.get("leaders", []))
            why = (notes.get(t["name"]) or {}).get("why") or (t.get("watch") or {}).get("why") \
                or "재료 확인 전 — 예약 작업이 뉴스로 보강"
            if s.get("why"):
                why += f" / 편입 사유: {s['why']}"
            today = market_date(m, now)
            idx = idx_data.get(MARKETS[m]["index"])
            p = {"id": f"{today}-{m}-{method}-{s['ticker']}", "market": m, "method": method,
                 "ticker": s["ticker"], "name": s["name"], "currency": cur, "theme": t["name"],
                 "recAt": now.isoformat(timespec="minutes"), "recDate": today, "recPrice": round(x["c"], 2),
                 "recIndex": float(idx["Close"].iloc[-1]) if idx is not None else None,
                 "reasons": [
                     f"테마: {t['name']}({t['kind']}) 오늘 {t['chg']:+.1f}% · 3일 {t['chg3']:+.1f}% · 상승 {t['up']}/하락 {t['down']}"
                     + (f" · 대장주 {ld}" if ld else "") + (" · 예정 이슈 테마" if t.get("watch") else "")
                     + (f" · 🎯 집중 테마({t['focus']})" if t.get("focus") else ""),
                     f"재료: {why}"[:220],
                     f"종목: 오늘 {x['chg']:+.1f}% — 대장주보다 덜 오른 후발주 · 거래량 평소의 {x['vr']:.1f}배(장중 보정)"
                     + (f" · 대장주들과 동조성 {x['corr']:.2f}(60일)" if x.get("corr") is not None else ""),
                     f"차트·수급: 20일선 위 상승 추세, RSI {x['rsi']:.0f} · 외국인·기관 5일 {x['flow']}",
                     f"리스크: 테마주는 재료가 꺼지면 급락 — 손절 {fmt_price(x['stop'], cur)} ({(x['stop'] / x['c'] - 1) * 100:.1f}%), "
                     f"목표 {fmt_price(x['target'], cur)} ({(x['target'] / x['c'] - 1) * 100:+.1f}%), 최대 5거래일 보유",
                 ],
                 "source": label,
                 "features": {"signal": "theme", "theme": t["name"], "category": t["kind"], "focus": t.get("focus"),
                              "watch": bool(t.get("watch")), "lasting": t["chg3"] > 0, "flow": x["flow"],
                              "rsi": round(x["rsi"], 1), "regime": (mkt_info.get(m) or {}).get("regime")},
                 "status": "active", "verdict": "판단 중", "stop": round(x["stop"], 2),
                 "target": round(x["target"], 2),
                 "chartNote": "이슈 테마 안에서 대장주보다 덜 오른 종목을 20일선(주황) 위 추세일 때 잡은 자리(▲)입니다. "
                              "규칙(12/23~): +3%에 절반 익절 후 나머지는 손절선을 매수가로, 손절은 -7%에 절반·-10%(빨간 점선)에 나머지, 최대 20거래일."}
            if method == "theme":
                p["paper"] = paper
            if (ef := entry_from(m, now)):
                p.update(entry="pending", entryFrom=ef, verdict="진입 대기")
            picks.append(p)
            write_prices(s["ticker"], x["df"])
            active.add(s["ticker"])
            return p

        # ① 정식 추천: 이틀 이상 이어진 테마(3일 등락 +) 또는 예정 이슈 테마, 테마당 1종목, 하루 limit 종목
        for x in cands:
            if n >= limit:
                break
            t, s = x["t"], x["s"]
            if s["ticker"] in active or t["name"] in used_theme or not (t.get("watch") or t["chg3"] > 0):
                continue
            # 같은 재료(구성 종목이 30% 넘게 겹치는 테마)는 하루 한 종목만
            if any(len(t["codes"] & u["codes"]) > 0.3 * min(len(t["codes"]), len(u["codes"]) or 1)
                   for u in sel if u["name"] in used_theme and u is not t):
                continue
            make(x, "theme", "이슈 테마 후발주" + (" (모의 — 성적 부진으로 일시 중단 중)" if paper else ""))
            used_theme.add(t["name"])
            n += 1
            added.append(f"{s['market']}:{s['name']}(테마)")
            t.setdefault("picked", []).append(s["name"])

        # ② 테마별 후보: 강한 테마마다 조건에 가장 잘 맞는 1종목(학습용, 하루 테마당 1회)
        cand_done = {(p.get("features") or {}).get("theme") for p in picks
                     if p["method"] == "theme_cand" and p["recDate"] == today_kr}
        for t in sel:
            if t["name"] in cand_done or t.get("picked") or t["name"] in used_theme:
                continue
            x = next((x for x in cands if x["t"] is t and x["s"]["ticker"] not in active), None)
            if x:
                make(x, "theme_cand", "테마별 후보 (학습용 — 정식 추천 아님)")
                t["cand"] = {"name": x["s"]["name"], "chg": round(x["chg"], 1)}
                added.append(f"{x['s']['market']}:{x['s']['name']}(테마 후보)")
        # ③ 대장주 후보(학습용, 알림 없음): 뜬 테마마다 오늘 가장 많이 오른 종목 — 후발주 방식과 성적 비교용
        lead_done = {(p.get("features") or {}).get("theme") for p in picks
                     if p["method"] == "theme_lead" and p["recDate"] == today_kr}
        for t in sel:
            top = (t.get("top") or [None])[0]
            if not top or t["name"] in lead_done or top.get("ticker") in active:
                continue
            df = data.get(top["ticker"])
            if df is None or len(df) < 60:
                continue
            c, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
            chg = (c / prev - 1) * 100
            if not (3 <= chg < 29):   # 상한가 근처는 살 수 없어 제외
                continue
            vr = float(df["Volume"].iloc[-1]) / (float(df["Volume"].iloc[-21:-1].mean()) * max(frac, 0.05) or 1)
            x = {"t": t, "s": next(s for s in t["stocks"] if s.get("ticker") == top["ticker"]), "c": c, "chg": chg,
                 "rsi": float(rsi(df["Close"]).iloc[-1]), "vr": vr, "flow": flow_tag(flows.get(top["ticker"])),
                 "stop": c * 0.93, "target": c * 1.14, "corr": None, "df": df}
            p = make(x, "theme_lead", "테마 대장주 후보 (학습용 — 정식 추천 아님, 후발주와 비교)")
            p["reasons"][2] = f"종목: 오늘 {chg:+.1f}% — 테마 대장주(테마 안에서 가장 많이 오름) · 거래량 평소의 {vr:.1f}배(장중 보정)"
            p["chartNote"] = "이슈 테마에서 그날 가장 많이 오른 대장주를 그 자리(▲)에서 샀다고 기록한 학습용 후보입니다. 후발주 방식과 성적을 비교하려고 남깁니다."
            added.append(f"{x['s']['market']}:{x['s']['name']}(대장주 후보)")
        # 오늘 이미 기록된 정식 추천·후보도 카드에 표시
        for p in picks:
            if p["method"] == "theme" and p["recDate"] == today_kr:
                t = next((t for t in sel if t["name"] == (p.get("features") or {}).get("theme")), None)
                if t is not None and p["name"] not in t.get("picked", []):
                    t.setdefault("picked", []).append(p["name"])
        for p in picks:
            if p["method"] == "theme_cand" and p["recDate"] == today_kr:
                t = next((t for t in sel if t["name"] == (p.get("features") or {}).get("theme")), None)
                if t is not None and "cand" not in t:
                    t["cand"] = {"name": p["name"]}

    # 나중에 재료가 확인되면 진행 중 테마 추천의 '재료' 줄을 채운다
    notes = load_json(NOTES_FILE, {})
    for p in picks:
        if p["method"] in ("theme", "theme_cand", "theme_lead") and p["status"] == "active" and len(p.get("reasons", [])) > 1 \
                and "재료 확인 전" in p["reasons"][1]:
            w = (notes.get((p.get("features") or {}).get("theme")) or {}).get("why")
            if w:
                p["reasons"][1] = p["reasons"][1].replace("재료 확인 전 — 예약 작업이 뉴스로 보강", w)
    # 놓친 종목 점검(missed.py)용: 오늘 띄운 테마의 구성 종목 코드(최근 10거래일 보관)
    mem = load_json(DATA / "theme_members.json", {})
    mem[market_date("KOSPI", now)] = {t["name"]: sorted(t.get("codes") or []) for t in sel}
    save_json(DATA / "theme_members.json", dict(sorted(mem.items())[-10:]))
    for t in sel:
        t.pop("stocks", None)
        t.pop("codes", None)
    save_json(THEMES_FILE, {"updated": now.isoformat(timespec="minutes"), "mode": "모의" if paper else "실전",
                            "max": limit, "themes": sel,
                            "candidates": [{"name": x["s"]["name"], "theme": x["t"]["name"], "chg": round(x["chg"], 1),
                                            "score": round(x["score"], 1)} for x in cands[:10]]})
    print(f"[themes] 테마 {len(sel)}개, 후보 {len(cands)}종목, 신규 {added}")
    return added
