# AnchorRAG 1.0.5 运行维护

在项目根目录用 PowerShell 执行下列命令。新安装使用 .venv，旧安装可将命令中的 .venv 换为 runtime。使用 Python 3.12 及以上版本。运行 setup.ps1 安装依赖。模型默认放在项目 models 下。迁移到另一台机器时请重建虚拟环境。

## 检索和复核

search 默认检查资料目录，比较文档内容签名，仅在变更后同步。refresh=true 强制同步，text_only=true 跳过结构和知识卡，check_image=false 关闭本次自动看图。batch_rank=true 可选批量重排。索引锁被占用时，查询会给出提示并检查已有候选的文件哈希。音视频分析由后台任务完成。

首次使用旧库时自动安装 corpus_generation 和触发器，保留旧索引。正文、结构、页面映射、向量在事务提交后使已有缓存失效。进程仍需要扫描目录，新进程首次计算文件哈希可能较慢。

问答视觉默认跟随管理中心。可通过 MCP 服务环境变量 LOCALRAG_QA_MODEL 单独指定 4B、9B 或 off。管理中心关闭时所有问答视觉请求都停用。问答复用同一模型，空闲 45 秒后释放。LOCALRAG_4B_DIR 和 LOCALRAG_9B_DIR 可指定模型目录，LOCALRAG_ASR_PYTHON 可指定独立语音解释器。

旧版因长度、层级或超时失败的页面会在下一轮后台处理时用平铺转录重试。检测到多行规则目录点线时，仅在传给视觉模型的副本中清除引导点。平铺输出无效、超时或超长时优先沿行间空白切开页面，找不到空白时使用重叠分区。review_pages 给出应检查的文件、页码和原因。请对照原图核实分区边界和公式。提取成功不等同于人工确认。

practice(job) 查看已建卡的练习进度和到期错题。用户要求记录时，用 practice(job, unit, outcome="wrong", mistake="错因") 或 outcome="right"。错题立即进入队列，连续答对后按 1、3、7、14、30 天安排复习。练习记录不改变证据核验结果。full_read 的 connections 阶段按涉及的上下文数排序，共同术语仍需核实。

## 备份和恢复

```powershell
.\.venv\Scripts\python.exe scripts\snapshot.py . ..\AnchorBackup
.\.venv\Scripts\python.exe scripts\snapshot.py ..\AnchorBackup ..\AnchorRecovered --restore
```

目标必须是新目录。备份逐库使用 SQLite 在线备份并校验，包含主库和已存在的记忆、经验数据库。恢复时会检查 SHA-256 与数据库完整性。保留原库，在独立目录验证恢复结果后再切换。切换前关闭管理中心、MCP 和后台任务，整组移出旧 sqlite、wal 和 shm 文件，避免复用旧日志。原件、报告、模型和 Background 中的设置需单独备份。资料路径发生变化时重新索引。个人记录依赖原 Windows 用户的 DPAPI，复制数据库不保证可在其他账户解密。

## 本地定位评测

```powershell
.\.venv\Scripts\python.exe scripts\benchmark.py --generate
.\.venv\Scripts\python.exe scripts\benchmark.py --limit 10
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

从已有索引抽样生成最多 100 个短语定位样本。首次运行后复用 Background/location-cases.json，可替换成手工问题。每条包含 scope、query、file、page。结果保存在 Background/benchmark-reranked.json。命中指正文前五条或结构前三条中出现目标页。including_same_text 另计重新核实过文件哈希的同文出处，located 还包含同片段的其他定位结果。后两项不计入主命中率。计时包括首次模型加载和重排，不触发索引同步，不含自动看图及云端回答。样本及结果包含私有资料，保留在本机。

## 升级

更新后重启 MCP 客户端和管理中心。后台监视器用 idle_index.py --stop 正常退出后，按原状态使用 --resume 启动。保留旧版实验目录以便回查，日常开发只在 Git 检出目录进行。正式库、模型、个人记录和报告不进入版本控制。
