"""Environment and runtime configuration."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PILOT_PRODUCTS_PATH = PROJECT_ROOT / 'pilot_products.json'
DEFAULT_LOG_DIR = PROJECT_ROOT / 'logs'
DEFAULT_CHROME_PROFILE = PROJECT_ROOT / '.chrome-profile-wayfair'

WAYFAIR_BASE_URL = 'https://www.wayfair.com'
WAYFAIR_SEARCH_TMPL = 'https://www.wayfair.com/keyword.php?keyword={query}{filters_suffix}'
SEMANTIC_THRESHOLD = 0.72
SEMANTIC_THRESHOLD_SITE_SETTING = 72  # maps to 0.72 via gate_semantic
MAX_CANDIDATES = 80
DEFAULT_REQUEST_DELAY_SECONDS = 90
DEFAULT_PAGE_TIMEOUT_MS = 60_000
DEFAULT_NAVIGATION_WAIT_MS = 3_000
DEFAULT_PDP_NAVIGATION_WAIT_MS = 5_000
DEFAULT_WAYFAIR_DETAIL_DELAY_SECONDS = 60
DEFAULT_PDP_BLOCK_ATTEMPTS = 3
DEFAULT_PDP_BLOCK_RETRY_SECONDS = 60
DEFAULT_PDP_LOAD_TIMEOUT_SECONDS = 45
DEFAULT_PDP_CAPTCHA_WAIT_SECONDS = 180
DEFAULT_PDP_POLL_INTERVAL_SECONDS = 2.5


def lake_effect_root() -> Path:
    """Resolve the Django project that owns catalog/matching models."""
    override = (os.environ.get('LAKE_EFFECT_PROJECT_ROOT') or '').strip()
    if override:
        path = Path(override)
        if path.is_dir():
            return path.resolve()

    sibling = PROJECT_ROOT.parent / 'lake-effect-pricing-system'
    if sibling.is_dir():
        return sibling.resolve()

    raise RuntimeError(
        'Could not find lake-effect-pricing-system. '
        'Set LAKE_EFFECT_PROJECT_ROOT in .env to the Django project path.'
    )


def load_environment() -> None:
    """Load .env from the scraper project root."""
    load_dotenv(PROJECT_ROOT / '.env', override=False)


def chrome_user_data_dir() -> Path:
    raw = (os.environ.get('CHROME_USER_DATA_DIR') or '').strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return DEFAULT_CHROME_PROFILE


def chrome_profile_directory() -> str | None:
    raw = (os.environ.get('CHROME_PROFILE_DIRECTORY') or '').strip()
    return raw or None


def chrome_cdp_url() -> str | None:
    raw = (os.environ.get('CHROME_CDP_URL') or '').strip()
    return raw or None


def chrome_sync_profile_on_start() -> bool:
    return (os.environ.get('CHROME_SYNC_PROFILE_ON_START') or 'true').strip().lower() in {
        '1', 'true', 'yes',
    }


def chrome_source_profile_paths() -> tuple[Path | None, str | None]:
    raw_user_data = (os.environ.get('CHROME_SOURCE_USER_DATA_DIR') or '').strip()
    raw_profile = (os.environ.get('CHROME_SOURCE_PROFILE_DIRECTORY') or '').strip()
    if not raw_user_data or not raw_profile:
        return None, None
    return Path(raw_user_data).expanduser().resolve(), raw_profile


def chrome_launch_paths() -> tuple[Path, str | None]:
    """
    Resolve Playwright persistent-context paths.

    Accepts either:
    - CHROME_USER_DATA_DIR = .../User Data + CHROME_PROFILE_DIRECTORY = Profile 1
    - CHROME_USER_DATA_DIR = .../User Data/Profile 1 (profile suffix auto-detected)
    """
    raw = (os.environ.get('CHROME_USER_DATA_DIR') or '').strip()
    if not raw:
        return DEFAULT_CHROME_PROFILE, None

    path = Path(raw).expanduser().resolve()
    if path.name == 'Profile 1' or path.name == 'Default' or path.name.startswith('Profile '):
        return path.parent, path.name

    return path, chrome_profile_directory()


def uses_system_chrome_profile() -> bool:
    user_data_dir, _ = chrome_launch_paths()
    if user_data_dir == DEFAULT_CHROME_PROFILE:
        return False
    lowered = str(user_data_dir).lower()
    return 'google' in lowered and 'chrome' in lowered and 'user data' in lowered


def chrome_channel() -> str:
    return (os.environ.get('CHROME_CHANNEL') or 'chrome').strip() or 'chrome'


def headless() -> bool:
    return (os.environ.get('HEADLESS') or 'false').strip().lower() in {'1', 'true', 'yes'}


def request_delay_seconds() -> float:
    raw = (os.environ.get('REQUEST_DELAY_SECONDS') or '').strip()
    if raw:
        return float(raw)
    return float(DEFAULT_REQUEST_DELAY_SECONDS)


def semantic_threshold() -> float:
    raw = (os.environ.get('SEMANTIC_THRESHOLD') or '').strip()
    if raw:
        value = float(raw)
        if value > 1:
            return round(value / 100, 3)
        return value
    return SEMANTIC_THRESHOLD


def _float_env(name: str, default: float) -> float:
    raw = (os.environ.get(name) or '').strip()
    if raw:
        return float(raw)
    return default


def _int_env(name: str, default: int) -> int:
    raw = (os.environ.get(name) or '').strip()
    if raw:
        return int(raw)
    return default


def wayfair_detail_delay_seconds() -> float:
    return _float_env('WAYFAIR_DETAIL_DELAY_SECONDS', DEFAULT_WAYFAIR_DETAIL_DELAY_SECONDS)


def pdp_navigation_wait_ms() -> int:
    return _int_env('PDP_NAVIGATION_WAIT_MS', DEFAULT_PDP_NAVIGATION_WAIT_MS)


def pdp_block_attempts() -> int:
    return max(1, _int_env('PDP_BLOCK_ATTEMPTS', DEFAULT_PDP_BLOCK_ATTEMPTS))


def pdp_block_retry_seconds() -> float:
    return _float_env('PDP_BLOCK_RETRY_SECONDS', DEFAULT_PDP_BLOCK_RETRY_SECONDS)


def pdp_load_timeout_seconds() -> float:
    return _float_env('PDP_LOAD_TIMEOUT_SECONDS', DEFAULT_PDP_LOAD_TIMEOUT_SECONDS)


def pdp_captcha_wait_seconds() -> float:
    return _float_env('PDP_CAPTCHA_WAIT_SECONDS', DEFAULT_PDP_CAPTCHA_WAIT_SECONDS)


def pdp_poll_interval_seconds() -> float:
    return _float_env('PDP_POLL_INTERVAL_SECONDS', DEFAULT_PDP_POLL_INTERVAL_SECONDS)
