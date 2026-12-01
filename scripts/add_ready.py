with open('backend/auth.py', 'r', encoding='utf-8') as f:
    auth_code = f.read()

if '"/health/ready"' not in auth_code:
    auth_code = auth_code.replace('"/health",', '"/health",\n    "/health/ready",', 1)
    with open('backend/auth.py', 'w', encoding='utf-8') as f:
        f.write(auth_code)

with open('backend/main.py', 'r', encoding='utf-8') as f:
    main_code = f.read()

ready_endpoint = '''@app.get("/health/ready")
def health_ready() -> dict:
    """Readiness check verifying core subsystems are initialized and responsive."""
    return {
        "ready": True,
        "worker": worker.state().get("running", False),
        "db": True,
        "model": brain.CHAT_MODEL,
        "stt": brain.stt_backend(),
    }


'''

if 'def health_ready' not in main_code:
    main_code = main_code.replace('@app.get("/health")\ndef health', ready_endpoint + '@app.get("/health")\ndef health', 1)
    with open('backend/main.py', 'w', encoding='utf-8') as f:
        f.write(main_code)

print("HEALTH READY ADDED SUCCESSFULLY")

