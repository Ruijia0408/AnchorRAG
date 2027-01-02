"""Stable course tool signatures and wiring for the task services."""
from __future__ import annotations

from mcp.server.mcpserver import Image as Picture

from dbcore import DB_PATH, REPORTS, norm_alnum
import catalog
import course5
import page_reader
from page_reader import collapse_ranges as _collapse_ranges
from pages3 import *  # noqa: F401,F403 — preserve exports
import policy
import rounds
import structure
import summary_validation as validation
from summary_validation import citation_ranges, _RE_CITED_PAGE, _norm_text  # legacy exports
import usage3
import visual_cache
import course_cards
import course_prepare
import course_read
import course_report
import course_store
from course_styles import DEFAULT_STYLE, clean_style, load_style, save_style, get_style
from course_store import manifest, get_unit, stale_reuse, ReviewedPage, reviewed_pages, _use_review
from course_read import meter
from course_review import _RE_CONTINUATION
from course_read import _RE_CHAP_START

jobs = REPORTS
jobs.mkdir(exist_ok=True)


def db():
    return course_store.db(DB_PATH)


def pick(scope: str) -> list[Path]:
    folder = (docs / scope).resolve()
    if not folder.is_relative_to(docs.resolve()):
        raise ValueError('超出资料目录')
    result = [p for p in files() if p == folder or p.is_relative_to(folder)]
    if result and all(usage3.is_course(p) for p in result):
        result.sort(key=usage3.course_key)
    return result


def library(scope: str = '', offset: int = 0) -> dict:
    """列出 Documents 下文件和最近任务。"""
    names = [str(p.relative_to(docs)) for p in pick(scope) + course5.files(scope)]
    with db() as c:
        return {
            'total': len(names),
            'courses': [{'scope': k, 'name': catalog.shown(k)} for k in catalog.shelves()],
            'files': names[offset:offset + 100],
            'recent': [dict(r) for r in c.execute('select * from job order by created desc limit 12')],
        }


def source_path(r) -> Path:
    p = (docs / r['name']).resolve()
    if not p.is_relative_to(docs.resolve()) or not p.is_file() or key(p) != r['h']:
        raise ValueError('资料已变化，重新 full_start。旧任务已保留。')
    return p


def full_start(scope: str, goal: str, mode: str = '', start_page: int = 1, end_page: int = 0, force_recheck: bool = False) -> dict:
    """总结先调 summary_plan。直接全量分析时省略模式沿用已保存的严格偏好，轻量偏好须显式覆盖。页码仅限单文档。scope 是相对文件或目录，多个课程时须指定一个课程目录。默认 balanced 按风险选图，strict 逐页看图并二次复核。相同内容和目标恢复任务。默认沿用同版已核知识，要求从头核验传 force_recheck=true。先 full_prepare 再 full_read。含音视频时使用本地时间轴，strict 仅对文档逐页看图；blocked 时等待本地处理。"""
    return start_course(scope, goal, mode, start_page, end_page, force_recheck=force_recheck)


def start_course(scope, goal, mode, start_page, end_page, tiers=None, force_recheck=False):
    return course_prepare.start_course(scope, goal, mode, start_page, end_page, tiers, force_recheck, db=db,
                                       docs=docs, pick=pick, load_style=load_style, full_status=full_status)


def full_status(job: str) -> dict:
    """恢复任务，查看尚缺页、仍有疑点的卡片 unresolved、原文字符数和图片像素。复核完成不代表疑点消除。非账单。"""
    return course_store.full_status(job, db=db)


def full_prepare(job: str, amount: int = 24, allow_image_fallback: bool = False) -> dict:
    """千问整页提取和复查。循环至 prepare.pending=0。blocked=true 时保留任务，稍后重试，避免紧密轮询。仅允许直接改用大批原图时传 allow_image_fallback=true。"""
    return course_prepare.full_prepare(job, amount, allow_image_fallback, db=db, source_path=source_path,
                                       full_status=full_status)


def full_read(job: str, start: int, amount: int = 6, stage: str = 'analysis') -> dict:
    """analysis 逐页读结构和原始证据，compare_excerpt 是两轮首处差异摘录，按原图判断。color_emphasis 是千问识别的[字色,对应正文]，不代表考点。candidate_outline 为本地候选，按 required 整图核验，只依据资料，禁止课外补写；review 仅返回风险待复核页。source 强制查全文，outline 读知识目录，cards 读已存卡片。brief 读缓存综述与章节，connections 遍历跨文件或章节同名概念候选，非因果结论。视频默认只读本地音画时间轴；repeat_lines 编号在本单元内展开。按 next 游标继续。"""
    return course_read.full_read(job, start, amount, stage, db=db, source_path=source_path)


def page_image(job: str, unit: int, region: list[float] | None = None, focus: bool = False, original: bool = False) -> Picture:
    """整页回查。original=true 调高分辨率，region 可按左上右下比例 0 到 1 放大局部，不替代整页核验。"""
    return course_read.page_image(job, unit, region, focus, original, db=db, source_path=source_path,
                                  get_unit=get_unit, visual=visual)


def local_check(job: str, unit: int) -> dict:
    """选用。疑难页查本机千问整页辨认结果，不作为原始依据。"""
    return course_read.local_check(job, unit, db=db, source_path=source_path)


def full_save(
    job: str,
    unit: int,
    stage: str,
    note: str,
    points: list[str],
    chapter: str = '',
    formulas: list[str] | None = None,
    links: list[str] | None = None,
    doubts: str = '',
    portable: bool = False,
    reason: str = '',
) -> dict:
    """保存 analysis 或 review 完整卡。points 写原子知识点，非教学页可空但须填 reason。formulas 写公式及条件，links 为关联概念，doubts 记录疑点。portable 仅限独立完整、脱离上下文可复用的事实。"""
    return course_cards.full_save(job, unit, stage, note, points, chapter, formulas, links, doubts,
                                  portable, reason, db=db, source_path=source_path)


def save_batch(job: str, stage: str, cards: list[dict]) -> dict:
    """同文件连续页可传 {chapter,note,parts:[{unit,points,formulas},…]}，共同推导写 note，各页保留对应要点和公式。depth=lite 可交 unit 和 summary。每次至多 12 张，字段同 full_save 去掉 job,stage。复核无修改只传 {"unit":1,"accept":true}。逐条提交，返回具体漏项。公式差异列在 warnings 和 doubts，核实为等价变形可在复核卡 reason 中说明并清除疑点。"""
    return course_cards.save_batch(job, stage, cards, db=db, full_save=full_save)


def chapter_save(job: str, first: int, last: int, title: str, body: str) -> dict:
    """写入按逻辑章节组织的复习正文。范围不得交叉。卡片明细另附，不需重复输出。"""
    return course_report.chapter_save(job, first, last, title, body, db=db)


def _report_style(c, j, plan_id):
    return course_report._report_style(c, j, plan_id, load_style=load_style)


def full_report(job: str, overview: str = '', relations: list[dict] | None = None, plan_id: str = '') -> dict:
    """空 overview 输出进度和漏项。最终综述可附 relations，每项 claim 为基于证据的跨章关联，units 至少两个已分析单元号。最终传入综述，传本次 plan_id 按计划添加章节、知识点、公式和疑点，仅勾选来源标注时附出处和重复映射。未完成必需步骤会拦截。"""
    return course_report.full_report(job, overview, relations, plan_id, db=db, source_path=source_path,
                                     jobs=jobs, bulk_cues=bulk_cues, load_style=load_style)


def revisit(job: str, first: int, last: int) -> dict:
    """样本有漏项、复用不合适或需纠错时，指定范围升级为原图复核。保留既有草稿。"""
    return course_cards.revisit(job, first, last, db=db, source_path=source_path, full_status=full_status)


def guide_save(job: str, body: str, kind: str = '精修讲义', stars: list[str] | None = None) -> dict:
    """保存第二段教学精修稿（精修讲义/结构速查），并自动对照第一段覆盖检查.json核查标星重点、公式、知识点及关键页码锚点是否遗漏。"""
    if policy.check_typesetting(body):
        raise ValueError(policy.FORMULA_GUIDE)
    return audit_guide(job, body, kind, stars, save=True)


def audit_guide(job, body, kind, stars, *, save):
    return course_report.audit_guide(job, body, kind, stars, save=save, db=db, source_path=source_path,
                                     jobs=jobs)


def read_pages(target: str, start_page: int = 1, end_page: int = 0, limit_chars: int = 28000, plan_only: bool = False, plan_id: str = '') -> dict:
    """总结先 summary_plan，传 plan_id 记录实际读取页，沿 next_page 读至空，再 summary_check。plan_only=true 仅预检范围，不返回正文、不算已读。轻全量按页区间直读：适用于单章或单份讲义/PPT精讲（约15–250页）。target为Documents内相对文件或子目录路径，返回紧凑正文、零GPU角标重点(badges)、异色强调(colors)及风险候选risk_pages。无level为R0，R1通常跳过，R2先看上下文，R3未解见image_pages。visual_check为历史核图记录，仅复用相同疑点，核新图用save_visual_check。只对正文不能确认的核心公式、图表或纯图内容单轮original_image，不批量核候选；pending_local 须等待本地核验后重读或逐页核图，禁止当作已完成。超长自动返回next_page游标。"""
    return _read_pages(target, start_page, end_page, limit_chars, plan_only, plan_id)


def _read_pages(target, start_page=1, end_page=0, limit_chars=28000, plan_only=False,
                plan_id='', *, selected=None):
    from lite_receipts import Receipts
    return page_reader.read(target, start_page, end_page, limit_chars, plan_only, plan_id,
                            db=db, bulk_cues=bulk_cues, receipts=Receipts(db, docs), selected=selected)


# Compatibility for existing Python clients. Server assembly lives in mcp_tools.
def exposed(func):
    from mcp_tools import exposed as wrap
    return wrap(func)


def register(app) -> None:
    from mcp_tools import register_library
    register_library(app)
