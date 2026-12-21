import json
import os
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
import urllib3


urllib3.disable_warnings(
    urllib3.exceptions.InsecureRequestWarning
)


# ============================================================
# 기본 설정
# ============================================================

NOTICE_URL = (
    "https://www.gersang.co.kr/"
    "news/notice.gs?GSbid=1001"
)

NOTICE_PAGE_URL = (
    "https://www.gersang.co.kr/"
    "news/notice.gs?GSbid=1001&page={page}"
)

EVENT_URL = (
    "https://www.gersang.co.kr/"
    "news/event.gs"
)

STATE_FILE = Path("last_seen.json")


NOTICE_WEBHOOK_URL = os.environ.get(
    "DISCORD_NOTICE_WEBHOOK_URL",
    "",
).strip()

EVENT_WEBHOOK_URL = os.environ.get(
    "DISCORD_EVENT_WEBHOOK_URL",
    "",
).strip()

MAX_SEND_PER_RUN = int(
    os.environ.get(
        "MAX_SEND_PER_RUN",
        "5",
    )
)



# HTTP 헤더
# ============================================================

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/140.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;"
        "q=0.9,image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": (
        "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7"
    ),
    "Referer": (
        "https://www.gersang.co.kr/"
    ),
}


# 거상 홈페이지 가져오기
# ============================================================

CONSECUTIVE_FETCH_FAILURES = 0


def reset_fetch_failures():
    global CONSECUTIVE_FETCH_FAILURES
    CONSECUTIVE_FETCH_FAILURES = 0


def get_fetch_failures():
    return CONSECUTIVE_FETCH_FAILURES


def fetch_html(url, max_retries=2, timeout=10):
    global CONSECUTIVE_FETCH_FAILURES
    last_error = None

    for attempt in range(max_retries):
        try:
            response = requests.get(
                url,
                headers=HEADERS,
                timeout=timeout,
                verify=False,
            )

            response.raise_for_status()

            if (
                not response.encoding
                or response.encoding.lower()
                == "iso-8859-1"
            ):
                response.encoding = (
                    response.apparent_encoding
                    or "utf-8"
                )

            CONSECUTIVE_FETCH_FAILURES = 0

            print(
                f"페이지 접속 성공: {url} "
                f"(HTTP {response.status_code}, "
                f"{len(response.text)} bytes)"
            )

            return response.text

        except requests.RequestException as e:
            last_error = e

            print(
                f"접속 실패 "
                f"({attempt + 1}/{max_retries}): {e}"
            )

            if attempt < max_retries - 1:
                wait_seconds = 3

                print(
                    f"{wait_seconds}초 후 "
                    "다시 시도합니다."
                )

                time.sleep(
                    wait_seconds
                )

    CONSECUTIVE_FETCH_FAILURES += 1
    raise last_error



# ============================================================

def normalize_image_url(
    image_url,
    base_url,
):
    if not image_url:
        return None

    image_url = image_url.strip()

    if not image_url:
        return None

    if image_url.lower().startswith(
        "data:"
    ):
        return None

    if image_url.lower().startswith(
        "javascript:"
    ):
        return None

    if image_url.startswith("//"):
        image_url = (
            "https:"
            + image_url
        )

    full_url = urljoin(
        base_url,
        image_url,
    )

    parsed = urlparse(
        full_url
    )

    if parsed.scheme not in {
        "http",
        "https",
    }:
        return None

    return full_url



# ============================================================

def load_state():
    default = {
        "notice_last_id": None,
        "notice_seen_ids": [],
        "event_seen_urls": [],
    }

    if not STATE_FILE.exists():
        return default

    try:
        data = json.loads(
            STATE_FILE.read_text(
                encoding="utf-8"
            )
        )

        raw_seen_ids = data.get(
            "notice_seen_ids",
            [],
        )
        seen_ids = []
        for x in raw_seen_ids:
            try:
                seen_ids.append(int(x))
            except Exception:
                continue

        return {
            "notice_last_id": data.get(
                "notice_last_id"
            ),
            "notice_seen_ids": seen_ids,
            "event_seen_urls": list(
                data.get(
                    "event_seen_urls",
                    [],
                )
            ),
        }

    except Exception as e:
        print(
            f"상태 파일 읽기 실패: {e}"
        )

        return default


def save_state(state):
    STATE_FILE.write_text(
        json.dumps(
            state,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


