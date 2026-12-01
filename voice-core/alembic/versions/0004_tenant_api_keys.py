"""0004_tenant_api_keys

Revision ID: 0004_tenant_api_keys
Revises: 0003_stock_and_assets
Create Date: 2026-11-24 15:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = '0004_tenant_api_keys'
down_revision: Union[str, None] = '0003_stock_and_assets'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'tenant_api_keys',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('tenant_id', sa.String(length=64), nullable=False),
        sa.Column('key_hash', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False, server_default='Default Key'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
        sa.Column('revoked_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_tenant_api_keys_tenant_id', 'tenant_api_keys', ['tenant_id'])
    op.create_index('ix_tenant_api_keys_key_hash', 'tenant_api_keys', ['key_hash'], unique=True)


def downgrade() -> None:
    op.drop_index('ix_tenant_api_keys_key_hash', table_name='tenant_api_keys')
    op.drop_index('ix_tenant_api_keys_tenant_id', table_name='tenant_api_keys')
    op.drop_table('tenant_api_keys')

