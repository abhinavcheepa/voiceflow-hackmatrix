"""Names for what a business does, for the owner's admin panel: the action, never what was written or said."""

import re

ACTIONS = {
    ("POST", "/api/auth/logout"): "Logout kiya",
    ("POST", "/api/customer-accounts/{account_id}/approve"): "Customer ko manzoori di",
    ("POST", "/api/customer-accounts/{account_id}/reject"): "Customer ko mana kiya",
    ("PUT", "/api/models/routing"): "Model ka kram badla",
    ("POST", "/api/models/switch"): "Model badla",
    ("PUT", "/api/models/{model_id:path}/key"): "Model ki key daali",
    ("DELETE", "/api/models/{model_id:path}/key"): "Model ki key hatayi",
    ("POST", "/api/models/{model_id:path}/test"): "Model test kiya",
    ("POST", "/api/models/benchmark"): "Models ki tulna ki",
    ("POST", "/api/system/controls"): "System ki setting badli",
    ("POST", "/api/calls/outbound"): "Phone call lagayi",
    ("POST", "/api/vapi/sip-number"): "SIP number joda",
    ("POST", "/api/whatsapp/clear-error"): "WhatsApp ka error hataya",
    ("POST", "/api/whatsapp/allowlist"): "Allowed list mein number joda",
    ("DELETE", "/api/whatsapp/allowlist/{phone}"): "Allowed list se number hataya",
    ("PUT", "/api/whatsapp/allowlist"): "Allowed list badli",
    ("PUT", "/api/whatsapp/agent"): "WhatsApp ka agent badla",
    ("PUT", "/api/whatsapp/retention"): "Chats rakhne ka samay badla",
    ("PUT", "/api/whatsapp/auto-reply"): "Auto-reply ki setting badli",
    ("PUT", "/api/conversations/{phone}/auto-reply"): "Ek chat ka auto-reply badla",
    ("POST", "/api/whatsapp/sync"): "WhatsApp chats mangwaye",
    ("POST", "/api/whatsapp/logout"): "WhatsApp logout kiya",
    ("POST", "/api/whatsapp/pair"): "WhatsApp jodne ka code liya",
    ("POST", "/api/whatsapp/start"): "WhatsApp Connect dabaya",
    ("POST", "/api/whatsapp/send"): "WhatsApp message bheja",
    ("PUT", "/api/whatsapp/tone-settings"): "Tone ki setting badli",
    ("PUT", "/api/whatsapp/styles/{phone}"): "Ek contact ki tone badli",
    ("DELETE", "/api/whatsapp/styles/{phone}"): "Ek contact ki tone hatayi",
    ("POST", "/api/whatsapp/styles/{phone}/refresh"): "Ek contact ki tone dobara seekhi",
    ("POST", "/api/whatsapp/styles/{phone}/approve"): "Ek contact ki tone manzoor ki",
    ("POST", "/api/whatsapp/styles/{phone}/preview"): "Tone ka namoona dekha",
    ("POST", "/api/business/profile"): "Dukaan ki jaankari badli",
    ("PUT", "/api/voice/tuning"): "Awaaz ki setting badli",
    ("POST", "/api/voice/select"): "Awaaz chuni",
    ("POST", "/api/voice/provider"): "Awaaz ki service badli",
    ("PUT", "/api/voice/style"): "Awaaz ka andaaz badla",
    ("POST", "/api/voice/preview"): "Awaaz ka namoona suna",
    ("POST", "/api/voice/clone"): "Apni awaaz clone ki",
    ("DELETE", "/api/voice/clone"): "Clone ki hui awaaz hatayi",
    ("DELETE", "/api/voice/cloned-audios/{audio_id}"): "Awaaz ki file hatayi",
    ("POST", "/api/kb"): "Agent ko jaankari di",
    ("DELETE", "/api/kb/{doc_id}"): "Jaankari hatayi",
    ("DELETE", "/api/bookings/{booking_id}"): "Booking hatayi",
    ("POST", "/api/agents"): "Agent banaya",
    ("POST", "/api/agents/with-documents"): "Agent banaya",
    ("PUT", "/api/agents/{agent_id}"): "Agent badla",
    ("DELETE", "/api/agents/{agent_id}"): "Agent hataya",
    ("PUT", "/api/agents/{agent_id}/answers-calls"): "Phone uthane wala agent chuna",
    ("PUT", "/api/contacts/{contact_id}"): "Contact badla",
    ("DELETE", "/api/contacts/{contact_id}"): "Contact hataya",
    ("POST", "/api/bulk"): "Ek saath kai cheezein hatayi ya badli",
    ("POST", "/api/campaigns"): "Campaign banaya",
    ("POST", "/api/campaigns/read-list"): "Campaign ke liye list padhi",
    ("PUT", "/api/campaigns/{campaign_id}/targets/{target_id}"): "Campaign mein kise call karni hai, badla",
    ("POST", "/api/campaigns/{campaign_id}/start"): "Campaign shuru kiya",
    ("POST", "/api/campaigns/{campaign_id}/stop"): "Campaign roka",
    ("DELETE", "/api/campaigns/{campaign_id}"): "Campaign hataya",
    ("DELETE", "/api/conversations/{conversation_id}"): "Chat hataya",
    ("DELETE", "/api/conversations/{conversation_id}/messages/{message_id}"): "Message hataya",
    ("POST", "/api/stock"): "Stock mein cheez jodi",
    ("PUT", "/api/stock/{stock_id}"): "Stock ki cheez badli",
    ("DELETE", "/api/stock/{stock_id}"): "Stock se cheez hatayi",
    ("POST", "/api/stock/{stock_id}/entries"): "Stock ki ginti badli",
    ("DELETE", "/api/bills/{bill_id}"): "Bill hataya",
    ("POST", "/api/bill-files"): "Bill ki photo ya PDF daali",
    ("PUT", "/api/bill-files/{file_id}/layout"): "Bill ka format set kiya",
    ("DELETE", "/api/bill-files/{file_id}"): "Bill ki photo ya PDF hatayi",
    ("PUT", "/api/learned/{learned_id}"): "Seekha hua jawab badla",
    ("DELETE", "/api/learned/{learned_id}"): "Seekha hua jawab hataya",
    ("POST", "/api/evals"): "Test sawaal joda",
    ("POST", "/api/evals/{case_id}/run"): "Test chalaya",
    ("DELETE", "/api/evals/{case_id}"): "Test sawaal hataya",
    ("PUT", "/api/phone/line"): "Apna phone number daala",
    ("POST", "/api/billing/order"): "Credits kharidne laga",
    ("POST", "/api/billing/confirm"): "Payment poora kiya",
    ("POST", "/api/billing/upi"): "UPI se paisa bhejne ki baat batayi",
}

# Sent by the page or by another service, not by a person. Sign-up and login name their business themselves.
_NOISE = re.compile(r"/api/(auth|events|track|push|admin|studio|customer/login|assistant/auth|web-call"
                    r"|whatsapp/webhook|whatsapp/web|vapi/webhook|phone/(answer|outgoing|over))(/|$)")


def label(method: str, route: str) -> str | None:
    """What to call this request in the admin panel; None if it is not something a person did."""
    if method in ("GET", "HEAD", "OPTIONS"):
        return None
    known = ACTIONS.get((method, route))
    if known or _NOISE.match(route):
        return known
    if route.startswith(("/api/voice/omnivoice", "/api/voice/indic")):
        return "Awaaz clone mein badlav kiya"
    return f"{method} {route}"
