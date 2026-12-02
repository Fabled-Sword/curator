"""Quart app factory."""

import logging
from datetime import UTC, datetime

from quart import Quart

from .api import all_blueprints
from .config import get_config
from .frontend import frontend_bp


def create_app() -> Quart:
    cfg = get_config()
    logging.basicConfig(level=cfg.log_level)

    app = Quart(__name__)
    app.secret_key = cfg.secret_key
    # When this process started: the first account can be made within the
    # setup window after it (gate.setup_state).
    app.config["CURATOR_STARTED_AT"] = datetime.now(UTC)

    # Stream files in 4 MiB chunks instead of Quart's 8 KiB default. The image
    # library lives on a CIFS/SMB share (mounted rsize=4 MiB), so 8 KiB reads
    # meant ~19k network round-trips for one large original — 30–58s downloads
    # that starved both the GPU agent and the browser. 4 MiB matches the mount's read size → one round-trip per read,
    # ~500× fewer. buffer_size is the MAX read, so small thumbnails still read in
    # a single gulp, and Range/mime/ETag/conditional handling lives on Response,
    # so this keeps all of it. Guarded so a future Quart-internal change can't
    # break boot — worst case we fall back to the slow default.
    try:
        from quart.wrappers.response import FileBody
        FileBody.buffer_size = 4 * 1024 * 1024
    except Exception:
        logging.getLogger(__name__).warning(
            "could not raise FileBody.buffer_size — file serving stays on 8 KiB chunks"
        )

    for bp in all_blueprints():
        app.register_blueprint(bp)
    # Registered last so /api/* routes win over the SPA catch-all.
    app.register_blueprint(frontend_bp)

    # Every /api route, /content and /thumbs require a signed-in account (or
    # the GPU agent's token on its own paths); see gate.py.
    from . import gate

    app.before_request(gate.require_sign_in)
    app.after_request(gate.add_https_headers)

    @app.before_serving
    async def _announce_setup_window():
        await gate.announce_setup_window(app)

    @app.after_serving
    async def _dispose_db_engine() -> None:
        from .extensions import dispose_engine
        await dispose_engine()

    return app
