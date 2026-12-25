"""Use the page the way a person would: keyboard only, at phone size and at desktop size.

    pip install playwright==1.62.0 && playwright install chromium
    python tools/page_check.py [folder for screenshots]

Checks the live page (with the stand-in, a cap that is too low, and a killed server) and the recorded runs.
"""
from __future__ import annotations

import functools
import http.server
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

from tools.stack import Stack, free_port  # noqa: E402

SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
checks: dict[str, bool] = {}


def check(name, ok):
    checks[name] = bool(ok)
    print("ok  " if ok else "FAIL", name, flush=True)


def shot(page, name):
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def tab_to(page, text, most=60):
    """Press Tab until the element with this text or label has the focus."""
    for _ in range(most):
        page.keyboard.press("Tab")
        found = page.evaluate("""() => { const e = document.activeElement; if (!e || e === document.body) return '';
            return [e.innerText, e.labels && e.labels[0] && e.labels[0].innerText, e.getAttribute('aria-label')].filter(Boolean).join(' | ') }""")
        if text.lower() in found.lower():
            return True
    return False


def too_wide(page):
    return page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")


def small_targets(page):
    """Buttons and fields smaller than 24 pixels, the least size that WCAG 2.2 AA asks for."""
    return page.evaluate("""() => [...document.querySelectorAll('button, input, select, textarea, summary, a')].filter(e => {
        const r = e.getBoundingClientRect(); return r.width > 0 && (r.height < 24 || r.width < 24) }).map(e => e.outerHTML.slice(0, 80))""")


def without_name(page):
    return page.evaluate("""() => [...document.querySelectorAll('button, input, select, textarea, video, img')].filter(e =>
        !(e.innerText || e.getAttribute('aria-label') || e.alt || (e.labels && e.labels.length))).map(e => e.outerHTML.slice(0, 80))""")


def live(browser, size, name):
    plan = {"label": "Practice faults are switched on", "rules": [{"on": "submit", "kind": "rate_limit", "at": [2], "retry_after_s": 2}]}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, Stack(tmp, plan=plan, stand_in_s=0.6, settings={"CLIP_WIDTH": "480", "BACKOFF_FIRST_S": "0.5"}) as s:
        s.start()
        page = browser.new_page(viewport=size)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(str(s.http.base_url))
        tab_to(page, "your idea")
        page.keyboard.type("a small red kite over a green hill")
        shot(page, f"{name}_1_idea")
        check(f"{name}: keyboard reaches the cap", tab_to(page, "spending cap"))
        page.keyboard.press("Control+A")
        page.keyboard.type("12")
        tab_to(page, "plan the clip")
        page.keyboard.press("Enter")
        page.get_by_text("Two quick questions first").wait_for(timeout=20000)
        page.keyboard.type("children")
        tab_to(page, "write the storyboard")
        page.keyboard.press("Enter")
        page.get_by_role("heading", name="Check the storyboard").wait_for(timeout=20000)
        check(f"{name}: the focus moves on to the storyboard", page.evaluate("document.activeElement.innerText || ''").startswith("Check the storyboard"))
        shot(page, f"{name}_2_storyboard")
        check(f"{name}: keyboard reaches the order button", tab_to(page, "draw four pictures"))
        page.keyboard.press("Enter")
        page.keyboard.press("Enter")
        page.locator(".frame.waiting").first.wait_for(timeout=20000)
        check(f"{name}: a waiting picture says why", "busy" in page.locator(".frame.waiting .status").first.inner_text())
        shot(page, f"{name}_3_drawing")
        page.get_by_text("The spending cap is reached", exact=True).wait_for(timeout=30000)
        shot(page, f"{name}_4_cap")
        check(f"{name}: money is marked as simulated", page.get_by_text("Simulated money").is_visible())
        s.kill_server()
        page.get_by_text("The connection is gone").wait_for(timeout=15000)
        s.start_server()
        page.get_by_text("The connection is gone").wait_for(state="detached", timeout=30000)
        check(f"{name}: the page reconnects after a server kill", "stopped and started again" in page.locator(".log").inner_text())
        check(f"{name}: keyboard reaches the answer about the cap", tab_to(page, "raise the cap"))
        page.keyboard.press("Enter")
        try:
            page.get_by_role("heading", name="The clip", exact=True).wait_for(timeout=60000)
        except Exception:
            shot(page, f"{name}_stuck")
            print(page.locator(".board").inner_text()[:3000], (s.folder / "app.log").read_text(encoding="utf8")[-1500:])
            raise
        page.wait_for_function("document.querySelector('.clip video').readyState >= 1")
        shot(page, f"{name}_5_done")
        check(f"{name}: four pictures and one clip", page.locator(".frame.done img").count() == 4)
        check(f"{name}: ordered once although Enter was pressed twice", len(s.bill()["charges"]) == 4)
        check(f"{name}: no sideways scrolling", not too_wide(page))
        bad = small_targets(page) + without_name(page)
        print(*bad, sep="\n", end="\n" if bad else "")
        check(f"{name}: no tiny targets, no nameless controls", not bad)
        check(f"{name}: no script errors", not errors)
        page.close()


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def replay(browser, size, name):
    handler = functools.partial(Quiet, directory=str(ROOT / "site"))
    port = free_port()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.handle_error = lambda *a: None  # the browser hangs up on a video once it has enough
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = browser.new_page(viewport=size)
    outside, errors = [], []
    page.on("request", lambda r: None if r.url.startswith((f"http://127.0.0.1:{port}", "data:")) else outside.append(r.url))
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"http://127.0.0.1:{port}/")
    page.get_by_role("button", name="Play", exact=True).wait_for()
    page.wait_for_function("document.querySelectorAll('.board').length > 0")
    shot(page, f"{name}_1_start")
    check(f"{name}: keyboard reaches Play", tab_to(page, "play"))
    page.keyboard.press("Enter")
    page.wait_for_timeout(2500)
    check(f"{name}: it plays", page.locator(".log li").count() > 0)
    check(f"{name}: keyboard reaches the end button", tab_to(page, "go to the end"))
    page.keyboard.press("Enter")
    page.get_by_role("heading", name="The clip", exact=True).wait_for()
    page.wait_for_function("[...document.querySelectorAll('.frame img')].length === 4 && [...document.querySelectorAll('.frame img')].every(i => i.complete && i.naturalWidth > 0)")
    shot(page, f"{name}_2_end")
    reached = 0
    for idea in page.locator("#run option").all_inner_texts():
        page.locator("#run").select_option(label=idea)
        page.locator(".headline .idea").get_by_text(idea, exact=True).wait_for()
        page.locator("#time").focus()
        page.keyboard.press("Home")
        page.keyboard.press("End")
        page.get_by_role("heading", name="The clip is ready").wait_for(timeout=5000)
        reached += page.locator(".clip video").count()
    check(f"{name}: the End key on the time slider reaches the clip in all ten runs", reached == 10)
    page.locator("#time").press("ArrowLeft")
    check(f"{name}: one step back from the end is not the end", page.locator(".clip video").count() == 0)
    check(f"{name}: the licence texts are there", "Meta Platforms" in page.request.get(f"http://127.0.0.1:{port}/" + page.get_by_role("link", name="Licence texts").get_attribute("href")).text())
    length = page.evaluate("async () => { const v = document.querySelector('.film video'); v.preload = 'metadata'; v.load(); await new Promise(r => v.onloadedmetadata = r); return v.duration }")
    check(f"{name}: the film loads and lasts about a minute", 50 <= length <= 70)
    check(f"{name}: nothing is loaded from other sites", not outside)
    check(f"{name}: no sideways scrolling", not too_wide(page))
    bad = small_targets(page) + without_name(page)
    print(*bad, sep="\n", end="\n" if bad else "")
    check(f"{name}: no tiny targets, no nameless controls", not bad)
    check(f"{name}: no script errors", not errors)
    page.close()
    server.shutdown()


def main():
    phone, desktop = {"width": 375, "height": 812}, {"width": 1280, "height": 900}
    only = sys.argv[2] if len(sys.argv) > 2 else ""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for size, name in ((phone, "phone"), (desktop, "desktop")):
            if only in ("", "live"):
                live(browser, size, f"live {name}")
            if only in ("", "replay"):
                replay(browser, size, f"recorded {name}")
        browser.close()
    if not only:
        out = {"what": "The page used with the keyboard only, in Chromium, at 375 and 1280 pixels width.", "at": time.strftime("%Y-%m-%d"),
               "passed": sum(checks.values()), "checks": len(checks), "rows": checks}
        (ROOT / "results" / "page_check.json").write_text(json.dumps(out, indent=1), encoding="utf8", newline="\n")
    print(sum(checks.values()), "of", len(checks))
    return not all(checks.values())


if __name__ == "__main__":
    sys.exit(main())
