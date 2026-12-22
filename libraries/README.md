# Reusable Engine Libraries (`libraries/`)

Versioned, engine-specific code modules shared across game projects.

## Structure
```text
libraries/
└── <engine>/
    └── <library-name>/
        ├── AGENT_API.md        # Required: compact integration contract for agents
        └── ...                 # Engine-native module/addon/package source
```

## Extraction Policy (Rule of Two)
Do not generalize a subsystem on its first game. When a second game needs the same system (or a `library-candidate` card appears twice in curation), extract it here with a concise `AGENT_API.md` (using `templates/library-agent-api.md`) and list it in `CATALOG.md`.
