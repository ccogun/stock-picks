"""지수 신호 — 코스피200(KODEX 200 가격) 추세로 '지수 ETF 보유 / 현금 대기'를 정한다. 장 마감 뒤(15:40~) 하루 한 번.
기본 신호: 종가가 60일선보다 2% 넘게 아래면 현금, 2% 넘게 위면 보유(사이에선 그대로 — 헛신호 줄이는 여유 구간).
반등 조짐(단서): 기본 신호가 '현금'인 동안 종가가 20일선 위로 올라오면 표시·알림(현금 구간마다 한 번).
  백테스트에서 '60일선 아래 매도 → 20일선 위 매수'는 반등을 더 일찍 잡았지만 60일선 근처에서 헛매매가 잦아(연 37회)
  매매 신호가 아니라 '분할로 일부 먼저 들어갈지 볼 때'라는 단서로만 쓴다.
백테스트(2016.9~, 비용 포함): 그냥 보유 연 13.8%·최대손실 -50.5% / 기본 신호 연 16.3%·-28.6%(연 4회 매매) /
빠른 신호 연 15.4%·-27.5%(연 37회). 결과는 docs/data/index_dir_bt.json. 신호가 바뀌는 날에만 폰 알림.
결과: docs/data/index_signal.json"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, load_json, now_kst, save_json  # noqa: E402

NAMES = {"main": "기본 신호(60일선 ±2%)"}


def states(close):
    m20, m60 = close.rolling(20).mean(), close.rolling(60).mean()
    out = {"main": []}
    sm = 1
    for i in range(len(close)):
        c, a, b = close.iloc[i], m20.iloc[i], m60.iloc[i]
        if b == b:
            if sm == 1 and c < b * 0.98:
                sm = 0
            elif sm == 0 and c > b * 1.02:
                sm = 1
        out["main"].append(sm)
    return out, m20, m60


MK = {
    "kr": {"ticker": "069500.KS", "label": "코스피200", "src": "KODEX 200", "unit": "원",
           "products": {"1배": "RISE 200(148020) 1순위 — 실부담비용 최저 · ACE 200(105190) 2순위 · TIGER 200(102110)도 무난",
                        "2배": "TIGER 레버리지(123320) — 2배 중 보수 최저",
                        "인버스": "쓰지 않음(현금이 나았음)"}},
    "us": {"ticker": "^GSPC", "label": "S&P500", "src": "S&P500 지수", "unit": "pt",
           "products": {"1배": "TIGER 미국S&P500(360750) — 실부담비용 최저권, ISA·연금계좌 추천",
                        "2배": "쓰지 않음(국내 상장 2배 상품은 비용·추적오차가 큼)",
                        "인버스": "쓰지 않음"}},
}


def closes(ticker, region, now):
    import yfinance as yf
    from common import NY
    df = yf.download(ticker, period="3y", interval="1d", auto_adjust=True, progress=False)
    close = (df["Close"][ticker] if hasattr(df["Close"], "columns") else df["Close"]).dropna()
    close.index = close.index.tz_localize(None) if close.index.tz else close.index
    # 장이 아직 안 끝난 오늘 봉은 버림(장중 값으로 신호가 흔들리지 않게)
    if region == "kr" and close.index[-1].date() == now.date() and (now.hour, now.minute) < (15, 40):
        close = close.iloc[:-1]
    if region == "us":
        ny = now.astimezone(NY)
        if close.index[-1].date() == ny.date() and (ny.hour, ny.minute) < (16, 10):
            close = close.iloc[:-1]
    return close


def one(key, now, prev, post):
    cfg = MK[key]
    close = closes(cfg["ticker"], key, now)
    if len(close) < 130:
        print("[index_signal] 시세 부족", key)
        return prev
    st, m20, m60 = states(close)
    arr = st["main"]
    last = close.index[-1].strftime("%Y-%m-%d")
    since = next((close.index[i].strftime("%Y-%m-%d") for i in range(len(arr) - 1, 0, -1) if arr[i - 1] != arr[i]), None)
    changes = [{"date": close.index[i].strftime("%Y-%m-%d"), "to": arr[i], "px": round(float(close.iloc[i]))}
               for i in range(1, len(arr)) if arr[i] != arr[i - 1]][-8:]
    sig = {"main": {"name": NAMES["main"], "state": "보유" if arr[-1] else "현금", "since": since, "changes": changes}}
    c, a, b = float(close.iloc[-1]), float(m20.iloc[-1]), float(m60.iloc[-1])
    u = cfg["unit"]
    out = {"label": cfg["label"], "src": cfg["src"], "unit": u, "date": last, "close": round(c), "ma20": round(a), "ma60": round(b),
           "gap60": round((c / b - 1) * 100, 2), "gap20": round((c / a - 1) * 100, 2),
           "sellAt": round(b * 0.98), "buyAt": round(b * 1.02), "signals": sig, "products": cfg["products"],
           "notified": (prev or {}).get("notified", {})}
    cash_since = since if sig["main"]["state"] == "현금" else None
    out["hint"] = bool(cash_since and c > a)
    out["hintText"] = (f"반등 조짐 — 현금 구간인데 20일선 위로 올라왔어요(+{out['gap20']:.1f}%). 매수선 {out['buyAt']:,}{u}까지 "
                       f"{(out['buyAt'] / c - 1) * 100:+.1f}%. 일부만 먼저 들어갈지 볼 때예요." if out["hint"] else "")
    was = ((prev or {}).get("signals") or {}).get("main", {}).get("state")
    k1 = f"main:{last}"
    if was and was != sig["main"]["state"] and k1 not in out["notified"]:
        msg = (f"{cfg['label']}({cfg['src']}) 종가 {c:,.0f}{u} · 60일선 {b:,.0f}{u}({out['gap60']:+.1f}%) · 20일선 {a:,.0f}{u}({out['gap20']:+.1f}%)\n"
               + (f"→ 지수 ETF 매수/보유 ({cfg['products']['1배'].split(' —')[0]})" if sig["main"]["state"] == "보유" else "→ 지수 ETF 매도 후 현금 대기")
               + "\n참고용 신호예요. 투자 판단은 본인 몫이에요.")
        if post(None, None, f"[지수 신호/{cfg['label']}] {was} → {sig['main']['state']}", msg, ["chart_with_upwards_trend"], 4):
            out["notified"][k1] = True
    k2 = f"hint:{cash_since}"
    if out["hint"] and k2 not in out["notified"] and (prev or {}).get("signals"):
        if post(None, None, f"[지수 신호/{cfg['label']} 반등 조짐] 20일선 회복", out["hintText"] + "\n참고용 단서예요. 투자 판단은 본인 몫이에요.",
                ["eyes"], 3):
            out["notified"][k2] = True
    out["notified"] = dict(list(out["notified"].items())[-20:])
    print(f"[index_signal] {cfg['label']} {last} 종가 {c:,.0f} 60일선 {out['gap60']:+.2f}% · {sig['main']['state']} · 반등 조짐 {out['hint']}")
    return out


def main(force=False) -> None:
    now = now_kst()
    if not force and now.weekday() >= 5 and now.weekday() != 5:   # 일요일엔 쉼(토요일 아침엔 미국 금요일 장 반영)
        return
    from notify import post
    prev = load_json(DATA / "index_signal.json", {})
    kr = one("kr", now, prev, post)
    us = one("us", now, prev.get("us"), post)
    out = {**kr, "updated": now.isoformat(timespec="minutes"), "us": us}
    save_json(DATA / "index_signal.json", out)


if __name__ == "__main__":
    main(force="--force" in sys.argv)
