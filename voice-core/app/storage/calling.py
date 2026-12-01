"""Tenant-scoped persistence for inbound business calls."""

import sqlalchemy as sa
from app.storage.database import Base

metadata = Base.metadata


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


phone_numbers = sa.Table(
    "phone_numbers", metadata, identifier(), tenant(),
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

telephony_credentials = sa.Table(
    "telephony_credentials", metadata, identifier(), tenant(),
    sa.Column("provider_ref", sa.String(128), nullable=False, unique=True),
    sa.Column("ciphertext", sa.LargeBinary, nullable=False), timestamp("created_at", True),
    sa.Column("active", sa.Boolean, nullable=False), sa.Index("ix_telephony_credentials_tenant", "tenant_id"),
)

calling_policy = sa.Table(
    "calling_policy", metadata, sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
    sa.Column("recording_enabled", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("retention_days", sa.Integer, nullable=False, server_default="7"),
    sa.Column("max_concurrent", sa.Integer, nullable=False, server_default="2"),
    sa.Column("max_duration_s", sa.Integer, nullable=False, server_default="300"),
    sa.Column("daily_minute_cap", sa.Integer, nullable=False, server_default="60"),
    sa.Column("disclosure_text", sa.Text), sa.CheckConstraint(
        "retention_days BETWEEN 0 AND 365 AND max_concurrent > 0 AND max_duration_s > 0 AND daily_minute_cap > 0",
        name="ck_calling_policy_limits"),
)

call_sessions = sa.Table(
    "call_sessions", metadata, identifier(), tenant(),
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

call_events = sa.Table(
    "call_events", metadata, identifier(), tenant(),
    sa.Column("call_id", sa.String(64), nullable=False), child("call_sessions", "call_id"),
    sa.Column("kind", sa.String(48), nullable=False), sa.Column("payload", sa.JSON, nullable=False),
    timestamp("created_at", True), sa.UniqueConstraint("tenant_id", "call_id", "id"),
    sa.Index("ix_call_events_timeline", "tenant_id", "call_id", "created_at"),
)

usage_meter = sa.Table(
    "usage_meter", metadata, sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
    sa.Column("usage_day", sa.Date, primary_key=True), sa.Column("seconds", sa.Integer, nullable=False, server_default="0"),
    sa.Column("completed_calls", sa.Integer, nullable=False, server_default="0"),
    sa.CheckConstraint("seconds >= 0 AND completed_calls >= 0", name="ck_usage_nonnegative"),
)

disclosure_log = sa.Table(
    "disclosure_log", metadata, identifier(), tenant(),
    sa.Column("call_id", sa.String(64), nullable=False), child("call_sessions", "call_id"),
    sa.Column("text_version", sa.String(64), nullable=False), timestamp("played_at", True),
    sa.Column("consent", sa.Boolean, nullable=False), sa.UniqueConstraint("tenant_id", "call_id"),
)

orders_draft = sa.Table(
    "orders_draft", metadata, identifier(), tenant(),
    sa.Column("call_id", sa.String(64), nullable=False), child("call_sessions", "call_id"),
    sa.Column("items", sa.JSON, nullable=False), sa.Column("party", sa.String(128)),
    sa.Column("delivery", sa.String(256)), money("estimated_value"), sa.Column("status", sa.String(16), nullable=False),
    timestamp("readback_at", True), timestamp("created_at", True), timestamp("decided_at"),
    sa.Column("approved_by", sa.String(128)), sa.UniqueConstraint("tenant_id", "call_id"),
    sa.CheckConstraint("status IN ('pending','approved','rejected')", name="ck_orders_draft_status"), scoped_id(),
)

calling_artifacts = sa.Table(
    "calling_artifacts", metadata, identifier(), tenant(), sa.Column("call_id", sa.String(64), nullable=False),
    child("call_sessions", "call_id"), sa.Column("kind", sa.String(32), nullable=False),
    sa.Column("object_key", sa.String(512)), sa.Column("transcript", sa.Text), timestamp("expires_at", True),
    sa.Index("ix_calling_artifacts_expiry", "tenant_id", "expires_at"),
)

calling_receipts = sa.Table(
    "calling_receipts", metadata, sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id"), primary_key=True),
    sa.Column("event_id", sa.String(128), primary_key=True), sa.Column("body_hash", sa.String(64), nullable=False),
    timestamp("created_at", True),
)
