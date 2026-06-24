"""Build Wayfair keyword search URLs from pilot/catalog products."""

from __future__ import annotations

from urllib.parse import quote_plus

from scraper.config import WAYFAIR_SEARCH_TMPL


def build_search_query(
    *,
    manufacturer: str,
    short_description: str,
) -> str:
    """URL-encoded query string (manufacturer + short description)."""
    parts = [manufacturer, short_description]
    text = ' '.join(part for part in parts if part)
    return quote_plus(text)


def build_search_url(
    *,
    manufacturer: str,
    short_description: str,
) -> str:
    query = build_search_query(
        manufacturer=manufacturer,
        short_description=short_description,
    )
    return WAYFAIR_SEARCH_TMPL.format(query=query)
