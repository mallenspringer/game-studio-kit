---
name: harvest-learnings
description: >-
  Extract reusable game development learnings (engine gotchas, architecture
  patterns, library candidates, or friction with studio libraries/skills) from
  the current game project and write structured learning cards to the Game
  Studio Kit inbox. Use at the end of a milestone, after resolving a tricky
  engine issue, or whenever the user asks to report/harvest learnings back to
  the studio reference library.
---

# Harvest Learnings

Capture high-signal, reusable knowledge from an active game project into the Game Studio Kit staging `inbox/` without polluting canonical reference docs.

**Studio Kit Root:** `C:\Users\Michael\Documents\00 - apps\game-studio-kit`
**Template:** `C:\Users\Michael\Documents\00 - apps\game-studio-kit\templates\learning-card.md`
**Inbox:** `C:\Users\Michael\Documents\00 - apps\game-studio-kit\inbox\`

## Quality Bar (High Signal Only)

Only create cards for findings that will genuinely save time on a **future** game:
- **Include:** Non-obvious engine bugs/workarounds, version-specific API traps, export/build/MCP quirks, proven reusable gameplay/UI/architecture patterns, subsystems that are strong `library-candidate`s, or friction/bugs found in existing studio libraries, reference docs, or skills.
- **Skip:** Game-specific story/level tweaks, routine typos, standard syntax every agent already knows, and unverified guesses (if still tentative, mark `confidence: "provisional"`).

## Steps

1. **Gather Evidence from the Current Project**
   - Inspect the current conversation context and (when helpful) recent git commits/diffs in the active game workspace to spot solved problems, workarounds, and reusable systems.
   - Identify the exact **project name**, **engine**, and **engine version** (check `project.godot`, `package.json`, `ProjectVersion.txt`, etc. when available).

2. **Check for Obvious Duplicates**
   - Skim `C:\Users\Michael\Documents\00 - apps\game-studio-kit\CATALOG.md` and current filenames in `inbox/`.
   - If an existing reference doc already covers the topic but is incomplete or outdated, still write a card with `related_paths` pointing to that doc and `kind: "gotcha"` or `"skill-update"` explaining what changed.

3. **Write One Card per Distinct Learning**
   - Read `templates/learning-card.md` and match its YAML frontmatter and sections strictly.
   - Filename format (collision-safe across concurrent projects):
     `YYYY-MM-DD-<project-slug>-<topic-slug>.md`
     (lowercase kebab-case; example: `2026-12-21-hex-map-godot-tilemap-layer-offset.md`).
   - Destination:
     - Write directly to `C:\Users\Michael\Documents\00 - apps\game-studio-kit\inbox\<filename>`.
     - If that directory is not writable (e.g., sandboxed workspace), write to `<current-project>/.agents/learnings/<filename>` and tell the user where it was staged.
   - Never modify `reference/` or `CATALOG.md` directly during harvest.

4. **Verify and Summarize**
   - Confirm each created file has valid YAML frontmatter (`title`, `date`, `project`, `kind`, `engine`, `engine_version` when applicable, `confidence`, `tags`) and a concrete, actionable solution.
   - Reply with a short list of the created card links and a 1-line summary of each. If nothing met the high-signal bar, say so clearly instead of writing filler cards.
