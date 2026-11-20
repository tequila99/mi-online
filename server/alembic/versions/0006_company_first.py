"""Put the fictional company first in automatically generated interview titles."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_POSITION_FIRST = "(config #>> '{scenario,position}') || ' · ' || (config #>> '{scenario,company}')"
_COMPANY_FIRST = "(config #>> '{scenario,company}') || ' · ' || (config #>> '{scenario,position}')"


def _retitle(previous: str, replacement: str) -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE "session"
            SET config = jsonb_set(config, '{{title}}', to_jsonb({replacement}))
            WHERE config ->> 'title' = ({previous})
            """
        )
    )


def upgrade() -> None:
    _retitle(_POSITION_FIRST, _COMPANY_FIRST)


def downgrade() -> None:
    _retitle(_COMPANY_FIRST, _POSITION_FIRST)
