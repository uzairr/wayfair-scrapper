"""JSON run logs compatible with lake-effect pilot_scrape format."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from scraper.config import DEFAULT_LOG_DIR


def _log_path(run_id: str | None = None) -> Path:
    DEFAULT_LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = run_id or datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    return DEFAULT_LOG_DIR / f'pilot_scrape_{stamp}.json'


def new_run_log(*, dry_run: bool = False) -> dict:
    return {
        'started_at': datetime.now(timezone.utc).isoformat(),
        'dry_run': dry_run,
        'source': 'playwright-chrome',
        'entries': [],
        'summary': {
            'total_fetches': 0,
            'successful_fetches': 0,
            'failed_fetches': 0,
            'total_candidates': 0,
            'total_matches': 0,
            'matches_by_gate': {'sku': 0, 'fuzzy': 0, 'semantic': 0},
            'detail_fetches': 0,
            'detail_writes': 0,
            'detail_skipped_fresh': 0,
            'detail_failures': 0,
            'reject_reasons': {},
        },
    }


def serialize_candidate_for_log(candidate: dict, evaluation: dict | None = None) -> dict:
    payload = {
        'title': candidate.get('title'),
        'price': candidate.get('price'),
        'url': candidate.get('url'),
        'sku': candidate.get('sku'),
        'identifiers': candidate.get('identifiers') or [],
        'manufacturer': candidate.get('manufacturer'),
        'color': candidate.get('color'),
        'collection': candidate.get('collection'),
        'size': candidate.get('size'),
        'size_label': candidate.get('size_label'),
        'piid': candidate.get('piid'),
        'variant_label': candidate.get('variant_label'),
    }
    if evaluation:
        payload.update({
            'sku_gate': evaluation.get('sku_gate'),
            'semantic_score': evaluation.get('semantic_score'),
            'semantic_threshold': evaluation.get('semantic_threshold'),
            'matched': evaluation.get('matched'),
            'gate': evaluation.get('gate'),
            'reject_reason': evaluation.get('reject_reason'),
            'client_size': evaluation.get('client_size'),
            'candidate_size': evaluation.get('candidate_size'),
            'size_gate': evaluation.get('size_gate'),
            'price_in_range': evaluation.get('price_in_range'),
        })
    return payload


def append_entry(
    log: dict,
    *,
    model: str,
    site: str,
    search_url: str,
    candidate_count: int,
    matches: list[dict],
    candidates: list[dict] | None = None,
    candidate_evaluations: list[dict] | None = None,
    error: str | None = None,
    source: str = 'playwright-chrome',
) -> None:
    evaluations_by_url = {
        evaluation['url']: evaluation
        for evaluation in (candidate_evaluations or [])
        if evaluation.get('url')
    }
    entry = {
        'model': model,
        'site': site,
        'search_url': search_url,
        'source': source,
        'candidate_count': candidate_count,
        'match_count': len(matches),
        'candidates': [
            serialize_candidate_for_log(
                candidate,
                evaluations_by_url.get(candidate.get('url')),
            )
            for candidate in (candidates or [])
        ],
        'matches': [
            {
                'title': match.get('title'),
                'price': match.get('price'),
                'url': match.get('url'),
                'gate': match.get('gate'),
                'confidence': match.get('confidence'),
                'size': match.get('size'),
                'size_label': match.get('size_label'),
                'piid': match.get('piid'),
            }
            for match in matches
        ],
        'api_cost': None,
        'error': error,
    }
    log['entries'].append(entry)

    summary = log['summary']
    summary['total_fetches'] += 1
    if error:
        summary['failed_fetches'] += 1
    else:
        summary['successful_fetches'] += 1
    summary['total_candidates'] += candidate_count
    summary['total_matches'] += len(matches)
    for match in matches:
        gate = match.get('gate')
        if gate in summary['matches_by_gate']:
            summary['matches_by_gate'][gate] += 1

    reject_counts = summary.setdefault('reject_reasons', {})
    for evaluation in (candidate_evaluations or []):
        reason = evaluation.get('reject_reason')
        if reason:
            reject_counts[reason] = reject_counts.get(reason, 0) + 1


def append_detail_result(log: dict, *, status: str) -> None:
    summary = log['summary']
    if status == 'written':
        summary['detail_writes'] += 1
        summary['detail_fetches'] += 1
    elif status == 'skipped_fresh':
        summary['detail_skipped_fresh'] += 1
    elif status == 'failed':
        summary['detail_failures'] += 1
        summary['detail_fetches'] += 1


def finalize_log(log: dict) -> dict:
    log['finished_at'] = datetime.now(timezone.utc).isoformat()
    return log


def write_log(log: dict, run_id: str | None = None) -> Path:
    path = _log_path(run_id)
    path.write_text(json.dumps(log, indent=2), encoding='utf-8')
    return path
