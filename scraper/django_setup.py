"""Bootstrap Django so we can use catalog/matching ORM and embeddings."""

from __future__ import annotations

import os
import sys

from scraper.config import lake_effect_root, load_environment


def setup_django() -> None:
    """Configure Django once before importing project models."""
    load_environment()
    # Playwright sync API can leave an asyncio loop active; allow sync ORM in the scraper CLI.
    os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
    root = lake_effect_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'pricewatch.settings.local')

    import django
    from django.apps import apps

    if not apps.ready:
        django.setup()
