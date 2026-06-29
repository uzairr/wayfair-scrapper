import unittest
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scraper.django_setup import prepare_django_environment

prepare_django_environment()

from scraper.query import (  # noqa: E402
    build_search_query,
    build_search_query_variants,
    format_wayfair_search_url,
    iter_search_urls,
    sanitize_search_text,
    wayfair_mattress_size_filter,
)


class SearchQueryTests(unittest.TestCase):
    def test_sanitize_strips_trademark_symbols(self):
        raw = 'Tempur-LuxeBreeze® Medium Hybrid Twin XL'
        cleaned = sanitize_search_text(raw)
        self.assertNotIn('®', cleaned)
        self.assertIn('LuxeBreeze', cleaned)

    def test_sanitize_strips_blocking_symbols(self):
        raw = 'Tempur!@# LuxeBreeze$%^ Medium & Hybrid *-'
        cleaned = sanitize_search_text(raw)
        for symbol in '!@#$%^&*-':
            self.assertNotIn(symbol, cleaned)
        self.assertIn('Tempur LuxeBreeze Medium Hybrid', cleaned)

    def test_sanitize_replaces_hyphen_with_space(self):
        self.assertEqual(
            sanitize_search_text('Tempur-LuxeBreeze Medium Hybrid'),
            'Tempur LuxeBreeze Medium Hybrid',
        )

    def test_dedupes_manufacturer_prefix(self):
        variants = build_search_query_variants(
            manufacturer='Tempur-pedic',
            short_description='Tempur-LuxeBreeze® Medium Hybrid Twin XL',
        )
        self.assertTrue(variants)
        self.assertNotIn('®', variants[0])
        self.assertNotIn('Tempur-pedic Tempur-pedic', variants[0])

    def test_primary_query_omits_size_from_keyword(self):
        query = build_search_query(
            manufacturer='Tempur-pedic',
            short_description='Tempur-LuxeBreeze® Medium Hybrid Twin XL',
        )
        self.assertNotIn('Twin', query)
        self.assertNotIn('XL', query)
        self.assertIn('LuxeBreeze', query)

    def test_stearns_query_is_readable(self):
        query = build_search_query(
            manufacturer='Stearns & Foster',
            short_description='Estate Firm Tight Top Twin Long',
            collection='Estate',
        )
        self.assertIn('Stearns', query)
        self.assertIn('Estate', query)
        self.assertNotIn('%C2%AE', query)
        self.assertNotIn('%26', query)

    def test_wayfair_size_filter_mapping(self):
        self.assertEqual(wayfair_mattress_size_filter('twin_xl'), 'a76258~279092')
        self.assertEqual(wayfair_mattress_size_filter('queen'), 'a76258~279095')
        self.assertIsNone(wayfair_mattress_size_filter(None))

    def test_search_url_includes_size_filter_when_catalog_size_known(self):
        url = format_wayfair_search_url(
            'Tempur LuxeBreeze Medium Hybrid',
            client_size='twin_xl',
        )
        self.assertIn('keyword=Tempur+LuxeBreeze+Medium+Hybrid', url)
        self.assertIn('filters=a76258~279092', url)

    def test_iter_search_urls_applies_size_filter_from_description(self):
        tiers = iter_search_urls(
            manufacturer='Tempur-pedic',
            short_description='Tempur-LuxeBreeze® Medium Hybrid Twin XL',
        )
        self.assertTrue(tiers)
        self.assertIn('filters=a76258~279092', tiers[0][1])


if __name__ == '__main__':
    unittest.main()
