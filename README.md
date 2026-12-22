# Game Studio Kit

A shared **code library, reference knowledge base, and agent skill bundle** for agent-assisted game development.

## Why This Exists

Instead of letting coding agents re-solve the same game-dev problems across every project, this repo separates reusable assets into three layers:

1. **`libraries/` — Import, don't rewrite.** Versioned, engine-specific reusable modules (e.g., save systems, input buffers, audio pools, UI helpers). Every library ships with an `AGENT_API.md` so agents can integrate it cleanly.
2. **`plugins/game-studio-kit/` — How agents work.** A global Antigravity plugin containing a lightweight always-on studio rule (`rules/AGENTS.md`) and three on-demand skills:
   - `studio-consult` — Check `CATALOG.md`, libraries, and engine gotchas before implementing core systems or debugging tricky engine issues.
   - `harvest-learnings` — Capture structured, version-tagged learning cards from an active game project into `inbox/`.
   - `curate-studio-kit` — Triage `inbox/`, deduplicate and promote verified notes into `reference/`, update `CATALOG.md`, and flag repeated patterns as library candidates.
3. **`reference/` — What we've learned.** Version-tagged engine gotchas, architecture patterns, and short studio decisions (ADRs), all indexed by [`CATALOG.md`](./CATALOG.md).

## The Feedback Loop (Capture → Curate → Promote)

Game-project agents **never edit `reference/` directly** during active development. That keeps concurrent projects from creating merge conflicts or dumping unverified notes into canonical docs.

1. **During a game project (Capture):** After finishing a milestone, fixing a tricky engine quirk, or hitting friction with a studio library, tell the agent:
   > *"Run `harvest-learnings` for what we just built/fixed."*
   
   The agent writes one or more small, dated Markdown cards into `inbox/`.
2. **Between milestones or games (Curate):** Open a session and tell the agent:
   > *"Run `curate-studio-kit` to triage the inbox."*
   
   The curator agent merges verified findings into `reference/`, updates `CATALOG.md`, proposes edits to `skills/` or `libraries/` when friction is reported, and archives processed cards to `inbox/processed/`.
3. **Rule of Two (Promote to Library):** When the same pattern or subsystem shows up in **2+ games**, extract it into `libraries/<engine>/<name>/` with an `AGENT_API.md` and register it in `CATALOG.md`.

## Directory Layout

```text
game-studio-kit/
├── CATALOG.md                  # Compact master index agents read first
├── inbox/                      # Staging queue for incoming learning cards
│   └── processed/              # Archived cards after curation
├── libraries/                  # Reusable engine-specific code modules + AGENT_API.md
├── plugins/
│   └── game-studio-kit/        # Antigravity plugin (rules + skills)
├── reference/
│   ├── decisions/              # Studio Architecture Decision Records (ADRs)
│   ├── engines/                # Version-tagged engine gotchas & API quirks
│   └── patterns/               # Engine-agnostic game development patterns
└── templates/                  # Canonical templates for cards, docs, and AGENT_API.md
```

## Repo Location & Global Registration

- **Local clone:** `C:\Users\Michael\Documents\00 - apps\game-studio-kit`
- **Antigravity plugin registration:** `C:\Users\Michael\.gemini\config\plugins.json` points to `plugins/`, so updates pulled into this repo are live across all workspaces automatically.
