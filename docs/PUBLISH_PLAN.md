# Safe Publish & History Hygiene Plan (F115 / F119 / F132)

> **DO NOT EXECUTE** these destructive ref-removal or push commands without explicit owner approval.

---

## 1. Pre-Rewrite Backup Bundle (Keep Outside Repo)
- **Location**: `../voiceflow-pre-rewrite.bundle` (`C:\Users\PC\Desktop\all hacathon project\voiceflow-pre-rewrite.bundle`)
- **Size**: `6,113,013` bytes
- **SHA256**: `C4B68A5F6E9AFABFE71FD6268ACC853A042E9CB324F292D12DED4F903351EC3B`
- **Verified**: `git bundle verify ../voiceflow-pre-rewrite.bundle` passes; throwaway clone outside the repo confirmed it contains pre-rewrite commits `a5b900b`, `f12d05e`, `6f8274b`, and `2225cea`.
- **Rule**: Keep this bundle **outside** the `voiceflow-hackmatrix` repository directory at all times so it is never accidentally staged or pushed.

---

## 2. Removing `refs/remotes/pre-rewrite/*` Locally (DO NOT RUN YET)
Currently `refs/remotes/pre-rewrite/wa-stability` (`39bb56c`) keeps the old pre-rewrite commits reachable inside `.git` (`git rev-list --all --count` = `243`). Once the owner confirms the external bundle is safely archived:

```powershell
# 1. List all pre-rewrite refs
git for-each-ref --format="%(refname) %(objectname)" refs/remotes/pre-rewrite/

# 2. Delete only refs/remotes/pre-rewrite/* (do NOT use update-ref on active branches)
git for-each-ref --format="%(refname)" refs/remotes/pre-rewrite/ | ForEach-Object { git update-ref -d $_ }

# 3. Expire reflog and garbage-collect unreachable objects
git reflog expire --expire=now --all
git gc --prune=now --aggressive
```

### Implications of `git reflog expire` and `git gc`
- `git reflog expire --expire=now --all` removes all reflog entries pointing to pre-rewrite commits.
- `git gc --prune=now --aggressive` permanently deletes unreachable blobs/trees/commits from `.git/objects`.
- **After `reflog expire` + `gc`**, pre-rewrite commits (`2225ceab`, `39bb56c`, etc.) can no longer be recovered from `.git` — recovery is possible **only** from the external `voiceflow-pre-rewrite.bundle` file.

---

## 3. Safe Publishing Rules (No Force-Push, No `--all`, No `--mirror`)
- **NEVER run `git push --all`** — it would push `refs/remotes/*` or unintended refs/tags if configured, or expose unreviewed branches.
- **NEVER run `git push --mirror`** — it pushes **every** ref in `.git/refs/` (including `refs/remotes/pre-rewrite/*` if still present, stashes, and tool checkpoints) and overwrites/deletes remote refs.
- **NEVER force-push `main`** (`git push --force origin main` is prohibited).
- **Push ONLY new branch names**:
  ```powershell
  git push -u origin wa-stability:wa-stability-clean
  ```
- **What rewrite does NOT fix on a public remote**:
  - Any commit, audio file, or `.wwebjs_cache` snapshot previously pushed to `origin` remains exposed in existing forks, local clones, GitHub pull-request diffs, and GitHub object caches until GitHub Support purges cached unreachable objects.
  - All exposed API keys/tokens that ever appeared in pushed history must be treated as compromised and rotated.

---

## 4. Multi-Agent Concurrency Rule
- **Codex and Antigravity must NOT both write to this repository concurrently.**
- Concurrent writes from two agents on the same branch/worktree caused interleaved commits (`58bde8d`, `c11bb92` on `wa-stability` while Antigravity was auditing) and dirty working-tree conflicts (`voice-core/tests/test_omnivoice_preview.py`).
- Before starting any session, verify no other agent process (`codex`, second `python`/editor agent) is active on the workspace, or isolate work in separate clones.

