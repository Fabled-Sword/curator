import importlib

import pytest

from backend.app.services.platforms import (
    PLATFORMS,
    PlatformInfo,
    known_platform_keys,
    to_dict,
)


def test_known_platform_keys_are_the_supported_four():
    # The original five, less pixiv (retired).
    assert known_platform_keys() == frozenset({
        "patreon", "subscribestar", "hentaifoundry", "discord",
    })


def test_pixiv_is_retired():
    # Unregistering is what switches pixiv off: the
    # registry feeds /api/platforms, the source validator and the download
    # guard, so this one absence is load-bearing everywhere else.
    assert "pixiv" not in PLATFORMS
    assert "pixiv" not in known_platform_keys()


def test_pixiv_code_and_tables_are_gone():
    """Phase 1 made pixiv unreachable; this is
    the guard that it stays deleted rather than drifting back in.

    Both halves assert absence from a DATA STRUCTURE — the module table and the
    declarative metadata — not from prose. The trap is an absence
    check against a comment, which passes the moment someone rewords the
    comment; a re-added module or a re-declared table cannot hide from these.

    DeviantArt is the reason this exists: it was retired in code on
    2026-08-27 and its credential row was still sitting in the database seven
    weeks later. A retirement nothing asserts is a retirement that
    half-happens.
    """
    from backend.app.models.base import Base

    for module in (
        "backend.app.services.pixiv_client",
        "backend.app.services.pixiv_downloader",
        "backend.app.services.pixiv_ingester",
        "backend.app.services.platforms.pixiv",
        "backend.app.models.pixiv_seen_media",
        "backend.app.models.pixiv_failed_media",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(module)

    # Alembic 0102 drops these; nothing may re-declare them.
    assert "pixiv_seen_media" not in Base.metadata.tables
    assert "pixiv_failed_media" not in Base.metadata.tables


def test_fanbox_not_in_registry():
    # Sanity check — 'fanbox' was once added by mistake; it's not a supported platform.
    assert "fanbox" not in PLATFORMS


def test_deviantart_is_retired():
    # DeviantArt was dropped on 2026-07-05 (FC downloaders = ART-
    # DEDICATED services only). The registry is what /api/platforms, the
    # source validator and the credential validator all read, so its absence
    # here is what actually retires the platform everywhere else.
    assert "deviantart" not in PLATFORMS


@pytest.mark.parametrize("module", [
    "backend.app.services.download_service",
    "backend.app.services.gallery_dl",
    "backend.app.services.patreon_client",
    "backend.app.services.subscribestar_client",
    "backend.app.services.discord_client",
    "backend.app.services.credential_service",
    "backend.app.services.scheduler_service",
    "backend.app.services.extension_service",
    "backend.app.tasks.download",
    "backend.app.tasks.external",
    "backend.app.api.credentials",
    "backend.app.api.downloads",
    "backend.app.api.extension",
])
def test_curator_does_not_download(module):
    """Curator imports what a downloader writes into its import folder; it
    fetches nothing itself. The download, credential, schedule and extension
    code is gone, and this keeps it from drifting back in."""
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)


def test_each_platform_has_required_fields():
    for key, info in PLATFORMS.items():
        assert isinstance(info, PlatformInfo)
        assert info.key == key
        assert info.name


def test_to_dict_is_key_and_name():
    assert to_dict(PLATFORMS["patreon"]) == {"key": "patreon", "name": "Patreon"}


def test_post_permalinks_are_built_from_the_sidecar():
    sub = PLATFORMS["subscribestar"].derive_post_url
    assert sub({"post_id": 360360}) == "https://www.subscribestar.com/posts/360360"
    hf = PLATFORMS["hentaifoundry"].derive_post_url
    assert hf({"user": "ann", "index": 7}) == (
        "https://www.hentai-foundry.com/pictures/user/ann/7"
    )
    dc = PLATFORMS["discord"].derive_post_url
    assert dc({"server_id": 1, "channel_id": 2, "message_id": 3}) == (
        "https://discord.com/channels/1/2/3"
    )
    assert PLATFORMS["patreon"].derive_post_url is None
