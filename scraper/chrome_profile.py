"""Copy a real Chrome profile into an isolated scraper user-data directory."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from scraper.config import (
    DEFAULT_CHROME_PROFILE,
    chrome_launch_paths,
    chrome_source_profile_paths,
    uses_system_chrome_profile,
)

logger = logging.getLogger(__name__)

LOCK_FILES = ('SingletonLock', 'SingletonCookie', 'SingletonSocket', 'lockfile')


def _remove_lock_files(profile_root: Path) -> None:
    for name in LOCK_FILES:
        lock_path = profile_root / name
        if lock_path.exists():
            lock_path.unlink(missing_ok=True)


def sync_chrome_profile(*, force: bool = False) -> Path:
    """
    Copy CHROME_SOURCE_* into CHROME_USER_DATA_DIR for Playwright launch.

    Chrome must be fully closed before syncing, or files may be incomplete.
    """
    source_user_data, source_profile = chrome_source_profile_paths()
    dest_user_data, _ = chrome_launch_paths()

    if source_user_data is None or source_profile is None:
        raise RuntimeError(
            'Profile sync requires CHROME_SOURCE_USER_DATA_DIR and '
            'CHROME_SOURCE_PROFILE_DIRECTORY in .env'
        )

    source_profile_dir = source_user_data / source_profile
    if not source_profile_dir.is_dir():
        raise RuntimeError(f'Source profile not found: {source_profile_dir}')

    if dest_user_data.exists() and not force:
        marker = dest_user_data / '.profile-synced'
        if marker.exists():
            logger.info('Using existing synced profile at %s', dest_user_data)
            return dest_user_data

    logger.info(
        'Syncing Chrome profile %s -> %s (close Chrome before this step)',
        source_profile_dir,
        dest_user_data,
    )

    if dest_user_data.exists():
        shutil.rmtree(dest_user_data)

    dest_user_data.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_profile_dir, dest_user_data / 'Default', dirs_exist_ok=True)

    local_state_src = source_user_data / 'Local State'
    if local_state_src.exists():
        shutil.copy2(local_state_src, dest_user_data / 'Local State')
        _rewrite_local_state_for_default(dest_user_data / 'Local State')

    _remove_lock_files(dest_user_data)
    _remove_lock_files(dest_user_data / 'Default')
    (dest_user_data / '.profile-synced').write_text(source_profile, encoding='utf-8')
    return dest_user_data


def _rewrite_local_state_for_default(local_state_path: Path) -> None:
    """Point copied Local State at the Default profile folder."""
    try:
        payload = json.loads(local_state_path.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError):
        return

    info_cache = payload.get('profile', {}).get('info_cache', {})
    if source_profile := next(iter(info_cache), None):
        info_cache['Default'] = info_cache.pop(source_profile, {'name': 'Default'})
        payload.setdefault('profile', {})['last_used'] = 'Default'
        local_state_path.write_text(json.dumps(payload), encoding='utf-8')


def prepare_chrome_profile() -> Path:
    """Resolve launch user-data dir and sync from source profile when configured."""
    if uses_system_chrome_profile():
        raise RuntimeError(
            'Playwright cannot use your live Chrome User Data folder directly. '
            'Set CHROME_USER_DATA_DIR=.chrome-profile-wayfair and configure '
            'CHROME_SOURCE_USER_DATA_DIR + CHROME_SOURCE_PROFILE_DIRECTORY, '
            'or set CHROME_CDP_URL to attach to Chrome started with '
            '--remote-debugging-port=9222.'
        )

    user_data_dir, profile_directory = chrome_launch_paths()
    if profile_directory:
        raise RuntimeError(
            'CHROME_PROFILE_DIRECTORY only works with the live Chrome User Data folder. '
            'For the isolated scraper profile, run profile sync instead.'
        )

    from scraper.config import chrome_sync_profile_on_start

    source_user_data, source_profile = chrome_source_profile_paths()
    if chrome_sync_profile_on_start() and source_user_data and source_profile:
        return sync_chrome_profile()

    user_data_dir.mkdir(parents=True, exist_ok=True)
    return user_data_dir
