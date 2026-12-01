"""Add inbound calling storage. Frozen migration definitions."""

from alembic import op
import sqlalchemy as sa

revision = "0006_inbound_calling"
down_revision = "0005_tenants_table"
branch_labels = None
depends_on = None

def tenant():
    return sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), nullable=False)


def identifier():
    return sa.Column("id", sa.String(64), primary_key=True)


def timestamp(name, required=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=not required)


def money(name):
    return sa.Column(name, sa.Numeric(16, 4))


def child(parent, column):
    return sa.ForeignKeyConstraint(["tenant_id", column], [parent + ".tenant_id", parent + ".id"])


def scoped_id():
    return sa.UniqueConstraint("tenant_id", "id")



def upgrade():
    op.create_table(
        "phone_numbers", identifier(), tenant(),
        sa.Column("e164", sa.String(16), nullable=False, unique=True),
        sa.Column("provider", sa.String(32), nullable=False), sa.Column("provider_ref", sa.String(128)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("agent_id", sa.String(64), nullable=False),
        sa.Column("handoff_number", sa.String(16)), sa.Column("business_hours", sa.JSON, nullable=False),
        sa.Column("challenge_hash", sa.String(64)), timestamp("challenge_expires_at"),
        timestamp("claim_expires_at"), timestamp("created_at", True), timestamp("activated_at"),
        timestamp("last_verified_at"), timestamp("last_heard_at"), sa.Column("error_code", sa.String(64)),
        scoped_id(), sa.CheckConstraint("status IN ('pending','verifying','active','disabled','failed')", name="ck_phone_status"),
    )
    op.create_table(
        "telephony_credentials", identifier(), tenant(),
        sa.Column("provider_ref", sa.String(128), nullable=False, unique=True),
        sa.Column("ciphertext", sa.LargeBinary, nullable=False), timestamp("created_at", True),
        sa.Column("active", sa.Boolean, nullable=False), sa.Index("ix_telephony_credentials_tenant", "tenant_id"),
    )
    op.create_table(
        "calling_policy", sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("recording_enabled", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("retention_days", sa.Integer, nullable=False, server_default="7"),
        sa.Column("max_concurrent", sa.Integer, nullable=False, server_default="2"),
        sa.Column("max_duration_s", sa.Integer, nullable=False, server_default="300"),
        sa.Column("daily_minute_cap", sa.Integer, nullable=False, server_default="60"),
        sa.Column("disclosure_text", sa.Text), sa.CheckConstraint(
            "retention_days BETWEEN 0 AND 365 AND max_concurrent > 0 AND max_duration_s > 0 AND daily_minute_cap > 0",
            name="ck_calling_policy_limits"),
    )
    op.create_table(
        "call_sessions", identifier(), tenant(),
        sa.Column("number_id", sa.String(64), nullable=False), child("phone_numbers", "number_id"),
        sa.Column("provider_call_id", sa.String(128), nullable=False),
        sa.Column("caller_masked", sa.String(24)), sa.Column("caller_hash", sa.String(64)),
        timestamp("started_at", True), timestamp("ended_at"), timestamp("deadline_at", True),
        sa.Column("duration_s", sa.Integer), sa.Column("outcome", sa.String(16)),
        sa.Column("disclosure_played", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("recording_consent", sa.Boolean, nullable=False, server_default=sa.false()),
        money("est_cost"), sa.Column("error_code", sa.String(64)),
        sa.UniqueConstraint("tenant_id", "provider_call_id"), scoped_id(),
        sa.Index("ix_call_sessions_tenant_started", "tenant_id", "started_at"),
        sa.CheckConstraint("outcome IN ('answered','handoff','failed','abandoned')", name="ck_call_outcome"),
    )
    op.create_table(
        "call_events", identifier(), tenant(),
        sa.Column("call_id", sa.String(64), nullable=False), child("call_sessions", "call_id"),
        sa.Column("kind", sa.String(48), nullable=False), sa.Column("payload", sa.JSON, nullable=False),
        timestamp("created_at", True), sa.UniqueConstraint("tenant_id", "call_id", "id"),
        sa.Index("ix_call_events_timeline", "tenant_id", "call_id", "created_at"),
    )
    op.create_table(
        "usage_meter", sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("usage_day", sa.Date, primary_key=True), sa.Column("seconds", sa.Integer, nullable=False, server_default="0"),
        sa.Column("completed_calls", sa.Integer, nullable=False, server_default="0"),
        sa.CheckConstraint("seconds >= 0 AND completed_calls >= 0", name="ck_usage_nonnegative"),
    )
    op.create_table(
        "disclosure_log", identifier(), tenant(),
        sa.Column("call_id", sa.String(64), nullable=False), child("call_sessions", "call_id"),
        sa.Column("text_version", sa.String(64), nullable=False), timestamp("played_at", True),
        sa.Column("consent", sa.Boolean, nullable=False), sa.UniqueConstraint("tenant_id", "call_id"),
    )
    op.create_table(
        "orders_draft", identifier(), tenant(),
        sa.Column("call_id", sa.String(64), nullable=False), child("call_sessions", "call_id"),
        sa.Column("items", sa.JSON, nullable=False), sa.Column("party", sa.String(128)),
        sa.Column("delivery", sa.String(256)), money("estimated_value"), sa.Column("status", sa.String(16), nullable=False),
        timestamp("readback_at", True), timestamp("created_at", True), timestamp("decided_at"),
        sa.Column("approved_by", sa.String(128)), sa.UniqueConstraint("tenant_id", "call_id"),
        sa.CheckConstraint("status IN ('pending','approved','rejected')", name="ck_orders_draft_status"), scoped_id(),
    )
    op.create_table(
        "calling_artifacts", identifier(), tenant(), sa.Column("call_id", sa.String(64), nullable=False),
        child("call_sessions", "call_id"), sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("object_key", sa.String(512)), sa.Column("transcript", sa.Text), timestamp("expires_at", True),
        sa.Index("ix_calling_artifacts_expiry", "tenant_id", "expires_at"),
    )
    op.create_table(
        "calling_receipts", sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("event_id", sa.String(128), primary_key=True), sa.Column("body_hash", sa.String(64), nullable=False),
        timestamp("created_at", True),
    )


def downgrade():
    op.drop_table("calling_receipts")
    op.drop_table("calling_artifacts")
    op.drop_table("orders_draft")
    op.drop_table("disclosure_log")
    op.drop_table("usage_meter")
    op.drop_table("call_events")
    op.drop_table("call_sessions")
    op.drop_table("calling_policy")
    op.drop_table("telephony_credentials")
    op.drop_table("phone_numbers")
