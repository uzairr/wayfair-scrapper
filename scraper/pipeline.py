"""Orchestrate listing fetch, semantic matching, and DB writes from listing data."""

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
from scraper.query import iter_search_urls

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


def _detail_from_listing_match(match: dict) -> dict:
    """Build the detail payload for write_match from listing + matcher output."""
    return {
        'url': match.get('url') or '',
        'title': match.get('title') or '',
        'price': match.get('price'),
        'sku': match.get('sku') or '',
    }


def _merge_candidates(existing: list[dict], new_items: list[dict]) -> list[dict]:
    merged = list(existing)
    seen = {candidate.get('url') for candidate in existing if candidate.get('url')}
    for candidate in new_items:
        url = candidate.get('url')
        if url and url in seen:
            continue
        if url:
            seen.add(url)
        merged.append(candidate)
    return merged


def run_product(
    browser: WayfairBrowser,
    product: dict,
    *,
    client_product,
    site,
    parser,
    skip_detail: bool = False,
    write_db: bool = True,
    log: dict | None = None,
) -> ProductRunResult:
    from matching.engine import run_with_evaluations
    from prices.parsers.identifiers import enrich_candidate
    from prices.scrapers.wayfair.urls import canonical_wayfair_url
    from prices.writer import match_is_fresh, write_match

    model = product['model']
    catalog_size = None
    if client_product is not None:
        from matching.utils.size import client_product_size_code

        catalog_size = client_product_size_code(client_product.short_description)
    search_tiers = iter_search_urls(
        manufacturer=product['manufacturer'],
        short_description=product['short_description'],
        collection=product.get('collection') or '',
        client_size=catalog_size,
    )[:2]
    result = ProductRunResult(model=model, search_url=search_tiers[0][1] if search_tiers else '')

    if client_product is None:
        result.error = f'ClientProduct {model} not found in database'
        return result

    if client_product.embedding is None:
        result.error = f'ClientProduct {model} has no embedding — run generate_embeddings first'
        return result

    if site is None:
        result.error = 'CompetitorSite wayfair.com not found — run seed_competitor_sites'
        return result

    candidates: list[dict] = []
    evaluations: list[dict] = []
    matches: list[dict] = []
    threshold_setting = _site_threshold_setting()

    for tier_index, (tier_label, search_url) in enumerate(search_tiers):
        fetch = browser.fetch_listing(search_url)
        if fetch.error:
            result.error = fetch.error
            return result
        if fetch.blocked:
            result.error = 'Wayfair bot-block page detected'
            return result

        tier_candidates = [enrich_candidate(candidate) for candidate in fetch.candidates]
        if not tier_candidates and fetch.html:
            tier_candidates = parser.parse_listing(fetch.html)

        for candidate in tier_candidates:
            if candidate.get('url'):
                candidate['url'] = canonical_wayfair_url(candidate['url'])

        candidates = _merge_candidates(candidates, tier_candidates)
        tier_matches, tier_evaluations = run_with_evaluations(
            client_product,
            candidates,
            semantic_threshold=threshold_setting,
        )

        result.search_url = search_url
        evaluations = tier_evaluations
        matches = tier_matches

        if matches:
            logger.info('Match found on %s search tier=%s model=%s', tier_label, tier_index + 1, model)
            break

        if tier_index < len(search_tiers) - 1:
            logger.info(
                'No match on %s tier for model=%s; trying fallback search (%s)',
                tier_label,
                model,
                search_tiers[tier_index + 1][0],
            )

    result.candidate_count = len(candidates)
    result.candidates = candidates
    result.matches = matches
    result.candidate_evaluations = evaluations

    for match in matches:
        if match.get('url'):
            match['url'] = canonical_wayfair_url(match['url'])

    if not skip_detail and write_db and matches:
        for match in matches:
            url = match.get('url') or ''
            if not url:
                continue
            if match_is_fresh(client_product, site, url):
                logger.info('Match skipped (fresh) model=%s url=%s', model, url)
                if log is not None:
                    append_detail_result(log, status='skipped_fresh')
                continue

            detail = _detail_from_listing_match(match)
            if detail.get('price') is None:
                logger.warning(
                    'Match missing listing price, cannot write model=%s url=%s',
                    model,
                    url,
                )
                if log is not None:
                    append_detail_result(log, status='failed')
                continue

            try:
                write_match(client_product, site, detail, match)
            except Exception:
                logger.exception('Match write failed model=%s url=%s', model, url)
                if log is not None:
                    append_detail_result(log, status='failed')
                continue

            logger.info(
                'Match written model=%s url=%s gate=%s confidence=%s',
                model,
                url,
                match.get('gate'),
                match.get('confidence'),
            )
            if log is not None:
                append_detail_result(log, status='written')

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
                log=log,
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
