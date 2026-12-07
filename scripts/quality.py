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
