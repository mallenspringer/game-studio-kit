# Engine Reference (`reference/engines/`)

Store version-tagged engine gotchas, API quirks, export/build pitfalls, and verified workarounds here.

## Organization
Group by engine name, using concise kebab-case files:
```text
reference/engines/
├── godot/
│   └── 4x-physics-interpolation-jitter.md
├── unity/
└── web/
```

Always populate `engine`, `engine_version`, `status`, and `last_verified` in YAML frontmatter (see `templates/reference-gotcha.md`).
