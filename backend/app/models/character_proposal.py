"""CharacterProposal — a group of untagged pictures whose figures look like
one character, offered to the operator to name.

The nightly grouping job (`services.ml.character_groups`) writes these. The
operator names a group, which tags its pictures with a character, or
dismisses it. A named or dismissed proposal is kept as the decision: a later
rebuild that finds mostly the same pictures does not offer them again.
Pending proposals are replaced on every rebuild, keeping the id of the one a
new group matches, so a link to a group still opens it the next day.

`image_ids` lists the member pictures, the most typical first, and
`region_ids` the figure on each that linked it, in the same order. A figure
region can be re-detected and get a new id, so a missing region falls back
to the picture itself.

`near_tag_id` is the existing character the group's figures resemble most
and `near_score` the mean of its members' best cosines to that character.
`name_votes` is the tagger's guesses over the group: [{name, pictures}],
most pictures first, in the tagger's own spelling.

status is a plain string (no Postgres ENUM): pending | named | dismissed.
"""

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class CharacterProposal(Base):
    __tablename__ = "character_proposal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    image_ids: Mapped[list] = mapped_column(JSON, nullable=False)
    region_ids: Mapped[list] = mapped_column(JSON, nullable=False)
    n_pictures: Mapped[int] = mapped_column(Integer, nullable=False)
    n_artists: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # Mean best figure-pair cosine over every pair of member pictures.
    cohesion: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    near_tag_id: Mapped[int | None] = mapped_column(
        ForeignKey("tag.id", ondelete="SET NULL"), nullable=True
    )
    near_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    name_votes: Mapped[list] = mapped_column(JSON, nullable=False, server_default="[]")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="pending", index=True
    )
    # The character the operator named the group as.
    tag_id: Mapped[int | None] = mapped_column(
        ForeignKey("tag.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class CharacterProposalExclusion(Base):
    """A picture the operator took out of a group. It never rejoins the
    group that carries this proposal's id, on any later rebuild."""

    __tablename__ = "character_proposal_exclusion"

    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("character_proposal.id", ondelete="CASCADE"), primary_key=True
    )
    image_record_id: Mapped[int] = mapped_column(
        ForeignKey("image_record.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
