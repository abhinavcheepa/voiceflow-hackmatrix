"""0005_tenants_table

Revision ID: 0005_tenants_table
Revises: 0004_tenant_api_keys
Create Date: 2026-11-24 19:30:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = '0005_tenants_table'
down_revision: Union[str, None] = '0004_tenant_api_keys'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'tenants',
        sa.Column('id', sa.String(length=64), primary_key=True),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now()),
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "INSERT INTO tenants (id, name, created_at) "
            "SELECT DISTINCT tenant_id, 'Default Tenant', NOW() FROM tenant_api_keys "
            "ON CONFLICT (id) DO NOTHING;"
        )
    else:
        op.execute(
            "INSERT OR IGNORE INTO tenants (id, name, created_at) "
            "SELECT DISTINCT tenant_id, 'Default Tenant', CURRENT_TIMESTAMP FROM tenant_api_keys;"
        )


def downgrade() -> None:
    op.drop_table('tenants')
