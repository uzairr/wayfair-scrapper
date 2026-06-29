"""Build Wayfair keyword search URLs from pilot/catalog products."""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import quote_plus

from scraper.config import WAYFAIR_SEARCH_TMPL

SYMBOL_CHARS_RE = re.compile(r'[®™©℠]')
BLOCKING_SYMBOLS_RE = re.compile(r'[!@#$%^&*\-]+')

# Wayfair mattress size facet on keyword search (attribute~value).
WAYFAIR_MATTRESS_SIZE_FACET_ATTR = 'a76258'
WAYFAIR_MATTRESS_SIZE_FACET_IDS: dict[str, str] = {
    'twin': '279091',
    'twin_xl': '279092',
    'full': '279093',
    'queen': '279095',
    'king': '279096',
    'cal_king': '279097',
    'split_king': '472447',
    'split_cal_king': '472448',
}


def sanitize_search_text(text: str) -> str:
    """Strip trademark symbols, blocking punctuation, and normalize whitespace."""
    normalized = unicodedata.normalize('NFKD', text or '')
    normalized = SYMBOL_CHARS_RE.sub('', normalized)
    normalized = normalized.replace('\u00ae', '').replace('\u2122', '').replace('\u00a9', '')
    normalized = BLOCKING_SYMBOLS_RE.sub(' ', normalized)
    return re.sub(r'\s+', ' ', normalized).strip()


def resolve_catalog_size(short_description: str | None) -> str | None:
    """Canonical mattress size token from catalog short description."""
    try:
        from matching.utils.size import client_product_size_code

        return client_product_size_code(short_description)
    except ImportError:
        return None


def wayfair_mattress_size_filter(client_size: str | None) -> str | None:
    """Wayfair filters query value for mattress size, e.g. a76258~279092."""
    if not client_size:
        return None
    value_id = WAYFAIR_MATTRESS_SIZE_FACET_IDS.get(client_size)
    if not value_id:
        return None
    return f'{WAYFAIR_MATTRESS_SIZE_FACET_ATTR}~{value_id}'


def format_search_filters_suffix(client_size: str | None) -> str:
    facet = wayfair_mattress_size_filter(client_size)
    if not facet:
        return ''
    return f'&filters={facet}'


def format_wayfair_search_url(query_text: str, *, client_size: str | None = None) -> str:
    encoded = quote_plus(query_text)
    filters_suffix = format_search_filters_suffix(client_size)
    return WAYFAIR_SEARCH_TMPL.format(query=encoded, filters_suffix=filters_suffix)


def dedupe_manufacturer_prefix(manufacturer: str, description: str) -> str:
    """Avoid repeating the manufacturer when it already starts the description."""
    mfr = sanitize_search_text(manufacturer)
    desc = sanitize_search_text(description)
    if not mfr:
        return desc
    if not desc:
        return mfr

    mfr_tokens = [token for token in re.sub(r'[^a-z0-9]+', ' ', mfr.lower()).split() if token]
    desc_lower = desc.lower()
    if mfr_tokens and desc_lower.startswith(mfr_tokens[0]):
        return desc
    if desc_lower.startswith(mfr.lower()):
        return desc
    return f'{mfr} {desc}'.strip()


def _strip_size_from_line(text: str) -> str:
    try:
        from matching.utils.size import strip_size_tokens

        return strip_size_tokens(text)
    except ImportError:
        return text


def build_search_query_variants(
    *,
    manufacturer: str,
    short_description: str,
    collection: str = '',
) -> list[str]:
    """
    Progressive search queries from most to least specific.

    Size is omitted from primary queries; gate_size enforces variant alignment.
    """
    combined = dedupe_manufacturer_prefix(manufacturer, short_description)
    if not combined:
        return []

    line_without_size = _strip_size_from_line(combined)
    mfr = sanitize_search_text(manufacturer)

    variants: list[str] = []
    if mfr and line_without_size and not line_without_size.lower().startswith(mfr.lower()):
        variants.append(f'{mfr} {line_without_size}'.strip())
    if line_without_size:
        variants.append(line_without_size)

    collection_name = sanitize_search_text(collection)
    if collection_name and line_without_size:
        collection_query = f'{mfr} {collection_name} {line_without_size}'.strip() if mfr else f'{collection_name} {line_without_size}'.strip()
        variants.append(collection_query)

    if combined != line_without_size:
        variants.append(combined)

    seen: set[str] = set()
    unique: list[str] = []
    for variant in variants:
        key = variant.lower()
        if not variant or key in seen:
            continue
        seen.add(key)
        unique.append(variant)
    return unique


def build_search_query(
    *,
    manufacturer: str,
    short_description: str,
    collection: str = '',
) -> str:
    """Primary URL-encoded query (first variant)."""
    variants = build_search_query_variants(
        manufacturer=manufacturer,
        short_description=short_description,
        collection=collection,
    )
    text = variants[0] if variants else ''
    return quote_plus(text)


def build_search_url(
    *,
    manufacturer: str,
    short_description: str,
    collection: str = '',
    client_size: str | None = None,
) -> str:
    variants = build_search_query_variants(
        manufacturer=manufacturer,
        short_description=short_description,
        collection=collection,
    )
    text = variants[0] if variants else ''
    size = client_size if client_size is not None else resolve_catalog_size(short_description)
    return format_wayfair_search_url(text, client_size=size)


def iter_search_urls(
    *,
    manufacturer: str,
    short_description: str,
    collection: str = '',
    client_size: str | None = None,
) -> list[tuple[str, str]]:
    """Return (tier_label, url) pairs for primary and fallback listing searches."""
    variants = build_search_query_variants(
        manufacturer=manufacturer,
        short_description=short_description,
        collection=collection,
    )
    size = client_size if client_size is not None else resolve_catalog_size(short_description)
    labels = ('primary', 'fallback_line', 'fallback_collection', 'fallback_full')
    urls: list[tuple[str, str]] = []
    for index, text in enumerate(variants):
        label = labels[index] if index < len(labels) else f'fallback_{index}'
        urls.append((label, format_wayfair_search_url(text, client_size=size)))
    return urls
