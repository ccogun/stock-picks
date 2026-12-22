"""즉시 폰 알림(ntfy): alerts.json 에서 notified=false 인 항목을 ntfy 로 보내고 notified=true 로 표시.

폰에 ntfy 앱(무료)을 설치하고 아래 TOPIC 을 구독하면 알림이 온다.
※ 공개 저장소라 이 주제 이름은 누구나 볼 수 있다(보유 종목·매수가도 이미 공개). 바꾸려면 이 값과 앱 구독만 바꾸면 된다.
"""
from __future__ import annotations

import requests

from common import DATA, load_json, save_json

TOPIC = "sp-c2a50f24aa22f3fd"
FILE = DATA / "alerts.json"


APP = "https://ccogun.github.io/stock-picks/"


def name_button(ticker, name):
    """ntfy 안에서 종목명을 누르면 분석창: ntfy(안드로이드)는 본문 글자를 링크로 못 만들어서, 종목명 버튼으로 둔다.
    알림 자체를 누르면 ntfy 앱의 알림 내용 화면이 열린다(click 주소를 두지 않음)."""
    return [{"action": "view", "label": f"📊 {name or ticker}"[:40], "url": link(ticker), "clear": False}]


def link(ticker=None):
    """알림을 누르면 열 주소: 그 종목 분석창(종목이 없으면 앱 첫 화면)."""
    if not ticker:
        return APP
    from urllib.parse import quote
    return APP + "?s=" + quote(ticker)


# 알림 모양: 제목 "[성격/할 일] 종목명", 그림은 성격별 하나, 본문 1줄 가격(%) · 2줄부터 상세
CATS = [  # (행동에 들어 있는 말, 제목 구분, 그림(ntfy 태그), 우선순위)
    ("영웅문 감시가", "관리/영웅문 감시가 변경", "arrow_up", 4),
    ("전량 손절", "손절/전량 매도", "small_red_triangle_down", 5),
    ("절반 부분 손절", "1차 손절/절반 매도", "small_red_triangle_down", 5),
    ("본전 정리", "정리/전량 매도", "small_red_triangle_down", 5),
    ("남은 물량 정리", "익절 마무리/남은 물량 매도", "moneybag", 5),
    ("1/4 추가 익절", "익절/1/4 매도", "moneybag", 5),
    ("1차 익절 (절반)", "익절/절반 매도 +3%", "moneybag", 5),
    ("기간 만료 정리", "정리/기한 만료 매도", "hourglass", 5),
    ("절반 익절", "익절/절반 매도", "moneybag", 5),
    ("1/3 부분 익절", "익절/1/3 매도", "moneybag", 5),
    ("1차 익절 근접", "익절 근접/매도 준비", "moneybag", 4),
    ("경계", "경고/손절선 접근", "warning", 4),
    ("손절선을 매수가로", "관리/손절선 올리기", "arrow_up", 3),
    ("추적 손절", "보유/추적 손절", "white_check_mark", 3),
    ("보유", "보유/유지", "white_check_mark", 3),
]


def holding_card(a: dict) -> tuple[str, str, list, int]:
    """'이름 — 행동: 현재 X(+y%) · 상세 | 상세' → (제목, 본문, 태그, 우선순위)"""
    name = a.get("name", "")
    m = a.get("msg", "")
    head, _, rest = m.partition(": ")
    action = head.split(" — ", 1)[-1]
    label, tag, pr = "알림/확인", "bell", 3
    for key, lb, tg, p in CATS:
        if key in action:
            label, tag, pr = lb, tg, p
            break
    price, _, body = rest.partition(" · ")
    price = price.replace("현재 ", "").replace("(", " (")
    lines = [price] + [x.strip() for x in body.split(" | ") if x.strip()]
    if "보유 기한" in action:
        lines.append("보유 기한(5거래일) 지남 — 단기 추천이라 정리 시점을 함께 고려")
    return f"[{label}] {name}", "\n".join(lines), [tag], pr


def level_card(a: dict) -> tuple[str, str, list, int]:
    lv, last = a.get("level"), a.get("last")
    line1 = f"{lv} 도달" + (f" (현재 {last})" if last else "")
    return (f"[가격 도달/관심] {a.get('name')}", line1 + "\n" + (a.get("note") or ""), ["bell"], 5)


LOG = DATA / "notify_log.json"


def log_sent(ticker, name, title, msg, tags) -> str:
    """보낸 알림을 그대로 남김 → 앱 분석창에 같은 내용으로 보여줌(최근 400건)."""
    from common import now_kst
    j = load_json(LOG, {"items": []})
    now = now_kst()
    lid = now.strftime("%m%d%H%M%S") + str(len(j["items"]) % 100)
    j["items"].append({"id": lid, "t": ticker, "n": name, "title": title, "body": msg,
                       "tag": (tags or [""])[0], "at": now.isoformat(timespec="minutes")})
    j["items"] = j["items"][-400:]
    save_json(LOG, j)
    return lid


def post(ticker, name, title, msg, tags, pr, acts=None) -> bool:
    """ntfy로 보내고 기록. 알림을 누르면 앱의 그 종목 분석창이 열리고, 맨 위에 같은 알림 내용이 보인다."""
    lid = log_sent(ticker, name, title, msg, tags)
    url = link(ticker) + ("&" if ticker else "?") + "a=" + lid
    try:
        r = requests.post("https://ntfy.sh/", json={"topic": TOPIC, "title": title, "message": msg, "tags": tags,
                                                    "priority": pr, "click": url, **({"actions": acts} if acts else {})},
                          timeout=15)
        if not r.ok:
            print("[notify] 실패", r.status_code, r.text[:200])
        return r.ok
    except Exception as e:  # noqa: BLE001
        print("[notify] 오류", e)
        return False


def open_tickers() -> set | None:
    """보내기 직전 최신 내 종목 목록(저장소 main) — 체결 수집기·앱이 매도 처리한 종목엔 알림을 보내지 않기 위해.
    받지 못하면 None(그때는 그대로 보냄)."""
    import json
    import subprocess
    try:
        subprocess.run(["git", "fetch", "-q", "origin", "main"], timeout=20, check=True)
        raw = subprocess.run(["git", "show", "origin/main:docs/data/holdings.json"], timeout=10, check=True,
                             capture_output=True, text=True).stdout
        hj = json.loads(raw)
    except Exception as e:  # noqa: BLE001
        print("[notify] 최신 내 종목 확인 실패:", e)
        return None
    sold = {k for k, v in (hj.get("history") or {}).items() if v and v.get("sold")}
    return {h.get("ticker") for h in hj.get("items", []) if h.get("id") not in sold}


def main() -> None:
    j = load_json(FILE, {"alerts": []})
    sent = skipped = 0
    pending = [a for a in j.get("alerts", []) if a.get("hitAt") and not a.get("notified")]
    live = open_tickers() if any(a.get("kind") == "holding" for a in pending) else None
    for a in j.get("alerts", []):
        if not a.get("hitAt") or a.get("notified"):
            continue
        if a.get("kind") == "holding" and live is not None and a.get("ticker") not in live:
            a["notified"], a["notifiedBy"] = True, "skip-sold"   # 그 사이 매도·삭제됨 → 보내지 않음
            skipped += 1
            print(f"[notify] {a.get('name')}: 방금 매도·삭제돼 알림 생략")
            continue
        title, msg, tags, pr = holding_card(a) if a.get("kind") == "holding" else level_card(a)
        if post(a.get("ticker"), a.get("name"), title, msg, tags, pr):
            a["notified"], a["notifiedBy"] = True, "ntfy"
            sent += 1
    if sent or skipped:
        save_json(FILE, j)
    print(f"[notify] {sent}건 발송" + (f", 매도 확인돼 {skipped}건 생략" if skipped else ""))


if __name__ == "__main__":
    main()
