"""Headless Chromium (Playwright) for careers pages that build their job list with JavaScript.

Slow (a few seconds per page), so sources.py only uses it when a plain HTTP fetch finds no jobs.
Debug a single page:  python -m app.browser https://company.com/careers
"""
import logging
import re
import sys

log = logging.getLogger("browser")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
MORE = re.compile(r"load more|show more|view more|see more|more jobs|more roles|more openings", re.I)


def render(url: str, timeout_ms: int = 30000) -> tuple[str, str]:
    """Open `url`, let the JavaScript run, scroll and press any 'Load more', return (final_url, html)."""
    from playwright.sync_api import sync_playwright  # lazy: only needed on this path

    with sync_playwright() as p:
        # --no-sandbox / --disable-dev-shm-usage are required inside Cloud Run containers
        browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = browser.new_page(user_agent=UA, viewport={"width": 1280, "height": 900})
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass  # some pages poll forever; take what has loaded

            last_height = 0
            for _ in range(6):  # infinite scroll + "Load more" buttons
                page.mouse.wheel(0, 6000)
                page.wait_for_timeout(600)
                clicked = False
                for role in ("button", "link"):
                    el = page.get_by_role(role, name=MORE)
                    try:
                        if el.count() and el.first.is_visible():
                            el.first.click(timeout=3000)
                            page.wait_for_timeout(1000)
                            clicked = True
                            break
                    except Exception:
                        pass
                height = page.evaluate("document.body.scrollHeight")
                if not clicked and height == last_height:
                    break
                last_height = height
            return page.url, page.content()
        finally:
            browser.close()


if __name__ == "__main__":
    final_url, html = render(sys.argv[1])
    print(final_url, len(html), "bytes,", html.count("<a "), "links")
