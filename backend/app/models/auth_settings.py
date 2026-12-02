"""AuthSettings — single-row table for how sign-in behaves.

- `session_days`: how long a browser stays signed in without being used. Each
  use extends it.
- `trusted_proxy_hops`: how many reverse proxies stand in front of Curator.
  It decides which entry of X-Forwarded-For and X-Forwarded-Proto is believed
  (the client's address for the sign-in limit, and whether the request was
  HTTPS, which makes the session cookie Secure). 0 believes no header; 1 suits
  one proxy such as Traefik.
- `setup_window_minutes`: how long after a start the first account can be
  created, while none exists.
- `setup_guide_done_at`: when an admin finished or skipped the guided setup
  that follows the first account (folders, ML, backups). Until then an admin
  is taken to it.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, select
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class AuthSettings(Base):
    __tablename__ = "auth_settings"
    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default="30",
    )
    trusted_proxy_hops: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1",
    )
    setup_window_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=15, server_default="15",
    )
    setup_guide_done_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )

    @classmethod
    async def load(cls, session) -> AuthSettings:
        """The singleton row (id=1), via an async session."""
        return (await session.execute(select(cls).where(cls.id == 1))).scalar_one()

    @classmethod
    def load_sync(cls, session) -> AuthSettings:
        """The singleton row (id=1), via a sync session."""
        return session.execute(select(cls).where(cls.id == 1)).scalar_one()
