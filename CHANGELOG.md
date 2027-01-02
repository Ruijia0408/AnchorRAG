# Changelog

All notable changes to **AnchorRAG** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.2.1] - 2027-01-02

- **课程检索**。指定课程时按路径索引查找知识卡，避免扫描其他课程。修复快速改写小文件时误用旧摘要，以及 Windows 目录变更偶尔未触发刷新的问题。
- **事实核查**。加强数字、单位、条件和符号的比对，校验引用范围、模型返回的证据编号和缓存记录，保留证据歧义及核图提示。
- **架构与兼容性**。拆分检索、资料管理、课程任务、事实核查和媒体处理模块。保留原有 MCP 工具接口、旧版任务续跑和 Windows 更新目录布局。
- **本地推理**。统一子进程超时、取消和设备资源释放，减少视觉推理日志中的敏感内容。
- **软件更新**。补全程序文件检查。升级中断后若发现安装记录被其他进程修改，保留现场并提示核对。

## [1.2.0](https://github.com/Ruijia0408/AnchorRAG/compare/v1.1.4...v1.2.0) - 2026-12-30

- **课程归纳**。新增 `summary_plan` 与 `summary_check`，可按课程保存偏好，按资料难度分配阅读深度。连续推导可共享讲解，逐页保留要点和公式。
- **事实核查**。新增 `verify_facts`，按计划限定来源，逐条检查总结、知识卡和答复。区分证据不足、原文冲突和需要核图的内容。
- **资料导入**。在当前文件夹直接粘贴分享文字或拖入视频链接，自动提取网址并预填目标路径。长视频下载期间管理服务保持运行。文件导入支持复制与剪切粘贴。
- **多模态证据**。改进语音分段接缝、数字与单位冲突检查和指定时间取帧。区分画面主体推测与转写原文，保留公式疑点。
- **数据保护与评测**。增加中断移动恢复、备份校验和隔离评测，覆盖检索、图像、音视频与归纳流程。

## [1.1.4](https://github.com/Ruijia0408/AnchorRAG/releases/tag/v1.1.4) - 2026-12-27

- **自动校准**。接电且索引同步后，利用空闲时间测试向量检索、重排和语音对齐的 CPU 线程数。支持 DirectML 的电脑还会根据启动成本和任务量选择对齐设备。
- **音视频处理**。支持 Vulkan 语音识别和独立的 DirectML 时间对齐组件。预读下一段音频或画面，减少等待。视觉、转写与对齐共用 GPU 使用权。
- **检索与索引**。按查询范围检查资料变化，限制缓存容量，批量写入向量。管理中心显示最近的语音识别与对齐耗时。

## [1.1.3](https://github.com/Ruijia0408/AnchorRAG/releases/tag/v1.1.3) - 2026-12-26

- **给 AI 写备注**。文件、文件夹和当前目录旁都有「备注」入口，写完就能看到摘要。AI 读取资料时先看到相关备注。文件夹备注会传给下级，同一事项以更具体的备注为准。
- **备注跟着资料走**。在资料管理中移动、复制或重命名，备注会随资料一起更新。保存备注无需重建索引，也不会打断当前浏览位置。
- **按原操作粘贴**。在 Windows 资源管理器中剪切或复制文件、文件夹，进入目标知识库目录按 Ctrl+V 即可。剪切会移动，复制保留原件。无法识别剪切标记时按复制处理。
- **导入按钮改为「移动导入」**。选择本地文件或文件夹后，逐个校验，成功后移除对应原件。同名项目会跳过，不支持的文件留在原处。想保留原件，可以直接拖放或复制粘贴。
- **文件夹更好辨认**。列表和网格中的文件夹使用金色图标，适配浅色和暗色模式。

## [1.1.2](https://github.com/Ruijia0408/AnchorRAG/releases/tag/v1.1.2) - 2026-12-26

- 资料列表和网格支持连续滚动。后台刷新保留浏览位置，搜索可找到课程和空文件夹，清除搜索后回到原目录。
- 多选后右键或拖动可一起操作，Ctrl+A 选择全部匹配项。移动和复制时可以搜索或新建目标目录，移动和重命名后可在提示中撤销。
- 简化资料导入，全部成功时自动收起进度窗口，跳过或失败的文件仍会列出详情。
- 预览按文件内容记忆阅读位置，复用相邻页面缓存。方向键翻页，Home 和 End 跳至首页和末页，Ctrl+G 定位页码。

## [1.1.1](https://github.com/Ruijia0408/AnchorRAG/releases/tag/v1.1.1) - 2026-12-26

- 合并资料管理导航与课程列表，统一搜索入口，支持折叠课程、按状态筛选和直接跳页预览。
- 文件与文件夹支持多选、复制、移动、拖放、重命名和移入 Windows 回收站。移动时同步索引路径和全量任务引用，删除前提示受影响的资料。
- 修复子目录导入和打开位置、目录状态与筛选残留问题。管理中心使用内置右键菜单，调整暗色模式下使用指引的提示框。

## [1.1.0](https://github.com/Ruijia0408/AnchorRAG/releases/tag/v1.1.0) - 2026-12-24

- Windows 安装程序、便携包、可选离线检索包；分开设置程序、资料和模型目录。
- 首次引导、组件校验与断点续传、真实示例检索。修复旧版只下载 ONNX 结构而缺少权重的问题。
- 增加 Codex、VS Code 配置合并和通用 JSON 接入说明。

## [1.0.7] - 2026-12-24

- 管理中心新增本地诊断和报告导出、关于与反馈、后台设置重置、手动与每周备份以及恢复到独立目录。
- 进度面板区分提取和复核失败，支持重新处理失败项；首页故障时仍可进入诊断和备份。
- 安装脚本区分缺少检索模型与环境错误，Windows CI 安装核心依赖后执行回归测试。

## [1.0.6] - 2026-12-24

- 管理中心支持启动及定时检查 GitHub 正式版，可选择仅提醒、自动安装或关闭自动检查。
- 新增一键更新、任务空闲等待、本地改动保护、升级备份与启动检查失败自动回滚。

## [1.0.5] - 2026-12-24

- 修复跨连接索引缓存失效、课程范围复用和问答视觉选择问题。
- 文件未变时跳过同步，保留来源核对和强制刷新。支持题干匹配、批量重排、按页复核列表和分区转录重试。
- 增加练习记录、错题复习、数据库快照恢复与本地定位评测。升级说明见 [运行维护](OPERATIONS.md)。

## [1.0.4] - 2026-12-24

### Added
- **Unified One-Click AI Tool Integration (`mcp_clients.py`, `control.py`, `console/app.js`, `scripts/generate_mcp_config.py`)**:
  - Added one-click idempotent installation with automatic `.bak` backup for **all 4 supported clients**: **DeepSeek Harness** (`cordis.patch.yml`), **Antigravity** (`mcp_config.json`), **Claude Desktop** (`claude_desktop_config.json`), and **Cursor** (`.cursor/mcp.json`), merging `local_rag` without overwriting existing entries.
  - Simplified UI wording and icon to plain-language **「接入 AI 工具」** (`plug-zap`), removing unused VS Code and Codex CLI tabs.

### Fixed
- **Rate-Limit-Free Update Checker (`control.py`)**: Replaced `api.github.com` (subject to 60 req/hr unauthenticated 403 rate limits) with `github.com/.../releases/latest` redirect resolution + `raw.githubusercontent.com/.../VERSION` fallback and raw `CHANGELOG.md` release notes parsing.
- **MCP stdio Startup Hardening (`rag.py`)**: Forced `PYTHONUTF8=1` and suppressed Python warnings prior to MCP `stdio` transport startup.
- **DeepSeek Harness Profile Detection (`mcp_clients.py`)**: Filtered out `node_modules` and hidden directories under `.dsh/profiles/`.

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
