"""정책 관심목록(docs/data/policy_watch.json) 알림 — 새 정책이 올라오면 한 번, 일정 3일 전·당일에 한 번씩.
상태: docs/data/policy_notified.json. 앱의 '테마' 탭 위쪽 '정책 관심목록'과 같은 내용."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import DATA, load_json, now_kst, save_json  # noqa: E402
from notify import post  # noqa: E402

STATE = DATA / "policy_notified.json"


def main(init=False) -> None:
    pw = load_json(DATA / "policy_watch.json", {}).get("items", [])
    st = load_json(STATE, {"sent": []})
    done = set(st["sent"])
    today = now_kst().date()
    if not (7 <= now_kst().hour <= 21):   # 밤에는 보내지 않음
        return
    sent = 0
    for it in pw:
        if it.get("until") and it["until"] < today.isoformat():
            continue
        names = ", ".join(x["n"] for x in it.get("tickers", [])[:5])
        k = "new|" + it["id"]
        if k not in done:
            done.add(k)
            if not init:
                nxt = next((d for d in sorted(it.get("dates", []), key=lambda d: d["date"]) if d["date"] >= today.isoformat()), None)
                msg = it.get("what", "") + (f"\n다음 일정: {nxt['date']} {nxt['event']}" if nxt else "") + \
                      (f"\n관련: {names}" if names else "") + "\n지켜볼 일정 — 매수 신호 아님"
                if post(None, None, f"[정책/관심목록 추가] {it['title']}", msg, ["classical_building"], 3):
                    sent += 1
        for d in it.get("dates", []):
            try:
                dd = date.fromisoformat(d["date"])
            except ValueError:
                continue
            left = (dd - today).days
            for tag, cond in (("d3", 0 < left <= 3), ("d0", left == 0)):
                k = f"{tag}|{it['id']}|{d['date']}"
                if not cond or k in done:
                    continue
                done.add(k)
                if init:
                    continue
                when = "오늘" if left == 0 else f"D-{left} ({d['date']})"
                msg = f"{d['event']}\n" + (f"관련: {names}\n" if names else "") + (it.get("signal", "")[:160])
                if post(None, None, f"[정책 일정/{when}] {it['title']}", msg, ["calendar"], 3):
                    sent += 1
    save_json(STATE, {"sent": sorted(done)})
    if sent:
        print(f"[policy] {sent}건 발송")


if __name__ == "__main__":
    main(init="--init" in sys.argv)
