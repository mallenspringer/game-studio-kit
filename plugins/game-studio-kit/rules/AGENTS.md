# Game Studio Kit — Global Studio Rules

Apply these rules when working on a **game development project** (ignore them for unrelated non-game projects).

The shared studio repository lives at:
`C:\Users\Michael\Documents\00 - apps\game-studio-kit`

## 1. Check the Studio Kit Before Reinventing
- Before implementing a reusable game subsystem (save/load, input buffering, audio pooling, state machines, UI navigation/scaling, debug overlays, shaders, build/export pipelines) or spending significant time debugging a tricky engine quirk, use the `studio-consult` skill to inspect `CATALOG.md` first.
- If a matching studio library exists in `libraries/`, prefer integrating it via its `AGENT_API.md` over writing a fresh implementation from scratch.

## 2. Protect the Canonical Reference Library
- While working inside a game project, **never edit `reference/` or `CATALOG.md` directly**.
- Route all new discoveries, workarounds, library friction, and skill improvement ideas through the `harvest-learnings` skill, which writes structured cards into `inbox/`.

## 3. Capture High-Signal Learnings as You Go
- Watch for four kinds of reusable findings:
  1. **Engine gotchas** (non-obvious engine bugs, version-specific API quirks, export/build pitfalls).
  2. **Reusable patterns** (architecture or gameplay/UI recipes worth repeating in future games).
  3. **Library candidates** (subsystems that feel generic enough to share across 2+ games).
  4. **Kit friction** (outdated reference notes, unclear `AGENT_API.md` docs, or gaps in studio skills).
- If the user's task explicitly asks to report learnings, run `harvest-learnings` before finishing.
- Otherwise, when you hit a genuinely reusable finding, add a single brief line at the end of your reply offering to harvest it into the studio inbox—do not clutter routine turns with empty reminders.
