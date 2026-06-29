#!/usr/bin/env python3
"""Convenience launcher: python run_scraper.py [--model 53001330] [--no-db]"""

from scraper.__main__ import main

if __name__ == '__main__':
    raise SystemExit(main())
