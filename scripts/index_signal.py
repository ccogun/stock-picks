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

TICKER = "069500.KS"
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


def main(force=False) -> None:
    now = now_kst()
    if not force and (now.weekday() >= 5 or (now.hour, now.minute) < (15, 40)):
        return
    import yfinance as yf
    df = yf.download(TICKER, period="3y", interval="1d", auto_adjust=True, progress=False)
    close = (df["Close"][TICKER] if hasattr(df["Close"], "columns") else df["Close"]).dropna()
    close.index = close.index.tz_localize(None) if close.index.tz else close.index
    if len(close) < 130:
        print("[index_signal] 시세 부족"); return
    st, m20, m60 = states(close)
    last = close.index[-1].strftime("%Y-%m-%d")
    prev = load_json(DATA / "index_signal.json", {})
    sig = {}
    for k, arr in st.items():
        cur = arr[-1]
        since = next((close.index[i].strftime("%Y-%m-%d") for i in range(len(arr) - 1, 0, -1) if arr[i - 1] != arr[i]), None)
        changes = [{"date": close.index[i].strftime("%Y-%m-%d"), "to": arr[i], "px": round(float(close.iloc[i]))}
                   for i in range(1, len(arr)) if arr[i] != arr[i - 1]][-8:]
        sig[k] = {"name": NAMES[k], "state": "보유" if cur else "현금", "since": since, "changes": changes}
    c, a, b = float(close.iloc[-1]), float(m20.iloc[-1]), float(m60.iloc[-1])
    out = {"updated": now.isoformat(timespec="minutes"), "date": last, "close": round(c), "ma20": round(a), "ma60": round(b),
           "gap60": round((c / b - 1) * 100, 2), "gap20": round((c / a - 1) * 100, 2),
           "sellAt": round(b * 0.98), "buyAt": round(b * 1.02), "signals": sig,
           "products": {"1배": {"롱": "KODEX 200(069500) 또는 ACE 200(105190)", "인버스": "KODEX 인버스(114800)"},
                        "2배": {"롱": "KODEX 레버리지(122630)", "인버스": "KODEX 200선물인버스2X(252670)"}},
           "notified": prev.get("notified", {})}
    # 반등 조짐: 현금 구간에서 20일선 위로 올라옴(이번 현금 구간에서 처음일 때만 알림)
    cash_since = sig["main"]["since"] if sig["main"]["state"] == "현금" else None
    out["hint"] = bool(cash_since and c > a)
    out["hintText"] = (f"반등 조짐 — 현금 구간인데 20일선 위로 올라왔어요(+{out['gap20']:.1f}%). 기본 신호 매수선 {out['buyAt']:,}원까지 "
                       f"{(out['buyAt'] / c - 1) * 100:+.1f}%. 일부만 먼저 들어갈지 볼 때예요." if out["hint"] else "")
    # 신호가 바뀐 날 알림(하루 한 번, 처음 실행 때는 보내지 않음)
    from notify import post
    for k, s in sig.items():
        key = f"{k}:{last}"
        was = (prev.get("signals") or {}).get(k, {}).get("state")
        if was and was != s["state"] and key not in out["notified"]:
            msg = (f"코스피200(KODEX 200) 종가 {c:,.0f}원 · 60일선 {b:,.0f}원({out['gap60']:+.1f}%) · 20일선 {a:,.0f}원({out['gap20']:+.1f}%)\n"
                   + ("→ 지수 ETF 매수/보유 (1배 KODEX 200·ACE 200)" if s["state"] == "보유" else "→ 지수 ETF 매도 후 현금 대기")
                   + "\n참고용 신호예요. 투자 판단은 본인 몫이에요.")
            if post(None, None, f"[지수 신호/{s['name'].split('(')[0]}] {was} → {s['state']}", msg, ["chart_with_upwards_trend"], 4):
                out["notified"][key] = True
    hk = f"hint:{cash_since}"
    if out["hint"] and hk not in out["notified"] and prev.get("signals"):
        if post(None, None, "[지수 신호/반등 조짐] 20일선 회복", out["hintText"] + "\n참고용 단서예요. 투자 판단은 본인 몫이에요.",
                ["eyes"], 3):
            out["notified"][hk] = True
    out["notified"] = dict(list(out["notified"].items())[-20:])
    save_json(DATA / "index_signal.json", out)
    print(f"[index_signal] {last} 종가 {c:,.0f} 60일선 {out['gap60']:+.2f}% · 기본 {sig['main']['state']} · 반등 조짐 {out['hint']}")


if __name__ == "__main__":
    main(force="--force" in sys.argv)
