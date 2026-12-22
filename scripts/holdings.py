"""내가 산 종목 감시: docs/data/holdings.json(앱이 동기화)을 매시간 확인해 대응이 바뀌면 알림을 만든다.

holdings.json: {"updated": "...", "items": [{"id", "ticker", "name", "market", "currency", "price", "at"}]}
- 판단 규칙은 앱(index.html holdingPlan)과 같다: 손절(최대 -8%), 경계·절반 손절, 손절선 매수가로, 과열 1/3 익절,
  1차 목표 절반 익절, 2차 목표 1/4 익절, 추적 손절(최고 종가 - 2ATR).
- 이전과 '할 일'이 달라졌을 때만 alerts.json 에 kind="holding" 알림을 추가(notified=false) → 예약 작업이 푸시.
"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd

from quality import V2_STOP, V2_T1, V3_HOLD, V3_S1, V3_S2, V3_T1, is_v2, is_v3

from common import DATA, load_json, now_kst, save_json

HOLD = DATA / "holdings.json"
STATE = DATA / "holdings_state.json"
ALERTS = DATA / "alerts.json"
SHORT = {"swing", "theme", "theme_cand", "theme_lead"}
QUIET = {"보유", "보유 · 추가 매수 금지", "보유 (추적 손절)", "경계 · 손절선 이탈 확인 중", "보유 (본전 손절)", "보유 · 남은 절반은 -10% 손절"}   # 이 상태로 바뀔 때는 알리지 않음
EXIT = {"전량 손절", "본전 정리", "남은 물량 정리", "절반 부분 손절", "기간 만료 정리"}


def fmt(v: float, cur: str) -> str:
    return f"{v:,.0f}원" if cur == "KRW" else f"${v:,.2f}"


def tick(v: float, cur: str) -> float:
    """한국 호가 단위로 내림(미국은 0.01)"""
    if cur != "KRW":
        return int(v * 100) / 100
    for lim, t in ((2000, 1), (5000, 5), (20000, 10), (50000, 50), (200000, 100), (500000, 500)):
        if v < lim:
            return v // t * t
    return v // 1000 * 1000


def plan_v3(df: pd.DataFrame, cur: float, h: dict, pick: dict | None, mem: dict, session: str = "regular") -> tuple[str, str]:
    """12/23 테마 규칙 v3: +3%에 절반 익절 → 나머지 손절선 매수가 / -7%에 절반, -10%에 나머지 손절 / 최대 20거래일."""
    b = float(h["price"])
    cu = h.get("currency", "KRW")
    P = lambda v: fmt(v, cu)                                         # noqa: E731
    since = h.get("at") or (pick or {}).get("recDate") or str(df.index[-1].date())
    after = df[df.index >= pd.Timestamp(since)]
    days = max(len(after) - 1, 0)
    t1, s1, s2 = b * (1 + V3_T1), b * (1 - V3_S1), b * (1 - V3_S2)
    hi = max([b, cur, float(mem.get("peak") or 0), *after["High"].iloc[1:].tolist()])
    mem["peak"] = hi
    done = set(mem.get("done") or [])
    hit = "t1" in done or hi >= t1
    left = max(0, V3_HOLD - days)
    now_s = f"현재 {P(cur)}({(cur / b - 1) * 100:+.1f}%)"
    ev = mem.setdefault("ev", [])

    def mark(k, label, px):
        if not any(e.get("k") == k for e in ev):
            ev.append({"k": k, "t": label, "at": now_kst().strftime("%m/%d %H:%M"), "px": P(px)})

    line = b if hit else (s2 if "halfstop" in done else s1)
    mem["kw"] = {"v3": True, "stop": float(tick(line, cu)), "t1": float(tick(t1, cu)), "t2": float(tick(t1, cu)),
                 "s1": float(tick(s1, cu)), "s2": float(tick(s2, cu)), "trailGap": 0.0, "trailPct": 0.0,
                 "reached": False, "be": bool(hit), "half": "halfstop" in done, "left": left}
    ex = mem.get("exit")
    if ex:
        return ex["a"], f"{now_s} · {ex['at']} {ex.get('px', '')} 정리 안내 — 반등해도 번복하지 않아요. 매도했으면 앱에 매도 기록을 남겨주세요"
    # 판단(우선순위: 손절 → 본전 → 익절 → 기한)
    if hit and "t1" in done and cur <= b:
        a, why, q = "본전 정리", f"1차 익절 뒤 손절선(매수가 {P(b)}) 이탈 — 남은 절반 정리", "남은 물량 전부"
    elif not hit and cur <= s2:
        a, why, q = "전량 손절", f"-10% {P(s2)} 이탈 — {'남은 절반' if 'halfstop' in done else '전량'} 정리", ("남은 물량 전부" if "halfstop" in done else "전량")
    elif not hit and cur <= s1 and "halfstop" not in done:
        a, why, q = "절반 부분 손절", f"1차 손절 -7% {P(s1)} 도달 — 절반 매도, 나머지는 -10% {P(s2)}에서", "절반"
    elif cur >= t1 and "t1" not in done:
        a, why, q = "1차 익절 (절반)", f"+3% {P(t1)} 도달 — 절반 매도, 나머지 손절선은 매수가({P(b)})", "절반"
    elif hit and "t1" not in done:   # 장중에 +3%를 찍고 내려온 경우(지정가를 걸어뒀다면 체결)
        a, why, q = "1차 익절 (절반)", f"오늘 +3% {P(t1)}에 닿았어요 — 지정가를 걸어뒀으면 체결, 아니면 지금 절반 매도 · 나머지 손절선은 매수가 {P(b)}", "절반"
    elif days >= V3_HOLD:
        a, why, q = "기간 만료 정리", f"보유 기한 {V3_HOLD}거래일이 지났어요 — 결과와 관계없이 남은 물량 정리", "남은 물량 전부"
    elif hit:
        a, why, q = "보유 (본전 손절)", f"절반 익절 완료 · 나머지 손절선 {P(b)}(매수가) · 기한 {left}거래일 남음", None
    elif "halfstop" in done:
        a, why, q = "보유 · 남은 절반은 -10% 손절", f"손절 {P(s2)} · 1차 익절 {P(t1)}(+3%, 남은 물량의 절반) · 기한 {left}거래일 남음", None
    elif cur >= t1 * 0.99:
        a, why, q = "1차 익절 근접", f"+3% {P(t1)}까지 {(t1 / cur - 1) * 100:.1f}% — 지정가 절반 {P(tick(t1, cu))}", None
    else:
        a, why, q = "보유", f"1차 익절 +3% {P(t1)}(절반) · 손절 -7% {P(s1)}(절반), -10% {P(s2)}(나머지) · 기한 {left}거래일 남음", None
    if a in EXIT and session != "regular":
        return "경계 · 손절선 이탈 확인 중", f"{now_s} · 시간외 가격(거래 적음) — 정규장에서 확인 후 안내"
    if a in ("전량 손절", "본전 정리"):   # 잔흔들림 거르기: 2번 연속 이탈하거나 0.5% 넘게 깨질 때만 확정
        ln = b if a == "본전 정리" else s2
        mem["below"] = int(mem.get("below") or 0) + 1
        if mem["below"] < 2 and cur > ln * 0.995:
            return "경계 · 손절선 이탈 확인 중", f"{now_s} · {P(ln)} 살짝 아래 — 2분 뒤에도 아래면 정리 안내(잔흔들림 거르기)"
    else:
        mem["below"] = 0
    if a in ("전량 손절", "본전 정리", "기간 만료 정리"):
        mem["exit"] = {"a": a, "at": now_kst().strftime("%m/%d %H:%M"), "px": P(cur)}
        mark("exit", {"전량 손절": "손절(-10%)", "본전 정리": "본전 손절선 이탈", "기간 만료 정리": f"{V3_HOLD}거래일 종료"}[a], cur)
    if a == "절반 부분 손절":
        mem["done"] = sorted(done | {"halfstop"}); mark("halfstop", "1차 손절(-7%) 도달", cur)
    if a == "1차 익절 (절반)":
        mem["done"] = sorted(done | {"t1"}); mem["be"] = True; mark("t1", "1차 익절(+3%) 도달", max(cur, t1))
    if q:
        px = max(cur, t1) if a.startswith("1차 익절") and cur >= t1 else cur
        why = f"매도 {q} · {P(tick(px, cu))} 부근(지정가) | " + why
    return a, f"{now_s} · {why}"


def plan(df: pd.DataFrame, cur: float, h: dict, pick: dict | None, mem: dict | None = None, session: str = "regular") -> tuple[str, str]:
    if is_v3(pick, h.get("at")) and (str(h.get("at") or "")[:10] >= "2026-12-23" or (pick or {}).get("rule") == "v3"):
        return plan_v3(df, cur, h, pick, mem if mem is not None else {}, session)
    C, H, L = df["Close"].to_numpy(), df["High"].to_numpy(), df["Low"].to_numpy()
    n = len(C)
    b = float(h["price"])
    rp = float((pick or {}).get("recPrice") or b)
    k = b / rp
    tr = [max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1])) for i in range(n - 14, n)]
    atr = sum(tr) / len(tr)
    ma20 = C[n - 20:].mean()
    g = sum(max(C[i] - C[i - 1], 0) for i in range(n - 14, n))
    lo = sum(max(C[i - 1] - C[i], 0) for i in range(n - 14, n))
    rsi = 100 - 100 / (1 + g / lo) if lo else 100
    since = h.get("at") or (pick or {}).get("recDate") or str(df.index[-1].date())
    after = df[df.index >= pd.Timestamp(since)]
    mem = mem if mem is not None else {}
    # 최고가는 일봉 종가 + 장중에 확인한 가격 중 최고(기억해 둠) — 되돌림이 와도 이미 나온 안내를 뒤집지 않기 위해
    hi_c = max([b, cur, float(mem.get("peak") or 0), *after["Close"].tolist()])
    mem["peak"] = hi_c
    # 손절·목표는 차트에 그린 추천 가격 그대로(지지·저항 가격 자리). 매수가가 손절가 아래/목표가 위일 때만 비율 환산. 손절 최대 -8%
    ps = float(pick["stop"]) if pick and pick.get("stop") else None
    pt = float(pick["target"]) if pick and pick.get("target") else None
    stop = max((ps if ps < b else ps * k) if ps else b - 2 * atr, b * 0.92)
    t1 = max((pt if pt > b else pt * k) if pt else 0, b + 2 * (b - stop))
    v2 = is_v2(h.get("at")) or (pick or {}).get("rule") == "v2"
    if v2:   # 12/8 이후 매수분: 손절 -7% 고정, 1차 +14%, 손절선을 매수가로 올리지 않음(6년 백테스트 결과)
        stop, t1 = b * (1 - V2_STOP), b * (1 + V2_T1)
    t2 = b + (t1 - b) * 1.8
    R = max(b - stop, 1e-9)
    cu = h.get("currency", "KRW")
    P = lambda v: fmt(v, cu)                                         # noqa: E731
    pc = lambda v: f"{(v / b - 1) * 100:+.1f}%"                      # noqa: E731
    below20 = C[-1] < ma20 and C[-2] < ma20
    done = set(mem.get("done") or [])                  # 이미 안내한 익절 단계(같은 익절을 두 번 시키지 않음)
    reached = hi_c >= t1 or bool(mem.get("reached"))
    trail = max(b - 0.25 * atr, hi_c - 2 * atr)
    # 한 번 '손절선을 매수가로 올리기'가 나온 뒤에는 손절선을 매수가로 고정(일부라도 익절했으면 마찬가지)
    gain_done = bool(done & {"t1", "t2", "hot"})
    be = (hi_c - b >= R or bool(mem.get("be")) or gain_done) and not reached and not v2
    mem["be"] = (bool(mem.get("be")) or hi_c - b >= R or gain_done) and not v2
    mem["reached"] = reached
    bline = b - 0.25 * atr   # '매수가' 손절선은 매수가보다 평균 변동폭의 1/4 아래 — 매수가 근처 잔흔들림에 털리지 않게
    if be:
        stop = max(stop, bline)
    if be and cur <= stop:
        a, why = "본전 정리", f"매수가로 올린 손절선 {P(tick(stop, cu))} 이탈 — 최고가 {P(hi_c)}({pc(hi_c)})에서 되돌림"
    elif cur <= stop:
        a, why = "전량 손절", f"손절선 {P(stop)}({pc(stop)}) 이탈"
    elif reached and cur <= trail:
        a, why = "남은 물량 정리", f"최고 종가 {P(hi_c)}에서 2ATR 넘게 하락(추적 손절선 {P(trail)})"
    elif cur >= t2 and "t2" not in done:
        a, why = "1/4 추가 익절, 나머지는 추적", f"2차 목표 {P(t2)}({pc(t2)}) 도달, 추적 손절선 {P(trail)}"
    elif cur >= t1 and "t1" not in done:
        a, why = "절반 익절", f"1차 목표 {P(t1)}({pc(t1)}) 도달 — 나머지는 손절선을 매수가로"
    elif cur - b >= max(R, 0.5 * (t1 - b)) and rsi > 75 and cur > ma20 + 2.5 * atr and not done:   # 수익이 충분할 때 한 번만
        a, why = "1/3 부분 익절", f"단기 과열(RSI {rsi:.0f}, 20일선 위 2.5ATR 이상)"
    elif reached:
        a, why = "보유 (추적 손절)", f"추적 손절선 {P(trail)}"
    elif cur >= t1 * 0.98:
        a, why = "1차 익절 근접", f"1차 목표 {P(t1)}({pc(t1)})까지 {(t1 / cur - 1) * 100:.1f}% — 닿으면 절반 익절 준비"
    elif be:
        a, why = "보유 · 손절선을 매수가로 올리기", f"손절선 {P(tick(stop, cu))}(매수가 바로 아래) — 최고가 {P(hi_c)}({pc(hi_c)})"
    elif cur >= b:
        a, why = "보유", f"1차 익절 {P(t1)}, 손절 {P(stop)}"
    else:
        f = (b - cur) / R
        if f >= 0.5 and below20 and "halfstop" not in done:   # 한 번만
            a, why = "절반 부분 손절", f"손절선까지 절반 넘게 하락 + 20일선 아래 2일 마감, 나머지 손절 {P(stop)}"
        elif f >= 0.5:
            a, why = "경계 · 추가 매수 금지", f"손절선 {P(stop)}까지 {(cur / stop - 1) * 100:.1f}% 남음"
        else:
            a, why = "보유 · 추가 매수 금지", f"손절 {P(stop)}({pc(stop)})"
    # ── 시점 기록: 손절선 상향·1차 목표(익절선) 도달·2차 목표 도달·손절선 이탈을 처음 일어난 시각·가격으로 남김 ──
    ev = mem.setdefault("ev", [])
    def mark(k, label, px):
        if not any(e.get("k") == k for e in ev):
            ev.append({"k": k, "t": label, "at": now_kst().strftime("%m/%d %H:%M"), "px": P(px)})
    if be or reached:
        mark("be", "손절선 매수가로 상향", hi_c)
    if reached:
        mark("t1", "1차 목표(익절선) 도달", max(hi_c, t1) if hi_c >= t1 else cur)
    if hi_c >= t2:
        mark("t2", "2차 목표 도달", hi_c)
    # ── 영웅문 자동감시주문에 넣을 값(앱 분석창에 표시, 손절 감시가가 오르면 알림) ──
    live_stop = max(trail, stop) if reached else stop
    gap = 2 * atr
    mem["kw"] = {"stop": float(tick(live_stop, cu)), "t1": float(tick(t1, cu)), "t2": float(tick(t2, cu)),
                 "trailGap": float(round(gap, 2)), "trailPct": float(round(gap / max(hi_c, 1e-9) * 100, 1)),
                 "reached": bool(reached), "be": bool(be or reached)}
    # ── 오락가락 방지 ──
    # 1) 정리·손절 안내는 한 번 나가면 번복하지 않음(반등해도 유지). 매도 기록을 남기면 그때 멈춤.
    # 2) 손절선 근처 잔흔들림에 바로 정리하지 않음: 2번 연속(약 4분) 이탈하거나, 손절선보다 0.5ATR 넘게 깨질 때만 확정.
    today = str(df.index[-1].date())
    ex = mem.get("exit")
    if ex:
        a = ex["a"]
        why = f"{ex['at']} {ex.get('px', '')} 정리 안내 — 반등해도 번복하지 않아요. 매도했으면 앱에 매도 기록을 남겨주세요"
        return a, f"현재 {P(cur)}({(cur / b - 1) * 100:+.1f}%) · {why}"
    if a in EXIT and session != "regular":
        line = trail if a == "남은 물량 정리" else stop
        a, why = "경계 · 손절선 이탈 확인 중", f"{P(line)} 아래지만 시간외 가격(거래 적음) — 정규장에서 확인 후 안내"
        return a, f"현재 {P(cur)}({(cur / b - 1) * 100:+.1f}%) · {why}"
    if a in EXIT and a != "절반 부분 손절":
        line = trail if a == "남은 물량 정리" else stop
        mem["below"] = int(mem.get("below") or 0) + 1
        if mem["below"] < 2 and cur > line - 0.5 * atr:
            a, why = "경계 · 손절선 이탈 확인 중", f"{P(line)} 살짝 아래 — 2분 뒤에도 아래면 정리 안내(잔흔들림 거르기)"
            return a, f"현재 {P(cur)}({(cur / b - 1) * 100:+.1f}%) · {why}"
        mem["exit"] = {"a": a, "at": now_kst().strftime("%m/%d %H:%M"), "px": P(cur)}
        mark("exit", {"전량 손절": "손절선 이탈", "본전 정리": "본전 손절선 이탈", "남은 물량 정리": "추적 손절선 이탈"}.get(a, a), cur)
    elif a == "절반 부분 손절":
        pass
    else:
        mem["below"] = 0
    step = {"1/4 추가 익절, 나머지는 추적": "t2", "절반 익절": "t1", "1/3 부분 익절": "hot", "절반 부분 손절": "halfstop"}.get(a)
    if step:
        mem["done"] = sorted(done | {step} | ({"t1"} if step == "t2" else set()))
    if pick and pick.get("method") in SHORT and len(after) >= 5 and "손절" not in a and "정리" not in a:
        a += " · 보유 기한(5거래일) 지남"
    # 매도 행동이면 수량·가격을 맨 앞에
    sell = {"전량 손절": ("전량", cur), "본전 정리": ("전량", cur), "남은 물량 정리": ("남은 물량 전부", cur), "절반 부분 손절": ("절반", cur),
            "1/3 부분 익절": ("1/3", cur), "절반 익절": ("절반", max(cur, t1)), "1/4 추가 익절, 나머지는 추적": ("1/4", cur)}
    if a in sell:
        q, px = sell[a]
        why = f"매도 {q} · {P(tick(px, cu))} 부근(지정가) | " + why
        if a == "1/3 부분 익절":
            why += f" | 나머지: 1차 목표 {P(t1)}, 손절선은 매수가 {P(b)}로"
        elif a == "절반 익절":
            why += f" | 나머지 2차 목표 {P(t2)}"
    elif a == "1차 익절 근접":
        why = f"지정가 매도 준비 · 절반 {P(tick(t1, cu))} | " + why
    return a, f"현재 {P(cur)}({(cur / b - 1) * 100:+.1f}%) · {why}"


def main() -> None:
    hj = load_json(HOLD, {})
    sold = {k for k, v in (hj.get("history") or {}).items() if v and v.get("sold")}
    items = [h for h in hj.get("items", []) if h.get("id") not in sold]   # 전량 매도한 종목은 확인·알림 안 함
    if not items:
        return
    from run import download
    picks = {p["id"]: p for p in load_json(DATA / "picks.json", {}).get("picks", [])}
    data = download([h["ticker"] for h in items], "6mo")
    state = load_json(STATE, {})
    alerts = load_json(ALERTS, {"alerts": []})
    now = now_kst()
    new = 0
    from common import session_phase
    from naver import quotes as nq
    live = nq(sorted({h["ticker"] for h in items}))
    recent_sent = {(a.get("ticker"), a.get("msg", "").split(":")[0]) for a in alerts.get("alerts", [])
                   if a.get("kind") == "holding" and a.get("hitAt", "") >= (now - timedelta(hours=20)).isoformat()}
    for h in items:
        region = "KR" if h["ticker"].endswith((".KS", ".KQ")) else "US"
        if session_phase(region, now) == "closed":
            continue   # 그 종목의 장이 닫혀 있으면 가격이 안 변하니 확인·알림 안 함
        df = data.get(h["ticker"])
        if df is None or len(df) < 25 or not h.get("price"):
            continue
        pick = picks.get(h["id"])
        nv = live.get(h["ticker"])
        if not nv:
            continue   # 실시간 시세를 못 받으면 이번엔 판단 보류(어제 종가 같은 다른 값으로 판단이 튀지 않게)
        cur = nv["p"]
        key = f"{h['id']}|{h['price']}"
        mem = dict(state.get(key, {}).get("mem") or {})
        if mem.get("at") and h.get("at") and mem["at"] != h["at"]:
            mem = {}   # 같은 추천·같은 가격으로 다시 산 경우: 이전 매매의 기억(도달·매도 신호)은 버리고 새로 시작
        if h.get("at"):
            mem["at"] = h["at"]
        if not mem.get("v"):   # 처음이면 이미 보낸 알림에서 진행 단계를 되살림
            mem["v"] = 2
            for al in alerts.get("alerts", []):
                if al.get("kind") != "holding" or al.get("ticker") != h["ticker"] or (al.get("hitAt") or "") < (h.get("at") or ""):
                    continue
                m = al.get("msg", "")
                if "손절선을 매수가로" in m or "익절" in m:
                    mem["be"] = True
                for k2, tag in (("1/3 부분 익절", "hot"), ("절반 익절:", "t1"), ("1/4 추가 익절", "t2"), ("1차 익절 (절반)", "t1"), ("절반 부분 손절", "halfstop")):
                    if k2 in m:
                        mem["done"] = sorted(set(mem.get("done", [])) | {tag})
        if "ev" not in mem:   # 시점 기록이 처음이면 이미 보낸 알림에서 되살림
            import re as _re
            ev = []
            for al in alerts.get("alerts", []):
                if al.get("kind") != "holding" or al.get("ticker") != h["ticker"] or (al.get("hitAt") or "") < (h.get("at") or ""):
                    continue
                m = al.get("msg", ""); at = (al.get("hitAt") or "")[5:16].replace("-", "/").replace("T", " ")
                px = (_re.search(r"현재 ([\d,.$]+원?)", m) or [None, ""])[1]
                for key2, k, label in (("손절선을 매수가로", "be", "손절선 매수가로 상향"), ("절반 익절", "t1", "1차 목표(익절선) 도달"),
                                       ("1/4 추가 익절", "t2", "2차 목표 도달"), ("본전 정리", "exit", "본전 손절선 이탈"),
                                       ("전량 손절", "exit", "손절선 이탈"), ("남은 물량 정리", "exit", "추적 손절선 이탈")):
                    if key2 in m and not any(e["k"] == k for e in ev):
                        ev.append({"k": k, "t": label, "at": at, "px": px})
            mem["ev"] = ev
        if nv and nv.get("hi") and (nv.get("at") or "")[:10] == now.strftime("%Y-%m-%d"):
            mem["peak"] = max(float(mem.get("peak") or 0), float(nv["hi"]))   # 오늘 장중 고가도 최고가로
        sess = nv.get("session") or "regular"
        action, detail = plan(df, cur, h, pick, mem, "regular" if sess in ("regular", "closed") else sess)
        prev = state.get(key, {}).get("action")
        state[key] = {"action": action, "detail": detail, "at": now.isoformat(timespec="minutes"), "mem": mem,
                      "ticker": h["ticker"], "id": h["id"]}
        back = (prev in ("1차 익절 근접", "경계 · 손절선 이탈 확인 중")) and action.startswith("보유")   # 살짝 오갔다 돌아온 건 알리지 않음
        dup = (h["ticker"], f"{h.get('name')} — {action}") in recent_sent   # 20시간 안에 같은 안내를 이미 보냄
        thin = sess in ("pre", "after")   # 시간외: 거래가 적어 가격이 튐 → 화면 판단만 갱신, 폰 알림은 정규장에서만
        # 영웅문 손절 감시가가 1.5% 넘게 올라가면 바꾸라고 알림(처음 값은 앱에만 표시)
        kw = mem.get("kw") or {}
        if kw.get("stop") and action not in EXIT and not mem.get("exit"):
            last_kw = mem.get("kwSent")
            if last_kw is None:
                mem["kwSent"] = kw["stop"]
            elif kw["stop"] >= last_kw * 1.015 and not thin:
                cu2 = h.get("currency", "KRW")
                alerts.setdefault("alerts", []).append({
                    "id": f"hold-kw-{h['id']}-{now.strftime('%m%d%H%M')}", "kind": "holding", "ticker": h["ticker"],
                    "name": h.get("name", h["ticker"]),
                    "msg": f"{h.get('name')} — 영웅문 감시가 변경({fmt(kw['stop'], cu2)}): 현재 {fmt(cur, cu2)}({(cur / float(h['price']) - 1) * 100:+.1f}%)"
                           f" · 자동감시주문 손절가 {fmt(last_kw, cu2)} → {fmt(kw['stop'], cu2)}로 수정하세요",
                    "active": False, "hitAt": now.isoformat(timespec="minutes"), "notified": False})
                mem["kwSent"] = kw["stop"]
                new += 1
                state[key]["mem"] = mem
        if action != prev and not (prev is None and action in QUIET) and action not in QUIET and not back and not dup and not thin:
            alerts.setdefault("alerts", []).append({
                "id": f"hold-{h['id']}-{now.strftime('%m%d%H%M')}", "kind": "holding", "ticker": h["ticker"],
                "name": h.get("name", h["ticker"]), "msg": f"{h.get('name')} — {action}: {detail}",
                "active": False, "hitAt": now.isoformat(timespec="minutes"), "notified": False})
            new += 1
            print(f"[holdings] {h.get('name')}: {prev} → {action}")
    # 오래된 보유 알림 정리(알림 끝난 것 30개만 유지)
    hold_done = [a for a in alerts["alerts"] if a.get("kind") == "holding" and a.get("notified")]
    if len(hold_done) > 30:
        drop = {a["id"] for a in hold_done[:-30]}
        alerts["alerts"] = [a for a in alerts["alerts"] if a["id"] not in drop]
    save_json(STATE, state)
    save_json(ALERTS, alerts)
    print(f"[holdings] {len(items)}종목 확인, 새 알림 {new}")


if __name__ == "__main__":
    main()
