import os, sys, time
import requests
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

PAGE = "https://glados.cloud/console/checkin"
PUSH = "https://www.pushplus.plus/send"

def cookies():
    raw = os.getenv("GLADOS_COOKIE", "")
    return [p.strip() for item in raw.replace("\r", "\n").split("&") for p in item.split("\n") if p.strip()]

def browser_cookies(header):
    out = []
    for part in header.split(";"):
        name, sep, value = part.strip().partition("=")
        if sep and name and value:
            out.append({"name": name, "value": value, "domain": "glados.cloud", "path": "/", "secure": True})
    return out

def notify(token, title, content):
    if not token: return
    try: requests.get(PUSH, params={"token": token, "title": title, "content": content}, timeout=15)
    except requests.RequestException as e: print(f"PushPlus notification failed: {e}")

def checkin_button(page):
    buttons = page.locator("button")
    for i in range(buttons.count()):
        b = buttons.nth(i)
        try: text = " ".join(b.inner_text(timeout=1000).split()).lower()
        except PlaywrightTimeoutError: continue
        compact = text.replace(" ", "")
        if "donefortoday" in compact or "alreadychecked" in compact: return b, "done"
        if "checkin" in compact or "check-in" in text: return b, "checkin"
    return None, "missing"

def click_turnstile(page):
    for frame in page.frames:
        if "challenges.cloudflare.com" not in frame.url: continue
        try:
            box = frame.get_by_role("checkbox")
            if box.count() and box.is_visible():
                box.click(force=True, timeout=1500)
                return True
        except Exception: pass
    frames = page.locator('iframe[src*="challenges.cloudflare.com"]')
    for i in range(frames.count()):
        try:
            iframe = frames.nth(i)
            if iframe.is_visible():
                rect = iframe.bounding_box()
                if rect:
                    page.mouse.click(rect["x"] + 28, rect["y"] + rect["height"] / 2)
                    return True
        except Exception: pass
    return False

def account(index, cookie, pw):
    browser = context = None
    try:
        browser = pw.chromium.launch(headless=False, args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(locale="en-US")
        context.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        context.add_cookies(browser_cookies(cookie))
        page = context.new_page()
        page.goto(PAGE, wait_until="domcontentloaded", timeout=45000)
        end = time.monotonic() + 150
        while time.monotonic() < end:
            if click_turnstile(page): page.wait_for_timeout(1500)
            button, state = checkin_button(page)
            if state == "done": return True, f"Account {index} already checked in today"
            if state == "checkin" and button is not None:
                try:
                    if button.is_enabled():
                        button.click(timeout=1500)
                        result_end = min(end, time.monotonic() + 20)
                        while time.monotonic() < result_end:
                            page.wait_for_timeout(500)
                            if checkin_button(page)[1] == "done": return True, f"Account {index} checked in successfully"
                except PlaywrightTimeoutError: pass
            page.wait_for_timeout(500)
        return False, f"Account {index} did not pass Cloudflare Turnstile"
    except PlaywrightTimeoutError as e: return False, f"Account {index} page timeout: {e}"
    except Exception as e: return False, f"Account {index} browser error: {e}"
    finally:
        if context: context.close()
        if browser: browser.close()

def main():
    cs = cookies()
    if not cs: print("GLADOS_COOKIE is empty"); return 1
    token, results, ok_count = os.getenv("PUSHPLUS_TOKEN", "").strip(), [], 0
    with sync_playwright() as pw:
        for i, cookie in enumerate(cs, 1):
            ok, result = account(i, cookie, pw); print(result); results.append(result)
            if ok: ok_count += 1
            else: notify(token, f"GLaDOS account {i} check-in failed", result)
    if token and results: notify(token, "GLaDOS check-in result", "\n".join(results))
    return 0 if ok_count else 1

if __name__ == "__main__": sys.exit(main()
)
