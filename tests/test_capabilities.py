"""Every route names the capability it needs, and each role gets what
its preset says."""

import pytest
from quart import Quart

from backend.app import create_app
from backend.app.capabilities import (
    ADMIN,
    AGENT,
    CAPABILITIES,
    OPEN,
    ROUTES,
    SHARE,
    TAG,
    VIEW,
    capabilities_of,
)

# Quart's own static-file route; the app serves no files through it.
_BUILT_IN = {"static"}


def undeclared(app: Quart) -> set[str]:
    """Endpoints in the app's URL map that the capability table doesn't name."""
    return {r.endpoint for r in app.url_map.iter_rules()} - _BUILT_IN - set(ROUTES)


def test_every_route_names_its_capability():
    assert undeclared(create_app()) == set()


def test_an_undeclared_route_is_reported():
    app = create_app()

    async def probe():
        return "probe"

    app.add_url_rule("/api/probe", "probe", probe)
    assert undeclared(app) == {"probe"}


def test_every_entry_names_a_real_route_and_a_known_capability():
    endpoints = {r.endpoint for r in create_app().url_map.iter_rules()}
    assert set(ROUTES) - endpoints == set()
    assert set(ROUTES.values()) <= set(CAPABILITIES) | {OPEN, AGENT}


def test_roles_are_presets_and_can_tag_adjusts_tagging():
    assert capabilities_of("admin", None) == set(CAPABILITIES)
    assert capabilities_of("editor", None) == set(CAPABILITIES) - {ADMIN}
    assert capabilities_of("viewer", None) == {VIEW, SHARE}
    assert TAG in capabilities_of("viewer", True)
    assert TAG not in capabilities_of("editor", False)
    assert capabilities_of("unknown", None) == set()


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.parametrize(("role", "can_tag", "browse", "tag", "settings"), [
    ("viewer", None, 200, 403, 403),
    ("viewer", True, 200, 400, 403),
    ("editor", None, 200, 400, 403),
    ("editor", False, 200, 403, 403),
    ("admin", None, 200, 400, 200),
])
async def test_what_each_role_can_reach(client_as, role, can_tag, browse, tag, settings):
    # POST /api/tags with no name is refused by the route itself (400), so
    # reaching that 400 shows the account got past the capability check.
    async with client_as(role, can_tag) as c:
        assert (await c.get("/api/platforms")).status_code == browse
        assert (await c.post("/api/tags", json={})).status_code == tag
        answer = await c.get("/api/settings/import")
        assert answer.status_code == settings
        if settings == 403:
            assert (await answer.get_json()) == {"error": "not_allowed", "needs": ADMIN}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_who_am_i_lists_the_accounts_capabilities(client_as):
    async with client_as("viewer") as c:
        account = (await (await c.get("/api/auth/me")).get_json())["account"]
    assert account["capabilities"] == sorted([VIEW, SHARE])
