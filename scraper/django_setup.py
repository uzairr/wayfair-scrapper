"""Bootstrap Django so we can use catalog/matching ORM and embeddings."""

from __future__ import annotations

import os
import sys

from scraper.config import lake_effect_root, load_environment


def prepare_django_environment():
    """Load .env, add lake-effect to sys.path, set Django settings module."""
    load_environment()
    os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
    root = lake_effect_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'pricewatch.settings.local')
    return root


def setup_django() -> None:
    """Configure Django once before importing project models."""
    prepare_django_environment()

    import django
    from django.apps import apps

    if not apps.ready:
        django.setup()
