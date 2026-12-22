---
name: course-synthesis
description: 基于 LocalRAG 本地知识库进行“按规模分流 + 事实底座与教学精修分离”的课程分析与讲义生成。支持按用户偏好动态定制输出样式，同时确保知识点与标星重点零遗漏。
---

# 课程讲义合成：按规模分流 + 事实与样式分离

先判规模再选入口，**严禁先 `search` 探路再 `full_start` 重复读取同一范围**：
- **轻全量（单章 / 单份讲义或 PPT 总结，约 15–250 页）**：用 `local_rag.library` 定位路径 → 直接 `local_rag.read_pages(target, start_page, end_page)` 沿 `next_page` 游标顺序读完紧凑正文，并利用返回的 `badge_pages`/`badges` 捕获全部角标重点（`重点/考点/难点/回顾/了解`）→ 仅对 `risk_pages` 中与核心知识点/公式/图表相关的页单轮调 `original_image` 核对原图（不重复看图）→ 读取 `local_rag.get_style` 后直接输出讲义（无需走 `full_start`/`save_batch`/`full_report` 重流程）。
- **重全量（整门课 / 跨多文件夹大规模建档、持久化卡片复用、防长尾图表漏检或 `strict` 逐页复核）**：走下方完整两段式流程。

## 第一段：事实底座（重全量专用，不可动摇、全覆盖）
1. **前置扫标星与总目录**：用 `local_rag.library` 确认课程范围（含并行 PDF/文档与图片课件），先定位总目录、大纲或标星页，锁定全课结构与 `★`/`★★` 重点清单。
2. **全量遍历建底稿**：按 `full_start` → `full_prepare` → `full_read` → 按 `required` 调 `page_image` → `save_batch` → 复核 → `chapter_save` → `full_report` 产出 `报告.md` 与 `覆盖检查.json`。
3. **铁律**：100% 忠于原件，保留定义、公式、适用条件、否定词、原话与出处；原件缺失展开页如实标注“原件未拍到/待核实”，绝不脑补。

## 第二段：教学精修（样式随用户喜好动态定制）
1. **自动读取终端样式配置（不套死模板）**：
   - 优先读取用户在 LocalRAG 管理中心「输出样式」页保存的配置（`local_rag.get_style`）；若用户本次对话口头提出了新要求或给了样板，以本次口头要求覆盖默认配置。
2. **守住底线、灵活重排**：
   - 无论样式如何变化，底稿全部知识点、公式及标星重点均不可遗漏，且超出原件的解释或补充须与原件内容区分标注。
3. **程序级防遗漏核查（重全量）**：调用 `guide_save(job, body, kind, stars)` 保存并自动比对 `覆盖检查.json`，确认 `missing_stars`、`missing_formulas` 与 `missing_points` 无真实漏项后再交付。
