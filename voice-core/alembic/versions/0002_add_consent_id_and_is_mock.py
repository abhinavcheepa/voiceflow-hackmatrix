"""0002_add_consent_id_and_is_mock

Revision ID: 0002_add_consent_id_and_is_mock
Revises: 0001_initial_schema
Create Date: 2026-11-22 00:01:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = '0002_add_consent_id_and_is_mock'
down_revision: Union[str, None] = '0001_initial_schema'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add consent_id to voices
    op.add_column('voices', sa.Column('consent_id', sa.String(length=64), nullable=True))

    # Add is_mock to provider_calls with default false
    op.add_column('provider_calls', sa.Column('is_mock', sa.Boolean(), nullable=False, server_default=sa.text('false')))


def downgrade() -> None:
    op.drop_column('provider_calls', 'is_mock')
    op.drop_column('voices', 'consent_id')

