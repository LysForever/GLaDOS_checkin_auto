import hashlib
import os
import sys
import time
from typing import Any

import requests
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

PAGE = "https://glados.cloud/console/checkin"
API_BASE = "https://glados.cloud/api"
PUSHPLUS_URL = "https://www.pushplus.plus/send"
CHECKIN_DEADLINE_SECONDS = 150
PAGE_LOAD_TIMEOUT_MS = 45_000
POLL_INTERVAL_MS = 500
TURNSTILE_WAIT_SECONDS = 90


def read_cookies() -> list[str]:
    """Read Cookie headers separated by '&' or a line break."""
    raw = os.getenv("GLADOS_COOKIE", "")
    return [
        part.strip()
        for item in raw.replace("\r", "\n").split("&")
        for part in item.split("\n")
        if part.strip()
    ]


def browser_cookies(cookie_header: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for part in cookie_header.split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name and value:
            result.append(
                {
                    "name": name,
                    "value": value,
                    "domain": "glados.cloud",
                    "path": "/",
                    "secure": True,
                }
            )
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
            text = " ".join(button.inner_text(timeout=1000).split()).lower()
        except PlaywrightTimeoutError:
            continue
        compact = text.replace(" ", "")
        if "donefortoday" in compact or "alreadychecked" in compact:
            return button, "done"
        if "checkin" in compact or "check-in" in text or "签到" in text:
            return button, "checkin"
    return None, "missing"


def click_turnstile(page: Any) -> bool:
    """Click the visible Cloudflare widget and let it issue its token."""
    for frame in page.frames:
        if "challenges.cloudflare.com" not in frame.url:
            continue
        try:
            checkbox = frame.get_by_role("checkbox")
            if checkbox.count() and checkbox.is_visible():
                checkbox.click(force=True, timeout=1500)
                return True
        except Exception:
            continue

    # Some Chromium versions expose only the iframe bounding box to the
    # parent page. The checkbox is about 28 px from the iframe's left edge.
    frames = page.locator('iframe[src*="challenges.cloudflare.com"]')
    for index in range(frames.count()):
        try:
            iframe = frames.nth(index)
            if iframe.is_visible():
                rect = iframe.bounding_box()
                if rect:
                    page.mouse.click(rect["x"] + 28, rect["y"] + rect["height"] / 2)
                    return True
        except Exception:
            continue
    return False


def render_turnstile(page: Any, sitekey: str, nonce: str) -> bool:
    """Render the same explicit Turnstile widget used by GLaDOS."""
    try:
        return bool(
            page.evaluate(
                """
                async ({sitekey, nonce}) => {
                    if (!window.turnstile) {
                        await new Promise((resolve, reject) => {
                            const script = document.createElement('script');
                            script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
                            script.async = true;
                            script.onload = resolve;
                            script.onerror = reject;
                            document.head.appendChild(script);
                            setTimeout(() => reject(new Error('Turnstile script load timeout')), 15000);
                        });
                    }
                    let host = document.getElementById('codex-turnstile-host');
                    if (!host) {
                        host = document.createElement('div');
                        host.id = 'codex-turnstile-host';
                        host.style.minHeight = '65px';
                        document.body.appendChild(host);
                    }
                    if (window.__codexTurnstileNonce === nonce &&
                        window.__codexTurnstileWidget !== undefined) return true;
                    if (window.__codexTurnstileWidget !== undefined) {
                        window.turnstile.remove(window.__codexTurnstileWidget);
                    }
                    window.__codexTurnstileNonce = nonce;
                    window.__codexTurnstileToken = '';
                    window.__codexTurnstileWidget = window.turnstile.render(host, {
                        sitekey,
                        action: 'checkin',
                        cData: nonce,
                        appearance: 'always',
                        callback: (token) => { window.__codexTurnstileToken = token; },
                        'expired-callback': () => { window.__codexTurnstileToken = ''; },
                        'error-callback': () => { window.__codexTurnstileToken = ''; }
                    });
                    return true;
                }
                """,
                {"sitekey": sitekey, "nonce": nonce},
            )
        )
    except Exception as error:
        print(f"Turnstile 渲染失败：{error}")
        return False

def turnstile_token(page: Any) -> str:
    try:
        token = page.evaluate("window.__codexTurnstileToken || ''")
        if token:
            return str(token)
    except Exception:
        pass
    selectors = (
        'input[name="cf-turnstile-response"]',
        'textarea[name="cf-turnstile-response"]',
        'input[name="g-recaptcha-response"]',
    )
    for selector in selectors:
        fields = page.locator(selector)
        for index in range(fields.count()):
            try:
                value = fields.nth(index).input_value(timeout=500)
            except Exception:
                continue
            if value:
                return value
    return ""


def challenge(page: Any) -> dict[str, Any] | None:
    response = page.request.get(f"{API_BASE}/user/checkin/challenge", timeout=15_000)
    if not response.ok:
        return None
    data = response.json()
    if not isinstance(data, dict) or data.get("code") != 0 or not data.get("nonce"):
        return None
    return data


def proof_for_nonce(nonce: str) -> str:
    value = f"{nonce}.glados-observe-v1".encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def submit_checkin(page: Any, current: dict[str, Any], token: str) -> tuple[bool, str]:
    body: dict[str, Any] = {
        "token": "glados.cloud",
        "nonce": current["nonce"],
        "proof": proof_for_nonce(str(current["nonce"])),
        "tsState": "ok" if current.get("turnstile") else "off",
    }
    if current.get("turnstile"):
        body["turnstile"] = token
    response = page.request.post(f"{API_BASE}/user/checkin", data=body, timeout=30_000)
    try:
        data = response.json()
    except Exception:
        data = {}
    if response.ok and isinstance(data, dict) and data.get("code") == 0:
        return True, str(data.get("message") or "签到成功")
    message = data.get("message") if isinstance(data, dict) else ""
    return False, str(message or f"签到接口返回 HTTP {response.status}")


def check_account(index: int, cookie: str, playwright: Any) -> tuple[bool, str]:
    parsed = browser_cookies(cookie)
    if not parsed:
        return False, f"账号{index} Cookie 格式为空或无法解析"

    browser = context = None
    try:
        browser = playwright.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(locale="en-US")
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        context.add_cookies(parsed)
        page = context.new_page()
        page.goto(PAGE, wait_until="domcontentloaded", timeout=PAGE_LOAD_TIMEOUT_MS)

        end = time.monotonic() + CHECKIN_DEADLINE_SECONDS
        current: dict[str, Any] | None = None
        clicked_at = 0.0
        checkin_clicked = False
        rendered_nonce = ""
        while time.monotonic() < end:
            button, state = find_checkin_button(page)
            if state == "done":
                return True, f"账号{index} 今日已经签到"

            # The site only mounts its Turnstile widget after the page button
            # is clicked. Do this once before polling the challenge token.
            if state == "checkin" and button is not None and not checkin_clicked:
                try:
                    if button.is_enabled():
                        button.click(timeout=1500)
                        checkin_clicked = True
                        page.wait_for_timeout(1000)
                except PlaywrightTimeoutError:
                    pass

            if current is None or time.monotonic() - float(current.get("_loaded_at", 0)) > 120:
                try:
                    current = challenge(page)
                    if current is not None:
                        current["_loaded_at"] = time.monotonic()
                except Exception:
                    current = None

            if current and current.get("turnstile"):
                nonce = str(current["nonce"])
                if rendered_nonce != nonce:
                    render_turnstile(page, str(current["turnstile"]), nonce)
                    rendered_nonce = nonce
                token = turnstile_token(page)
                if not token and time.monotonic() - clicked_at > 1:
                    if click_turnstile(page):
                        clicked_at = time.monotonic()
                if not token:
                    token = turnstile_token(page)
                if token:
                    ok, message = submit_checkin(page, current, token)
                    if ok:
                        return True, f"账号{index} 签到成功：{message}"
                    # A stale nonce or token needs a fresh challenge.
                    current = None
                    page.wait_for_timeout(1000)
                    continue
            elif current and not current.get("turnstile"):
                ok, message = submit_checkin(page, current, "")
                if ok:
                    return True, f"账号{index} 签到成功：{message}"
                current = None

            if state == "checkin" and button is not None and not current:
                try:
                    if button.is_enabled():
                        button.click(timeout=1500)
                except PlaywrightTimeoutError:
                    pass
            page.wait_for_timeout(POLL_INTERVAL_MS)

        return False, f"账号{index} 未获取到有效的 Cloudflare Turnstile 令牌"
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
