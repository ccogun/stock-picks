"""장중 상주 실행기.

GitHub의 예약 실행(cron)은 바쁠 때 몇 시간씩 건너뛰어서, 장중 스캔·10분 알림이 빠지는 일이 잦다.
그래서 한 번 시작되면 최대 5시간 40분 동안 직접 시간을 재며
  - 2분마다: 내 종목 대응·가격 알림 확인 → 바뀌면 즉시 폰 알림(바로 기록)
  - 10분마다: 진행 중 추천 전체 시세 갱신·기록
  - 1시간마다(매시 20~35분): 추천 스캔·복기·히트맵·종목 소개
를 돌리고, 끝날 때 장이 곧 열려 있으면 자기 자신을 다시 실행시킨다(이어달리기).
주말처럼 오래 닫혀 있으면 멈추고, 예약 실행이나 Claude 예약 작업이 다시 깨운다.
"""
import os
import subprocess
import sys
import time
from datetime import timedelta

sys.path.insert(0, os.path.dirname(__file__))
from common import now_kst, session_phase  # noqa: E402

LIMIT = 5 * 3600 + 40 * 60
START = time.time()


def is_open(dt):
    return any(session_phase(r, dt) != "closed" for r in ("KR", "US"))


def opens_within(hours):
    now = now_kst()
    return any(is_open(now + timedelta(minutes=m)) for m in range(0, int(hours * 60) + 1, 10))


def sh(cmd):
    print("+", cmd, flush=True)
    return subprocess.run(cmd, shell=True).returncode


def sync():
    sh("git pull -q --rebase --autostash -X theirs || git rebase --abort || true")


def commit(paths, msg):
    sh(f"git add {paths}")
    if subprocess.run("git diff --cached --quiet", shell=True).returncode == 0:
        return
    sh(f'git commit -qm "{msg}"')
    for _ in range(5):
        if sh("git pull -q --rebase -X theirs && git push -q") == 0:
            return
        time.sleep(7)


def stamp(fmt):
    return now_kst().strftime(fmt)


def alert_keys():
    import json
    try:
        a = json.load(open("docs/data/alerts.json", encoding="utf-8")).get("alerts", [])
    except Exception:  # noqa: BLE001
        return set()
    return {(x.get("id"), bool(x.get("active")), x.get("hitAt")) for x in a}


def publish_live():
    """시세를 'live' 브랜치에 바로 올린다(화면 배포를 거치지 않아 1~2분 안에 앱에 보임).
    매번 부모 없는 커밋 1개로 브랜치를 덮어써서 기록이 쌓이지 않게 한다."""
    import base64
    import json
    files = {}
    for name in ("quotes.json", "holdings_state.json", "alerts.json", "notify_log.json"):   # 시세·판단·알림·보낸 알림 기록
        try:
            files[name] = open(f"docs/data/{name}", encoding="utf-8").read()
        except Exception:  # noqa: BLE001
            pass
    if "quotes.json" not in files:
        return

    def api(args, data=None):
        r = subprocess.run(["gh", "api", *args, "--input", "-"], input=json.dumps(data or {}),
                           capture_output=True, text=True)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None

    repo = os.environ.get("GITHUB_REPOSITORY", "ccogun/stock-picks")
    entries = []
    for name, content in files.items():
        blob = api(["-X", "POST", f"repos/{repo}/git/blobs"],
                   {"content": base64.b64encode(content.encode()).decode(), "encoding": "base64"})
        if blob:
            entries.append({"path": name, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    if not entries:
        return
    tree = api(["-X", "POST", f"repos/{repo}/git/trees"], {"tree": entries})
    commit = tree and api(["-X", "POST", f"repos/{repo}/git/commits"],
                          {"message": "live quotes", "tree": tree["sha"], "parents": []})
    if not commit:
        return
    if not api(["-X", "PATCH", f"repos/{repo}/git/refs/heads/live"], {"sha": commit["sha"], "force": True}):
        api(["-X", "POST", f"repos/{repo}/git/refs"], {"ref": "refs/heads/live", "sha": commit["sha"]})


def quick(full):
    # 시세는 매 확인(2분)마다 받아 live 브랜치로 바로 올림 → 앱이 1분마다 읽어 감
    sh("python scripts/quotes.py || echo 'quotes 실패'")
    if full:
        sync()
        sh("python scripts/recnotify.py || echo 'recnotify 실패'")   # Claude 승인/보류 알림
        sh("python scripts/policynotify.py || echo 'policynotify 실패'")   # 정책 관심목록 일정 알림
    if not full:   # 매 확인마다 앱에서 바꾼 내 매수 목록(매도·삭제 포함)을 최신으로
        sh("git fetch -q origin main && git checkout origin/main -- docs/data/holdings.json || true")
    before = alert_keys()
    for s in ("alerts", "holdings", "notify"):
        sh(f"python scripts/{s}.py || echo '{s} 실패'")
    publish_live()   # 판단·알림까지 끝난 뒤 한 번 더(앱 '대응 방향'이 폰 알림과 같도록)
    if full or alert_keys() != before:   # 새 알림이 생겼을 때만 바로 기록
        commit("docs/data/alerts.json docs/data/holdings_state.json docs/data/quotes.json docs/data/rec_notified.json docs/data/notify_log.json docs/data/policy_notified.json",
               f"data: 알림 확인 {stamp('%m-%d %H:%M')}")


def scan():
    sync()
    sh("python scripts/run.py --markets auto || echo 'scan 실패'")
    sh("python scripts/gate.py || echo 'gate 실패'")
    sh("python scripts/review.py || echo 'review 실패'")
    sh("python scripts/rule_sim.py || echo 'rule_sim 실패'")
    sh("python scripts/heatmap.py || echo 'heatmap 실패'")
    sh("python scripts/profiles.py || echo 'profiles 실패'")
    sh("python scripts/missed.py || echo 'missed 실패'")   # 장 마감 뒤 놓친 종목 점검
    sh("python scripts/index_signal.py || echo 'index_signal 실패'")   # 장 마감 뒤 지수 신호(바뀐 날만 알림)
    commit("docs/data", f"data: {stamp('%Y-%m-%d %H:%M')} 갱신")
    # 새 추천 알림은 자료를 올린 뒤에 보낸다(알림을 눌렀을 때 화면에 자료가 있도록)
    sh("python scripts/recnotify.py || echo 'recnotify 실패'")
    sh("python scripts/policynotify.py || echo 'policynotify 실패'")
    commit("docs/data/rec_notified.json docs/data/notify_log.json docs/data/policy_notified.json", "data: 새 추천 알림 기록")


def main():
    last_scan = 0.0
    last_full = 0.0
    while time.time() - START < LIMIT:
        now = now_kst()
        if is_open(now):
            due = time.time() - last_scan > 40 * 60 and (20 <= now.minute < 35 or last_scan == 0)
            if due:
                scan()
                last_scan = time.time()
            full = time.time() - last_full >= 9.5 * 60
            quick(full)
            if full:
                last_full = time.time()
        elif not opens_within(1):
            print("장이 1시간 안에 열리지 않음 → 종료", flush=True)
            return False
        # 장중엔 다음 2분 경계까지, 닫혀 있으면 10분 경계까지 대기
        step = 120 if is_open(now_kst()) else 600
        time.sleep(max(20, step - (time.time() % step)))
    return opens_within(12)


if __name__ == "__main__":
    again = main()
    if again and os.environ.get("GH_TOKEN"):
        sh("gh workflow run market-loop.yml --ref main")
