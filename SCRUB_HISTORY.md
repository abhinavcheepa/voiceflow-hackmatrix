# Git History Scrub Instructions (`wa-bridge/bridge.prev.log`)

> **WARNING — DO NOT RUN BLINDLY:** These commands rewrite git commit history across all branches and require a coordinated force-push. Review every step carefully during a planned maintenance window. **None of these commands have been executed yet.**

## Why This Is Needed

`wa-bridge/bridge.prev.log` was previously tracked and committed in git history. Even though it was removed from tracking later, its contents remain reachable in older commits:

- `8593e91` (`S0: stop tracking bridge.prev.log and isolate outbound policy flags in tests`)
- `20296f8` (`callingactivated`)
- `2225cea` (`callingactivated`)

In addition, tokens and provider keys were shared in chat during setup/debugging and must be rotated regardless of git history cleanup.

---

## 1. Prerequisites

1. **Install `git-filter-repo`** (recommended over legacy `git filter-branch`):
   ```bash
   pip install git-filter-repo
   # or: pipx install git-filter-repo
   ```
   Verify installation:
   ```bash
   git filter-repo --version
   ```
2. **Coordinate a freeze window:** Tell all collaborators (including **Raghav**) to stop committing/pushing until the scrub and re-clone are finished.
3. **Ensure `phase3` is pushed before mirroring** (if you also want `phase3` rewritten via the same mirror clone):
   ```bash
   git push -u origin phase3
   ```
4. **Temporarily allow force-pushes on protected branches** in GitHub Repository Settings (`Settings -> Branches / Rulesets`), then **re-enable protection immediately after Step 4**.

---

## 2. Scrub `wa-bridge/bridge.prev.log` on a Fresh Mirror Clone

Always run `git filter-repo` on a **fresh `--mirror` clone**, never directly on your everyday working tree.

```bash
# 1. Create a fresh mirror clone in a temporary directory
git clone --mirror https://github.com/abhinavcheepa/voiceflow-hackmatrix.git voiceflow-hackmatrix-mirror.git
cd voiceflow-hackmatrix-mirror.git

# 2. Confirm baseline before scrubbing (currently shows commits 8593e91, 20296f8, 2225cea)
git log --all --oneline -- wa-bridge/bridge.prev.log

# 3. Strip wa-bridge/bridge.prev.log from every commit in history
git filter-repo --path wa-bridge/bridge.prev.log --invert-paths

# 4. git filter-repo removes the origin remote by design; add it back before pushing
git remote add origin https://github.com/abhinavcheepa/voiceflow-hackmatrix.git
```

---

## 3. Verify the Scrub

Run the verification command inside `voiceflow-hackmatrix-mirror.git`:

```bash
git log --all -- wa-bridge/bridge.prev.log
```

- **Expected output:** **nothing** (completely empty output).
- Before scrubbing, this command prints commits `2225cea`, `20296f8`, and `8593e91`. If any commit still prints, stop and investigate before pushing.

Optional extra check across all git objects:

```bash
git rev-list --objects --all | grep "wa-bridge/bridge.prev.log"
```

(Must also print nothing.)

---

## 4. Force-Push Every Branch to `origin`

Force-push each branch explicitly:

```bash
git push --force origin main
git push --force origin wa-stability
git push --force origin audit-fixes
git push --force origin logo-theme
git push --force origin whatsapp-reliability
git push --force origin phase3
```

If any tags exist on the repository, force-push them as well:

```bash
git push --force origin --tags
```

After pushing:

1. Re-enable GitHub branch protection / rulesets on `main` (and any other protected branches).
2. Remove the temporary mirror directory (`cd .. && rm -rf voiceflow-hackmatrix-mirror.git` or delete it on Windows).
3. **Important:** Your existing local working copy (outside the mirror) still has pre-rewrite commits — delete it and take a fresh clone too!

---

## 5. Mandatory Warning for Collaborators (Raghav)

> **CRITICAL FOR COLLABORATORS (RAGHAV):**
> Do **NOT** run `git pull`, `git merge`, or `git rebase` inside an existing clone after the force-push. Merging old local history with rewritten remote history will silently **re-introduce `wa-bridge/bridge.prev.log` and commits `2225cea`, `20296f8`, `8593e91` back onto GitHub**.

Every collaborator (including **Raghav**) must:

1. Save any uncommitted local patches/files separately (e.g. keep a backup of local `.env` files outside the repo folder).
2. Delete the old local repository folder completely.
3. Re-clone fresh from GitHub:
   ```bash
   git clone https://github.com/abhinavcheepa/voiceflow-hackmatrix.git
   ```
4. Restore only local untracked configuration (such as `backend/.env` with freshly rotated keys — see Section 6).

---

## 6. Rotate All Exposed Tokens and Provider Keys (CRITICAL)

Rewriting git history does **not** revoke secrets that were already fetched, cached by forks/CI/GitHub PR refs, or shared in chat. **Rotate all of the following immediately:**

- **`API_TOKEN`** — generate a new strong random secret (`openssl rand -hex 32` or equivalent) and update `backend/.env` + deployment env vars.
- **`WA_BRIDGE_TOKEN`** (and any legacy bridge secret, if set) — generate a new secret and update both backend (`backend/.env`) and WhatsApp bridge env configs together.
- **Every provider API key and webhook/app secret** because keys were shared in chat and/or present in earlier environments/logs:
  - Groq API key(s)
  - Sarvam API key(s)
  - Cartesia API key(s)
  - NVIDIA NIM / Build API keys
  - Vapi private key & webhook secret
  - WhatsApp token & app secret
  - Any push/VAPID keys, PINs, tunnel tokens, or model-hosting tokens (e.g. Kaggle/HuggingFace/etc.)

Never commit `backend/.env` or any `.env` / `.log` / `.db` file to git — keep secrets strictly in local untracked `.env` files and your hosting provider's secret manager.
