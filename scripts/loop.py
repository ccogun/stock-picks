"""장중 상주 실행기.

GitHub의 예약 실행(cron)은 바쁠 때 몇 시간씩 건너뛰어서, 장중 스캔·10분 알림이 빠지는 일이 잦다.
그래서 한 번 시작되면 최대 5시간 40분 동안 직접 시간을 재며
  - 10분마다: 시세·가격 알림·내 종목 대응·폰 알림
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


def quick():
    sync()
    for s in ("quotes", "alerts", "holdings", "notify"):
        sh(f"python scripts/{s}.py || echo '{s} 실패'")
    commit("docs/data/alerts.json docs/data/holdings_state.json docs/data/quotes.json",
           f"data: 알림 확인 {stamp('%m-%d %H:%M')}")


def scan():
    sync()
    sh("python scripts/run.py --markets auto || echo 'scan 실패'")
    sh("python scripts/review.py || echo 'review 실패'")
    sh("python scripts/heatmap.py || echo 'heatmap 실패'")
    sh("python scripts/profiles.py || echo 'profiles 실패'")
    commit("docs/data", f"data: {stamp('%Y-%m-%d %H:%M')} 갱신")


def main():
    last_scan = 0.0
    while time.time() - START < LIMIT:
        now = now_kst()
        if is_open(now):
            due = time.time() - last_scan > 40 * 60 and (20 <= now.minute < 35 or last_scan == 0)
            if due:
                scan()
                last_scan = time.time()
            quick()
        elif not opens_within(1):
            print("장이 1시간 안에 열리지 않음 → 종료", flush=True)
            return False
        # 다음 10분 경계까지 대기
        time.sleep(max(30, 600 - (time.time() % 600)))
    return opens_within(12)


if __name__ == "__main__":
    again = main()
    if again and os.environ.get("GH_TOKEN"):
        sh("gh workflow run market-loop.yml --ref main")
