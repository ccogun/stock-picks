"""미국 테마(섹터·테마 ETF 기준) — 2026-12-23 사용자 요청: 어떤 섹터가 관심받는지 알림 + 학습용 기록.

미국엔 네이버 같은 테마 분류가 없어서 대표 테마 ETF의 움직임으로 판단한다.
- 정규장 시작 1시간 뒤부터(장중 진행률 15%+) 매 스캔: ETF 등락률이 S&P500보다 +1.0%p 넘게 강하고 +1.0% 이상이면 '뜬 테마'(최대 4개).
  집중 테마(소프트웨어·보안·로봇)는 +0.8% 이상·S&P500보다 강하면 포함.
- 뜬 테마마다(하루 1번) 구성 대표 종목 중
  · 대장주 후보(theme_lead): 그 테마에서 오늘 가장 많이 오른 종목(+2% 이상)
  · 후발주 후보(theme_cand): 대장주보다 덜 올랐지만 테마를 따라 오르는 종목(20일선 위, 거래량 평소 1.2배+, RSI 75 미만)
  둘 다 학습용(정식 추천 아님) — 한국 테마와 같은 규칙 v3(+3% 절반·본전, -7%/-10% 분할 손절, 20거래일)로 평가(run.py가 적용).
- 그날 처음 뜬 테마가 생기면 '[미국 테마/관심 섹터]' 요약 알림 1번(대장주·후보 알림은 recnotify가 보냄).
결과: docs/data/us_themes.json(오늘 테마 순위), picks.json(후보 기록), us_themes_notified.json(요약 알림 상태)"""
from __future__ import annotations

from common import DATA, MARKETS, fmt_price, load_json, save_json

MK = "SP500"   # 미국 테마 후보는 모두 S&P500 지수와 비교
THEMES = {
    "반도체": ("SMH", ["NVDA", "TSM", "AVGO", "AMD", "ASML", "QCOM", "MU", "AMAT", "LRCX", "KLAC", "INTC", "TXN", "MRVL", "ARM"]),
    "소프트웨어": ("IGV", ["MSFT", "ORCL", "CRM", "ADBE", "NOW", "INTU", "PLTR", "SNOW", "WDAY", "ADSK", "DDOG", "TEAM", "APP"]),
    "사이버보안": ("CIBR", ["CRWD", "PANW", "FTNT", "ZS", "OKTA", "NET", "CHKP", "S", "QLYS", "TENB", "RBRK"]),
    "로봇·자동화": ("BOTZ", ["NVDA", "ISRG", "TER", "ROK", "SYM", "PATH", "CGNX", "ZBRA", "TSLA", "SERV"]),
    "클라우드": ("SKYY", ["AMZN", "GOOGL", "MSFT", "ORCL", "NET", "DDOG", "SNOW", "MDB", "TWLO", "NTNX"]),
    "양자컴퓨터": ("QTUM", ["IONQ", "RGTI", "QBTS", "QUBT", "IBM", "HON"]),
    "원전·우라늄": ("URA", ["CCJ", "OKLO", "SMR", "NNE", "LEU", "BWXT", "UEC", "NXE", "DNN"]),
    "전력·데이터센터 인프라": ("GRID", ["ETN", "VRT", "PWR", "GEV", "VST", "CEG", "NRG", "TLN", "HUBB"]),
    "태양광": ("TAN", ["FSLR", "ENPH", "RUN", "SEDG", "NXT", "ARRY", "CSIQ"]),
    "2차전지·리튬": ("LIT", ["ALB", "SQM", "TSLA", "LAC", "ENVX", "QS"]),
    "바이오": ("XBI", ["VRTX", "REGN", "ALNY", "MRNA", "BIIB", "INCY", "EXEL", "SRPT", "IONS", "NBIX", "BMRN"]),
    "방산·우주": ("ITA", ["LMT", "RTX", "NOC", "GD", "LHX", "BA", "HII", "AXON", "RKLB", "KTOS"]),
    "에너지(석유)": ("XLE", ["XOM", "CVX", "COP", "EOG", "SLB", "OXY", "MPC", "PSX"]),
    "지역은행": ("KRE", ["ZION", "CFG", "FITB", "HBAN", "KEY", "RF", "MTB", "WAL"]),
    "주택건설": ("XHB", ["DHI", "LEN", "PHM", "NVR", "TOL", "KBH", "HD", "LOW"]),
    "금광": ("GDX", ["NEM", "AEM", "GOLD", "WPM", "FNV", "KGC", "AU"]),
    "구리·원자재": ("COPX", ["FCX", "SCCO", "TECK", "HBM"]),
    "항공": ("JETS", ["DAL", "UAL", "AAL", "LUV", "ALK"]),
    "가상자산": ("BITQ", ["COIN", "MSTR", "MARA", "RIOT", "HOOD", "CLSK", "HUT"]),
    "소매·소비": ("XRT", ["WMT", "COST", "TGT", "TJX", "ROST", "DG", "DLTR", "BBY"]),
}
FOCUS = {"소프트웨어": "소프트웨어", "사이버보안": "보안", "로봇·자동화": "로봇"}   # 한국과 같은 집중 테마
STATE = DATA / "us_themes_notified.json"


def tops(top):
    return ", ".join("%s %+.1f%%" % (z["ticker"], z["chg"]) for z in top)


def run(picks: list[dict], now, idx_data: dict, frac: float) -> list[str]:
    from run import download, entry_from, market_date, rsi, write_prices
    from notify import post

    tick = sorted({e for e, _ in THEMES.values()} | {s for _, ms in THEMES.values() for s in ms} | {"SPY"})
    data = download(tick, period="6mo")
    if "SPY" not in data:
        print("[us_themes] SPY 시세 없음")
        return []

    def chg(t, n=1):
        df = data.get(t)
        if df is None or len(df) < n + 1:
            return None
        c = df["Close"]
        return (float(c.iloc[-1]) / float(c.iloc[-1 - n]) - 1) * 100

    spy = chg("SPY")
    rows = []
    for name, (etf, mem) in THEMES.items():
        c1, c5 = chg(etf), chg(etf, 5)
        if c1 is None:
            continue
        ms = sorted([(s, chg(s)) for s in mem if chg(s) is not None], key=lambda x: -x[1])
        rows.append({"name": name, "etf": etf, "chg": round(c1, 2), "chg5": round(c5, 2) if c5 is not None else None,
                     "rel": round(c1 - spy, 2), "up": sum(1 for _, v in ms if v > 0), "down": sum(1 for _, v in ms if v < 0),
                     "top": [{"ticker": s, "name": s, "chg": round(v, 2)} for s, v in ms[:3]], "focus": FOCUS.get(name)})
    rows.sort(key=lambda r: -r["rel"])
    hot = [r for r in rows if r["chg"] >= 1.0 and r["rel"] >= 1.0][:4]
    hot += [r for r in rows if r["focus"] and r not in hot and r["chg"] >= 0.8 and r["rel"] > 0]
    today = market_date(MK, now)
    save_json(DATA / "us_themes.json", {"updated": now.isoformat(timespec="minutes"), "date": today, "spy": round(spy, 2),
                                         "themes": rows, "hot": [r["name"] for r in hot]})
    if frac < 0.15:   # 장 초반 1시간은 기록·알림 없이 순위만
        return []

    added = []
    done = {(p.get("features") or {}).get("theme") + "|" + p["method"] for p in picks
            if p.get("currency") == "USD" and p["method"] in ("theme_lead", "theme_cand") and p["recDate"] == today
            and (p.get("features") or {}).get("theme")}
    active = {p["ticker"] for p in picks if p["status"] == "active"}
    idx = idx_data.get(MARKETS[MK]["index"])
    for t in hot:
        tname = "🇺🇸 " + t["name"]
        etf, mem = THEMES[t["name"]]
        cand = []
        for s in mem:
            df = data.get(s)
            if df is None or len(df) < 60 or s in active:
                continue
            c = float(df["Close"].iloc[-1])
            v = (float(df["Volume"].iloc[-1]) / max(frac, 0.05)) / max(float(df["Volume"].iloc[-21:-1].mean()), 1)
            cand.append({"s": s, "c": c, "chg": chg(s), "vr": v, "rsi": float(rsi(df["Close"]).iloc[-1]),
                         "ma20": float(df["Close"].tail(20).mean()), "df": df})
        if not cand:
            continue
        lead = max(cand, key=lambda x: x["chg"])

        def make(x, method, line):
            p = {"id": f"{today}-{MK}-{method}-{x['s']}", "market": MK, "method": method, "ticker": x["s"], "name": x["s"],
                 "currency": "USD", "theme": tname, "recAt": now.isoformat(timespec="minutes"), "recDate": today,
                 "recPrice": round(x["c"], 2), "recIndex": float(idx["Close"].iloc[-1]) if idx is not None else None,
                 "reasons": [f"테마: 미국 {t['name']}({etf}) 오늘 {t['chg']:+.1f}% · S&P500 대비 {t['rel']:+.1f}%p · 5일 "
                             f"{(t['chg5'] or 0):+.1f}% · 구성 상승 {t['up']}/하락 {t['down']}"
                             + (f" · 🎯 집중 테마({t['focus']})" if t["focus"] else ""),
                             "재료: 확인 전 — 예약 작업이 뉴스로 보강 · 오늘 상위 " + tops(t["top"]),
                             line,
                             f"차트: RSI {x['rsi']:.0f} · 20일선 {'위' if x['c'] > x['ma20'] else '아래'}",
                             f"리스크: 손절 {fmt_price(x['c'] * 0.93, 'USD')} (-7%), 목표 {fmt_price(x['c'] * 1.14, 'USD')} (+14%), 최대 5거래일 보유"],
                 "source": ("미국 테마 대장주 후보" if method == "theme_lead" else "미국 테마 후발주 후보") + " (학습용 — 정식 추천 아님)",
                 "features": {"signal": "theme", "theme": tname, "category": "미국 테마 ETF", "focus": t["focus"], "us": True,
                              "rsi": round(x["rsi"], 1)},
                 "status": "active", "verdict": "판단 중", "stop": round(x["c"] * 0.93, 2), "target": round(x["c"] * 1.14, 2),
                 "chartNote": f"미국 {t['name']} 테마({etf} ETF 기준)가 S&P500보다 강한 날 기록한 학습용 후보입니다. 5거래일이 지나면 종료합니다."}
            if (ef := entry_from(MK, now)):
                p.update(entry="pending", entryFrom=ef, verdict="진입 대기")
            picks.append(p)
            write_prices(x["s"], x["df"])
            active.add(x["s"])
            added.append(f"US:{x['s']}({t['name']} {'대장주' if method == 'theme_lead' else '후발주'})")

        if f"{tname}|theme_lead" not in done and lead["chg"] >= 2.0:
            make(lead, "theme_lead", f"종목: 오늘 {lead['chg']:+.1f}% — 테마 대장주(대표 종목 중 가장 많이 오름) · 거래량 평소의 {lead['vr']:.1f}배(장중 보정)")
        if f"{tname}|theme_cand" not in done:
            pool = [x for x in cand if x is not lead and x["s"] not in active and 0.3 * t["chg"] <= x["chg"] < lead["chg"] * 0.7
                    and x["c"] > x["ma20"] and x["vr"] >= 1.2 and x["rsi"] < 75]
            if pool:
                b = max(pool, key=lambda x: x["vr"])
                make(b, "theme_cand", f"종목: 오늘 {b['chg']:+.1f}% — 대장주({lead['s']} {lead['chg']:+.1f}%)보다 덜 오른 후발주 · 거래량 평소의 {b['vr']:.1f}배(장중 보정)")

    # 관심 섹터 요약 알림: 그날 새로 뜬 테마가 생겼을 때만
    st = load_json(STATE, {})
    seen = set(st.get(today, []))
    new = [t for t in hot if t["name"] not in seen]
    if new:
        lines = [("🎯 " if t["focus"] else "") + f"{t['name']}({t['etf']}) {t['chg']:+.1f}% · S&P500 대비 {t['rel']:+.1f}%p · 대장 "
                 + tops(t["top"][:2]) for t in new]
        lines.append(f"S&P500(SPY) {spy:+.1f}% · 학습용 정보예요(정식 추천 아님).")
        if post(None, None, "[미국 테마/관심 섹터] " + " · ".join(t["name"] for t in new), "\n".join(lines), ["us"], 3):
            st[today] = sorted(seen | {t["name"] for t in new})
            save_json(STATE, dict(sorted(st.items())[-10:]))
    print(f"[us_themes] SPY {spy:+.2f}% · 뜬 테마 {[t['name'] for t in hot]} · 기록 {added}")
    return added
