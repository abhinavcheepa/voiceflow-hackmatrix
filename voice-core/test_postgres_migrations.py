import asyncio
import asyncpg
import subprocess

def run_cmd(cmd):
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    print(f"=== CMD: {cmd} ===")
    if res.stdout:
        print(res.stdout.strip())
    if res.stderr:
        print("ERR:", res.stderr.strip())
    if res.returncode != 0:
        raise RuntimeError(f"Command failed with code {res.returncode}")

async def inspect_db():
    conn = await asyncpg.connect("postgresql://postgres:postgres@host.docker.internal:5433/voice_core")
    voices_rows = await conn.fetch("SELECT column_name FROM information_schema.columns WHERE table_name = 'voices' ORDER BY ordinal_position")
    calls_rows = await conn.fetch("SELECT column_name FROM information_schema.columns WHERE table_name = 'provider_calls' ORDER BY ordinal_position")
    await conn.close()
    return [r["column_name"] for r in voices_rows], [r["column_name"] for r in calls_rows]

async def main():
    # 1. Upgrade to 0001 (baseline schema)
    run_cmd("alembic upgrade 0001_initial_schema")
    v_cols1, c_cols1 = await inspect_db()
    print("\n[After 0001 Migration]")
    print("voices columns:", v_cols1)
    print("consent_id present in voices?:", "consent_id" in v_cols1)
    print("provider_calls columns:", c_cols1)
    print("is_mock present in provider_calls?:", "is_mock" in c_cols1)
    assert "consent_id" not in v_cols1
    assert "is_mock" not in c_cols1

    # Insert rows into voices and provider_calls on 0001 schema
    conn = await asyncpg.connect("postgresql://postgres:postgres@host.docker.internal:5433/voice_core")
    await conn.execute("""
        INSERT INTO voices (id, tenant_id, owner_id, name, voice_type, status, provider)
        VALUES ('v_pre_existing', 'tenant_01', 'owner_01', 'Pre-existing Voice', 'cloned', 'ready', 'chatterbox')
    """)
    await conn.execute("""
        INSERT INTO provider_calls (id, tenant_id, call_type, provider_name, latency_ms, success)
        VALUES ('call_pre_existing', 'tenant_01', 'tts', 'sarvam_bulbul', 150, true)
    """)
    await conn.close()
    print("\nInserted pre-existing rows into voices and provider_calls on 0001 schema.")

    # 2. Upgrade to 0002 (add consent_id and is_mock)
    run_cmd("alembic upgrade head")
    v_cols2, c_cols2 = await inspect_db()
    print("\n[After 0002 Migration (HEAD)]")
    print("voices columns:", v_cols2)
    print("consent_id present in voices?:", "consent_id" in v_cols2)
    print("provider_calls columns:", c_cols2)
    print("is_mock present in provider_calls?:", "is_mock" in c_cols2)
    assert "consent_id" in v_cols2
    assert "is_mock" in c_cols2

    # Verify pre-existing data integrity
    conn = await asyncpg.connect("postgresql://postgres:postgres@host.docker.internal:5433/voice_core")
    v_row = await conn.fetchrow("SELECT id, consent_id FROM voices WHERE id = 'v_pre_existing'")
    c_row = await conn.fetchrow("SELECT id, is_mock FROM provider_calls WHERE id = 'call_pre_existing'")
    await conn.close()

    print(f"Pre-existing voice: {dict(v_row)}")
    print(f"Pre-existing call: {dict(c_row)}")
    assert v_row["consent_id"] is None
    assert c_row["is_mock"] is False
    print("Pre-existing data integrity verified (consent_id is None, is_mock defaults to False)!")

    # 3. Test Downgrade
    run_cmd("alembic downgrade -1")
    v_cols3, c_cols3 = await inspect_db()
    print("\n[After Downgrade -1]")
    print("consent_id present in voices?:", "consent_id" in v_cols3)
    print("is_mock present in provider_calls?:", "is_mock" in c_cols3)
    assert "consent_id" not in v_cols3
    assert "is_mock" not in c_cols3

    # 4. Re-upgrade to head
    run_cmd("alembic upgrade head")
    v_cols4, c_cols4 = await inspect_db()
    assert "consent_id" in v_cols4
    assert "is_mock" in c_cols4
    print("\n[Re-upgrade to HEAD SUCCESSFUL]")

if __name__ == "__main__":
    asyncio.run(main())

