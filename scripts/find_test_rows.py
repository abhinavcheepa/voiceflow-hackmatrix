import json
import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8")
conn = sqlite3.connect("backend/voiceflow.db")

print("================================================================================")
print("             POTENTIAL TEST DATA ROWS IN LIVE DATABASE (voiceflow.db)")
print("================================================================================")

# 1. Contacts
print("\n[CONTACTS]")
test_contacts = conn.execute("""
    SELECT id, name, phone, created_at FROM contacts 
    WHERE name LIKE '%Test%' 
       OR name IN ('Neha', 'Ramesh', 'Pinky didi', 'Lavish')
       OR phone IN ('918817882519', '919999900001', '919812345678', '919999999999', '919811111111', '919300000000', '919811122233', '919301012363', 'Web call')
""").fetchall()
for r in test_contacts:
    print(f"  ID {r[0]}: Name='{r[1]}', Phone='{r[2]}', Created='{r[3]}'  --> from test fixtures")

# 2. Conversations
print("\n[CONVERSATIONS]")
test_convs = conn.execute("""
    SELECT id, name, phone, language, updated_at FROM conversations
    WHERE name LIKE '%Test%' 
       OR name IN ('Pinky didi')
       OR phone IN ('918817882519', '919999900001', '919812345678', '919999999999', '919811122233', '919301012363')
""").fetchall()
for r in test_convs:
    print(f"  ID {r[0]}: Name='{r[1]}', Phone='{r[2]}', Lang='{r[3]}', Updated='{r[4]}' --> from test fixtures")

# 3. Bookings
print("\n[BOOKINGS]")
test_bookings = conn.execute("""
    SELECT id, phone, name, item, when_text, status, created_at FROM bookings
    WHERE name = 'Neha' OR phone = '919811111111' OR item = 'sofa'
""").fetchall()
for r in test_bookings:
    print(f"  ID {r[0]}: Name='{r[2]}', Phone='{r[1]}', Item='{r[3]}', Created='{r[6]}' --> test_assistant.py line 145")

# 4. Bills
print("\n[BILLS]")
test_bills = conn.execute("""
    SELECT id, bill_number, customer_name, total, status, created_at FROM bills
    WHERE customer_name = 'Ravi' AND total = 700.0
""").fetchall()
for r in test_bills:
    print(f"  ID {r[0]}: Number='{r[1]}', Customer='{r[2]}', Total={r[3]}, Created='{r[5]}' --> test_issue05_db.py / test_assistant.py")

# 5. Bill Items
print("\n[BILL_ITEMS]")
test_bill_items = conn.execute("""
    SELECT id, bill_id, item_name, quantity, rate, amount FROM bill_items
    WHERE item_name = 'Cement bag'
""").fetchall()
for r in test_bill_items:
    print(f"  ID {r[0]}: BillID={r[1]}, Item='{r[2]}', Qty={r[3]}, Rate={r[4]}, Amount={r[5]} --> test bill items")

# 6. Scheduled Jobs
print("\n[SCHEDULED_JOBS]")
test_jobs = conn.execute("""
    SELECT id, job_type, payload, status, created_at FROM scheduled_jobs
    WHERE payload LIKE '%persistence test%' OR job_type = 'reminder'
""").fetchall()
for r in test_jobs:
    print(f"  ID {r[0]}: Type='{r[1]}', Payload='{r[2]}', Status='{r[3]}', Created='{r[4]}' --> test_issue05_db.py")

# 7. Messages from test conversations
print("\n[MESSAGES IN TEST CONVERSATIONS]")
test_conv_ids = [r[0] for r in test_convs]
if test_conv_ids:
    qmarks = ",".join("?" for _ in test_conv_ids)
    test_msgs = conn.execute(f"""
        SELECT id, conversation_id, sender, body, created_at FROM messages
        WHERE conversation_id IN ({qmarks})
    """, test_conv_ids).fetchall()
    for r in test_msgs:
        print(f"  ID {r[0]}: ConvID={r[1]}, Sender='{r[2]}', Body='{r[3]}', Created='{r[4]}'")

conn.close()
