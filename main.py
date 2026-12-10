import os
import subprocess
import sys
import time
import requests
from common import load_state, save_state, reset_fetch_failures, get_fetch_failures
from notices import process_notices
from events import process_events

# ============================================================
# 메인 실행 엔진 (연속 감시 & 자가 릴레이 모드)
# ============================================================

def sync_latest_state_from_remote():
    """
    실행 시작 시 원격(origin/main)의 최신 last_seen.json을 강제로 fetch & checkout합니다.
    이전 액션 러너가 직전에 푸시한 상태가 깃허브 액션 checkout 캐시에 아직 안 잡혔더라도,
    무조건 원격 최신 상태를 강제로 덮어써서 중복 발송을 100% 방지합니다.
    """
    try:
        print("[동기화] 원격 저장소(origin/main)의 최신 상태 파일을 확인합니다...")
        subprocess.run(["git", "fetch", "origin", "main"], capture_output=True, text=True, timeout=15)
        res = subprocess.run(["git", "checkout", "origin/main", "--", "last_seen.json"], capture_output=True, text=True, timeout=15)
        if res.returncode == 0:
            print("[동기화 완료] origin/main의 최신 상태 파일(last_seen.json) 동기화 완료")
    except Exception as e:
        print(f"[동기화 건너뜀] {e}")


def push_state_to_remote():
    """
    공지나 이벤트 발송 후 즉시 원격지(GitHub)에 상태를 커밋&푸시합니다.
    이를 통해 다음 액션이 이전 상태를 읽고 중복 발송하는 현상을 원천 방지합니다.
    """
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain", "last_seen.json"],
            capture_output=True,
            text=True,
        )
        if "last_seen.json" in res.stdout:
            print("[동기화] 새 상태를 원격 저장소에 즉시 푸시합니다...")
            subprocess.run(["git", "config", "user.name", "github-actions[bot]"], check=True)
            subprocess.run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"], check=True)
            subprocess.run(["git", "add", "last_seen.json"], check=True)
            subprocess.run(["git", "commit", "-m", "Update Gersang watcher state"], check=True)

            for attempt in range(3):
                subprocess.run(["git", "pull", "--rebase", "origin", "main"], capture_output=True, text=True)
                push = subprocess.run(["git", "push", "origin", "HEAD:main"], capture_output=True, text=True)
                if push.returncode == 0:
                    print("[동기화 완료] 상태 파일 원격 푸시 성공 (중복 발송 방지 완료)")
                    return True
                time.sleep(2)
            print("[동기화 경고] 원격 푸시 3회 실패, check.yml 후속 스텝에서 재시도")
    except Exception as e:
        print(f"[동기화 예외] {e}")
    return False


def run_check_cycle(cycle_index, total_cycles):
    print(f"\n--- [체크 {cycle_index}/{total_cycles}] {time.strftime('%Y-%m-%d %H:%M:%S')} ---")
    reset_fetch_failures()
    state = load_state()
    changed = False

    # 공지 확인
    if process_notices(state):
        changed = True

    # 공지 1~2페이지 모두 연속 접속 실패(IP 차단/타임아웃) 시 이벤트 확인을 생략하고 즉시 새 IP 러너로 전환
    if get_fetch_failures() >= 2:
        print("[Fail-Fast] 현재 러너 IP에서 거상 홈페이지 연속 접속 실패 감지! 즉시 새 IP 러너로 전환합니다.")
        return changed, True

    # 이벤트 확인
    if process_events(state):
        changed = True

    # 상태 변경 시 즉시 로컬 파일 갱신 및 원격 푸시
    if changed:
        save_state(state)
        print("상태 파일 갱신 완료")
        push_state_to_remote()
    else:
        print("신규 등록 항목 없음")

    return changed, False


def trigger_next_relay():
    """
    깃허브 액션이 게으른 자체 cron 스케줄러 때문에 멈추지 않도록,
    작업 종료 직전 깃허브 API를 호출하여 다음 액션을 즉시 깨우는 자가 릴레이 함수입니다.
    일시적인 깃허브 API 장애(HTTP 500, 502, 일시적 타임아웃 등)에도 릴레이가 끊기지 않도록
    최대 10회 재시도합니다.
    """
    token = os.environ.get("GH_PAT")
    if not token:
        print("\n[자가 릴레이] GH_PAT 환경변수가 설정되지 않아 대기합니다.")
        return False

    repo = os.environ.get("GITHUB_REPOSITORY", "AdultFakeMonk/GDB")
    workflow_id = "337555667"
    url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_id}/dispatches"
    
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": "Gersang-Self-Relay",
    }
    data = {"ref": "main"}
    
    # 직전 푸시가 깃허브 캐시에 전파될 수 있도록 5초간 대기 후 다음 릴레이 예약
    time.sleep(5)

    # 이미 대기 중인(queued) 워크플로(cron 등으로 등록된 것)가 있는지 확인하여 불필요한 중복 큐잉 방지
    try:
        runs_url = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow_id}/runs?status=queued"
        r_queued = requests.get(runs_url, headers=headers, timeout=10)
        if r_queued.status_code == 200 and r_queued.json().get("total_count", 0) > 0:
            print("[자가 릴레이] 이미 대기 중인(queued) 워크플로가 있어 중복 예약을 건너뜁니다.")
            return True
    except Exception as e:
        print(f"[자가 릴레이 확인 건너뜀] {e}")

    for attempt in range(1, 11):
        try:
            print(f"\n[자가 릴레이] 다음 실행 예약 시도 ({attempt}/10)...")
            res = requests.post(url, headers=headers, json=data, timeout=15)
            if res.status_code in (200, 204):
                print("다음 릴레이 예약 성공! (24시간 무중단 연속 감시 유지)")
                return True
            print(f"릴레이 응답: HTTP {res.status_code} ({res.text})")
        except Exception as e:
            print(f"릴레이 호출 예외 발생: {e}")

        wait_sec = min(5 * attempt, 30)
        print(f"{wait_sec}초 후 재시도합니다...")
        time.sleep(wait_sec)

    print("[자가 릴레이 경고] 10회 재시도 모두 실패")
    return False


def main():
    # 깃허브 액션 1회 실행 당 반복 횟수 및 간격 (기본 3회 / 180초 = 약 9분 상주)
    cycles = int(os.environ.get("RUN_CYCLES", "3"))
    delay_seconds = int(os.environ.get("CYCLE_DELAY_SECONDS", "180"))

    print("==================================================")
    print("거상 공지/이벤트 24시간 자가 릴레이 모니터링 시작")
    print(f"설정: 총 {cycles}회 반복 감시, 체크 간격 {delay_seconds}초 (총 약 {int(cycles * delay_seconds / 60)}분 상주)")
    print("==================================================")

    # 실행 전 원격 저장소 최신 상태 강제 동기화 (오래된 캐시 체크아웃으로 인한 중복 발송 방지)
    sync_latest_state_from_remote()

    for i in range(1, cycles + 1):
        _, should_rotate_ip = run_check_cycle(i, cycles)

        if should_rotate_ip:
            print("\n[IP 교체] 15초 대기 후 새 러너(새 IP)를 즉시 호출하고 현재 작업을 종료합니다...")
            time.sleep(15)
            break

        # 마지막 주기가 아니면 다음 주기까지 대기
        if i < cycles:
            print(f"\n다음 체크까지 {delay_seconds}초 대기합니다...")
            time.sleep(delay_seconds)

    # 모든 주기를 마치고 상태가 완전히 반영된 후 다음 릴레이 호출
    trigger_next_relay()

    print("\n==================================================")
    print("이번 모니터링 작업을 성공적으로 마쳤습니다.")
    print("==================================================")
    return 0


if __name__ == "__main__":
    sys.exit(main())
