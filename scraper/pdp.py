"""Wayfair PDP load detection, captcha handling, and post-navigation waiting."""

from __future__ import annotations

import logging
import random
import time
from typing import TYPE_CHECKING, Literal

from scraper.config import (
    headless,
    pdp_captcha_wait_seconds,
    pdp_load_timeout_seconds,
    pdp_poll_interval_seconds,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page

logger = logging.getLogger(__name__)

PdpPageState = Literal['ready', 'captcha', 'loading', 'blocked']

CAPTCHA_MARKERS = (
    'px-captcha',
    'access to this page has been denied',
    'press & hold',
    'before we continue',
)

PDP_READY_SCRIPT = """
() => {
  const html = document.documentElement.innerHTML.toLowerCase();
  if (
    html.includes('px-captcha')
    || html.includes('access to this page has been denied')
    || html.includes('press & hold')
  ) {
    return 'captcha';
  }

  const hasTitle = Boolean(document.querySelector('h1'));
  const hasPrice = Boolean(
    document.querySelector('[data-enzyme-id="PriceDisplay"]')
    || document.querySelector('[itemprop="price"]')
    || document.querySelector('[class*="PriceDisplay"]')
  );
  const hasProductJson = Array.from(
    document.querySelectorAll('script[type="application/ld+json"]')
  ).some((node) => (node.textContent || '').toLowerCase().includes('"@type":"product"'));

  if (hasTitle && (hasPrice || hasProductJson)) {
    return 'ready';
  }

  if (hasProductJson) {
    return 'ready';
  }

  return 'loading';
}
"""


def is_wayfair_captcha_html(html: str) -> bool:
    lowered = html.lower()
    return any(marker in lowered for marker in CAPTCHA_MARKERS)


def is_wayfair_pdp_ready_html(html: str) -> bool:
    if is_wayfair_captcha_html(html):
        return False
    lowered = html.lower()
    if 'application/ld+json' in lowered and '"@type"' in lowered and 'product' in lowered:
        return True
    if '<h1' in lowered and (
        'data-enzyme-id="pricedisplay"' in lowered.replace(' ', '')
        or 'itemprop="price"' in lowered
        or '$' in lowered
    ):
        return True
    return False


def is_wayfair_pdp_blocked_html(html: str) -> bool:
    """True when the page is clearly not a usable PDP."""
    if is_wayfair_captcha_html(html):
        return True
    if is_wayfair_pdp_ready_html(html):
        return False
    # Small non-PDP pages after navigation are usually soft blocks or errors.
    return len(html) < 50_000


def read_pdp_page_state(page: Page) -> PdpPageState:
    try:
        state = page.evaluate(PDP_READY_SCRIPT)
    except Exception as exc:
        logger.debug('PDP state evaluate failed: %s', exc)
        html = page.content()
        if is_wayfair_captcha_html(html):
            return 'captcha'
        if is_wayfair_pdp_ready_html(html):
            return 'ready'
        return 'blocked'

    if state == 'ready':
        return 'ready'
    if state == 'captcha':
        return 'captcha'
    return 'loading'


def wait_for_pdp_ready(page: Page, *, url: str) -> PdpPageState:
    """
    Poll until the PDP is ready, a captcha is resolved, or we time out.

    In headed mode we allow extra time for manual captcha solving.
    """
    deadline = time.monotonic() + pdp_load_timeout_seconds()
    captcha_deadline = time.monotonic() + pdp_captcha_wait_seconds()
    captcha_logged = False

    while time.monotonic() < deadline:
        state = read_pdp_page_state(page)

        if state == 'ready':
            return 'ready'

        if state == 'captcha':
            if not captcha_logged:
                if headless():
                    logger.warning(
                        'PDP captcha detected in headless mode url=%s — cannot solve automatically',
                        url,
                    )
                else:
                    logger.warning(
                        'PDP captcha detected url=%s — solve it in the browser window '
                        '(waiting up to %.0fs)',
                        url,
                        pdp_captcha_wait_seconds(),
                    )
                captcha_logged = True

            if headless():
                return 'captcha'

            if time.monotonic() >= captcha_deadline:
                return 'captcha'

            page.wait_for_timeout(int(pdp_poll_interval_seconds() * 1000))
            continue

        if time.monotonic() >= deadline:
            break

        page.wait_for_timeout(int(pdp_poll_interval_seconds() * 1000))

    final_state = read_pdp_page_state(page)
    if final_state == 'ready':
        return 'ready'
    if final_state == 'captcha':
        return 'captcha'
    return 'blocked'


def humanize_pdp_page(page: Page) -> None:
    """Light scroll + pause so PDP requests look less bot-like."""
    try:
        page.mouse.wheel(0, random.randint(250, 600))
        page.wait_for_timeout(random.randint(500, 1200))
        page.mouse.wheel(0, random.randint(200, 500))
        page.wait_for_timeout(random.randint(400, 900))
    except Exception as exc:
        logger.debug('PDP humanize scroll failed: %s', exc)
