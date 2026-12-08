"""Process-wide asset manager shared by every module."""

import pygame

from scripts.core.asset_manager import AssetManager

asset_manager = AssetManager("assets", use_cache=True)


def load_assets(loading_screen=None) -> None:
    """Load all game assets into the shared `AssetManager`."""
    asset_manager.load(loading_screen=loading_screen)


def get_asset(name: str) -> pygame.Surface:
    """Return the loaded surface named `name` from the shared manager."""
    return asset_manager.get(name)
