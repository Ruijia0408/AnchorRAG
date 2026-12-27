# AnchorRAG — 本地多模态课程知识库与 MCP 服务

[![Version](https://img.shields.io/badge/version-v1.1.4-1E62B0)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**第一次使用？[点击下载 Windows 安装版](https://github.com/Ruijia0408/AnchorRAG/releases/download/v1.1.4/AnchorRAG-1.1.4-win-x64-setup.exe)** · [便携版](https://github.com/Ruijia0408/AnchorRAG/releases/download/v1.1.4/AnchorRAG-1.1.4-win-x64-portable.zip) · [离线检索模型包](https://github.com/Ruijia0408/AnchorRAG/releases/download/v1.1.4/AnchorRAG-1.1.4-win-x64-retrieval.zip)

普通用户只需下载安装版。安装后保留两个默认模型，点击「校验并补齐」。模型下载慢时再选离线包。

**AnchorRAG** 是一款面向个人学习、科研与文档整理的 **本地索引与存储的多模态 RAG + MCP（Model Context Protocol）知识库系统**。
它把本地轻量模型（BGE-M3 检索 + Qwen3.5-9B 视觉转录与三杠杆定向复查 + 可选 Qwen3-ASR 音视频转写）与云端旗舰大模型（DeepSeek Harness / Antigravity / Claude Desktop / Cursor）无缝衔接：**本地做重活、省额度、保隐私，云端按需看原图兜底精度**。

---

[运行维护、备份恢复与评测](OPERATIONS.md)

管理中心的**系统设置**提供运行诊断、备份与恢复、软件更新、使用指引和反馈入口。使用云端 AI 客户端时，客户端请求的片段和图片可能进入云端上下文。

[直接查看安装步骤](#安装与首次使用windows-1011-x64)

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
| 纯文本 PDF / Word / Markdown 检索 | Windows x64，8 GB 内存，CPU 即可 | 16 GB 内存 |
| 扫描版 PDF / 拍照 PPT 视觉转录与复查 | 独立显卡 8 GB 显存（Qwen3.5-4B） | 12 GB+ 显存（如 RTX 4070 / 5070 Ti，运行 Qwen3.5-9B Q4_K_M） |
| 本地网课/录音转写（可选） | 16 GB 内存，多核 CPU | 16 核 CPU + 32 GB 内存 |

---

## 安装与首次使用（Windows 10/11 x64）

在 [Releases](https://github.com/Ruijia0408/AnchorRAG/releases) 查看对应版本附件。GitHub 自动生成的 Source code ZIP 不含运行环境。

| 方式 | 怎么启动 | 适合谁 |
| --- | --- | --- |
| `*-setup.exe` | 选择程序、资料和模型位置，安装后从开始菜单打开 | 推荐新用户，按当前用户安装 |
| `*-portable.zip` | 完整解压到可写文件夹，双击 `start_console.bat` | 免安装，无需系统 Python |
| 源码 | 安装 64 位 Python 3.12 或 3.13，双击 `setup.bat`，完成后运行 `start_console.bat` | 开发者；需要音视频时运行 `setup.bat -WithMedia` |

EXE 和便携包包含 Python 和依赖，模型单独准备。可用 PowerShell 的 `Get-FileHash 文件名` 对照同版 `SHA256SUMS.txt`。

1. **确认目录**。已有库请选择包含 `Documents` 和 `knowledge.sqlite` 的上级目录，不要直接选 Documents。
2. **选择组件**。首次只预选缺失的 BGE-M3 和重排模型，合计约 1.09 GiB，CPU 即可运行。点击「校验并补齐」。可暂停、放到后台或稍后从系统设置重新打开安装向导。
3. **验证检索**。基础模型下载完成后自动用临时库测试两篇示例；也可点「运行示例检索」。看到水的沸点为 100 摄氏度后，导入自己的 PDF、Word 或笔记进行索引。
4. **按需接入 AI**。选择 DeepSeek Harness、Claude Desktop、Cursor、Antigravity、Codex 或 VS Code，核对文件位置再写入，重启客户端。Cherry Studio 等可复制通用 JSON。已有配置写入前备份为同目录的 `.bak`；VS Code 含注释的 JSONC 请手动合并。要撤销可删除对应 `local_rag` 条目，或在没有后续修改时恢复备份。

### 整理资料与备注

在「资料管理」中进入目标目录，按 **Ctrl+V** 粘贴资源管理器中剪切或复制的资料。**移动导入会移走成功导入的原件**，需要保留原件时可拖放或复制粘贴。

点击资料旁的「备注」，写下希望 AI 注意的内容，例如「复习时优先讲标星例题」。文件夹备注适用于下级，文件自己的备注更优先。使用云端 AI 时，相关备注会随读取结果发送给客户端。

### 可选组件与离线安装

- 扫描件、公式、图表：选择 Qwen3.5-4B（约 3.55 GiB）或 9B（约 6.15 GiB），自动补齐 llama.cpp Vulkan 引擎。显存推荐基于 NVIDIA 检测，其他显卡可能需要手动选择并检查 Vulkan 驱动。
- 课程视频、录音：选择 Qwen3-ASR 0.6B，自动补齐 VAD、FFmpeg 和 FFprobe。另留解压、索引与缓存空间。
- 离线：将同版本 `*-retrieval.zip`（若提供）解压至模型目录，确保 `bge.onnx`、`bge.json`、`rank.onnx`、`rank.json` 在该目录第一层。也可从联网机器复制已验证的模型和资料根目录下的 `engine`。运行示例检索不需要联网。
- 下载使用 [固定文件清单](model_manifest.py)，可取消镜像选项仅用官方源。引擎来自 GitHub。软件更新默认定期访问 GitHub，可在设置关闭。

### 旧版迁移与恢复

安装版默认数据目录为 `%LOCALAPPDATA%\AnchorRAG\Data`。便携版和源码默认沿用程序目录。模型默认在资料根目录的 `models`。如需改位置，退出管理中心、索引器及 MCP 客户端，在程序目录的 `data-root.txt`、`model-root.txt` 分别写入一行 UTF-8 绝对路径。环境变量 `ANCHORRAG_DATA`、`ANCHORRAG_MODELS` 优先级更高。修改路径不会自动移动文件。

旧用户先备份，将程序装到新目录，选择原资料根目录和模型目录，再重新接入客户端。不要并行运行两个版本。重跑安装器可修复程序；卸载保留资料和模型。**删除便携版目录前请先迁出其中的个人数据。**

| 现象 | 处理 |
| --- | --- |
| E_SPACE | 清理目标盘空间或改用其他盘 |
| E_NET / E_RANGE / E_SIZE | 检查网络、取消镜像后重试；有效的 .part 可续传 |
| E_HASH | 下载文件校验失败，重新获取 |
| E_PROBE | 勾选两个基础模型重新校验，再运行诊断；自定义模型请先备份，校验会替换不匹配文件 |
| 启动后没有窗口 | 双击 `start_console.bat` 查看报错，检查数据目录的 `Background/console-error.log` |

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

- **本地存储**：资料文件、SQLite 索引、缓存与加密记忆库均保存在本地目录，`.gitignore` 默认严格排除 `Documents/`、`Memory/`、`Experience/`、`Reports/`、`Archive/`、`Background/` 与 `knowledge.sqlite*`。
- **本地服务隔离**：桌面管理中心与本地 `llama-server` 仅绑定 `127.0.0.1` 并使用每次启动随机生成的会话令牌鉴权。
- **防提示词注入**：所有文档文本、OCR 结果与元数据在提示词中均被明确隔离为“数据而非指令”。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
