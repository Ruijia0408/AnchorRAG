# AnchorRAG 1.1.0 运行维护

在程序目录用 PowerShell 执行命令。下文默认源码安装；安装版和便携版将 `.venv\Scripts\python.exe` 换为 `runtime\python.exe`，旧版可能是 `runtime\Scripts\python.exe`。执行 `runtime\python.exe -X utf8 scripts\check_env.py` 检查依赖和模型哈希。数据路径与旧库迁移见 [README](README.md)。备份命令的源路径应指向实际资料根目录。

## 构建 Windows x64

使用完整的 Python 3.13 x64（包含 Tcl/Tk）、Git 和 Inno Setup（本机验证 7.1.1），在已跟踪所有程序文件的工作树运行 `py -3.13 installer/build.py --iscc "编译器路径\ISCC.exe"`。可追加 `--offline-models "模型目录"` 生成基础检索离线包。依赖版本和 SHA-256 在 installer/windows.lock，输出到 dist。只打包 Git 跟踪的程序和静态资源，个人数据不作为构建输入。标签构建只上传 Actions 产物。程序 MIT 许可不替代各模型及第三方依赖的许可。

## 检索和复核

search 默认检查资料目录，比较文档内容签名，仅在变更后同步。refresh=true 强制同步，text_only=true 跳过结构和知识卡，check_image=false 关闭本次自动看图。batch_rank=true 可选批量重排。索引锁被占用时，查询会给出提示并检查已有候选的文件哈希。音视频分析由后台任务完成。

首次使用旧库时自动安装 corpus_generation 和触发器，保留旧索引。正文、结构、页面映射、向量在事务提交后使已有缓存失效。进程仍需要扫描目录，新进程首次计算文件哈希可能较慢。

问答视觉默认跟随管理中心。可通过 MCP 服务环境变量 LOCALRAG_QA_MODEL 单独指定 4B、9B 或 off。管理中心关闭时所有问答视觉请求都停用。问答复用同一模型，空闲 45 秒后释放。LOCALRAG_4B_DIR 和 LOCALRAG_9B_DIR 可指定模型目录，LOCALRAG_ASR_PYTHON 可指定独立语音解释器。

旧版因长度、层级或超时失败的页面会在下一轮后台处理时用平铺转录重试。检测到多行规则目录点线时，仅在传给视觉模型的副本中清除引导点。平铺输出无效、超时或超长时优先沿行间空白切开页面，找不到空白时使用重叠分区。review_pages 给出应检查的文件、页码和原因。请对照原图核实分区边界和公式。提取成功不等同于人工确认。

practice(job) 查看已建卡的练习进度和到期错题。用户要求记录时，用 practice(job, unit, outcome="wrong", mistake="错因") 或 outcome="right"。错题立即进入队列，连续答对后按 1、3、7、14、30 天安排复习。练习记录不改变证据核验结果。full_read 的 connections 阶段按涉及的上下文数排序，共同术语仍需核实。

## 诊断与故障处理

系统设置 → 数据与维护 → 运行诊断，检查数据库、磁盘空间、模型文件和页面状态。报告仅写入 Reports，包含版本和汇总信息，不收集文件路径和原文。首页读取失败时也可从错误页进入。反馈按钮仅打开 GitHub Issues，不会发送报告。点击进度卡可查看失败项并重试，重试会执行一次正常同步并重试提取或复核失败的页面。风险提示不等于复核失败。

## 备份和恢复

系统设置 → 数据与维护 → 备份与恢复。手动备份存放在 Background/backups。每周自动备份默认关闭；开启后管理中心在空闲时检查，上一次手动或自动备份已满 7 天或没有备份时创建。自动备份累计 3 份后暂停，移走旧目录即可继续。建议定期复制到其他磁盘。校验并恢复副本会在同一目录创建 restored-*，不会切换在线数据库。也可使用以下命令：

```powershell
.\.venv\Scripts\python.exe scripts\snapshot.py . ..\AnchorBackup
.\.venv\Scripts\python.exe scripts\snapshot.py ..\AnchorBackup ..\AnchorRecovered --restore
```

目标必须是新目录。备份逐库使用 SQLite 在线备份并校验，包含主库和已存在的记忆、经验数据库。恢复时会检查 SHA-256 与数据库完整性。保留原库，在独立目录验证恢复结果后再切换。切换前关闭管理中心、MCP 和后台任务，整组移出旧 sqlite、wal 和 shm 文件，避免复用旧日志。新备份附带后台、主题、视觉模型选择、输出风格、更新与备份偏好。原件、报告、模型和其他文件需另行备份。使用副本时请在完全退出后将恢复目录中的文件按相对路径放回根目录。资料路径发生变化时重新索引。个人记录依赖原 Windows 用户的 DPAPI，复制数据库不保证可在其他账户解密。

## 本地定位评测

```powershell
.\.venv\Scripts\python.exe scripts\benchmark.py --generate
.\.venv\Scripts\python.exe scripts\benchmark.py --limit 10
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

从已有索引抽样生成最多 100 个短语定位样本。首次运行后复用 Background/location-cases.json，可替换成手工问题。每条包含 scope、query、file、page。结果保存在 Background/benchmark-reranked.json。命中指正文前五条或结构前三条中出现目标页。including_same_text 另计重新核实过文件哈希的同文出处，located 还包含同片段的其他定位结果。后两项不计入主命中率。计时包括首次模型加载和重排，不触发索引同步，不含自动看图及云端回答。样本及结果包含私有资料，保留在本机。

## 软件更新

在 **系统设置 → 维护与记录 → 软件更新** 中选择策略。新安装默认仅提醒。管理中心启动时以及运行期间每 6 小时检查一次 GitHub 最新正式版，关闭自动检查后仍可手动检查。自动安装和立即更新会等待索引、模型下载、导入和媒体下载空闲。Git 工作目录仅支持提醒，源码 ZIP 安装可以直接升级。

更新器只从 Ruijia0408/AnchorRAG 下载稳定版本标签的源码，检查 ZIP、版本和 Python 语法。首次升级时需要能访问当前版本标签，后续用本机安装清单比对改动。仅替换程序文件，不更新虚拟环境、模型或个人数据。安装前备份到 Background/updates，核心模块导入失败会自动回滚，中断后下次启动管理中心尝试恢复。若新版需要额外依赖，请按发布说明手动升级。安装成功后重启管理中心和 MCP 客户端，后台监视器按下方步骤重启。

## 升级

更新后重启 MCP 客户端和管理中心。后台监视器用 idle_index.py --stop 正常退出后，按原状态使用 --resume 启动。保留旧版实验目录以便回查，日常开发只在 Git 检出目录进行。正式库、模型、个人记录和报告不进入版本控制。
