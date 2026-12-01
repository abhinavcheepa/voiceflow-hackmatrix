import hashlib
import os
import subprocess
import sys

sys.path.insert(0, os.path.abspath("backend"))
PROD_DB = os.path.normpath(os.path.abspath("backend/voiceflow.db"))

def get_db_info():
    mtime = os.path.getmtime(PROD_DB)
    hasher = hashlib.sha256()
    with open(PROD_DB, "rb") as f:
        hasher.update(f.read())
    return mtime, hasher.hexdigest()

print("=" * 80)
print("              W1: TEST ISOLATION & GUARD MUTATION CHECK")
print("=" * 80)

# Step 1: Baseline mtime & sha256
mtime_before, hash_before = get_db_info()
print(f"1. BASELINE PROD DB:")
print(f"   Path:   {PROD_DB}")
print(f"   mtime:  {mtime_before}")
print(f"   SHA256: {hash_before}\n")

# Step 2: Mutation check 1 - SessionStart refuses when DB_PATH=backend/voiceflow.db
print("2. MUTATION CHECK 1: Running pytest with DB_PATH='backend/voiceflow.db'...")
env = dict(os.environ)
env["DB_PATH"] = PROD_DB
proc = subprocess.run(
    [sys.executable, "-m", "pytest", "backend/test_models_hub.py"],
    env=env,
    capture_output=True,
    text=True
)
print(f"   Exit code: {proc.returncode} (Expected non-zero UsageError)")
assert proc.returncode != 0, "Guard failed: pytest did not exit with error!"
assert "Refusing to start pytest" in proc.stderr or "Refusing to start pytest" in proc.stdout, "Guard message not found!"
print("   [MUTATION PASSED] Pytest session refused to start.\n")

# Step 3: Mutation check 2 - Runtime guard inside db.connect() blocks connection to prod DB
print("3. MUTATION CHECK 2: Runtime guard inside db.connect()...")
import db
db.DB_PATH = PROD_DB
os.environ["VF_TEST_MODE"] = "1"
blocked = False
try:
    with db.connect() as conn:
        pass
except RuntimeError as e:
    blocked = True
    print(f"   Caught expected RuntimeError: {e}")
assert blocked, "Runtime guard failed to block db.connect()!"
print("   [MUTATION PASSED] Runtime guard blocked connection to production DB.\n")

# Step 4: Run pytest test suite cleanly
print("4. RUNNING TEST SUITE WITH AUTOMATIC ISOLATION...")
env_clean = dict(os.environ)
env_clean.pop("DB_PATH", None)
env_clean.pop("DATABASE_PATH", None)
env_clean["VF_OFFLINE"] = "1"

proc_test = subprocess.run(
    [sys.executable, "-m", "pytest", "backend/test_models_hub.py", "backend/test_identity_guard.py", "backend/test_assistant.py"],
    env=env_clean,
    capture_output=True,
    text=True
)
print(proc_test.stdout[-500:] if len(proc_test.stdout) > 500 else proc_test.stdout)
if proc_test.stderr:
    print("Stderr:", proc_test.stderr[-500:])
assert proc_test.returncode == 0, f"Tests failed: {proc_test.stdout}"

# Step 5: Verify mtime and SHA256 unchanged
mtime_after, hash_after = get_db_info()
print("5. VERIFYING PRODUCTION DB HASH & MTIME:")
print(f"   mtime before:  {mtime_before} | after: {mtime_after}")
print(f"   SHA256 before: {hash_before}")
print(f"   SHA256 after:  {hash_after}")
assert mtime_before == mtime_after, "mtime changed!"
assert hash_before == hash_after, "SHA256 hash changed! Live DB was modified!"
print("\n[SUCCESS] PROD DB IS 100% UNTOUCHED (mtime & SHA256 EXACT MATCH).")
print("=" * 80)
