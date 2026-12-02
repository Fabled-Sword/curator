"""Clear failure state on sources that are disabled.

`failing_sources_clause()` now means "enabled AND erroring", so a disabled
source no longer counts as failing. That fixes what the surfaces REPORT; it
does not touch what the rows already CARRY, and the rows are the reason a
failing-source banner could stay up for days with no way to act on it (a guard does not undo the value already stored).

## The row this exists for

A source the membership sweep stopped as `former_patron`, correctly
clearing its failure state. A deep scan was
armed twenty minutes later — `/backfill` had no `enabled` guard, which this
release also fixes — and could not complete without access, so the recovery
sweep stranded it:

    consecutive_failures = 1
    last_error = "stranded by recovery sweep (no terminal status after time_limit)"

Nothing could clear that. A disabled source is never scheduled, so no
successful run resets the counter; `SourceService.update` clears failure
state only on an explicit disable, and the source was already disabled; and
the card's Retry routes to `/check`, which refuses a disabled source.

## Why every disabled source, not just that one

The clear matches what `SourceService.update` already does when a source is
disabled through the app — "disable the subs you're not paying for without
them lingering as failing" — so this brings rows disabled by any OTHER path
(the membership sweep, a retired platform in 0097) into line with the rows
disabled by hand. Same shape as 0097: a repair migration reaches the live
instance on deploy rather than waiting for someone to find the row.

Enabled sources are untouched — a real failure on a live source must keep
showing.

Revision ID: 0101
Revises: 0100
Create Date: 2026-09-21

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0101"
down_revision: Union[str, None] = "0100"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "UPDATE source SET last_error = NULL, error_type = NULL, "
        "consecutive_failures = 0 "
        "WHERE NOT enabled "
        "AND (last_error IS NOT NULL OR error_type IS NOT NULL "
        "     OR consecutive_failures <> 0)"
    )


def downgrade() -> None:
    # Irreversible by design: the cleared strings and counts are not recorded
    # anywhere, and restoring a failure state nobody can act on would only
    # re-create the banner this removes. There is no story backwards.
    pass
