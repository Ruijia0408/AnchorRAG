# AnchorRAG 离线效果评测

这套工具调用实际的入库、检索、页面渲染、本地推理、媒体读取和整库任务接口。它测量 AnchorRAG 提供给上层助手的证据。外部助手怎样组织答案、引用是否足以支撑整段陈述，以及是否在证据不足时拒答，需要单独盲评。

## 运行边界

- 仅在 Windows 上用干净的已审核源码导出运行。启动时拒绝带 Git 元数据或 Documents 的源码目录。每个阶段先创建随机空目录，覆盖子进程的数据根，再导入应用并核对数据路径。不要在日用目录执行评测脚本。
- 评测不连接日用 MCP，不读取已有用户文档、笔记或记忆。模型、推理引擎和转写运行环境由本机预先提供，建议使用独立副本。模型目录仅放所需公开模型和随附样本。无需联网传送结果。
- 结果含公开语料片段、模型输出和本机路径。只保存在仓库外。不要提交题库原件、数据库、报告、日志、模型或个人材料。
- 默认串行、低优先级、最多 6 个逻辑核，检索配置 3 线程。检测到 CPU 温度达到 83°C 时等待降至 79°C 以下，内存不足 4 GiB 或 CPU 忙时也会等待。约 3 分钟仍不满足则停止。传感器不可用时无法保护温度，检查发生在任务间，不能限制一次建库或单次推理的峰值。机器繁忙时应推迟评测。
- 视觉默认使用 CPU。显式加 `--gpu` 时需可用的 Vulkan 适配器及 nvidia-smi，启动时检查第一张 GPU 的利用率、温度、可用显存，逐图检查温度。多卡时请先确认设备一致。请勿并行启动其他推理任务。

## 复现一次完整评测

先准备仓库外的空工作区，安装项目依赖。需要 Windows Arial、Cambria Math、慧慧普通话语音、pywin32、FFmpeg 和可用的本地推理运行时。使用 [CMRC 2018 官方开发集](https://github.com/ymcui/cmrc2018/blob/master/squad-style-data/cmrc2018_dev.json)，按原项目许可使用，保留原始字节。脚本会核验 SHA-256。评测脚本不自动下载。示例使用 PowerShell，环境变量只在本次终端设置。

```powershell
# 在已审核的 Git 根目录导出当前提交。将路径替换为准备好的独立目录。
$work = 'E:/evaluation'
$python = "$work/runtime/Scripts/python.exe"
$src = "$work/src"
New-Item -ItemType Directory -Path $src,"$work/results" -ErrorAction Stop
git archive --format=zip --output="$work/source.zip" HEAD
if ($LASTEXITCODE) { throw 'export failed' }
Expand-Archive -LiteralPath "$work/source.zip" -DestinationPath $src
$env:ANCHORRAG_BENCH = "$work/results"
$env:ANCHORRAG_MODELS = "$work/models"
$env:BENCH_ASR = "$work/asr/Scripts/python.exe"
$env:BENCH_ENGINE = "$work/engine"
Set-Location $src
& $python -X utf8 benchmarks/suite.py --cmrc "$work/cmrc2018_dev.json" --gpu --extract
```

模型根目录包含 bge.onnx、bge.json、rank.onnx、rank.json、Qwen3.5-4B、silero-vad、sherpa-onnx-qwen3-asr-0.6B-int8 系列目录。语音模型的 test_wavs 应保留 fast1、cantonese、noise1-en、codeswitch 四个 WAV 和 transcript.txt。引擎目录包含 llama-server.exe 与配套 DLL。转写解释器和主解释器分别使用其对应依赖。

每次整套运行生成独立 suite 目录，runs.json 记录完成的阶段。打开 report/report.html 可离线筛选，summary.json 可用于下一次 `--compare`。比较仅对题单哈希一致的检索分组计算百分点变化。源码、模型和线程配置请同时核对。

也可沿用上述环境，按需单独运行。依次等待每条命令结束。报告参数使用同一个结果根下的目录名，省略可选的 workflow 或 extract 参数即可只汇总四个主要阶段。输出必须是新目录。

```powershell
& $python -X utf8 benchmarks/workflows.py
& $python -X utf8 benchmarks/run.py cmrc --cmrc "$work/cmrc2018_dev.json"
& $python -X utf8 benchmarks/run.py course
& $python -X utf8 benchmarks/media.py
& $python -X utf8 benchmarks/vision.py --gpu
& $python -X utf8 benchmarks/vision.py --gpu --extract
& $python -X utf8 benchmarks/report.py --cmrc cmrc-ID --course course-ID --media media-ID --vision vision-ID --workflow workflow-ID --extract vision-ID2 --out "$work/report"
```

中断时保留已有结果，重跑中断的阶段即可。汇总会验证完成标记、记录数、结果文件摘要、组别及样本对应关系。不要混用不同版本的检索结果。模型更新后若需对比，保留上一份 summary.json 和完整运行目录。

## 样本和计分

主测 600 项由不同单位组成，不计算混合总分。

| 任务 | 数量 | 样本及判定 |
|---|---:|---|
| 中文阅读检索 | 100 | 固定种子从 CMRC 开发集抽 200 篇建库，前 100 篇各抽 1 个原问题。按篇定位，另查返回片段是否含任一标注答案 |
| 原文、应用、公式 | 各 100 | topics.tsv 以竖线分隔。100 张自制卡片分别生成 TXT、Markdown、含表格的 DOCX 和原生 PDF 各 25 个知识点。题目不写入正文。原文取描述前 14 字，应用用情境改写，公式问题给出符号串 |
| 双证据 | 50 | 两页均须找到。25 题按名称，25 题按场景。只计前五个主结果 |
| 无答案 | 50 | 25 个库外主题，25 个主题相关但缺具体数据的问题。分别统计有候选、空结果和警告。异常单列 |
| 图表 | 50 | 10 张表格、柱状图和折线图，每张 3 个读数、最大值编号与差值。PNG 与图像 PDF 各半。按项和整张图分别评分 |
| 合成语音 | 25 | 同一个 Windows 普通话音色、5 档语速，真实转写后读取原始片段 |
| 视频 | 25 | 一段 10 fps 合成视频，帧内编码帧号。按预设毫秒调取画面，核对帧号和配套字幕文本及起止点 |

附加测评包括 10 张渲染页上的 100 条公式、4 段语音模型随附录音、合成资料的整库任务和记忆生命周期。视觉对照只让模型依次抄 5 个数，再由代码计算同一批题。主测与对照均使用 4B 模型的指定提示和 JSON 约束，不等同于默认自动识图流程。

- 文件名和页码组成相关性标识。前 K 命中率只要求一页。Recall@5 为找到的不同目标页数除以目标页数，全齐率要求全部命中。MRR@5 取第一个正确名次的倒数，nDCG@5 用二元相关性与对数折扣。重复页占位但不重复得分。未计入关联来源或附加结构。目标串对应用及原文题为知识点标题，对公式题为给定公式。
- 对照为同一批已入库文本块的 BM25Plus，分词与检索一致，delta 为 0，正分按降序，同分按文件、页、块排序。胜负按同题前五全齐比较。对照比较整条检索链，不能归因到某个模型。
- 语音 CER 采用 NFKC、小写并只保留文字和数字，编辑距离之和除以参考字符总数。混合语言也按字符，不能直接与词错误率比较。公式只统一空白、部分减号、竖线和二三次方写法，不做代数等价判断。
- 性能按单次调用记录，中位数与最近秩 P95 包含首次调用，不含题间资源等待。峰值为 Windows 进程工作集。索引规模、并发负载、温度和硬件变化都可能影响结果。
- 检索按文章或知识点固定留出 20%，同知识点的关联问题在同组。视觉按整张图留出，语音与视频按位置划分，语速与分组有关。留出数据已经查看，同主题题目、同图子题、同段视频各时间点相互关联，不能视作独立随机样本。比较后续版本请先冻结配置，正式盲测另建未见题集。
- 短卡片未覆盖长课件、复杂排版、手写推导、长视频语义、多说话人及真实私有库分布。格式与题目主题没有完全交叉，分格式差异只用于定位。流程测试检查程序状态，不给上层助手的分析深度打分。

## 三项重点对照

用同一套隔离环境运行以下命令。基线使用既有 course 和 vision 完整结果。额外的 contrast 需要在旧应用源码快照和新快照中各跑一次，使用相同版本的评测脚本。每个阶段的首行会打印独立结果目录。请串行执行，等待上一条命令返回。

```powershell
& $python -X utf8 benchmarks/vision.py --gpu --chart
& $python -X utf8 benchmarks/vision.py --gpu --fresh
& $python -X utf8 benchmarks/vision.py --gpu --fresh --chart
& $python -X utf8 benchmarks/run.py course --focus pairs
& $python -X utf8 benchmarks/run.py course --focus contrast
& $python -X utf8 benchmarks/run.py course --focus evidence
& $python -X utf8 benchmarks/report.py p0 --baseline $oldCourse --vision $oldVision --chart $chart --direct $newDirect --fresh $newChart --pairs $pairs --before $oldContrast --after $newContrast --evidence $evidence --out "$work/comparison"
```

- 传入各结果目录的路径。报告读取已完成的评测文件，对照组须使用相同模型、问题和目标标签。汇总生成 comparison.html 和 comparison.json。请保留旧批次，避免用新批次覆盖。阶段间对比不要求应用源码相同。
- chart 经由日用原图核验函数，从图中提取编号与数值，再计算极值和差值。计分使用函数返回的读数、极值编号和差值。目标页由评测指定，不考查搜图，也不评价上层助手生成的文字。fresh 更换随机数但复用版式。第二阶段的 extract 是单独的诊断对照。
- pairs 保留原课程的 50 个双证据问题和 10 个单问对照。contrast 在相同课程上额外加入十条校验记录，测试 10 个新组合问题、10 个确有记录的轮次和 10 个只在其他站点有记录的轮次。
- evidence 保留原课程的 50 个无答案问题与 30 个有答案对照。统计 evidence.status 中的 needs_review。旧版没有这项显式提示，按未提示计，不把一般的原图核查提醒当成缺证据。这个指标衡量检索端警示行为。是否最终拒答正确、答案和来源是否形成完整论证，需要另评。

## 检索融合小样本实验

准备好上述隔离模型、源码和结果目录后，在机器空闲时运行 `python -X utf8 benchmarks/run.py course --focus fusion --sample 5`。首次只测 5 道开发组情境题，检查资源与错误后再按 `--offset 5 --sample 5` 分批继续。固定顺序共 80 道，留出组不参与选型。每批单独建隔离索引，已完成批次不用重跑。

同一批正文比较现有固定加权和 RRF 的前 12 个候选，再测两者候选并集。RRF 把向量名次和正分关键词名次分别按 1/(60+名次) 求和。每个问题对相同文本只重排一次。rows.jsonl 中 arms 的 fixed、rrf、union 分别记录候选覆盖、候选数量、重排后前五和命中指标。实验复用算分，不能用它推断三条路径的独立耗时。保留真实 search 对照，实验结果不会自行改变检索策略。

## 第三阶段检索验收

在相同的隔离环境中使用 `benchmarks/run.py course --focus semantic --offset 0 --sample 5` 开始短批次测试。semantic 和 transfer 分别有 50 个新题，前者改写概念描述，后者改换应用场景。application、literal 和 formula 各有 100 个原题。后续小批量递增 offset，覆盖范围不可重叠。模型与语料保持一致，记录低负载时实际搜索的结果。verified 表示该来源编号存在、文件存在且分块正文和索引中对应页完全相同。

使用 `benchmarks/report.py quality manifest.json report-dir` 对照。清单是 JSON 对象，baseline 指向完整原版课程批次。fusion 指向开发组的全部 80 题，application 指向新版 100 题，semantic_base、semantic、transfer_base、transfer 分别指向改写和换场景两组的原版及新版 50 题。除 baseline 外，各字段均为批次目录的绝对路径数组。模型哈希、分组数量和题目不一致时停止汇总。比较需要保留各批次合成数据库，报告额外使用生成器中的文字核对每个文件与页码。

`benchmarks/workflows.py --context` 单独测试同名跨课程干扰、章节、相邻解答和数值单位。每次只返回一个主命中，邻页独立计分。原版对照采用相同的评测脚本和旧应用模块。该测试使用 6 份三页合成 PDF 和 12 个数值记录，不能推断大型课件的整体表现。

## 第四阶段公式错例核验

在干净评测快照中用  `python -X utf8 benchmarks/vision.py audit <原视觉批次目录> <新报告目录>` 读取已完成的结构化视觉评测。audit.html 与 audit.json 区分原判分通过、额外记法匹配和待核图。原始输出与原判分不改写，模型无需重跑。记法核查只识别已列出的 LaTeX 命令、部分幂与根号括号，不把下标、未知命令或代数等价式自动判对。
