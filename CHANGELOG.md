# Changelog

All notable changes to **AnchorRAG** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.3] - 2026-12-23

### Added
- **File Management in Documents Browser (`control.py`, `console/app.js`, `console/v6.css`)**:
  - `POST /moveFile`: Move or rename documents and media files (with sidecar subtitles) across shelves and nested subdirectories, automatically reconciling SQLite index records.
  - `POST /deleteFile`: Safe deletion to Windows Recycle Bin via Shell32 `SHFileOperationW` with automatic index cleanup.
  - `POST /mkdir` + `overview().dirs`: Create and browse empty subdirectories directly inside shelves.

### Fixed
- **Fixed Left Workbench Sidebar (`console/v6.css`)**: Changed `html, body` from `overflow-x: hidden` to `overflow-x: clip` and pinned `.wbSide` to `position: fixed` on desktop so the sidebar stays intact when scrolling down.

## [1.0.2] - 2026-12-22

### Added
- **First-Time Onboarding Guide (`console/app.js`, `console/v6.css`)**:
  - Added an interactive 4-step quick-start guide card on the Overview page (prepare models → import materials → build local index → connect AI client & copy output style prompt), with one-click shortcuts to each step and a persistent "我知道了，不再显示" dismiss option.
  - Added a persistent "使用指引" button in the Overview header and System Settings to reopen the full workflow guide modal at any time.

## [1.0.1] - 2026-12-22

### Added
- **Automatic Update Checker (`control.py` + `console/`)**:
  - Background non-blocking check against GitHub Releases (`Ruijia0408/AnchorRAG`) with 6-hour in-memory TTL cache and silent network failure handling.
  - Sidebar update badge (`#wbUpdateSlot`) when a newer version is available, plus manual "检查更新" button and version indicator in System Settings.
  - Release notes preview modal with allowlisted `openRelease` redirect to GitHub Releases.

## [1.0.0] - 2026-12-22

### Added
- **Unified Core Infrastructure (`dbcore.py`)**: Centralized path constants, WAL-tuned SQLite connection factory, atomic file writes with Windows lock retry, and shared JSON/hash helpers.
- **Three-Tier Retrieval & Synthesis Pipeline**:
  - `search`: Hybrid BGE-M3 dense + BM25Plus lexical retrieval with BGE-reranker-v2-m3 reranking and in-memory corpus caching (`PRAGMA data_version` invalidation).
  - `read_pages`: Zero-GPU visual cue pre-scanning (`badges`, `pure_image`, `figure_heavy`, `vector_heavy`, `pua_garble`) + tiered risk grading (`R0`–`R3`) + reusable `save_visual_check`.
  - `full_start` / `full_prepare` / `full_read` / `save_batch` / `full_report` / `guide_save`: Resumable whole-course card building with `balanced` and `strict` modes and coverage audit.
- **Hardware-Adaptive Model Selection & Setup Wizard**: Automatic GPU VRAM / RAM profiling (`L0`/`L1`/`L2`), manual override (`auto`/`9B`/`4B`/`off`), and first-run resumable background model downloader with mirror acceleration.
- **Desktop Workbench Console (`console/`)**: Layout A three-pane workbench, native light/dark mode with Windows 11 DWM titlebar tinting, non-blocking slide-over document preview drawer, hierarchical folder browser, and interactive Output Style Studio.
- **Local Encrypted Memory & Experience**: Windows DPAPI-encrypted `personal.py` store + standalone `record_viewer.py` GUI.
- **Optional Audio/Video Pipeline**: Local subtitle extraction, Silero VAD, Qwen3-ASR transcription, Qwen3 ForcedAligner word timestamps, video keyframe extraction, and online URL ingestion via `yt-dlp`.
- **Engineering Readiness**: Unit/smoke test suite (`tests/test_smoke.py`), GitHub Actions CI workflow, `.gitattributes` line-ending normalization, and issue templates.
