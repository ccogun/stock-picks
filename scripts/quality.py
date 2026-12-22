"""신호 품질 + 손익 규칙 v2 (6년 백테스트 결과 반영, 2026-12-07, docs/data/optimize.json)

백테스트(약 550종목·4만 건, 앞 3년/뒤 3년 따로 검증)에서 두 기간 모두 일관되게 좋았던 것만 반영:
- 좋은 신호 = RSI 65 이하 이면서 (20일 고점 돌파 · 20일선 아래 12% 이상 급락 후 회귀(그랜빌④) · 거래량 평소 2배 이상)
  → 평균 +0.35% → +1.25%, 승률 31% → 35% (앞·뒤 기간 +1.15 / +1.35)
- 손절 고정 7% + 손절선을 매수가로 올리지 않음 → 평균 +0.35% → +0.58%, 승률 31% → 43%
- 둘을 합치면 평균 +1.40%, 승률 43% (앞·뒤 +1.42 / +1.39)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

V2_FROM = "2026-12-08"   # 이날 이후 추천·매수분부터 새 손익 규칙(이미 가진 종목은 기존 규칙 유지 — 중간에 전략 뒤집지 않기)
V2_STOP = 0.07           # 손절 -7% 고정
V2_T1 = 0.14             # 1차 목표 +14%(손절폭 2배) — 절반 익절, 이후 최고가-2ATR 추적
# ── 규칙 v3(2026-12-23 사용자 결정, docs/data/safe_bt.json): 테마 추천(theme·theme_cand·theme_lead, 한국·미국) ──
# '잃지 않는 투자' 기준 — 평균보다 승률·연속 손실을 줄이는 쪽. 한국 테마 재현: 승률 45%→68%, 최장 연패 14→6, 평균 +0.26→+0.71%
# +3%에 절반 익절 → 나머지 손절선을 매수가로 / 손절 -7%에 절반, -10%에 나머지 / 최대 20거래일. 신호 날 종가(추천가) 기준.
# 12/23 이후 추천·매수분부터(이미 가진 종목은 원래 규칙 유지)
V3_FROM = "2026-12-23"
V3_METHODS = {"theme", "theme_cand", "theme_lead"}
V3_T1, V3_S1, V3_S2, V3_HOLD = 0.03, 0.07, 0.10, 20
V3_TEXT = "손익 규칙: +3%에 절반 익절 → 나머지는 손절선을 매수가로 · 손절 -7%에 절반, -10%에 나머지 · 최대 20거래일"


def is_v3(p: dict | None, date: str | None = None) -> bool:
    if not p:
        return False
    if p.get("rule") == "v3":
        return True
    d = str(date or p.get("recDate") or "")[:10]
    return p.get("method") in V3_METHODS and bool(d) and d >= V3_FROM


def v3_sim(after: pd.DataFrame, rp: float) -> dict:
    """추천 성과용(일봉): after 첫 행 = 추천일(추천가 rp로 매수). 같은 날 손절·익절이 다 닿으면 손절 먼저(백테스트와 같음).
    반환: ret(규칙대로 했을 때 수익률 %), closed, reason, state(t1/half/none), days"""
    O, H, L, C = (after[k].to_numpy(dtype=float) for k in ("Open", "High", "Low", "Close"))
    left, got, t1, half = 1.0, 0.0, False, False
    n = len(C)
    for i in range(1, n):
        if t1:
            if L[i] <= rp:
                got += left * (min(O[i], rp) / rp - 1)
                return {"ret": round(got * 100, 2), "closed": True, "reason": "1차 익절 뒤 본전 정리", "state": "t1", "days": i}
        else:
            if not half and L[i] <= rp * (1 - V3_S1):
                w = left * 0.5
                got += w * (min(O[i], rp * (1 - V3_S1)) / rp - 1); left -= w; half = True
            if L[i] <= rp * (1 - V3_S2):
                got += left * (min(O[i], rp * (1 - V3_S2)) / rp - 1)
                return {"ret": round(got * 100, 2), "closed": True, "reason": "손절(-7% 절반, -10% 나머지)", "state": "half", "days": i}
            if H[i] >= rp * (1 + V3_T1):
                w = left * 0.5
                got += w * (max(O[i], rp * (1 + V3_T1)) / rp - 1); left -= w; t1 = True
        if i >= V3_HOLD:
            got += left * (C[i] / rp - 1)
            return {"ret": round(got * 100, 2), "closed": True, "reason": f"보유 기한 {V3_HOLD}거래일 종료", "state": "t1" if t1 else ("half" if half else "none"), "days": i}
    got += left * (C[-1] / rp - 1) if n else 0
    return {"ret": round(float(got) * 100, 2), "closed": False, "reason": "", "state": "t1" if t1 else ("half" if half else "none"), "days": max(n - 1, 0)}


# 신호 품질 비중: 백테스트로는 좋은 신호가 확실히 낫지만, 실제 추천 200건(대부분 진행 중)에선 아직 반대(좋음 35건 -0.9% vs 보통 +1.8%).
# 앱 추천 방식(종합·테마 등)에 그대로 옮겨지는지 확인될 때까지 비중엔 반영하지 않고 기록·추적만(실제 표본 100건 넘으면 재검토)
GOOD_W, WEAK_W = 1.0, 1.0


def quality(df: pd.DataFrame, date: str | None = None) -> dict | None:
    """df: 일봉(O,H,L,C,V 열, 인덱스 'YYYY-MM-DD'). date 날짜(없으면 마지막 날) 기준 신호 품질."""
    if df is None or len(df) < 30:
        return None
    if date is not None:
        df = df[df.index <= date]
        if len(df) < 30:
            return None
    c, v = df["C"].astype(float), df["V"].astype(float)
    d = c.diff()
    g = d.clip(lower=0).rolling(14).mean().iloc[-1]
    lo = (-d.clip(upper=0)).rolling(14).mean().iloc[-1]
    rsi = 100.0 if not lo else float(100 - 100 / (1 + g / lo))
    vavg = v.iloc[-21:-1].mean()
    vr = float(v.iloc[-1] / vavg) if vavg else 0.0
    m20 = c.rolling(20).mean()
    brk = bool(c.iloc[-1] > c.iloc[-21:-1].max())
    g4 = bool(c.iloc[-1] / m20.iloc[-1] < 0.88 and m20.iloc[-1] <= m20.iloc[-6])
    good = rsi <= 65 and (brk or g4 or vr >= 2)
    return {"rsi": round(rsi, 1), "vr": round(vr, 2), "brk": brk, "g4": g4, "good": bool(good)}


def is_v2(date: str | None) -> bool:
    return bool(date) and str(date)[:10] >= V2_FROM


def why(q: dict) -> str:
    if not q:
        return ""
    if q["good"]:
        k = "돌파" if q["brk"] else ("급락 후 회귀" if q["g4"] else f"거래량 {q['vr']:.1f}배")
        return f"좋은 신호({k}, RSI {q['rsi']:.0f})"
    return "보통 신호" + (f"(RSI {q['rsi']:.0f} 과열 쪽)" if q["rsi"] > 65 else "(돌파·급락회귀·거래량 2배 없음)")


_ = np  # noqa
