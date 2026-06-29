"""CLI entry point: python -m scraper"""

from __future__ import annotations

import argparse
import logging
import sys

from scraper.config import load_environment
from scraper.pipeline import run_pilot


def main(argv: list[str] | None = None) -> int:
    load_environment()

    parser = argparse.ArgumentParser(
        description='Wayfair scraper — Playwright Chrome + EmbeddingGemma cosine matching',
    )
    parser.add_argument(
        '--model',
        action='append',
        dest='models',
        help='Limit to one or more pilot product models (repeatable)',
    )
    parser.add_argument(
        '--skip-detail',
        action='store_true',
        help='Listing + match only; do not write MatchPair rows to the database',
    )
    parser.add_argument(
        '--no-db',
        action='store_true',
        help='Do not write matches to the database',
    )
    parser.add_argument('--log-id', type=str, help='Optional run id for the JSON log filename')
    parser.add_argument('-v', '--verbose', action='store_true', help='Enable debug logging')
    parser.add_argument(
        '--sync-profile',
        action='store_true',
        help='Copy CHROME_SOURCE_* into CHROME_USER_DATA_DIR and exit',
    )
    parser.add_argument(
        '--force-sync-profile',
        action='store_true',
        help='Re-copy the Chrome source profile even if a synced profile already exists',
    )

    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )

    if args.sync_profile or args.force_sync_profile:
        from scraper.chrome_profile import sync_chrome_profile

        path = sync_chrome_profile(force=args.force_sync_profile)
        print(f'Synced Chrome profile to: {path}')
        return 0

    try:
        log_path = run_pilot(
            models=args.models,
            skip_detail=args.skip_detail,
            write_db=not args.no_db,
            run_id=args.log_id,
        )
    except Exception as exc:
        logging.getLogger(__name__).exception('Scraper run failed')
        print(f'Error: {exc}', file=sys.stderr)
        return 1

    print(f'Wrote log: {log_path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
