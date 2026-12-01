"""추천 검토(자동 점검): 모든 추천을 공통 안전 규칙으로 다시 점검해 docs/data/gate.json 에 기록한다.

방식별 스캔은 각자 규칙이 달라서, 한쪽에만 있는 안전 규칙이 다른 쪽에서 빠지는 일이 생긴다(MRNA 사례).
그래서 어떤 방식으로 나왔든 같은 기준으로 한 번 더 거른다.

결과: pass(통과) / warn(주의) / fail(제외)
  - fail 은 앱의 '추천만 보기'에서 빠지고, Claude 승인 대상에서도 빠진다.
  - Claude 예약 작업이 pass/warn 인 주 추천(종합·테마·투자자)을 뉴스로 확인해 approvals.json 에 승인/보류를 남긴다.

규칙 근거
  G1 급등 직후 진입 — 검증(book_compare): 재료 급등 news_gap -3.3%p, 다음 날 news_follow -3.8%p(20일, 지수 대비)
  G2 재무 위험 — 부채비율 300% 초과, 또는 적자(ROE<0)이면서 영업이익률 -20% 미만(종합 추천의 unsafe 규칙 확장)
  G3 손절 폭 — 10% 초과면 한 번 틀릴 때 손실이 너무 큼(오닐 7~8% 손절 원칙)
  G4 수급 — 한국: 외국인·기관 5일 동반 순매도
  G5 데이터 오류 — invalid 표시된 추천
  G6 과열 — 추천 시점 RSI 80 이상
점검 결과별 실제 성과(stats)도 함께 기록해, 규칙이 정말 손실을 거르는지 계속 확인한다.
"""
from __future__ import annotations

import json

import pandas as pd

from common import DATA, load_json, now_kst, save_json

OUT = DATA / "gate.json"
MAIN = {"combined", "theme", "investor"}


def price_df(ticker: str, upto: str) -> pd.DataFrame | None:
    try:
        j = json.load(open(DATA / "prices" / (ticker.replace("^", "IDX_") + ".json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    df = pd.DataFrame(j["d"], columns=["Date", "Open", "High", "Low", "Close", "Volume"]).set_index("Date")
    df = df[df.index <= upto]
    return df if len(df) >= 25 else None


def check(p: dict, fund: dict, flows: dict) -> tuple[str, list[str]]:
    fails, warns = [], []
    rec = p.get("recPrice") or 0

    # G1 급등 직후
    df = price_df(p["ticker"], p["recDate"])
    if df is not None:
        c = df["Close"]
        day = float(c.iloc[-1] / c.iloc[-2] - 1)
        prev = float(c.iloc[-2] / c.iloc[-3] - 1)
        spike = None
        try:
            from booksig import signals
            S = signals(df)
            if S["news_gap"][-3:].any() or S["news_follow"][-3:].any():
                spike = "최근 3일 안에 거래량 동반 재료 급등"
        except Exception:  # noqa: BLE001
            pass
        if spike is None and max(day, prev) >= 0.08:
            spike = f"추천 직전 하루 {max(day, prev) * 100:+.1f}% 급등"
        if spike:
            # 테마 추천은 원래 달아오른 테마를 단기로 노리는 방식이라 '주의'로만 표시
            (warns if p["method"] in ("theme", "theme_cand") else fails).append("급등 직후 진입: " + spike)

    # G2 재무 위험
    f = fund.get(p["ticker"]) or {}
    roe, om, de = f.get("roe"), f.get("om"), f.get("de")
    if de is not None and de > 3.0:
        fails.append(f"재무 위험: 부채비율 {de * 100:.0f}%")
    if roe is not None and roe < 0:
        if om is not None and om < -0.2:
            fails.append(f"재무 위험: 큰 적자(ROE {roe * 100:.0f}%, 영업이익률 {om * 100:.0f}%)")
        else:
            warns.append(f"적자 기업(ROE {roe * 100:.0f}%)")

    # G3 손절 폭
    if rec and p.get("stop"):
        risk = 1 - p["stop"] / rec
        if risk > 0.10:
            fails.append(f"손절 폭 {risk * 100:.1f}% — 10% 초과")
        elif risk > 0.08:
            warns.append(f"손절 폭 {risk * 100:.1f}%")

    # G4 수급(한국)
    fl = flows.get(p["ticker"])
    if fl and p["ticker"].endswith((".KS", ".KQ")):
        if (fl.get("f5") or 0) < 0 and (fl.get("i5") or 0) < 0:
            (fails if p["method"] in MAIN else warns).append("수급: 외국인·기관 5일 동반 순매도")

    # G5 데이터 오류
    if p.get("invalid"):
        fails.append("데이터 오류로 무효 처리된 추천")

    # G6 과열
    rsi = (p.get("features") or {}).get("rsi")
    if rsi is not None and rsi >= 80:
        fails.append(f"과열: 추천 시점 RSI {rsi:.0f}")
    elif rsi is not None and rsi >= 75:
        warns.append(f"과열 주의: RSI {rsi:.0f}")

    if fails:
        return "fail", fails + warns
    return ("warn" if warns else "pass"), warns


def main() -> None:
    picks = load_json(DATA / "picks.json", {}).get("picks", [])
    fund = load_json(DATA / "fundamentals.json", {})
    flows = load_json(DATA / "flows.json", {})
    g = load_json(OUT, {})
    items = g.get("items", {})
    now = now_kst().isoformat(timespec="minutes")
    n = 0
    for p in picks:
        it = items.get(p["id"])
        # 진행 중 추천은 수급·재무가 바뀌므로 첫 이틀은 매번 다시 본다. 그 뒤는 고정.
        fresh = p["recDate"] >= (now_kst() - pd.Timedelta(days=2)).strftime("%Y-%m-%d")
        if it and not (fresh and p.get("status") == "active"):
            continue
        res, why = check(p, fund, flows)
        items[p["id"]] = {"r": res, "why": why, "at": now}
        n += 1

    # 규칙 성과: 점검 결과별 지수 대비 성과(집계 가능한 추천만)
    stats = {}
    for res in ("pass", "warn", "fail"):
        xs = [p for p in picks if items.get(p["id"], {}).get("r") == res and p.get("excess") is not None
              and p.get("daysHeld", 0) >= 3]
        if xs:
            ex = [p["excess"] for p in xs]
            stats[res] = {"n": len(xs), "avgExcess": round(sum(ex) / len(ex), 2),
                          "win": round(sum(1 for x in ex if x > 0) / len(ex) * 100, 1)}
    save_json(OUT, {"updated": now, "items": items, "stats": stats})
    print(f"[gate] {n}건 점검 · " + ", ".join(f"{k} {v['n']}건 평균 {v['avgExcess']:+.2f}%p" for k, v in stats.items()))


if __name__ == "__main__":
    main()
