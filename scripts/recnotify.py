"""새 추천·승인 결과 폰 알림(ntfy).

- 새 주 추천(종합·테마·투자자)이 자동 점검에서 제외되지 않으면 바로 알림 → 추천 가격 근처에서 살 수 있게.
- Claude가 승인/보류하면 한 번 더 알림(최근 24시간 추천만).
학습용 후보(차트·전략·스윙·테마 후보)는 매수 추천이 아니라서 알리지 않는다.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import requests

from common import DATA, load_json, now_kst, save_json
from notify import TOPIC

STATE = DATA / "rec_notified.json"
MAIN = {"combined": "종합", "theme": "이슈 테마", "investor": "투자자"}
URL = "https://ccogun.github.io/stock-picks/"


def px(v, cur):
    if v is None:
        return "–"
    return f"{v:,.0f}원" if cur == "KRW" else f"${v:,.2f}"


def send(title, msg, tags, pr=4):
    try:
        r = requests.post("https://ntfy.sh/", json={"topic": TOPIC, "title": title, "message": msg,
                                                    "tags": tags, "priority": pr, "click": URL}, timeout=15)
        return r.ok
    except Exception as e:  # noqa: BLE001
        print("[recnotify] 오류", e)
        return False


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
    for p in picks:
        if p["method"] not in MAIN or p["id"] in done_rec or p.get("status") != "active":
            continue
        g = gate.get(p["id"])
        if g is None:
            continue   # 점검 전이면 다음 번에
        done_rec.add(p["id"])
        if g["r"] == "fail" or not recent(p["recAt"], 6):
            continue
        cur = p.get("currency")
        warn = (" · 주의: " + g["why"][0]) if g["r"] == "warn" and g["why"] else ""
        msg = (f"추천가 {px(p.get('recPrice'), cur)} · 손절 {px(p.get('stop'), cur)} · 1차 목표 {px(p.get('target'), cur)}"
               f"{warn}\nClaude 검토 대기(보통 1시간 안) — 승인 알림을 보고 사도 늦지 않으면 그게 더 안전해요.")
        if send(f"🆕 새 추천({MAIN[p['method']]}) {p['name']}", msg, ["new"]):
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
        msg = f"{a['why']}\n추천가 {px(p.get('recPrice'), cur)} · 현재 {px(p.get('lastPrice'), cur)}"
        if send(f"{'✅ 승인' if ok else '⛔ 보류'}: {p['name']}", msg, ["white_check_mark" if ok else "no_entry"], 4 if ok else 3):
            sent += 1
    save_json(STATE, {"rec": sorted(done_rec), "appr": sorted(done_appr)})
    print(f"[recnotify] {sent}건 발송")


if __name__ == "__main__":
    import sys
    main(init="--init" in sys.argv)
