"""Orchestrate listing fetch, semantic matching, and optional DB writes."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from scraper.browser import WayfairBrowser
from scraper.config import (
    PILOT_PRODUCTS_PATH,
    request_delay_seconds,
    semantic_threshold,
)
from scraper.django_setup import setup_django
from scraper.log import append_detail_result, append_entry, finalize_log, new_run_log, write_log
from scraper.query import build_search_url

logger = logging.getLogger(__name__)


@dataclass
class ProductRunResult:
    model: str
    search_url: str
    candidate_count: int = 0
    candidates: list[dict] = field(default_factory=list)
    matches: list[dict] = field(default_factory=list)
    candidate_evaluations: list[dict] = field(default_factory=list)
    error: str | None = None


def load_pilot_products(path: Path | None = None) -> list[dict]:
    source = path or PILOT_PRODUCTS_PATH
    payload = json.loads(source.read_text(encoding='utf-8'))
    return payload['products']


def _site_threshold_setting() -> int:
    """Convert float cosine threshold (0.72) to CompetitorSite fuzzy_threshold (72)."""
    threshold = semantic_threshold()
    if threshold <= 1:
        return int(round(threshold * 100))
    return int(threshold)


def run_product(
    browser: WayfairBrowser,
    product: dict,
    *,
    client_product,
    site,
    parser,
    skip_detail: bool = False,
    write_db: bool = True,
) -> ProductRunResult:
    from matching.engine import run_with_evaluations
    from prices.parsers.generic_html import merge_detail_with_match
    from prices.parsers.identifiers import enrich_candidate
    from prices.scrapers.wayfair.urls import canonical_wayfair_url
    from prices.writer import match_is_fresh, write_match

    model = product['model']
    search_url = build_search_url(
        manufacturer=product['manufacturer'],
        short_description=product['short_description'],
    )
    result = ProductRunResult(model=model, search_url=search_url)

    if client_product is None:
        result.error = f'ClientProduct {model} not found in database'
        return result

    if client_product.embedding is None:
        result.error = f'ClientProduct {model} has no embedding — run generate_embeddings first'
        return result

    if site is None:
        result.error = 'CompetitorSite wayfair.com not found — run seed_competitor_sites'
        return result

    fetch = browser.fetch_listing(search_url)
    if fetch.error:
        result.error = fetch.error
        return result
    if fetch.blocked:
        result.error = 'Wayfair bot-block page detected'
        return result

    candidates = [enrich_candidate(candidate) for candidate in fetch.candidates]
    if not candidates and fetch.html:
        candidates = parser.parse_listing(fetch.html)

    for candidate in candidates:
        if candidate.get('url'):
            candidate['url'] = canonical_wayfair_url(candidate['url'])

    threshold_setting = _site_threshold_setting()
    matches, evaluations = run_with_evaluations(
        client_product,
        candidates,
        semantic_threshold=threshold_setting,
    )

    for match in matches:
        if match.get('url'):
            match['url'] = canonical_wayfair_url(match['url'])

    result.candidate_count = len(candidates)
    result.candidates = candidates
    result.matches = matches
    result.candidate_evaluations = evaluations

    if not skip_detail and write_db and matches:
        for match in matches:
            url = match.get('url') or ''
            if not url:
                continue
            if match_is_fresh(client_product, site, url):
                logger.info('Detail skipped (fresh) model=%s url=%s', model, url)
                continue

            detail_fetch = browser.fetch_detail(url)
            if detail_fetch.error or detail_fetch.blocked:
                logger.warning(
                    'Detail fetch failed model=%s url=%s error=%s blocked=%s',
                    model,
                    url,
                    detail_fetch.error,
                    detail_fetch.blocked,
                )
                continue

            detail = parser.parse_detail(detail_fetch.html)
            detail = merge_detail_with_match(detail, match)
            write_match(client_product, site, detail, match)
            logger.info('Detail written model=%s url=%s', model, url)

    return result


def run_pilot(
    *,
    models: list[str] | None = None,
    skip_detail: bool = False,
    write_db: bool = True,
    run_id: str | None = None,
    products_path: Path | None = None,
) -> Path:
    setup_django()

    from catalog.models import ClientProduct
    from competitors.models import CompetitorSite
    from prices.parsers import get_parser

    products = load_pilot_products(products_path)
    if models:
        model_set = set(models)
        products = [product for product in products if product['model'] in model_set]

    if not products:
        raise ValueError('No pilot products to scrape')

    model_numbers = [product['model'] for product in products]
    client_products = {
        row.model: row
        for row in ClientProduct.objects.filter(model__in=model_numbers)
    }
    site = CompetitorSite.objects.filter(name='wayfair.com').first()
    parser = get_parser('wayfair.com')

    from matching import embedding

    logger.info('Loading EmbeddingGemma encoder for candidate scoring...')
    embedding.get_encoder()

    log = new_run_log(dry_run=False)
    delay = request_delay_seconds()

    with WayfairBrowser() as browser:
        for index, product in enumerate(products):
            logger.info(
                'Scraping model=%s (%s/%s)',
                product['model'],
                index + 1,
                len(products),
            )
            pair_result = run_product(
                browser,
                product,
                client_product=client_products.get(product['model']),
                site=site,
                parser=parser,
                skip_detail=skip_detail,
                write_db=write_db,
            )

            if pair_result.error:
                append_entry(
                    log,
                    model=pair_result.model,
                    site='wayfair.com',
                    search_url=pair_result.search_url,
                    candidate_count=0,
                    candidates=[],
                    matches=[],
                    error=pair_result.error,
                )
                logger.error('FAIL %s: %s', pair_result.model, pair_result.error)
            else:
                append_entry(
                    log,
                    model=pair_result.model,
                    site='wayfair.com',
                    search_url=pair_result.search_url,
                    candidate_count=pair_result.candidate_count,
                    candidates=pair_result.candidates,
                    candidate_evaluations=pair_result.candidate_evaluations,
                    matches=pair_result.matches,
                )
                match_label = (
                    f'{len(pair_result.matches)} match(es)'
                    if pair_result.matches
                    else 'no match'
                )
                logger.info(
                    'OK %s: %s candidates, %s',
                    pair_result.model,
                    pair_result.candidate_count,
                    match_label,
                )

            if index < len(products) - 1:
                logger.info('Waiting %.0fs before next request', delay)
                time.sleep(delay)

    finalize_log(log)
    log_path = write_log(log, run_id=run_id)
    logger.info('Wrote log: %s', log_path)
    return log_path
