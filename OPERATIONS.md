# AnchorRAG 1.2.1 运行维护

在程序目录用 PowerShell 执行命令。下文默认源码安装；安装版和便携版将 `.venv\Scripts\python.exe` 换为 `runtime\python.exe`，旧版可能是 `runtime\Scripts\python.exe`。执行 `runtime\python.exe -X utf8 scripts\check_env.py` 检查依赖和模型哈希。数据路径与旧库迁移见 [README](README.md)。备份命令的源路径应指向实际资料根目录。

## 构建 Windows x64

使用完整的 Python 3.13 x64（包含 Tcl/Tk）、Git 和 Inno Setup（本机验证 7.1.1），从审核过的提交建立独立的干净检出，在该目录运行 `py -3.13 installer/build.py --iscc "编译器路径\ISCC.exe"`。可追加 `--offline-models "模型目录"` 生成基础检索离线包。依赖版本和 SHA-256 在 installer/windows.lock，输出到 dist。只打包 Git 跟踪的程序和静态资源，个人数据不作为构建输入。标签构建只上传 Actions 产物。程序 MIT 许可不替代各模型及第三方依赖的许可。

## 检索和复核

search 默认检查资料目录，比较文档内容签名，仅在变更后同步。refresh=true 强制同步，text_only=true 跳过结构和知识卡，check_image=false 关闭本次自动看图。batch_rank=true 可选批量重排。索引锁被占用时，查询会给出提示并检查已有候选的文件哈希。音视频分析由后台任务完成。

对自然语言单问，检索保留精排的前两项，后续位置结合向量排序，并保护高分关键词。明确原文匹配不参与这种调整。同一数值与单位的常用中英文写法可以优先定位，例如 12 兆赫和 12 MHz。规则区分大小写，已支持常见单位的等值匹配，例如 1 kΩ、1000 Ω，以及 36 km/h、10 m/s。仅用于检索，不会改写原件，也不负责任意复合量纲计算。版式重复内容延后展示。

涉及章节、跨页推导或例题解答的问题，可在 context 中取得首条命中同一文件、同一版本的上一页末块和下一页首块。出现连续题号或明确续页提示时，每个方向最多查到第四个相邻页，已在主结果中的块不重复返回。它们有单独页码和 C 编号。相邻不表示内容必然相关，仍需核实标题、题号和上下文。仅正文模式不返回这些附加块。

当二至四个独立问题明确分开，或分别询问多个概念的定义、公式等时，search 可按子问独立召回与排序，再交替合并去重，返回 subqueries。limit 仍是总条数。合并后的候选应逐问核实，不能直接把第一、第二条当作各自答案。

evidence.status 为 needs_review 时，检查 checks 中的子问和原因。候选仍保留，可回看原页或调整关键词。constraint_matches 只记录符合指定字面约束的来源编号。unverified 表示未触发这些风险规则，不能据此断定资料充分。检测范围限于已返回的正文，省略、近义词、跨段信息或复杂表格可能影响判断。查询具体属性时会核对部分常见角色、指标名称及对应值。规则不能覆盖所有表达，尤其对复杂转述与表格需回查原文。证据仍不足时需要说明无法确认。

evidence.assessment 给出正文与原图的核对优先级。conflict 提醒核对平行表述的分歧，verify_image 需要核对原图，insufficient 表示各子问均缺依据，partial 表示仍需逐项判断，direct 仅在要求定位明确引文且找到逐字原文时提供 direct_sources。冲突或原图提示可以和 needs_review 同时出现。没有冲突提示不能排除矛盾。

明确要求编号读数、极值或差值的单系列图表会尝试先提取数据。vision.chart 保留编号、原始机器读数、极值编号与可解析的绝对差，vision.text 提供可核对的计算。数据不完整、编号重复等情况会提示核图并尝试常规视觉检查。引用数字前仍应核对单位、图例和原图。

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

### 文件操作和中断恢复

- 移动导入在移除来源前要核对两端内容和附加数据流。遇到占用、校验失败或文件系统不支持时可能保留两份文件，请核对后再处理。多项复制只清理未发布的临时文件，已出现的副本可能不完整或缺少备注。
- 资料管理的移动和重命名先记录原位置、目标和文件标识。进程意外退出后，管理中心刷新或下一次同步会核对位置并修复索引、任务路径和备注，不自动搬动原件。若两处内容无法判定，先在库外分别留存，再核实原文件并保留在原位置或目标位置，刷新检查。不要直接清除待恢复记录。资源管理器同步遇到同内容的多个可能去向时不猜测备注归属。
- 删除依赖 Windows 回收站。取消、失败或只完成部分项目后请先刷新核对。数据库备份不含原件，回收站不能替代独立的原件备份。
- 备份及恢复先在目标父目录暂存，校验完成后才生成正式目录。每个 SQLite 库各自使用在线一致快照。恢复时如发现清单外的数据库日志，请保留原备份并从未改动的备份副本重试，切勿为通过校验直接删除日志。
- 新的完整索引会记录文件标识和变更时间。兼容旧进度，在下次正常完整索引时升级。首次校验旧音视频可能多读一次原件，后续复用校验结果。原件变化时，先更新索引再引用转写或画面。
- 更新回滚遇到备份校验失败或程序文件被另行改动会停止，保留更新记录和现场。先备份当前程序、资料和更新目录，核实文件差异，使用匹配的旧程序及完整备份恢复。不要用其他版本覆盖资料目录。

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

## 本机语音调度

「系统设置 → 模型与设备」显示打开页面时的 CPU 温度和最近一次语音识别设备、线程、选择原因及单段推理耗时。耗时不含模型加载、等待及另一次对照推理。Background/asr-status.json 不记录文件名或文本。

### 安装与设备选择

- 在「模型管理与下载」勾选语音识别。Windows x64 检测到约 4 GiB 以上独立显存时联选 Vulkan 加速（约 823 MiB，可取消）。已装 CPU 模型的用户也可从这里补齐。选择 Vulkan 同时补齐本地 CPU 模型、VAD 和 FFmpeg。确认下载后自动校验并独立解包，不安装驱动，不更改系统 Python。没有独立语音环境或 sherpa-onnx 时，标准 CPython 3.12–3.15 x64 自动补齐匹配的 CPU 组件（约 20 MiB）。下载中断可再次校验补齐。管理中心更新代码后需重启。
- GPU 包采用 [speech.cpp v0.20.1](https://github.com/nyosegawa/speech.cpp/releases/tag/v0.20.1) 和 [Qwen3-ASR 0.6B Q8_0](https://huggingface.co/sakasegawa/Qwen3-ASR-0.6B-GGUF)，CPU 组件来自 [sherpa-onnx 2.0.4](https://pypi.org/project/sherpa-onnx/2.0.4/)。下载文件均固定版本、长度及 SHA-256。音频经匿名管道传递给本机进程，不开启网络服务器。
- 接电时优先在 Vulkan 枚举到的独显中选择空闲显存最大的设备。要求总量至少 3.5 GiB、空闲至少 3 GiB，运行时定期复查，低于 1.5 GiB 时释放。在无 Vulkan 候选时，已有适配的 sherpa CUDA 环境仍可试转。电池供电或无兼容组件时采用 CPU。无 nvidia-smi 的机器尝试用 Windows GPU 性能计数器判断后台空闲。
- 对至少 3 秒且 CPU 转写正常的片段试转，比较文本（忽略末尾句号等及空白差异）与速度。首次较慢且输出一致可预热后复测。文本分歧保留该段 CPU 结果，Vulkan 最多试三个有差异的片段。通过试转且推理提速超过 10% 才继续使用 GPU。后续片段不会逐段双跑，识别可能因量化方式不同而变化。GPU 异常、输出异常、切换到电池或显存不足时回退。
- 可在数据目录 Background/asr-runtime.json 写入 `{"provider":"cpu","threads":2}` 禁用试转并进一步限制线程，移除该文件恢复自动。无需编辑参与缓存签名的 asr.json。已提交片段继续复用，旧警告不会自动清除。转写按词表估算生成长度，保留空白、异常标记和重复检查。

### 温度和负载

- 手动和后台转写共用调度。根据物理核心、进程可用核心和可用内存使用 1–4 线程，电池模式最多 2 线程。逐词对齐创建会话时也使用此预算。CPU 转写使用较低进程优先级，在支持时请求 Windows 节能调度。任务内可降低线程，下批重新评估。
- 支持的华硕机型通过 ASUS System Control Interface 的 DSTS 只读查询 CPU 温度。其他机器尝试使用已有 LibreHardwareMonitor 或 OpenHardwareMonitor 的 WMI 数据。无可用传感器时显示不可用，仍根据资源和供电调度。连续三次采样达到 80°C 后，片段之间按 80、85、90°C 分档增加等待，达到 95°C 时等待回落至 85°C，30 秒未恢复则中断本轮。此机制不会中断正在执行的单片推理，也不能保证温度上限。
- 可选的本机性能设置为 Background/asr-runtime.json 中的 `{"provider":"vulkan","temperature":"monitor"}`。前者在设备可用时直接使用 Vulkan，跳过 CPU 文本对照及测速，量化差异可能影响术语和数字。设备不可用、显存不足、电池供电或推理异常时仍可回退。后者只记录温度，不因温度等待或暂停，不更改系统和硬件保护。两个选项相互独立，省略时使用自动模式。

### 音视频流水线和缓存

- 索引入口 rag.media_pipeline 依次执行转写、视频画面、逐词对齐、音画关联。批次结束释放 ASR 和画面模型后再进入下一阶段。跨进程问答服务由各自的空闲计时器管理。暂停保留已经提交的片段，最多可能有一段已开始预读的音频需要等待解码完成。
- GPU 转写期间只向前解码一个待处理片段；不预读历史已完成片段。SQLite 仍由主线程按时间顺序提交。最近的未裁剪音频按任务、音轨、起止毫秒保留至多 24 MiB 供同批对齐使用，不写入磁盘。缓存未命中时使用原有 FFmpeg 路径。
- Vulkan 终止消息指示本段输出可疑时仅该段交由 CPU 复核；设备故障、显存或供电变化仍走整批回退。视觉推理用 llama-server 自己的设备编号，按可用显存选择全量、部分卸载或 CPU。视觉关闭时保留旧结果。首次 GPU 服务启动失败后先回收再尝试一次 CPU。不同请求间仍可能因其他进程抢占显存而回退。
- 文本向量与重排使用 CPU ONNX。检索线程受本机资源策略限制，关闭会话空转。已有数据库格式、模型签名和转写缓存标识保持不变。

### 逐词对齐加速和时间轴

- 新的语音任务使用 24 秒窗口，重叠 0.9 秒。恢复旧任务时按已经提交的区间识别原 22 秒窗口，无法匹配时保留数据并报告。已完成的转写不因本次优化自动重算。提取 PCM 时最多提前 2 秒定位，按原时间戳重采样和裁切，减少视频关键帧定位造成的开头漏音。
- 已有 Qwen3 ForcedAligner 权重的 Windows x64 设备校验 Vulkan 语音组件时，可自动补齐约 25 MB 的独立 ONNX Runtime DirectML 1.24.4。支持标准 CPython 3.12–3.14。下载由 PyPI 提供，校验 SHA-256。模型权重不包含在这个运行包内。无需替换主 Python 环境。
- 接电且至少有 4 个待处理片段时，尝试在与 Vulkan 名称唯一匹配且空闲显存至少 4 GiB 的 DXGI 独显上启动对齐子进程。显存不足、设备不可用或启动失败时使用 CPU。无效时间戳交给 CPU 复核。可在 Background/asr-runtime.json 添加 `"alignment":"cpu"` 单独关闭对齐加速。管理中心显示最近一次对齐的设备和耗时。短片段组不强制加载 GPU。
- 逐词对齐不再按 420 个字符一刀切，保留 25 秒音频、2048 字符和 1536 输入位置限制。仅更新原长度上限以外的对齐签名。旧任务的片段时间可以补齐，旧文本不会自动改写。

### 本机自动校准

- 开启后台监视后，接通电源且索引已同步时，程序在空闲期间分批运行固定文本和合成静音测试。用户恢复操作会中止测试。无需上传资料或手动设置线程数。
- 检索、重排与语音对齐分别选择 CPU 线程数。耗时相差不超过 7% 时优先少用线程。具备 DirectML 对齐组件时，程序会比较预热后的速度与启动成本，预计每段节省至少 10% 且能抵消启动开销时才优先使用 GPU。
- 测量结果保存在 Background/auto-tune-*.json，默认有效期 30 天。校准未完成或记录失效时沿用资源检测策略。同一数据目录下，语音识别、时间对齐和视觉服务共用 GPU 使用权。

## 源码与私人资料隔离

Git 只接收 .gitignore 逐项列出的公开文件。新增源码时需审核路径和内容，再添加对应的例外规则。不要强制添加被忽略的文件。提交前检查暂存区及待推送的全部提交。示例课程放在 examples/quickstart.md，按需复制到资料目录。

包含 .git 的开发目录通过 Git 管理更新。测试和构建使用干净检出与独立的临时数据、模型目录，避免递归扫描真实资料。升级旧源码工作树前，请备份曾由 Git 跟踪的示例课程及本地修改。

## 独立备份与恢复演练

默认备份仅含指定数据库与配置。对本机可信的独立目标目录，可显式执行 `python scripts/snapshot.py 数据根 新备份目录 --materials`，增加 Documents 中原始资料和空文件夹。完整快照包含私人原文和数据库，需保存在仓库外的受保护存储，不要上传或提交。目标目录必须不存在且位于源目录之外。请在没有写入任务时运行，多数据库与文件系统之间没有全局事务。链接或原件变化会使操作停止。模型、运行环境和应用程序不包含在内。

用 `python scripts/snapshot.py 备份目录 新演练目录 --restore --materials` 恢复到独立位置，核对资料、笔记和数据库后再考虑切换。清单用于检测损坏，请仅使用可信来源的备份。`python scripts/snapshot.py 备份父目录 --retention-days 30` 只列出超过指定天数的复查建议，每类最新一份不标记，不自动删除。未启用自动跨盘复制。

隔离评测快照可执行 `benchmarks/workflows.py --fields` 或 `--review-search`，分别复测属性干扰以及多问、续页和单位等值检索。前者的列依次为问题、是否缺答案、是否提醒、是否命中指定文件页；后者为问题、命中文件、页码和子问。

## 总结任务执行与验收

- 日常单点问答仍用 search。总结先 library 确认相对路径，再 summary_plan(target, goal)。本次明确的 mode 和 style 覆盖已保存设置，其余沿用默认。章节先定位页码，跨文件按范围分别规划。保留 plan_id。禁止先 search 探路或重复 full_start。
- lite 用 read_pages(target, plan_id=计划号, start_page=起始页) 沿 next_page 读至空。plan_only 不计已读。保留角标和异色，pending_local 等待后重读或整页核图并 save_visual_check。R3 核 original_image 并 save_visual_check，只有全部疑点核清才标 resolved，partial 标明页码。R2 先核上下文。禁止建卡。
- balanced 和 strict 使用返回的 job，full_prepare 到 pending=0，沿 full_read(stage=analysis) 游标遍历，按 required 调整页 page_image，save_batch 检查 retry。仅对 full_status.review 逐一复核。strict 可视文档页两轮均须整页看图，不合并重复页。纯文字按段复核，媒体按时间轴。长篇 chapter_save 后 full_report(overview=综述)，检查 blocked、pending、chapter_gaps、doubts。断点续跑沿用计划号和任务号。
- 完整分析与输出详略分开。精炼摘要保留主干和重点，标准精讲展开条件与例题，全面详述保留推导、例外和来源。按计划交付对应格式并核实文件。交付前调用 summary_check(plan_id, body=最终正文, stars=标星重点原文列表, output_format=实际格式)，内部复用 guide_save 核查。漏项先补齐，误报、摘要取舍与未解项按 exceptions_required 逐条传 omissions 并向用户披露。只有 complete=true 才能声明检查通过。受阻时报告进度与未解项，不承诺零遗漏。
- 公式 R0 直接使用，R1 只恢复排版，不额外看图。R2 用同页原文消歧（至少6字，轻量 summary_check 的 formula_context 按页序字符串传，深度填卡片 reason），仍不明则核图。R3 必须核图，纯文字未解标疑点。严格模式仍两轮核图。保留符号与条件，分式用数学块，勿凭常识补式。
- 精炼摘要和仅重点与例题允许压缩一般细节，仍须覆盖核心结论和标星重点。formula_conflicts 表示公式符号或上下标存在差异，先对照原件修正，不能用 omissions 跳过。

### 归纳模式与复核

自动按目标、章节和风险分配深度。以 summary_plan 返回的 mode 选流程，routing 仅为预检。轻量按 topic、missing_sections 和 checks.sections.review_hints 核对章节。混合任务按 full_read 的 depth 与 required 执行，lite 可交 unit、summary。连续推导可用 chapter、note、parts 共享讲解，逐页保留 points、formulas。strict 第二轮按 verify 和 cross_check 查漏纠错。精炼输出不缩减阅读范围。

显式 mode 优先，省略时沿用管理中心的已保存模式。自动预检扫描指定范围的原生文字、视觉线索和公式，不启动推理模型。识别章节标题，过长或无标题的内容按最多 12 页分组。复杂图形、纯图、乱码和残缺公式等高风险可视页进入严格复核，公式、例题、重点或全量目标进入深度分析。音视频沿用时间轴。routing 展示前 40 组与总数，混合任务使用同一个 job。预检增加首轮开销，风险等级由规则估计。

轻量计划只为已交付页登记短主题。无明显标题时每 8 页形成一组线索；缺少明确章节时按提示补写或逐项说明。精炼摘要允许取舍，仍保留复查提示。既有任务没有主题的旧页不会自动补造记录。

同一文档的连续推导可以在 save_batch 的 cards 中提交以下结构。每批展开后最多 12 页。共同说明保存在首张卡，后续卡标明共同范围，单页可另写 note。按页返回 saved 与 retry，部分失败只重交失败页，复核仍须逐页完成。

~~~json
[{"chapter":"声速","note":"先定义传播速度，再代入距离和时间。","parts":[{"unit":2,"points":["速度是距离与时间的比值"],"formulas":["v=s/t"]},{"unit":3,"points":["计算时统一单位"]}]}]
~~~

严格页首轮保留原文条件、公式、图表与例外，次轮先核原件，再对照卡片的差异。可视页两次均调用整页 page_image。事实检查只比较有明确对应的原文和陈述，不能替代人工或模型判断。没有可靠文字层时仍需看图。

## 逐条事实核验

在现有 summary_plan 范围内，用 verify_facts(plan_id, body, start=1, amount=6) 核对总结、答复或知识卡草稿。单批最多 20 条，保持正文不变，沿 next_start 继续。每句标页码或单元，不同文件使用 [目录/文件名.pdf] p.2。同一行只有一个引用时各句共用。每条课外断言分别以“补充知识：”标明，下一条断言恢复正常核查。工具只读资料，不记录已读页，不替代核图和复核任务。

- coverage.total 是全文提取出的断言数。start 到 end 是本次处理范围，processed 等于 supported、supplements 和 needs_review 之和，pending 是 end 之后的条数。标题和表头根据内容筛选，复杂表格、短语和公式可能无法独立提取，统计不能衡量原稿全部知识的覆盖率。
- summary_check 执行逐条核查后，在 checks.fact_coverage 返回上述统计。checks.facts 为 extracted_claims_supported 表示提取出的断言均有依据，supported_except_supplements 表示另有未核查的课外补充，needs_review 表示仍需复核。仅规则检查通过时仍为 unverified。complete 只表示流程验收是否通过。

- 默认 auto 优先匹配原文、数值、规则。候选由 BM25 及可用的本地 BGE 向量和重排模型挑选。已有索引缺失时使用计划内的本地提取结果。向量只用于排序。mode=rules 关闭模型推理。
- supported 表示候选证据支持。contradicted、missing_condition、insufficient、disputed、unverified 需要查原件。supplement 是作者主动标出的补充。检查 items 中的来源、时间点、方法和引文。跨文件额外对照至多两份资料，不能证明所有文件一致。模型看图的 quote 是视觉转录，仍需核对。无音轨转录时不推断语音内容。
- summary_check 保留原参数，fact_mode=auto 在轻量正文未通过词项匹配时尝试本地语义复查。rules 只走原验收流程。需要逐条约束交付时传 full，在首个存在未解决断言的批次停止，修正后再提交完整正文。即使语义判定通过，原阅读、公式、标星和知识卡覆盖要求仍生效。长稿可能需要较长时间，建议先按批核验。
- 语义模型沿用本地问答的模型设置。无法启动模型、引文定位失败或缺少证据时不自动认定为正确。Archive/fact-decisions.sqlite 最多保留约 5000 条文本判定，键含资料快照、断言、候选证据、规则及模型版本信息。缓存保存标签、编号与原文偏移量，不保存正文、图像和提示词。图像重新核对，不复用文本判定。
- 可用本机 Python 运行 benchmarks/facts.py 复测六个合成样例。模型关闭时可能返回未核实，脚本对未达到预期的分类以非零状态退出。该实验不代表真实课程准确率。

### 归纳设置

1. 选择知识库，手动输入资料范围。留空整理全库。单文件可填 10-15,20 或第 2 章，多个文件可分行写相对路径和范围，音视频可写 03:00-05:00。明确范围可本地预检，主题描述由 AI 定位，有歧义时先确认。
2. 归纳方式有四个独立按钮，单选自动判断、轻量直读、深度全量或严格全图。三档详略只改变成品，不缩减读取和核验。自定义最多 3000 字，可保存课程偏好或全局默认。
3. 未选「标注原文出处」时，成品不附出处和单元映射。未选「保留重要原图」时，成品采用文字解释。内部核图、查证和覆盖检查仍保留。复制指令带上当前设置，调用 full_report 时传本次 plan_id，同一任务省略计划号时沿用最近的关联计划。
4. 「分析详情」按需预检，不启动正式任务。把指令交给连接知识库的 AI 客户端，验收时传实际输出格式。Studio.resolveSettings 预留声明式 Skill 交付偏好，当前不加载外部 Skill。

### 历史归纳复用

- 自动判断进入全量流程后、深度全量和严格全图均在 full_prepare 核对文件路径、版本、页码、页面标识和历史核验状态。严格页只接受有效的严格复核记录。独立卡可跨范围复用，其他卡仅在完整有序范围相同且已核图或严格复核时复用。带疑点的卡重新处理。轻量直读保留原文遍历。
- 以 full_status 的 reused 和各阶段 pending 为准。读取 outline、cards 核对新目标，未覆盖的要求用 revisit 定向回查，按本次要求重新组织并验收。来源卡修改或重开时，stale_reuse 列出需要回查的单元。覆盖检查中的 reuse_origins 记录文档卡来源。
- 勾选「本次强制重新核验」生成 force_recheck=true 的指令，每次启动都会新建严格任务。需要续做时使用返回的 job，避免重复创建。复制后选项复位，不写入课程或全局偏好。

## 资料一致性与表归属

新增文档格式时，在 document_paths 登记扩展名，在 pages3.reader 选择读取器。读取器提供计页、打开、读取和可选原图能力。文本页以分段结果为准，保留原有 3500 字符上限和断句规则。PDF 可以借用索引过程打开的句柄，调用者负责关闭。修改 PageContent 的标识算法会影响已有证据与卡片复用，需单独验证兼容性。

### 写入顺序和恢复

- 桌面操作按需先取主锁和导入锁，再取 Background/sync.lock 的第一个字节。索引与文档修改通过 dbcore.index_lock 共用这一约定。普通请求遇忙即返回，前台视觉索引沿用有界等待。文件句柄退出时释放锁。
- 允许先打开数据库连接。涉及资料变更时先取得文件锁，再恢复 pending_move 和开始写事务。保留每份文件的独立提交，部分范围扫描不能推断全局删除。移动中断后核对文件身份，无法确定时保留原件并报告冲突。
- corpus_generation 由 index_state 安装。vec、origin、branch、source_page 的增删改触发器在同一事务内更新代次。读取同一快照时在同一连接与读事务中取代次和行。文件指纹会话按缓存目录隔离，缓存不可用或身份不可信时核对文件内容。
- 表和索引均按需使用 IF NOT EXISTS。structure.schema 创建正文和证据表时安装代次与触发器，旧索引缺少代次时可在下一次检索补齐。library3.db 通过 course_store 初始化任务表，限定范围查询知识卡时创建 ix_search_card_path。course_store.plan_schema 按需创建计划快照表。已有库无列变更，无需重建或清空缓存。

### SQLite 清单

默认位于 knowledge.sqlite。fingerprint 属于 fingerprints-v1.sqlite，decisions 属于 fact-decisions.sqlite，这两项为缓存。records 分别位于 Memory 和 Experience 下的 records.sqlite。表格列出直接执行 SQL 的模块，写入方可同时读取，调用封装函数的上层模块不重复列出。索引列仅列显式命名索引。旧库中仅在清理时检测的 video_history 不由当前版本创建。

| 表 | 建表模块 | 写入模块 | 仅读取模块 | 索引 |
|---|---|---|---|---|
| av_match | video_align | video_align | — | — |
| branch | structure | control, rag, structure | idle_index, phrase_rank | branch_id |
| chapter | course_store | course_cards, course_report | course5 | — |
| corpus_generation | index_state | index_state | — | — |
| course_clip | course5 | course5 | course_report | — |
| course_final | course5 | course5 | control, course_store | — |
| course_final_history | course5 | course5 | — | — |
| course_relations | course5 | course5 | — | — |
| decisions | fact_model | fact_model | — | — |
| evidence | structure | control, rag, structure | study_review | — |
| filing | catalog | catalog, documents | rounds | — |
| fingerprint | file_identity | file_identity | — | — |
| fresh_job | course_store | course_prepare | — | — |
| history | course_store | course_cards | — | — |
| ink | catalog | control, rounds | structure | — |
| intake | catalog | catalog | — | intake_dst |
| job | course_store | course_prepare, documents | control, course_store, library3, material_notes, study_studio | — |
| lite_visual | visual_cache | visual_cache | — | — |
| material_note | material_notes | material_notes | — | — |
| media_info | catalog | catalog, documents, media_v1 | audio_local, control, course5, media_store, rag, speech, video3, video_align | media_hash |
| media_slot | catalog | catalog, documents, media_v1, speech | audio_local, course5, rag, video3, video_align | — |
| meter | course_store | course_read | course_store | — |
| node | structure | control, rag, structure | — | — |
| origin | structure | catalog, documents, rag | anchor_qa, control, idle_index, phrase_rank, retrieval_evidence, retrieval_service, structure | origin_id |
| outline | structure | control, rag, structure | catalog, idle_index, lite_risk, rounds | — |
| pending_move | documents | documents | — | — |
| practice_history | study_review | study_review | — | ix_practice |
| records | personal_store | personal | control, personal_store | — |
| reuse_origin | course_store | course_store | course_report | — |
| second_pass | catalog | control, rounds | catalog, lite_risk, structure | — |
| source_page | structure | catalog, documents, rag, structure | control, idle_index, index_state, page_reader, pages3, phrase_rank, policy, rounds, study_studio | source_uid |
| speech_job | media_store | control, speech | audio_local, course5, media_store | — |
| speech_link | media_store | catalog, control, documents, speech | audio_local, course5, media_store, video_align | speech_job_idx |
| speech_part | media_store | control, speech | audio_local, course5, media_store, video3, video_align | — |
| stamp | structure | catalog, documents, rag | control, idle_index, index_state, retrieval_service | stamp_digest |
| study_section | catalog | catalog, documents, rounds | — | — |
| summary_depth | course_store | course_prepare | control, course_cards, course_read, course_store | — |
| summary_equation | course_store | lite_receipts | — | — |
| summary_plan | course_store | summary_flow | course_report, course_store | — |
| summary_point | course_store | lite_receipts | — | — |
| summary_read | course_store | lite_receipts | — | — |
| summary_topic | course_store | lite_receipts | — | — |
| unit | course_store | course5, course_cards, course_prepare, course_read, course_store, documents | catalog, control, course_report, fact_sources, material_notes, rag, retrieval_evidence, structure, study_review, study_studio, summary_store | ix_page, ix_review_source, ix_search_card_path |
| vad_span | media_store | control, speech | — | — |
| vec | structure | rag, structure | anchor_qa, control, idle_index, retrieval_service | — |
| video_event | media_store | control, video3 | course5, media_store, rag, video_align | video_cache |
| video_fact | media_store | control, video3 | course5, media_store, video_align | — |
| video_job | media_store | control, video3 | media_store | — |
| video_pick | media_store | control, video3 | course5, media_store, video_align | — |
| volume | usage3 | usage3 | — | — |
| word_time | media_store | audio_local, control | media_transcript | — |

## 课程任务状态与恢复

状态由 job、unit、reuse_origin、chapter 与计划快照共同决定。客户端重连时用 full_status 读取服务端进度。不要从已导出的文件名推断完成。

| 操作 | 前置条件和状态变化 | 事务、失败和重试 |
|---|---|---|
| summary_plan、full_start | 核对范围和资料版本。轻量计划只记录读取范围，深度计划关联 job | 相同输入可恢复，force_recheck 新建严格任务。资料变化后重新规划 |
| full_prepare | 处理没有 uid 的单元，确定重复映射、读取方式与复核要求 | 按页保存进度，blocked 时按提示等待，再从 pending 继续。不能用部分准备结果宣告完成 |
| full_read、page_image | 分析和复核分别记录 seen、picture 为 1 和 2。需要原图时必须核对当轮完整页 | 同阶段可重读。局部图不代替整页，媒体使用时间轴。按 next 游标继续 |
| full_save、save_batch | 要求对应轮次已读，复核须有草稿。写入后清除两种读取标记，覆盖的章节失效 | 单卡使用立即写事务，批处理逐卡提交。失败查 retry，已成功卡无需重交。重复提交先核对状态 |
| revisit | 重开指定范围，解除复用并保留草稿，清除相关章节与核对标记 | 同一事务检查整个范围，出错回滚。来源卡重开或修订后检查 stale_reuse |
| chapter_save、full_report | 章节区间不能重叠。空综述可导出进度，最终报告检查原件、复用、缺页和章节覆盖 | 同一起点可重写。blocked 时补齐后重试。报告文件逐个原子替换，文件与数据库不构成联合事务 |
| read_pages、summary_check | 轻量回执按计划与页写入，plan_only 不计入。深度验收读取任务状态与报告 | 重读覆盖同页回执。资料、引用、公式、来源或覆盖检查不通过时按返回问题处理 |

## 媒体处理与本地推理

- 排查顺序为媒体轨道和解码（media_decode）、毫秒区间与续跑（media_timeline）、转写（speech、asr_backend）、对齐（audio_local、align_dml）、选帧（frame_selection）和证据合并（media_transcript、video_evidence）。media_store 管理媒体表及摘要，读取目录无需加载推理后端。字幕旁文件从 media_v1.sidecars 获取。
- 片段默认 24 秒，重叠 900 毫秒。旧任务按已完成区间识别 22 秒网格。区间不匹配时保留原记录并中止。视觉主体提示不能作为原文引用。
- 新语音后端实现 start(worker) 和 decode(proc, raw, first, device)，在 asr_backend 中注册并接入设备选择。测试可向 Worker 注入 backends 映射。Worker 管理进程复用、试转校验、CPU 回退及 GPU 占用。推理子进程单次转写限时 240 秒，DirectML 对齐限时 90 秒。inference_runtime 负责计时、关闭管道及回收进程。
- 视觉服务由 localvision.Batch 管理，vision_backend 负责设备选择与请求格式。GPU 启动失败可改用 CPU。取消时清理服务及会话凭据。排查时使用启动或推理阶段、异常类型和状态码，默认丢弃视觉服务进程原始输出，避免原文和凭据进入日志。

## 开发与发布演练

1. 保持根目录模块、scripts 脚本和 console 静态文件布局。1.2.0 更新器无法安装普通 Python 子包。新增程序模块时同步维护 release_files.MODULES，页面资源登记在 CONSOLE_ASSETS 或 CONSOLE_SCRIPTS，网络可访问的资源另查 desktop_http.STATIC_FILES。安装预设由 INSTALL_ONLY 管理，内置更新不会替换预设。
2. 在隔离的干净检出中设置 ANCHORRAG_DATA 和 ANCHORRAG_MODELS 为临时绝对路径。运行 python -X utf8 -m unittest discover -s tests，逐个对 console 的 JavaScript 文件运行 node --check。tests/test_contracts.py 覆盖 MCP 协议、管理中心子进程、安装清单和三个扩展样例。可用 start_console.bat --test 手工启动本地测试实例，地址含一次性凭据，禁止公开。测试模式仍需隔离数据目录。
3. 新格式在 document_paths.allowed 声明后缀，在 pages3.READER_FACTORIES 显式装配读取器工厂。重排模型沿 rag 中的 Scorer 注入，传入实际模型标签。新增核查规则加入 fact_check.SENTENCE_RULES，声明和证据共用同一规则，冲突证据需验证歧义处理。不要从资料目录加载插件。
4. 对同一候选提交检查 VERSION、变更记录、依赖锁、安装清单及标签。Windows x64 构建使用完整 Python 3.13 和 Inno Setup，执行 python installer/build.py --iscc 编译器路径。分别核验 SHA256SUMS.txt、便携版解压启动和 Sandbox 安装，检查路径配置及卸载后数据保留。离线检索包另用 --offline-models 指定模型目录验证。
5. 以旧版更新器加载旧标签及候选源码包，验证首次直升、已有安装记录的再次升级、本地修改保护、探测失败回滚、写入安装记录后中断恢复。用合成旧任务检查续跑及回退可读性。新版回滚遇到非预期安装记录或文件改动会保留现场，先备份并核对更新目录中的 manifest.json、installed.json 和待恢复日志，禁止直接删除日志或覆盖资料库。通过演练不代表已发布。
