"""새 추천·승인 결과 폰 알림(ntfy).

- 새 주 추천(종합·테마·투자자)이 자동 점검에서 제외되지 않으면 바로 알림 → 추천 가격 근처에서 살 수 있게.
- Claude가 승인/보류하면 한 번 더 알림(최근 24시간 추천만).
- 학습용 후보(차트·전략·스윙·테마 후보)도 자동 점검을 통과하면 알린다. 매수 추천이 아니라는 표시와 함께,
  한 번 스캔에서 나온 후보는 알림 하나로 묶어서 보낸다(알림 폭탄 방지).
"""
from __future__ import annotations

from datetime import datetime, timedelta

import requests

from quality import GOOD_W, WEAK_W
from common import BREAKOUT_W, is_kr_breakout
from common import DATA, load_json, now_kst, save_json
from notify import TOPIC, link, name_button, post

STATE = DATA / "rec_notified.json"
MAIN = {"combined": "종합", "theme": "이슈 테마", "investor": "투자자"}
def rule_line(p, px, pc):
    """알림 손익 규칙 한 줄 — 12/23 테마 규칙 v3면 분할 익절·손절"""
    cur, rp = p.get("currency"), p.get("recPrice")
    if p.get("rule") == "v3" and rp:
        return (f"1차 익절 +3% {px(rp * 1.03, cur)}(절반 → 나머지 손절선 매수가) · "
                f"손절 -7% {px(rp * 0.93, cur)}(절반) / -10% {px(rp * 0.90, cur)}(나머지) · 최대 20거래일")
    return f"손절 {px(p.get('stop'), cur)}{pc(p.get('stop'))} · 목표 {px(p.get('target'), cur)}{pc(p.get('target'))} · 최대 5거래일"


LEARN = {"chart": "차트", "strategy": "전략", "theme_cand": "테마 후보", "theme_lead": "대장주 후보"}   # 단기 스윙은 숨김 모의 기록이라 알리지 않음
URL = "https://ccogun.github.io/stock-picks/"


def px(v, cur):
    if v is None:
        return "–"
    return f"{v:,.0f}원" if cur == "KRW" else f"${v:,.2f}"


def send(title, msg, tags, pr=4, acts=None, ticker=None, name=None):
    # 학습용 묶음처럼 여러 종목이면 종목 버튼(acts)을 붙이고, 한 종목이면 알림을 누르면 바로 그 분석창
    return post(ticker, name, title, msg, tags, pr, acts if not ticker else None)


def leader_of(theme):
    """테마 대장주 한 줄: 오늘 그 테마에서 가장 많이 오른 종목(themes.json)"""
    if not theme:
        return ""
    if theme.startswith("🇺🇸 "):   # 미국 테마
        for t in load_json(DATA / "us_themes.json", {}).get("themes", []):
            if t.get("name") == theme[3:] and t.get("top"):
                x = t["top"][0]
                return f"대장주: {x['ticker']} ({x['chg']:+.1f}%) · {t['etf']} {t['chg']:+.1f}%"
        return ""
    for t in load_json(DATA / "themes.json", {}).get("themes", []):
        if t.get("name") == theme and t.get("top"):
            x = t["top"][0]
            chg = x.get("chg")
            return f"대장주: {x.get('name')}" + (f" ({chg:+.1f}%)" if isinstance(chg, (int, float)) else "")
    return ""


def recent(iso, hours):
    try:
        t = datetime.fromisoformat(iso)
    except Exception:  # noqa: BLE001
        return False
    return now_kst() - t <= timedelta(hours=hours)


def main(init=False) -> None:
    picks = load_json(DATA / "picks.json", {}).get("picks", [])
    gate = load_json(DATA / "gate.json", {}).get("items", {})
    appr = load_json(DATA / "approvals.json", {}).get("items", {})
    st = load_json(STATE, {"rec": [], "appr": []})
    done_rec, done_appr = set(st["rec"]), set(st["appr"])
    if init:   # 처음 켤 때는 기존 것들을 알린 것으로 표시(알림 폭탄 방지)
        done_rec |= {p["id"] for p in picks}
        done_appr |= set(appr)
    sent = 0
    learn, learn_acts, learn_p = [], [], []
    for p in picks:
        if p["id"] in done_rec or p.get("status") != "active":
            continue
        if p["method"] in LEARN:
            g = gate.get(p["id"])
            if g is None:
                continue
            done_rec.add(p["id"])
            fg = (p.get("features") or {}).get("focus")
            if p["method"] == "theme_lead" and g["r"] != "fail" and recent(p["recAt"], 3):
                # 테마 대장주(학습용): 그 테마에서 그날 가장 많이 오른 종목 — 후발주와 같이 알림(12/18 사용자 요청)
                cur, rp = p.get("currency"), p.get("recPrice")
                pc = lambda v: f" ({(v / rp - 1) * 100:+.1f}%)" if v and rp else ""   # noqa: E731
                lines = [f"기록가 {px(rp, cur)} · 테마 {p.get('theme') or ''}",
                         (p.get("reasons") or ["", "", ""])[2][:90],
                         rule_line(p, px, pc),
                         "대장주 후보(학습용, 정식 추천 아님) — 이미 많이 오른 뒤라 추격 매수는 위험"]
                if send(f"[테마 대장주/{p.get('theme') or ''}] {p['name']}", "\n".join(lines), ["crown"], 3,
                        ticker=p["ticker"], name=p["name"]):
                    sent += 1
                continue
            if p["method"] == "theme_cand" and fg and g["r"] != "fail" and recent(p["recAt"], 3):
                # 집중 테마(소프트웨어·보안·로봇) 후보는 묶음 대신 한 건씩 바로
                cur, rp = p.get("currency"), p.get("recPrice")
                pc = lambda v: f" ({(v / rp - 1) * 100:+.1f}%)" if v and rp else ""   # noqa: E731
                lines = [f"추천가 {px(rp, cur)} · 테마 {p.get('theme') or ''}",
                         rule_line(p, px, pc),
                         (p.get("reasons") or ["", ""])[1][:90]]
                if g["r"] == "warn" and g.get("why"):
                    lines.append("주의: " + g["why"][0])
                ld = leader_of(p.get("theme"))
                if ld:
                    lines.append(ld)
                lines.append("학습용 후보(정식 추천 아님) — 테마주는 변동이 커서 손절을 짧게")
                if send(f"[집중 테마/{fg}] {p['name']}", "\n".join(lines), ["dart"], 4, ticker=p["ticker"], name=p["name"]):
                    sent += 1
                continue
            if is_kr_breakout(p) and g["r"] != "fail" and recent(p["recAt"], 3):
                # 한국 차트 돌파: 비중을 싣는 신호라 묶음이 아니라 바로 한 건씩(효과는 추천 시점에 사야 남음)
                cur, rp = p.get("currency"), p.get("recPrice")
                wt = (load_json(DATA / "rule_sim.json", {}).get("pickW") or {}).get(p["id"]) or BREAKOUT_W
                pc = lambda v: f" ({(v / rp - 1) * 100:+.1f}%)" if v and rp else ""   # noqa: E731
                lines = [f"추천가 {px(rp, cur)} · 권장 비중 {wt:.1f}배",
                         f"손절 {px(p.get('stop'), cur)}{pc(p.get('stop'))} · 1차 목표 {px(p.get('target'), cur)}{pc(p.get('target'))}"]
                if g["r"] == "warn" and g.get("why"):
                    lines.append("주의: " + g["why"][0])
                lines.append("20일 고점 돌파 — 10년 재현에서 한국 방식 중 가장 나음(확정 아님). 추천 시점에 사야 효과, 다음 날 사면 거의 없음")
                if send(f"[돌파/매수] {p['name']}", "\n".join(lines), ["chart_with_upwards_trend"], 4,
                        ticker=p["ticker"], name=p["name"]):
                    sent += 1
                continue
            if g["r"] != "fail" and recent(p["recAt"], 6):
                cur = p.get("currency")
                learn_p.append(p)
                if len(learn_acts) < 3:
                    learn_acts += name_button(p["ticker"], p["name"])
                learn.append(f"{'⚠ ' if g['r'] == 'warn' else ''}{p['name']}({LEARN[p['method']]}) "
                             f"{px(p.get('recPrice'), cur)} · 손절 {px(p.get('stop'), cur)}")
            continue
        if p["method"] not in MAIN:
            continue
        g = gate.get(p["id"])
        if g is None:
            continue   # 점검 전이면 다음 번에
        done_rec.add(p["id"])
        if g["r"] == "fail" or not recent(p["recAt"], 6):
            continue
        cur = p.get("currency")
        rp, sp, tp = p.get("recPrice"), p.get("stop"), p.get("target")
        pct = lambda v: f" ({(v / rp - 1) * 100:+.1f}%)" if v and rp else ""   # noqa: E731
        rsj = load_json(DATA / "rule_sim.json", {})
        wt = (rsj.get("weights") or {}).get(p["method"])
        q = (p.get("features") or {}).get("quality")
        if wt and q:   # 신호 품질 반영(좋음 ×1.2 / 보통 ×0.8)
            wt = min(1.5, max(0.5, round(wt * (GOOD_W if q["good"] else WEAK_W), 1)))
        lines = [f"추천가 {px(rp, cur)}" + (f" · 권장 비중 {wt:.1f}배" if wt else "")
                 + ((" · 좋은 신호" if q["good"] else " · 보통 신호") if q else ""),
                 (rule_line(p, px, pct) if p.get("rule") == "v3" else f"손절 {px(sp, cur)}{pct(sp)} · 1차 목표 {px(tp, cur)}{pct(tp)}")]
        if g["r"] == "warn" and g["why"]:
            lines.append("주의: " + g["why"][0])
        if p["method"] == "theme" and (ld := leader_of(p.get("theme"))):
            lines.append(ld)
        lines.append("Claude 검토 대기(보통 1시간 안) — 승인 알림을 보고 사도 늦지 않으면 그게 더 안전해요")
        if send(f"[{MAIN[p['method']]}/매수] {p['name']}", "\n".join(lines), ["green_circle"], 4,
                ticker=p["ticker"], name=p["name"]):
            sent += 1
    if learn:
        msg = "\n".join(learn[:12]) + (f"\n외 {len(learn) - 12}개" if len(learn) > 12 else "") \
              + "\n학습용 후보 — 매수 추천 아님, Claude 승인 대상 아님(자동 점검만 통과)"
        one = learn_p[0] if len(learn_p) == 1 else {}   # 한 종목이면 알림을 누르면 바로 그 분석창
        if send(f"[학습용 후보/참고] {len(learn)}개", msg, ["blue_book"], 2, learn_acts,
                ticker=one.get("ticker"), name=one.get("name")):
            sent += 1
    byid = {p["id"]: p for p in picks}
    for pid, a in appr.items():
        if pid in done_appr:
            continue
        done_appr.add(pid)
        p = byid.get(pid)
        if not p or not recent(p["recAt"], 24):
            continue
        ok = a["v"] == "승인"
        cur = p.get("currency")
        rp, lp = p.get("recPrice"), p.get("lastPrice")
        line1 = f"{px(lp, cur)}" + (f" (추천가 대비 {(lp / rp - 1) * 100:+.1f}%)" if lp and rp else "")
        msg = f"{line1}\n{a['why']}"
        if send(f"[{'승인/매수 가능' if ok else '보류/매수 보류'}] {p['name']}", msg,
                ["white_check_mark" if ok else "no_entry"], 4 if ok else 3, ticker=p["ticker"], name=p["name"]):
            sent += 1
    save_json(STATE, {"rec": sorted(done_rec), "appr": sorted(done_appr)})
    print(f"[recnotify] {sent}건 발송")


if __name__ == "__main__":
    import sys
    main(init="--init" in sys.argv)
