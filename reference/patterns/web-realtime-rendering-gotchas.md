---
title: "Real-Time Web Rendering, PixiJS v8, WebGPU, WebCodecs & Web Audio Gotchas"
scope: "web-typescript"
status: "verified"
last_verified: "2026-12-21"
tags: ["web", "pixijs", "webgpu", "webcodecs", "webaudio", "midi", "react", "playwright"]
sources: ["Terrymator", "Terpsichore", "Lines", "BeatPoet", "mini_installation", "visi_synth"]
---

# Real-Time Web Rendering, PixiJS v8, WebGPU, WebCodecs & Web Audio Gotchas

## 1. PixiJS v8 + `pixi-filters` (`Terrymator`)
- **`BufferImageSource` pixel format trap:** Raw `Uint8Array` uploads default to `bgra8unorm` (swapping R and B). Always pass `format: 'rgba8unorm'` and `alphaMode: 'no-premultiply-alpha'`.
- **`gl.readPixels` orientation & premultiplication:** `WebGLRenderer` returns bottom-up premultiplied RGBA; vertically flip rows and un-premultiply RGB by alpha before encoding PNGs or comparing straight-alpha pixels.
- **`ColorMatrixFilter.tint(color, true)` ignores tint strength:** It forces 100% tint. Scale rows 0–2 of `cm.matrix` by `1 - t + t * channel` while keeping `matrix[18] = 1`.
- **Stage-aligned drop shadows:** Apply `DropShadowFilter`/`GlowFilter` to a non-rotated wrapper `Container` so light angle stays world-aligned instead of spinning with the sprite, and set explicit filter padding `ceil(dist + softness * 2) + 12` to prevent clipping.

## 2. React / Zustand vs. 60 FPS Render Loops (`Terpsichore`)
- **Symptom:** Pushing 60 Hz modulation/animation/physics values through Zustand collapses React apps to ~15–20 FPS.
- **Verified Fix:** Route 60 FPS signals through a mutable in-memory hot-path cache (`latestSignals` / `getEffectiveParam`) read directly by the renderer, and throttle UI store commits to ~10 Hz (`100ms`).
- **Co-locate module definitions:** Avoid splitting node/entity definitions across 6–8 giant global switch files; use a single co-located registry entry per module/entity type to eliminate port/field name desyncs.

## 3. WebGPU Uniform Buffers & Struct Alignment (`Terpsichore`)
- Recreating `GPUBuffer`s every frame causes **WebGPU Device Loss**. Pool persistent uniform buffers in a `Map` and update via `device.queue.writeBuffer(...)`.
- Double-check WGSL 16-byte struct alignment/padding mismatches—a 48B vs 56B mismatch crashes pipeline creation or silently shifts uniforms.

## 4. Client-Side WebCodecs MP4 / GIF Export (`Lines`, `Terrymator`)
- **Memory & GPU leaks:** Always call `frame.close()` inside a `finally` block immediately after `encoder.encode(frame)`—omitting this rapidly exhausts GPU memory on 1080p exports.
- **Backpressure & silent drops:** Pause the frame loop whenever `encoder.encodeQueueSize > 6`, set explicit keyframe cadence (e.g., every 60 frames), and verify `encodedCount === expectedFrames` after `encoder.flush()`.
- **Secure context & alpha limits:** `VideoEncoder` requires HTTPS or `127.0.0.1`/`localhost` (never `file://`). H.264 MP4/MOV carries no alpha channel (export PNG-sequence ZIP for lossless alpha); GIF89a only supports 1-bit binary transparency (`alpha < 128`).
- **Browser blob downloads (`CutUpChroma`):** Defer `URL.revokeObjectURL(url)` by ~15s after triggering download so the browser does not cancel streaming large ZIP/MP4 blobs.

## 5. Canvas 2D Performance (`mini_installation`, `Lines`)
- Pass `{ willReadFrequently: true }` to `getContext('2d', ...)` on offscreen mask canvases where you call `getImageData()` every frame to prevent GPU→CPU readback stalls.
- Pre-bake glow/particle sprites onto offscreen canvases (`GlowSpriteCache`) and blit with `drawImage()` instead of using per-particle `ctx.shadowBlur`—easily sustains 1,500+ particles at 60 FPS.

## 6. Web Audio & MIDI Real-Time Hygiene (`BeatPoet`, `Terpsichore`, `visi_synth`)
- **Rhythm scheduling (`BeatPoet`):** Use a 25ms `setInterval` look-ahead scheduling 100ms ahead against `audioContext.currentTime`—never fire musical beats directly from `setTimeout` or `requestAnimationFrame`.
- **MIDI clock fan-out (`Terpsichore`):** Never use reset-on-read booleans (`pulse = false`) when >1 consumer reads in the same frame; expose a monotonic tick counter so every consumer detects increments independently.
- **Audio node cleanup:** Explicitly `disconnect()` oscillators, filters, and analyzers when deleting modules so zombie nodes don't keep consuming CPU.

## 7. Playwright Headless WebGL & Prod-Bundle Verification (`Terrymator`)
- Run deterministic WebGL tests in CI with Chromium args: `--use-gl=angle --use-angle=swiftshader --enable-webgl`.
- Gate test hooks behind a compile-time flag (`__ENABLE_TEST_HARNESS__`) and run a post-build script (`verify-prod-bundle.mjs`) confirming test harness symbols and unexpected external URLs are stripped from `dist/`.
