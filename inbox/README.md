# Learning Inbox (`inbox/`)

Staging queue for candidate learnings harvested from active game projects.

## Rules
- Game-project agents write **new** files here (never modify `reference/` or `CATALOG.md` directly during active game work).
- One distinct finding per file, named `YYYY-MM-DD-<project>-<slug>.md` so concurrent projects never collide.
- Use `templates/learning-card.md`.
- Processed cards are moved to `inbox/processed/` by the `curate-studio-kit` skill.
