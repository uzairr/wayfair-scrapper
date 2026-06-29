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
    pdp_block_attempts,
    pdp_block_retry_seconds,
    pdp_navigation_wait_ms,
)
from scraper.chrome_profile import prepare_chrome_profile
from scraper.pdp import (
    humanize_pdp_page,
    is_wayfair_pdp_blocked_html,
    is_wayfair_pdp_ready_html,
    wait_for_pdp_ready,
)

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
  const MAX = 80;
  const SKIP = new Set([
    'sale', 'open box', 'clearance', 'add to cart', 'shop now', 'see price in cart',
    'shop all', 'ends soon',
  ]);
  const JUNK_TITLE = [
    /flash\\s+sale/i,
    /^shop\\s+all$/i,
    /^sale$/i,
    /^clearance$/i,
  ];
  const priceRe = /\\$[\\d,]+\\.?\\d*/g;
  const SIZE_PATTERNS = [
    [/\\bsplit\\s+cal(?:ifornia)?\\s+king\\b/i, 'split_cal_king'],
    [/\\bsplit\\s+king\\b/i, 'split_king'],
    [/\\btwin\\s*xl\\b/i, 'twin_xl'],
    [/\\bextra[\\s-]+long\\s+twin\\b/i, 'twin_xl'],
    [/\\bcal(?:ifornia)?\\s+king\\b/i, 'cal_king'],
    [/\\btwin\\b/i, 'twin'],
    [/\\bqueen\\b/i, 'queen'],
    [/\\bfull\\b/i, 'full'],
    [/\\bking\\b/i, 'king'],
  ];
  const SIZE_LABELS = {
    twin: 'Twin',
    twin_xl: 'Twin XL',
    full: 'Full',
    queen: 'Queen',
    king: 'King',
    cal_king: 'California King',
    split_cal_king: 'Split California King',
    split_king: 'Split King',
  };

  function isJunkTitle(title) {
    const lower = (title || '').trim().toLowerCase();
    if (!lower || lower.length < 8 || SKIP.has(lower)) return true;
    for (const pattern of JUNK_TITLE) {
      if (pattern.test(lower)) return true;
    }
    return false;
  }

  function parsePrice(text) {
    const matches = text.match(priceRe);
    if (!matches) return null;
    for (const token of matches) {
      const value = parseFloat(token.replace(/[$,]/g, ''));
      if (!Number.isNaN(value) && value > 0) return value;
    }
    return null;
  }

  function parseSize(text) {
    if (!text) return null;
    for (const [pattern, code] of SIZE_PATTERNS) {
      if (pattern.test(text)) return code;
    }
    return null;
  }

  function listingUrl(href) {
    try {
      const url = new URL(href, 'https://www.wayfair.com');
      const piid = url.searchParams.get('piid');
      const base = url.origin + url.pathname;
      return piid ? `${base}?piid=${encodeURIComponent(piid)}` : base;
    } catch (_err) {
      return href;
    }
  }

  function piidFromUrl(href) {
    try {
      return new URL(href, 'https://www.wayfair.com').searchParams.get('piid');
    } catch (_err) {
      return null;
    }
  }

  function tileTextFromLink(link) {
    let current = link.parentElement;
    for (let level = 0; level < 8 && current; level += 1) {
      const text = (current.innerText || '').replace(/\\s+/g, ' ').trim();
      if (text.length > 0) return text;
      current = current.parentElement;
    }
    return (link.innerText || '').trim();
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
    if (isJunkTitle(title)) return;
    const key = listingUrl(href);
    const existing = grouped.get(key);
    if (!existing || title.length > existing.title.length) {
      grouped.set(key, { title, url: key, link, href });
    }
  });

  const results = [];
  for (const entry of grouped.values()) {
    const price = priceFromAncestors(entry.link);
    if (price === null) continue;
    const tileText = tileTextFromLink(entry.link);
    const size = parseSize(tileText) || parseSize(entry.title);
    const payload = {
      title: entry.title,
      price,
      url: entry.url,
      sku: null,
      piid: piidFromUrl(entry.href),
      tile_text: tileText,
    };
    if (size) {
      payload.size = size;
      payload.size_label = SIZE_LABELS[size] || size;
      payload.variant_label = payload.size_label;
    }
    results.push(payload);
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
    block_reason: str | None = None
    error: str | None = None
    attempts: int = 1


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
        """Navigate to a Wayfair PDP with retries, captcha waits, and load polling."""
        if self._page is None:
            raise RuntimeError('Browser session is not started')

        max_attempts = pdp_block_attempts()
        last_block_reason: str | None = None
        last_result: FetchResult | None = None

        for block_attempt in range(max_attempts):
            if block_attempt:
                wait_seconds = pdp_block_retry_seconds() * block_attempt
                logger.warning(
                    'PDP blocked; retrying in %.0fs (attempt %s/%s) url=%s reason=%s',
                    wait_seconds,
                    block_attempt + 1,
                    max_attempts,
                    product_url,
                    last_block_reason,
                )
                time.sleep(wait_seconds)

            last_result = self._fetch_detail_once(product_url, attempt_number=block_attempt + 1)
            if not last_result.blocked and not last_result.error:
                return last_result

            last_block_reason = last_result.block_reason or last_result.error or 'unknown block'

        assert last_result is not None
        return FetchResult(
            url=product_url,
            html=last_result.html,
            status_code=last_result.status_code,
            candidates=[],
            blocked=True,
            block_reason=last_block_reason,
            attempts=max_attempts,
        )

    def _fetch_detail_once(self, product_url: str, *, attempt_number: int) -> FetchResult:
        assert self._page is not None
        page = self._page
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

        page.on('response', on_response)
        try:
            self._human_pause(1.5, 3.5)
            response = page.goto(
                product_url,
                wait_until='domcontentloaded',
                timeout=DEFAULT_PAGE_TIMEOUT_MS,
            )
            page.wait_for_timeout(pdp_navigation_wait_ms())

            load_state = wait_for_pdp_ready(page, url=product_url)
            if load_state == 'captcha':
                return FetchResult(
                    url=product_url,
                    html=page.content(),
                    status_code=response.status if response else 0,
                    candidates=[],
                    api_payloads=captured_payloads,
                    blocked=True,
                    block_reason='captcha_unresolved',
                    attempts=attempt_number,
                )
            if load_state == 'blocked':
                html = page.content()
                return FetchResult(
                    url=product_url,
                    html=html,
                    status_code=response.status if response else 0,
                    candidates=[],
                    api_payloads=captured_payloads,
                    blocked=True,
                    block_reason='pdp_not_ready',
                    attempts=attempt_number,
                )

            humanize_pdp_page(page)
            html = page.content()
            status_code = response.status if response else 0

            if is_wayfair_pdp_blocked_html(html) and not is_wayfair_pdp_ready_html(html):
                return FetchResult(
                    url=product_url,
                    html=html,
                    status_code=status_code,
                    candidates=[],
                    api_payloads=captured_payloads,
                    blocked=True,
                    block_reason='bot_block',
                    attempts=attempt_number,
                )

            logger.info(
                'PDP fetch success url=%s attempt=%s status=%s bytes=%s',
                product_url,
                attempt_number,
                status_code,
                len(html),
            )
            return FetchResult(
                url=product_url,
                html=html,
                status_code=status_code,
                candidates=[],
                api_payloads=captured_payloads,
                blocked=False,
                attempts=attempt_number,
            )
        except Exception as exc:
            logger.exception('Detail fetch failed url=%s attempt=%s', product_url, attempt_number)
            return FetchResult(
                url=product_url,
                html='',
                status_code=0,
                candidates=[],
                blocked=False,
                error=str(exc),
                attempts=attempt_number,
            )
        finally:
            page.remove_listener('response', on_response)

    def _scroll_results(self) -> None:
        if self._page is None:
            return
        for _ in range(5):
            self._page.mouse.wheel(0, random.randint(600, 1000))
            self._page.wait_for_timeout(random.randint(500, 1000))

    def _human_pause(self, low: float, high: float) -> None:
        time.sleep(random.uniform(low, high))
