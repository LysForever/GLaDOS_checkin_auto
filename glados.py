import os
import sys
from typing import Any

import requests


CHECKIN_URL = "https://glados.rocks/api/user/checkin"
STATUS_URL = "https://glados.rocks/api/user/status"
PUSHPLUS_URL = "https://www.pushplus.plus/send"
COMMON_HEADERS = {
    "referer": "https://glados.rocks/console/checkin",
    "origin": "https://glados.rocks",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
}


def read_cookies() -> list[str]:
    """Read full Cookie headers separated by '&' or a line break."""
    raw = os.getenv("GLADOS_COOKIE", "")
    cookies: list[str] = []
    for item in raw.replace("\r", "\n").split("&"):
        cookies.extend(part.strip() for part in item.split("\n") if part.strip())
    return cookies


def response_json(response: requests.Response) -> dict[str, Any]:
    try:
        value = response.json()
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def push_message(token: str, title: str, content: str) -> None:
    if not token:
        return
    try:
        requests.get(
            PUSHPLUS_URL,
            params={"token": token, "title": title, "content": content},
            timeout=15,
        )
    except requests.RequestException as error:
        print(f"PushPlus 推送失败：{error}")


def check_account(index: int, cookie: str, session: requests.Session) -> tuple[bool, str]:
    headers = {
        **COMMON_HEADERS,
        "cookie": cookie,
        "content-type": "application/json;charset=UTF-8",
    }
    try:
        checkin = session.post(
            CHECKIN_URL,
            headers=headers,
            json={"token": "glados.one"},
            timeout=20,
        )
        state = session.get(
            STATUS_URL,
            headers={**COMMON_HEADERS, "cookie": cookie},
            timeout=20,
        )
    except requests.RequestException as error:
        return False, f"账号{index} 请求失败：{error}"

    state_body = response_json(state)
    data = state_body.get("data")
    if not isinstance(data, dict):
        message = state_body.get("message", f"HTTP {state.status_code}")
        return False, f"账号{index} Cookie 无效或已过期：{message}"

    email = str(data.get("email") or f"账号{index}")
    left_days = str(data.get("leftDays", "未知")).split(".")[0]
    checkin_body = response_json(checkin)
    message = checkin_body.get("message")
    if message is None:
        message = f"签到接口返回异常（HTTP {checkin.status_code}）"
    checkin_code = checkin_body.get("code")
    result = f"{email}----结果--{message}----剩余({left_days})天"
    if checkin_code not in (None, 0, "0"):
        return False, f"{email}----签到失败--{message}----剩余({left_days})天"
    return True, result


def main() -> int:
    cookies = read_cookies()
    if not cookies:
        print("未获取到 COOKIE 变量 GLADOS_COOKIE")
        return 1

    pushplus_token = os.getenv("PUSHPLUS_TOKEN", "").strip()
    results: list[str] = []
    valid_accounts = 0
    failed_accounts = 0

    with requests.Session() as session:
        for index, cookie in enumerate(cookies, start=1):
            ok, result = check_account(index, cookie, session)
            print(result)
            results.append(result)
            if ok:
                valid_accounts += 1
            else:
                failed_accounts += 1
                push_message(pushplus_token, f"GLaDOS 账号{index}签到失败", result)

    if pushplus_token and results:
        push_message(pushplus_token, "GLaDOS 签到结果", "\n".join(results))

    # One bad Cookie must not prevent the other accounts from being checked.
    # Fail the job only when no account completed successfully.
    if valid_accounts == 0 or failed_accounts == len(cookies):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
