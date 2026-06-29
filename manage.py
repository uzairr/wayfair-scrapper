#!/usr/bin/env python
"""Django management CLI for the Wayfair scraper workspace."""
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> None:
    from scraper.django_setup import prepare_django_environment

    prepare_django_environment()

    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Activate the project venv and install requirements.txt."
        ) from exc

    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
