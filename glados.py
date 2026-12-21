import os, sys, time
from typing import Any
import requests
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

PAGE = "https://glados.cloud/console/checkin"
PUSH = "https://www.pushplus.plus/send"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"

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
    if token:
        try: requests.get(PUSH, params={"token": token, "title": title, "content": content}, timeout=15)
        except requests.RequestException as e: print(f"PushPlus 推送失败：{e}")

def checkin_button(page):
    for i in range(page.locator("button").count()):
        b = page.locator("button").nth(i)
        try: text = " ".join(b.inner_text(timeout=1000).split())
        except PlaywrightTimeoutError: continue
        compact = text.lower().replace(" ", "")
        if "donefortoday" in compact or "今日已签到" in text or "已完成" in text: return b, "done"
        if "checkin" in compact or "疝败" in text: return b, "checkin"
    return None, "missing"

def click_turnstile(page):
    for frame in page.frames:
        if "challenges.cloudflare.com" not in frame.url: continue
        try:
            box = frame.get_by_role("checkbox")
            if box.count() and box.is_visible(): box.click(timeout=1500); return True
        except Exception: pass
    return False

def account(index, cookie, pw):
    browser = context = None
    try:
        browser = pw.chromium.launch(headless=False, args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(user_agent=UA, locale="en-US")
        context.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        context.add_cookies(browser_cookies(cookie))
        page = context.new_page()
        page.goto(PAGE, wait_until="domcontentloaded", timeout=45000)
        end = time.monotonic() + 150
        while time.monotonic() < end:
            click_turnstile(page)
            button, state = checkin_button(page)
            if state == "done": return True, f"账号{index} 今日已经签到"
            if state == "checkin" and button is not None:
                try:
                    if button.is_enabled():
                        button.click(timeout=1500)
                        result_end = min(end, time.monotonic() + 20)
                        while time.monotonic() < result_end:
                            page.wait_for_timeout(500)
                            if checkin_button(page)[1] == "done": return True, f"账号{index} 签到成功"
                except PlaywrightTimeoutError: pass
            page.wait_for_timeout(500)
        return False, f"账号{index} 未通过网页验证，可能需要人工完成 Cloudflare Turnstile"
    except PlaywrightTimeoutError as e: return False, f"账号{index} 网页加载或操作超时：{e}"
    except Exception as e: return False, f"账号{index} 浏览器签到失败：{e}"
    finally:
        if context: context.close()
        if browser: browser.close()

def main():
    cs = cookies()
    if not cs: print("未获取到 COOKIE 变量 GLADOS_COOKIE"); return 1
    token, results, ok_count = os.getenv("PUSHPLUS_TOKEN", "").strip(), [], 0
    with sync_playwright() as pw:
        for i, cookie in enumerate(cs, 1):
            ok, result = account(i, cookie, pw); print(result); results.append(result)
            if ok: ok_count += 1
            else: notify(token, f"GLaDOS 账号{i}签到失败", result)
    if token and results: notify(token, "GLaDOS 签到结果", "\n".join(results))
    return 0 if ok_count else 1

if __name__ == "__main__": sys.exit(main())
