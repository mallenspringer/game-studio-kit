---
name: curate-studio-kit
description: >-
  Triage learning cards in the Game Studio Kit inbox, deduplicate and promote
  verified findings into the canonical reference library, refresh CATALOG.md,
  surface library extraction candidates (Rule of Two), and propose updates to
  studio skills or libraries. Use when the user asks to curate, triage, or
  process the studio kit inbox.
---

# Curate Studio Kit

Act as the Studio Librarian: turn raw staged cards in `inbox/` into a clean, compact, trustworthy knowledge base and library backlog.

**Studio Kit Root:** `C:\Users\Michael\Documents\00 - apps\game-studio-kit`

## Steps

1. **Inventory the Inbox and Current Catalog**
   - List all `.md` files directly inside `inbox/` (excluding `README.md` and `processed/`).
   - Also check if the user mentioned any game workspace `.agents/learnings/` folders to pull in.
   - Read `CATALOG.md` and any existing `reference/` files related to incoming cards.
   - If `inbox/` has no pending cards, report that the inbox is already clean and stop.

2. **Triage Each Card**
   For every pending card, decide one of four outcomes:
   - **Promote / Merge into `reference/`**:
     - `gotcha` → `reference/engines/<engine>/<slug>.md` (use `templates/reference-gotcha.md`; preserve `engine_version` and `last_verified`).
     - `pattern` → `reference/patterns/<slug>.md` (use `templates/reference-pattern.md`).
     - `decision` → `reference/decisions/<NNNN>-<slug>.md` (use `templates/reference-decision.md`).
     - If an existing doc already covers the topic, **merge and tighten** it (add the new `sources` project and update `last_verified`) rather than creating duplicate files.
   - **Apply or Propose Kit Maintenance (`skill-update` / `library-friction`)**:
     - For small, clear doc/skill clarifications, apply the improvement directly (or present a clear proposed edit if it changes code or workflow meaningfully).
   - **Track `library-candidate` (Rule of Two)**:
     - Check whether a similar subsystem or pattern has now been logged across **2+ distinct game projects** (check `reference/patterns/`, `inbox/processed/`, and `CATALOG.md`).
     - If it's the first appearance, record it as a pattern in `reference/patterns/` noting it as a future library candidate.
     - If it's the **2nd+ appearance**, explicitly recommend extracting it into `libraries/<engine>/<name>/` with an `AGENT_API.md` (using `templates/library-agent-api.md`) and ask the user if they want to extract it now.
   - **Hold or Discard**:
     - If `confidence: "provisional"` and unverified, leave it in `inbox/` (or ask the user) rather than polluting `reference/`.
     - Discard pure noise or game-specific one-offs (still move to `inbox/processed/` with a note in your summary).

3. **Refresh `CATALOG.md`**
   - Add or update one-line entries in `CATALOG.md` for every new or modified `reference/` doc or `libraries/` package.
   - Remove the placeholder `*(none yet)*` row in any section that now has real entries.
   - Keep `CATALOG.md` compact and scannable.

4. **Archive Processed Cards**
   - Move every triaged card (promoted, merged, applied, or discarded) from `inbox/<file>` to `inbox/processed/<file>` (keeping git history clean and preventing re-processing).
   - Leave any intentionally held `provisional` cards in `inbox/`.

5. **Verify and Report**
   - Run `git status` and `git diff --stat` inside `C:\Users\Michael\Documents\00 - apps\game-studio-kit`.
   - Present a concise triage report:
     - Promoted / merged docs (with file links)
     - Updated skills or libraries
     - Library extraction candidates that hit the Rule of Two
     - Held or discarded cards
   - Ask whether the user wants you to commit and push the curated changes.
