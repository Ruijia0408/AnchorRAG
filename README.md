# AnchorRAG — 本地多模态课程知识库与 MCP 服务

[![Version](https://img.shields.io/badge/version-v1.0.7-1E62B0)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**AnchorRAG** 是一款面向个人学习、科研与文档整理的 **本地索引与存储的多模态 RAG + MCP（Model Context Protocol）知识库系统**。
它把本地轻量模型（BGE-M3 检索 + Qwen3.5-9B 视觉转录与三杠杆定向复查 + 可选 Qwen3-ASR 音视频转写）与云端旗舰大模型（DeepSeek Harness / Antigravity / Claude Desktop / Cursor）无缝衔接：**本地做重活、省额度、保隐私，云端按需看原图兜底精度**。

---

[运行维护、备份恢复与评测](OPERATIONS.md)

管理中心的**系统设置**提供运行诊断、备份与恢复、软件更新、使用指引和反馈入口。使用云端 AI 客户端时，客户端请求的片段和图片可能进入云端上下文。

## 核心特性

- **多格式原生支持**：PDF、PPTX、DOCX、Markdown、TXT、课堂拍照图片（JPG/PNG/WebP），以及可选的本地音视频（MP4/MKV/MP3/M4A 等）。
- **零 GPU 视觉线索预扫**：自动检测纯图页、复杂表图、矢量结构式、PUA 乱码符号、彩色高亮框以及顶部角标重点（`重点/考点/难点/回顾/了解/★`），不耗显卡即可生成 `risk_pages` 与 `badge_pages`。
- **三杠杆高效二次复查**：
  1. 纯代码一轮异常预检（拦截空白、复读循环、括号失衡）；
  2. PDF 原生非乱码文本层异构交叉验证（0 GPU 拦截漏段/漏数）；
  3. 视觉定向找茬 + 合并异色重点提取（省掉第 3 遍视觉推理，输出量减少 3–5 倍）。
- **三档智能路由（省 token 不漏重点）**：
  - **单点查证（`search`）**：BM25 + BGE-M3 混合检索 + BGE-reranker 重排。
  - **轻全量直读（`read_pages`）**：单章/单份 15–250 页讲义顺序直读 + 仅对风险页单轮看原图，性价比最高。
  - **重全量建档（`full_start`）**：支持 `balanced`（首轮已看图正常页免重复看图）与 `strict`（逐页两轮看原图），支持持久化知识卡、`guide_save` 防遗漏核查与断点续跑。
- **硬件自适应与首次启动下载引导**：自动检测本机 GPU 显存与内存（`L2` 10 GB+ 推荐 `Qwen3.5-9B`、`L1` 6–8 GB 推荐 `Qwen3.5-4B`、`L0` 核显/无独显推荐纯本地检索 + 云端看图），支持手动覆盖与首次启动一键后台断点续传下载（支持国内镜像加速）。
- **开箱即用三栏桌面管理中心**：Layout A 三栏工作台 + 原生浅色/暗色模式、侧边非阻塞文档预览抽屉、分级目录浏览器、单条总进度展示、傻瓜式「输出样式」向导（分析模式 / 总结范围 / 保存格式 / 详略与风格偏好）、本地加密记忆与经验库。

---

## 硬件建议

| 场景 | 最低配置 | 推荐配置 |
| :--- | :--- | :--- |
| 纯文本 PDF / Word / Markdown 检索 | 任意 Windows PC，8 GB 内存，CPU 即可 | 16 GB 内存 |
| 扫描版 PDF / 拍照 PPT 视觉转录与复查 | 独立显卡 8 GB 显存（Qwen3.5-4B） | 12 GB+ 显存（如 RTX 4070 / 5070 Ti，运行 Qwen3.5-9B Q4_K_M） |
| 本地网课/录音转写（可选） | 16 GB 内存，多核 CPU | 16 核 CPU + 32 GB 内存 |

---

## 5 分钟快速上手（Windows）

### 第 1 步：一键初始化环境
确保已安装 **Python 3.12+**（安装时勾选 *Add Python to PATH*），然后：
```powershell
git clone https://github.com/Ruijia0408/AnchorRAG.git
cd AnchorRAG
.\setup.ps1
# 如果需要音视频转写与在线课程下载，改用：
# .\setup.ps1 -WithMedia
```
也可以直接双击 **`setup.bat`** 完成虚拟环境 `.venv` 创建、依赖安装、目录初始化与 MCP 配置生成。

初次安装缺少必选模型时，安装程序会提示模型未就绪（退出码 2），可打开管理中心下载。

### 第 2 步：放置本地模型与引擎
本仓库**不包含**大体积模型权重与二进制引擎，请按需下载放入对应目录（运行 `python scripts/check_env.py` 可随时检查缺失项）：

| 级别 | 组件 | 存放路径 | 用途 |
| :--- | :--- | :--- | :--- |
| **必选** | BGE-M3 (ONNX) | `models/bge.onnx` & `models/bge.json` | 本地语义向量检索 |
| **必选** | BGE-reranker-v2-m3 (ONNX) | `models/rank.onnx` & `models/rank.json` | 检索结果高精度重排 |
| **推荐** | `llama.cpp` Windows 预编译包 | `engine/llama-server.exe`（及同目录 DLL） | 本地 GPU 视觉模型推理（Vulkan/CUDA） |
| **推荐** | Qwen3.5-9B-Q4_K_M + mmproj | `models/Qwen3.5-9B/Qwen3.5-9B-Q4_K_M.gguf`<br>`models/Qwen3.5-9B/mmproj-F16.gguf` | 扫描件/PPT 结构化转录与定向复查 |
| 可选 | Qwen3.5-4B-Q5_K_M + mmproj | `models/Qwen3.5-4B/`（或设环境变量 `LOCALRAG_4B_DIR`） | 8 GB 显存轻量替代方案 |
| 可选 | Silero VAD + Qwen3-ASR + FFmpeg | `models/silero-vad/silero_vad.onnx`<br>`models/sherpa-onnx-qwen3-asr-0.6B-int8/`<br>`engine/ffmpeg.exe` & `ffprobe.exe` | 音视频课程转写与时间轴对齐 |

> 提示：你可以通过环境变量 `LOCALRAG_9B_DIR`、`LOCALRAG_4B_DIR`、`LOCALRAG_ASR_PYTHON` 自定义已有模型或环境路径，无需重复拷贝大模型文件。

### 第 3 步：启动管理中心 & 导入资料
1. 双击 **`start_console.bat`** 启动本地桌面管理中心（仅监听 `127.0.0.1` 回环地址，无外网上传）。
2. 把课程资料（PDF / PPTX / 图片等）拖入管理中心，或直接放进 `Documents/<课程名>/`。
3. 点击管理中心**立即处理**（或双击 `start_index.bat`）建立本地索引。

### 第 4 步：接入 AI 工具

所有主流 AI 工具均由 [mcp_clients.py](mcp_clients.py) 统一生成与安全写入（自动创建目录、自动 `.bak` 备份、不覆盖其他已有配置）：

| AI 工具 | 默认配置文件路径 | 接入方式 |
| :--- | :--- | :--- |
| **DeepSeek Harness**（推荐） | `%USERPROFILE%\.dsh\cordis.patch.yml` | 管理中心一键接入 / `--install dsh` |
| **Antigravity** | `%USERPROFILE%\.gemini\antigravity\mcp_config.json` | 管理中心一键接入 / `--install antigravity` |
| **Claude Desktop** | `%APPDATA%\Claude\claude_desktop_config.json` | 管理中心一键接入 / `--install claude` |
| **Cursor** | `%USERPROFILE%\.cursor\mcp.json` | 管理中心一键接入 / `--install cursor` |

#### 最快方式（图形化一键接入）
打开桌面管理中心，点击总览指引第 4 步或「系统设置 → **接入 AI 工具**」，切换标签页即可**一键接入**对应工具（重启客户端生效）。

#### 命令行一键接入
```powershell
# 一键接入 DeepSeek Harness（加 --profile web 仅写 web profile）
.venv\Scripts\python.exe scripts\generate_mcp_config.py --install dsh

# 一键接入 Antigravity / Claude Desktop / Cursor
.venv\Scripts\python.exe scripts\generate_mcp_config.py --install antigravity
.venv\Scripts\python.exe scripts\generate_mcp_config.py --install claude
.venv\Scripts\python.exe scripts\generate_mcp_config.py --install cursor
```

> 接入 DeepSeek Harness 后，工具将自动以 `mcp__local_rag__*` 命名空间注册（如 `mcp__local_rag__search`、`mcp__local_rag__read_pages`、`mcp__local_rag__full_start`）。

> **推荐同步配置 Agent 预设**：将 `agent-presets/rules/local-rag.md` 添加到你的 AI 规则中，并将 `agent-presets/skills/course-synthesis/` 放入技能目录，即可让 AI 自动遵守“单点 `search` / 轻全量 `read_pages` / 重全量 `full_start`”三档路由，避免无效 token 消耗。

---

## 目录结构

```text
AnchorRAG/
├── dbcore.py               # 统一路径、SQLite WAL 连接工厂与原子 I/O 基础设施
├── rag.py                  # MCP 服务端与混合检索引擎入口（含内存 BM25/矩阵缓存）
├── control.py              # 本地桌面管理中心后端（仅 127.0.0.1）
├── idle_index.py           # 低负载空闲自动索引守护进程
├── record_viewer.py        # 本地加密记忆与经验查看器
├── library3.py             # read_pages 轻全量与 full_* 重全量任务引擎
├── pages3.py               # 文档解析、纯文本快路径与零 GPU 视觉线索预扫
├── localvision.py          # 本地 llama-server 视觉推理调度
├── rounds.py               # 三杠杆二次复查（规则预检 / PDF 异构校验 / 定向找茬）
├── structure.py            # 视觉大纲解析、存储与检索分块
├── catalog.py              # 自动归类、目录移动同步与仪表盘统计
├── personal.py             # Windows DPAPI 加密的本地记忆与经验存储
├── speech.py / video3.py / audio_local.py / asr_worker.py  # 可选音视频处理链路
├── console/                # 桌面管理中心前端（原生 HTML/CSS/JS，零构建依赖）
├── scripts/                # 环境自检与 MCP 配置生成脚本
├── agent-presets/          # 开箱即用的 MCP 模板、路由规则与课程合成 Skill
└── Documents/              # 你的本地课程资料目录（默认已被 .gitignore 忽略）
```

---

## 隐私与安全声明

- **全部数据留在本机**：资料文件、SQLite 索引、缓存与加密记忆库均保存在本地目录，`.gitignore` 默认严格排除 `Documents/`、`Memory/`、`Experience/`、`Reports/`、`Archive/`、`Background/` 与 `knowledge.sqlite*`。
- **本地服务隔离**：桌面管理中心与本地 `llama-server` 仅绑定 `127.0.0.1` 并使用每次启动随机生成的会话令牌鉴权。
- **防提示词注入**：所有文档文本、OCR 结果与元数据在提示词中均被明确隔离为“数据而非指令”。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
