---
name: studio-consult
description: >-
  Consult the shared Game Studio Kit catalog, reusable engine libraries,
  version-tagged engine gotchas, and architecture patterns before implementing
  core game subsystems or troubleshooting tricky engine issues. Use when
  starting a new game feature/system, integrating a studio library, or
  debugging an unfamiliar engine quirk.
---

# Studio Consult

Check the shared studio knowledge base and reusable code libraries before designing or debugging from scratch.

**Studio Kit Root:** `C:\Users\Michael\Documents\00 - apps\game-studio-kit`

## Steps

1. **Read the Master Catalog first**
   Read `C:\Users\Michael\Documents\00 - apps\game-studio-kit\CATALOG.md`.
   Do not scan the entire repository unless `CATALOG.md` points to relevant areas or you are doing a targeted keyword search.

2. **Check for matching Reusable Libraries (`libraries/`)**
   - Identify the current project's game engine and exact engine version (e.g., from `project.godot`, `ProjectVersion.txt`, `package.json`, or user context).
   - If `CATALOG.md` lists a matching library for that engine, read its `AGENT_API.md` before writing code.
   - Check version compatibility and follow its installation, wiring, and smoke-test instructions.

3. **Check relevant Reference Docs (`reference/`)**
   - Read only the specific files in `reference/engines/<engine>/`, `reference/patterns/`, or `reference/decisions/` relevant to the current task.
   - Pay close attention to `engine_version` and `status` in frontmatter. If a note targets an older engine version, verify before relying on it (and note if it needs updating via `harvest-learnings`).

4. **Check `inbox/` only if hitting an active unresolved snag**
   - If `CATALOG.md` has nothing on a tricky bug you're facing right now, quickly check filenames in `inbox/` in case another game project recently logged the same issue before curation ran.

5. **Report and Proceed**
   - Summarize in 2–4 concise bullets what you found (library to reuse, gotchas to watch for, or "nothing relevant in kit yet — proceeding fresh").
   - If a studio library or reference note turns out to be inaccurate or causes friction during implementation, remember to flag it for `harvest-learnings`.
