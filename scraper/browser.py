"""Playwright browser session using installed Google Chrome and stealth patches."""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import BrowserContext, Page, Response, sync_playwright
from playwright_stealth import Stealth

from scraper.config import (
    DEFAULT_NAVIGATION_WAIT_MS,
    DEFAULT_PAGE_TIMEOUT_MS,
    chrome_cdp_url,
    chrome_channel,
    headless,
)
from scraper.chrome_profile import prepare_chrome_profile

logger = logging.getLogger(__name__)

BROWSER_HEADERS = {
    'Accept': (
        'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,'
        'image/webp,image/apng,*/*;q=0.8'
    ),
    'Accept-Language': 'en-US,en;q=0.9',
    'Cache-Control': 'no-cache',
    'Pragma': 'no-cache',
    'Sec-Fetch-Dest': 'document',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Site': 'none',
    'Sec-Fetch-User': '?1',
    'Upgrade-Insecure-Requests': '1',
}

LISTING_EXTRACT_SCRIPT = """
() => {
  const MAX = 50;
  const SKIP = new Set([
    'sale', 'open box', 'clearance', 'add to cart', 'shop now', 'see price in cart',
  ]);
  const priceRe = /\\$[\\d,]+\\.?\\d*/g;

  function parsePrice(text) {
    const matches = text.match(priceRe);
    if (!matches) return null;
    for (const token of matches) {
      const value = parseFloat(token.replace(/[$,]/g, ''));
      if (!Number.isNaN(value) && value > 0) return value;
    }
    return null;
  }

  function canonicalUrl(href) {
    try {
      const url = new URL(href, 'https://www.wayfair.com');
      return url.origin + url.pathname;
    } catch (_err) {
      return href;
    }
  }

  function priceFromAncestors(node, maxLevels = 10) {
    let current = node.parentElement;
    for (let level = 0; level < maxLevels && current; level += 1) {
      const price = parsePrice(current.innerText || '');
      if (price !== null) return price;
      current = current.parentElement;
    }
    return null;
  }

  const grouped = new Map();
  document.querySelectorAll('a[href*="/pdp/"]').forEach((link) => {
    const href = link.href;
    if (!href || href.startsWith('#')) return;
    const title = (link.innerText || '').trim().replace(/\\s+/g, ' ');
    if (title.length < 8 || SKIP.has(title.toLowerCase())) return;
    const key = canonicalUrl(href);
    const existing = grouped.get(key);
    if (!existing || title.length > existing.title.length) {
      grouped.set(key, { title, url: href, link });
    }
  });

  const results = [];
  for (const entry of grouped.values()) {
    const price = priceFromAncestors(entry.link);
    if (price === null) continue;
    results.push({ title: entry.title, price, url: entry.url, sku: null });
    if (results.length >= MAX) break;
  }
  return results;
}
"""


@dataclass
class FetchResult:
    url: str
    html: str
    status_code: int
    candidates: list[dict]
    api_payloads: list[dict | list] = field(default_factory=list)
    blocked: bool = False
    error: str | None = None


class WayfairBrowser:
    """Persistent Chrome session with stealth and human-like pacing."""

    def __init__(self) -> None:
        self._playwright = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None

    def __enter__(self) -> 'WayfairBrowser':
        self._playwright = sync_playwright().start()
        cdp_url = chrome_cdp_url()

        if cdp_url:
            browser = self._playwright.chromium.connect_over_cdp(cdp_url)
            self._context = browser.contexts[0] if browser.contexts else browser.new_context(
                extra_http_headers=BROWSER_HEADERS,
            )
            self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
            logger.info('Chrome session attached via CDP url=%s', cdp_url)
        else:
            user_data_dir = prepare_chrome_profile()
            launch_args = [
                '--disable-blink-features=AutomationControlled',
                '--no-first-run',
                '--no-default-browser-check',
            ]

            self._context = self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(user_data_dir),
                channel=chrome_channel(),
                headless=headless(),
                locale='en-US',
                timezone_id='America/New_York',
                viewport={'width': 1920, 'height': 1080},
                user_agent=(
                    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
                ),
                extra_http_headers=BROWSER_HEADERS,
                args=launch_args,
                ignore_default_args=['--enable-automation'],
            )
            self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
            logger.info(
                'Chrome session started user_data_dir=%s channel=%s headless=%s',
                user_data_dir,
                chrome_channel(),
                headless(),
            )

        Stealth().apply_stealth_sync(self._context)
        self._page.set_default_timeout(DEFAULT_PAGE_TIMEOUT_MS)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._context is not None:
            self._context.close()
        if self._playwright is not None:
            self._playwright.stop()
        self._context = None
        self._page = None
        self._playwright = None

    def fetch_listing(self, search_url: str) -> FetchResult:
        """Navigate to a Wayfair keyword search and extract listing candidates."""
        if self._page is None:
            raise RuntimeError('Browser session is not started')

        captured_payloads: list[dict | list] = []

        def on_response(response: Response) -> None:
            content_type = (response.headers.get('content-type') or '').lower()
            if 'application/json' not in content_type:
                return
            if response.status < 200 or response.status >= 300:
                return
            host = urlparse(response.url).netloc
            if 'wayfair' not in host:
                return
            try:
                body = response.json()
            except Exception:
                return
            if isinstance(body, (dict, list)):
                captured_payloads.append(body)

        self._page.on('response', on_response)
        try:
            self._human_pause(0.8, 2.0)
            response = self._page.goto(
                search_url,
                wait_until='domcontentloaded',
                timeout=DEFAULT_PAGE_TIMEOUT_MS,
            )
            self._page.wait_for_timeout(DEFAULT_NAVIGATION_WAIT_MS)
            self._scroll_results()

            html = self._page.content()
            status_code = response.status if response else 0
            candidates = self._page.evaluate(LISTING_EXTRACT_SCRIPT)

            from prices.scrapers.wayfair.block_detection import is_wayfair_blocked
            from prices.scrapers.wayfair.parser import WayfairHtmlParser

            blocked = is_wayfair_blocked(html)
            if not candidates and captured_payloads:
                parser = WayfairHtmlParser()
                candidates = parser._parse_listing_from_api(captured_payloads)

            return FetchResult(
                url=search_url,
                html=html,
                status_code=status_code,
                candidates=candidates,
                api_payloads=captured_payloads,
                blocked=blocked,
            )
        except Exception as exc:
            logger.exception('Listing fetch failed url=%s', search_url)
            return FetchResult(
                url=search_url,
                html='',
                status_code=0,
                candidates=[],
                error=str(exc),
            )
        finally:
            self._page.remove_listener('response', on_response)

    def fetch_detail(self, product_url: str) -> FetchResult:
        """Navigate to a Wayfair PDP and return rendered HTML for parsing."""
        if self._page is None:
            raise RuntimeError('Browser session is not started')

        captured_payloads: list[dict | list] = []

        def on_response(response: Response) -> None:
            content_type = (response.headers.get('content-type') or '').lower()
            if 'application/json' not in content_type:
                return
            if response.status < 200 or response.status >= 300:
                return
            host = urlparse(response.url).netloc
            if 'wayfair' not in host:
                return
            try:
                body = response.json()
            except Exception:
                return
            if isinstance(body, (dict, list)):
                captured_payloads.append(body)

        self._page.on('response', on_response)
        try:
            self._human_pause(1.0, 2.5)
            response = self._page.goto(
                product_url,
                wait_until='domcontentloaded',
                timeout=DEFAULT_PAGE_TIMEOUT_MS,
            )
            self._page.wait_for_timeout(DEFAULT_NAVIGATION_WAIT_MS)

            html = self._page.content()
            status_code = response.status if response else 0

            from prices.scrapers.wayfair.block_detection import is_wayfair_blocked

            return FetchResult(
                url=product_url,
                html=html,
                status_code=status_code,
                candidates=[],
                api_payloads=captured_payloads,
                blocked=is_wayfair_blocked(html),
            )
        except Exception as exc:
            logger.exception('Detail fetch failed url=%s', product_url)
            return FetchResult(
                url=product_url,
                html='',
                status_code=0,
                candidates=[],
                error=str(exc),
            )
        finally:
            self._page.remove_listener('response', on_response)

    def _scroll_results(self) -> None:
        if self._page is None:
            return
        for _ in range(3):
            self._page.mouse.wheel(0, random.randint(500, 900))
            self._page.wait_for_timeout(random.randint(400, 900))

    def _human_pause(self, low: float, high: float) -> None:
        time.sleep(random.uniform(low, high))
