"""Claude 승인 기록: python scripts/approve.py <추천id> 승인|보류 "이유 한 줄"

예약 작업이 주 추천(종합·테마·투자자)을 뉴스·공시로 확인한 뒤 남긴다. picks.json 은 건드리지 않는다.
"""
import sys

from common import DATA, load_json, now_kst, save_json

OUT = DATA / "approvals.json"

if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[2] not in ("승인", "보류"):
        sys.exit('사용법: approve.py <id> 승인|보류 "이유"')
    pid, v, why = sys.argv[1], sys.argv[2], " ".join(sys.argv[3:])
    ids = {p["id"] for p in load_json(DATA / "picks.json", {}).get("picks", [])}
    if pid not in ids:
        sys.exit(f"없는 추천 id: {pid}")
    a = load_json(OUT, {"items": {}})
    a.setdefault("items", {})[pid] = {"v": v, "why": why[:200], "at": now_kst().isoformat(timespec="minutes")}
    save_json(OUT, a)
    print(f"[approve] {pid} → {v}: {why}")
