"""0003_add_stock_voice_mappings_and_audio_assets

Revision ID: 0003_add_stock_voice_mappings_and_audio_assets
Revises: 0002_add_consent_id_and_is_mock
Create Date: 2026-11-23 18:55:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = '0003_stock_and_assets'
down_revision: Union[str, None] = '0002_add_consent_id_and_is_mock'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'stock_voice_mappings',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('voice_id', sa.String(length=64), nullable=False),
        sa.Column('provider_name', sa.String(length=64), nullable=False),
        sa.Column('provider_voice_id', sa.String(length=64), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true'))
    )
    op.create_index('ix_stock_voice_mappings_voice_id', 'stock_voice_mappings', ['voice_id'])

    op.create_table(
        'audio_assets',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('tenant_id', sa.String(length=64), nullable=False, server_default='default'),
        sa.Column('voice_id', sa.String(length=64), nullable=True),
        sa.Column('path', sa.Text(), nullable=False),
        sa.Column('kind', sa.String(length=32), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now())
    )
    op.create_index('ix_audio_assets_voice_id', 'audio_assets', ['voice_id'])


def downgrade() -> None:
    op.drop_index('ix_audio_assets_voice_id', table_name='audio_assets')
    op.drop_table('audio_assets')
    op.drop_index('ix_stock_voice_mappings_voice_id', table_name='stock_voice_mappings')
    op.drop_table('stock_voice_mappings')

