# VoiceFlow — Render par deploy (desktop + phone)

Ye backend folder **ready** hai: ek hi service API + website dono deta hai, DB encrypted,
safe mode on. Niche ke steps aapko karne hain (jahan account/clicks chahiye).

Repo folder: `C:\Users\PC\Desktop\all hacathon project\voiceflow-hackmatrix\backend`

---

## Step 1 — Code ko GitHub par daalein (private repo)

Sabse aasaan: **GitHub Desktop** (GUI).

1. https://desktop.github.com se GitHub Desktop install karein, apne GitHub se login.
2. **File → Add local repository** → upar wala backend folder chunein.
   (Git repo pehle se bana hua hai, bas "Add" karna hai.)
3. Upar **Publish repository** dabayein → naam `voiceflow` → **Keep this code private** ✅ tick → Publish.

Ho gaya — aapka code ab private GitHub repo mein hai.

> Note: `.env`, database, aur recordings **commit nahi hote** (.gitignore mein hain) —
> aapke secrets safe rehte hain.

---

## Step 2 — Render par service banayein

1. https://render.com par **free account** banayein → **GitHub se connect** karein.
2. Dashboard → **New +** → **Blueprint**.
3. Apna `voiceflow` repo chunein → Render `render.yaml` padh lega → **Apply**.
4. Render **Starter plan** maangega (permanent disk ke liye zaroori) → **card add** karein (~$7/mo).

---

## Step 3 — Secrets (API keys) daalein

1. Service ban-ne ke baad → **Environment** tab.
2. **Add from .env** (ya "Add Environment Variable" → bulk paste) → apne local
   `backend\.env` ka **poora content** paste karein → Save.
   - Isme `DB_ENCRYPTION_KEY`, `GROQ_API_KEY`, `SARVAM_API_KEY`, `API_TOKEN`, baaki sab aa jayenge.
   - `DB_PATH` **mat** daalein — wo `render.yaml` pehle se set karta hai (`/data/voiceflow.db`).
3. Save → Render dobara deploy karega.

---

## Step 4 — Khulega!

- Deploy ke baad Render ek URL dega: jaise `https://voiceflow.onrender.com`.
- **Desktop + phone dono** us URL se khulega:
  - `/me` → customer portal (Google login + web-call)
  - `/app` → owner dashboard (pehli baar password set karna hoga)
- Phone par browser menu se **"Add to Home Screen"** → app jaisa icon ban jayega.

---

## Baad ke steps (abhi zaroori nahi)

- **Google login live:** Render par `GOOGLE_CLIENT_ID` + `OWNER_EMAILS` env vars add karein,
  aur Google Console mein apne Render URL ko "Authorized JavaScript origins" mein daalein.
- **Full live (asli WhatsApp + outbound calls):** abhi **safe mode** on hai (web-call + portal chalte hain).
  Ye alag, soch-samajh kar karne wala step hai.

## Dhyaan rakhein

- Hosted app ek **naye khaali database** se shuru hoga — aapka local data local hi rehta hai.
  Hosted site par business info + owner password naye sire se set karenge.
- Frontend badalne par: main `webui/` dobara build karke dunga → aap GitHub Desktop se re-push karenge.
- Starter instance chhota (512MB) hai — zyada load par Render par bada plan chun sakte hain.
