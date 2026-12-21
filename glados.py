import os
import sys
import time
from typing import Any

import requests
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


CHECKIN_PAGE = "https://glados.cloud/console/checkin"
PUSHPLUS_URL = "https://www.pushplus.plus/send"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


def read_cookies() -> list[str]:
    """Read full Cookie headers separated by '&' or a line break."""
    raw = os.getenv("GLADOS_COOKIE", "")
    cookies: list[str] = []
    for item in raw.replace("\r", "\n").split("&"):
        cookies.extend(part.strip() for part in item.split("\n") if part.strip())
    return cookies


def browser_cookies(cookie_header: str) -> list[dict[str, Any]]:
    """Convert a Cookie header into cookies for glados.cloud."""
    result: list[dict[str, Any]] = []
    for part in cookie_header.split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name and value:
            result.append({
                "name": name,
                "value": value,
                "domain": "glados.cloud",
                "path": "/",
                "secure": True,
            })
    return result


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


def find_checkin_button(page: Any) -> tuple[Any | None, str]:
    buttons = page.locator("button")
    for index in range(buttons.count()):
        button = buttons.nth(index)
        try:
            text = " ".join(button.inner_text(timeout=1000).split())
        except PlaywrightTimeoutError:
            continue
        compact = text.lower().replace(" ", "")
        if "donefortoday" in compact or "今日已签到" in text or "已完成" in text:
            return button, "done"
        if "checkin" in compact or "签到" in text:
            return button, "checkin"
    return None, "missing"


def check_account(index: int, cookie: str, playwright: Any) -> tuple[bool, str]:
    parsed_cookies = browser_cookies(cookie)
    if not parsed_cookies:
        return False, f"账号{index} Cookie 格式为空或无法解析"

    browser = None
    context = None
    try:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(user_agent=USER_AGENT, locale="en-US")
        context.add_cookies(parsed_cookies)
        page = context.new_page()
        page.goto(CHECKIN_PAGE, wait_until="domcontentloaded", timeout=45_000)

        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            button, state = find_checkin_button(page)
            if state == "done":
                return True, f"账号{index} 今日已经签到"
            if state == "checkin" and button is not None:
                if button.is_enabled():
                    button.click(timeout=10_000)
                    done_deadline = time.monotonic() + 20
                    while time.monotonic() < done_deadline:
                        page.wait_for_timeout(1000)
                        _, after_state = find_checkin_button(page)
                        if after_state == "done":
                            return True, f"账号{index} 签到成功"
                    return False, f"账号{index} 点击签到后没有显示完成状态"
            page.wait_for_timeout(1000)

        return False, f"账号{index} 未通过网页验证，可能需要人工完成 Cloudflare Turnstile"
    except PlaywrightTimeoutError as error:
        return False, f"账号{index} 网页加载或操作超时：{error}"
    except Exception as error:
        return False, f"账号{index} 浏览器签到失败：{error}"
    finally:
        if context is not None:
            context.close()
        if browser is not None:
            browser.close()


def main() -> int:
    cookies = read_cookies()
    if not cookies:
        print("未获取到 COOKIE 变量 GLADOS_COOKIE")
        return 1

    pushplus_token = os.getenv("PUSHPLUS_TOKEN", "").strip()
    results: list[str] = []
    success_count = 0

    with sync_playwright() as playwright:
        for index, cookie in enumerate(cookies, start=1):
            ok, result = check_account(index, cookie, playwright)
            print(result)
            results.append(result)
            if ok:
                success_count += 1
            else:
                push_message(pushplus_token, f"GLaDOS 账号{index}签到失败", result)

    if pushplus_token and results:
        push_message(pushplus_token, "GLaDOS 签到结果", "\n".join(results))
    return 0 if success_count else 1


if __name__ == "__main__":
    sys.exit(main())
