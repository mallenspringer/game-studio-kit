---
title: "2D Editor Command, Undo/Redo, Tool Registry, and Recovery Architecture"
scope: "engine-agnostic"
status: "verified"
last_verified: "2026-12-21"
tags: ["editor", "undo", "commands", "architecture", "tools", "recovery"]
sources: ["Urania", "Terrymator", "quickPDF", "CutUp", "hex-map"]
---

# 2D Editor Command, Undo/Redo, Tool Registry, and Recovery Architecture

## When to Use
Use when building level editors, sprite/cutout tools, node graphs, or interactive design studios (web or desktop) where undo/redo, live previews, validation, and crash safety are essential.

## Core Design

### 1. Unidirectional Editor Pipeline (`Urania`)
```text
UI -> Active Tool -> Command -> Validator -> Model -> Resolved Scene -> Disposable Renderer
```
- **Renderers never own or mutate state.** They consume an immutable resolved scene projection.
- **Pluggable `Tool` interface:** `onActivate`, `onDeactivate`, `onPointerDown/Move/Up`, `onKeyDown`, `renderPreview(ctx)` operating in world coordinates via a shared `ToolContext`.

### 2. Transactional Command Execution with Validator Rollback (`Urania`)
- `executeCommand(cmd)` applies `cmd.execute()`, runs registered domain/geometry validators, and automatically calls `cmd.undo()` + surfaces the error if any severity-`"error"` issue occurs.
- Group multi-step gestures into a `BatchCommand` (or `beginBatch()` / `replace()` / `endBatch()` from `quickPDF`) so continuous drags collapse into a single undo step.

### 3. Memory-Safe Undo & Content-Addressed Blobs (`Terrymator`, `CutUp`)
- **Byte-budgeted history:** Cap undo history by *both* entry count (e.g., 100) and memory budget (e.g., 128 MB) with coalescing for rapid slider/drag edits.
- **Reference-preserving snapshots:** Never JSON-stringify multi-MB `ImageData`/texture buffers per undo step. Store immutable binary blobs in a SHA-256 content-addressed `BlobStore`, retain any blob referenced by live state or undo/redo stacks, and prune orphans on eviction.

### 4. Generational Crash Recovery (`Terrymator`)
- When auto-saving to IndexedDB or disk, write all referenced blobs and the new generation snapshot *first*, then atomically flip a single `activeGenId` pointer last.
- Back recovery storage with an injectable fault-injection interface (`MemoryRecoveryStorage`) so unit tests simulate mid-write crashes deterministically.

### 5. Node-Graph / Canvas Pointer UX Gotchas (`Terpsichore`)
- Call `preventDefault()` on interactive controls inside CSS-transformed canvas containers to stop browser focus-scroll from snapping the viewport back to `(0, 0)`.
- Anchor panel/node drags with `setPointerCapture` on the drag header so fast pointer movement over child buttons doesn't drop the drag.

## Pitfalls
- Mixing live drag-preview visuals into the committed document model creates noisy undo history and corrupted saves—keep transient preview geometry inside the active `Tool` until pointer release commits one `Command`.
