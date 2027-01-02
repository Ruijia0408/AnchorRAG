"""Synthetic end-to-end summary contracts. Never import the service against live data."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class SummaryFlow(unittest.TestCase):
    def compare(self, source, summary):
        import summary_validation as rules
        audit = rules.fact_audit(summary)
        audit.add(source, dict(file='test.txt', page=1, unit=1))
        return audit.result()

    def test_fact_conflicts(self):
        for original, changed, kind in [
                ('温度升高，反应速率通常增大。', '温度升高，反应速率通常减小。', 'direction'),
                ('浓度为0.01 mol/L', '浓度为0.1 mol/L', 'quantity'),
                ('样品用量为2 mg', '样品用量为2 mL', 'unit'),
                ('实验样本质量为2 mg', '实验样本质量为2 g', 'unit'),
                ('初始温度为−10 ℃', '初始温度为10 ℃', 'quantity'),
                ('溶液浓度为5%', '溶液浓度为50%', 'quantity'),
                ('该材料不溶于水', '该材料溶于水', 'negation'),
                ('光照是必要条件', '光照是充分条件', 'condition'),
                ('The rate increases.', 'The rate decreases.', 'direction'),
                ('The value is positive.', 'The value is not positive.', 'negation')]:
            with self.subTest(changed=changed):
                issue = self.compare(original, '标题\n' + changed + ' p.1')['fact_conflicts'][0]
                self.assertEqual((issue['kind'], issue['line']), (kind, 2))

    def test_fact_equivalents_and_insufficient_evidence(self):
        for original, equivalent in [
                ('环境温度为0 ℃', '环境温度为273.15 K'),
                ('药品质量为1000 mg', '药品质量为1 g'),
                ('样品质量为0.010克', '样品质量为10毫克'),
                ('浓度为0.01', '浓度为1%'),
                ('温度升高，反应加快', '温度升高，反应加快'),
                ('溶液体积为2 L', '溶液体积为2000 mL')]:
            result = self.compare(original, equivalent)
            self.assertFalse(result['fact_conflicts'])
            self.assertGreater(result['fact_comparisons'], 0)
        for original, summary in [
                ('低温时速率升高', '高温时速率降低'),
                ('样品质量为1 mg', '样品质量为5 mg p.2'),
                ('样品质量为1 mg', '样品质量为5 mg [other.txt] p.1'),
                ('样品质量为1 mg', '样品质量为5 mg 单元2'),
                ('反应速度增大', '误区：反应速度减小')]:
            self.assertFalse(self.compare(original, summary)['fact_conflicts'])
        result = self.compare('样品质量为1 mg。样品质量为3 mg。', '样品质量为2 mg')
        self.assertFalse(result['fact_conflicts'])
        self.assertEqual(result['fact_ambiguous'], 1)

    def test_slide_markers_and_exercises(self):
        import adaptive_summary as rules
        import summary_validation as validation
        self.assertEqual(rules.heading('3.2.1 波动'), '3.2.1 波动')
        self.assertFalse(rules.heading('0.12'))
        points = rules.key_points('➢ 定义：声速是声波传播的速度\n❑ 易发生反射\n介质界面会反射声波')
        self.assertEqual(len(points), 2)
        self.assertFalse(validation.section_check([], list(enumerate(points)), '声速是声波传播的速度，介质界面会反射声波')['missing_topics'])
        exercise = rules.key_points('Exercise 3 质量为42 mg，增加后质量为56 mg')
        self.assertTrue(validation.section_check([], [(1,exercise[0])], '物质质量发生改变')['missing_topics'])
        self.assertFalse(validation.section_check([], [(1,exercise[0])], '质量从42 mg增加到56 mg')['missing_topics'])

    def test_quantified_property(self):
        self.assertTrue(self.compare('由实验发现，材料通常不导热。', '材料通常导热，少数有例外。')['fact_conflicts'])
        self.assertFalse(self.compare('低温时，材料通常不导热。', '材料通常导热。')['fact_conflicts'])
        self.assertTrue(self.compare('距离越大，作用越弱。','距离越大，作用越强。')['fact_conflicts'])

    def test_slide_comparisons(self):
        import summary_validation as validation
        points = [(1, '金属半径')]
        self.assertTrue(validation.section_check([], points, '过渡金属的共价半径')['missing_topics'])
        self.assertFalse(validation.section_check([], points, '金属半径的定义')['missing_topics'])
        self.assertTrue(self.compare('沸 点：AB (235 ºC) > CD (123 ºC)', 'CD沸点132℃')['fact_conflicts'])
        self.assertFalse(self.compare('沸 点：AB (235 ºC) > CD (123 ºC)', 'CD熔点132℃')['fact_conflicts'])
        self.assertTrue(self.compare('流速越高，冲击越强，作用越大。','流速越高，冲击越弱。')['fact_conflicts'])
        self.assertFalse(self.compare('流速越高，冲击越强。','流速越低，冲击越弱。')['fact_conflicts'])

    def test_named_references(self):
        import summary_validation as rules
        spans = [('a/p99.pdf', 1, 2, 0), ('b/p99.pdf', 1, 3, 2)]
        for ref in ('p.1', '[p99.pdf] p.1', '[a/p99.pdf] p.3', '[missing.pdf] p.1'):
            self.assertTrue(rules.references(ref, spans, 1, 5)[1], ref)
        self.assertEqual(rules.references('[b/p99.pdf] p.1-2', spans, 1, 5), ({3, 4}, []))
        self.assertEqual(rules.references('单元5', spans, 1, 5), ({5}, []))
        self.assertEqual(rules.prose_only('[a/p99.pdf] p.1'), '')

    def test_summary_contracts(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, ANCHORRAG_DATA=d, ANCHORRAG_MODELS=str(Path(d) / 'models'))
            subprocess.run([sys.executable, '-X', 'utf8', __file__, '--isolated'], env=env, check=True)


async def mcp_contract(file, point):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=['-X', 'utf8', 'rag.py'],
                                   env={k: os.environ[k] for k in ('ANCHORRAG_DATA', 'ANCHORRAG_MODELS', 'PYTHONPATH') if k in os.environ})
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        names = {t.name for t in (await client.list_tools()).tools}
        assert {'summary_plan', 'summary_check'} <= names

        async def call(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.is_error, result.content[0].text
            if name in ('summary_plan', 'summary_check', 'read_pages'):
                assert result.structured_content
            import json
            return result.structured_content or json.loads(result.content[0].text)

        adaptive = await call('summary_plan', target='adaptive.pdf', goal='MCP adaptive', mode='auto')
        assert adaptive['routing']['counts']['strict'] == 1
        await call('full_prepare', job=adaptive['job'])
        first = await call('full_read', job=adaptive['job'], start=1)
        assert first['units'][0]['depth'] == 'lite'
        for mode in ('lite', 'balanced', 'strict'):
            p = await call('summary_plan', target=file, goal='MCP demo', mode=mode,
                           style={'scope': 'p.2', 'format': '仅在对话中展示'})
            args = dict(plan_id=p['plan_id'], output_format=p['style']['format'], body=point + ' p.2')
            assert (await call('summary_check', **args))['blocked']
            if mode == 'lite':
                data = await call('read_pages', target=file, plan_id=p['plan_id'])
                assert [e['page'] for e in data['pages']] == [2]
            else:
                job = p['job']
                await call('full_prepare', job=job)
                for stage in (['analysis', 'review'] if mode == 'strict' else ['analysis']):
                    await call('full_read', job=job, start=1, stage=stage)
                    if mode == 'strict':
                        image = await client.call_tool('page_image', dict(job=job, unit=1))
                        assert any(x.type == 'image' for x in image.content)
                    card = dict(unit=1, note=point, points=[point]) if stage == 'analysis' else dict(unit=1, accept=True)
                    result = await call('save_batch', job=job, stage=stage, cards=[card])
                    assert not result['retry'], result
                await call('full_report', job=job, overview=point)
            audit = await call('verify_facts', plan_id=p['plan_id'], body=point+' p.2', mode='rules')
            assert audit['total'] == 1 and audit['items'][0]['source']['page'] == 2, audit
            result = await call('summary_check', **args)
            assert result['complete'], result
            assert 'style' not in result
            wrong = point.replace('depends on', 'does not depend on') + ' p.2'
            rejected = await call('summary_check', **dict(args, body=wrong))
            assert rejected['blocked'] and not rejected['complete'], rejected
            issue = rejected['fact_conflicts'][0]
            assert issue['kind'] == 'negation' and issue['source']['page'] == 2, issue
            assert rejected['checks']['facts'] == 'conflict'
            for ref in ('p.2 p.3', '单元999', '第2页至第3页'):
                assert (await call('summary_check', **dict(args, body=point + ' ' + ref)))['blocked']
            unit = '单元2' if mode == 'lite' else '单元1'
            assert (await call('summary_check', **dict(args, body=point + ' ' + unit)))['complete']


def exercise():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import pymupdf
    import library3 as lib
    from summary_flow import summary_plan, summary_check

    expected = Path(os.environ['ANCHORRAG_DATA']).resolve(strict=True) / 'Documents'
    if lib.docs.resolve() != expected:
        raise AssertionError('Expected the isolated Documents directory')
    lib.docs.mkdir(exist_ok=True, parents=True)
    file = 'sample.pdf'
    point = 'The speed of sound depends on temperature and the medium.'
    with pymupdf.open() as pdf:
        for _ in range(3):
            pdf.new_page().insert_textbox((30, 30, 560, 800), (point + ' ') * 19, fontsize=10)
        pdf.save(lib.docs / file)

    def check(p, body=point + " p.1", **kw):
        return summary_check(p['plan_id'], body, output_format=p['style']['format'], **kw)

    from unittest.mock import patch
    import page_reader
    import pages3

    # Real PDF with separate sections and a broken expression on the final page.
    with pymupdf.open() as pdf:
        for title in ['Chapter 1 Sound', 'Chapter 2 Derivation', 'Worked example', 'Chapter 3 Audit\ny=(a+b']:
            pdf.new_page().insert_textbox((30, 30, 560, 800), title + '\n' + (point + ' ') * 10, fontsize=10)
        pdf.save(lib.docs / 'adaptive.pdf')
    auto = summary_plan('adaptive.pdf', 'lesson')
    assert auto['routing']['counts'] == dict(lite=1, balanced=2, strict=1), auto
    assert auto['mode'] == 'balanced'
    j = auto['job']
    assert summary_plan('adaptive.pdf', 'lesson')['job'] == j
    assert summary_plan('adaptive.pdf', 'lesson', 'balanced')['job'] != j
    assert summary_plan('adaptive.pdf', 'lesson', 'lite')['mode'] == 'lite'
    assert summary_plan('adaptive.pdf', 'lesson', 'strict')['mode'] == 'strict'
    assert summary_plan(file, '期末系统复习')['mode'] == 'balanced'
    assert summary_plan(file, '逐页核图')['mode'] == 'strict'
    assert summary_plan('adaptive.pdf', 'lesson', start_page=1, end_page=1)['mode'] == 'lite'
    assert not lib.full_prepare(j)['prepare']['pending']
    units, cursor = [], 1
    while cursor:
        packet = lib.full_read(j, cursor)
        units.extend(packet['units'])
        cursor = packet['next']
    assert [u['depth'] for u in units] == ['lite','balanced','balanced','strict'], [u['depth'] for u in units]
    assert lib.save_batch(j, 'analysis', [dict(unit=2, summary=point)])['retry']
    assert lib.save_batch(j, 'analysis', [dict(unit=1, summary=point)])['saved'] == [1]
    group = dict(chapter='Derivation', note=point, parts=[
        dict(unit=2, points=[point]), dict(unit=3, points=['Worked example'])])
    assert lib.save_batch(j, 'analysis', [group])['saved'] == [2,3]
    assert lib.full_read(j, 2, stage='cards')['units'][0]['card']['chapter'] == 'Derivation'
    assert units[-1]['required'] == 'page_image' and units[-1]['extract']
    card = dict(unit=4, points=[point], note=point, reason='broken expression', doubts='truncated')
    assert lib.save_batch(j, 'analysis', [card])['retry']
    lib.page_image(j, 4)
    assert lib.save_batch(j, 'analysis', [card])['saved'] == [4]
    review = lib.full_read(j, 4, stage='review')['units'][0]
    assert review['verify'] and review['required'] == 'page_image' and 'cross_check' in review
    assert lib.save_batch(j, 'review', [dict(unit=4, accept=True)])['retry']
    lib.page_image(j, 4)
    assert lib.save_batch(j, 'review', [dict(unit=4, accept=True)])['saved'] == [4]
    with pymupdf.open() as pdf:
        for title in ['Chapter 1 Sound speed', 'Chapter 2 Apple orchards']:
            pdf.new_page().insert_textbox((30, 30, 560, 800), title + '\n' + (point + ' ') * 8, fontsize=10)
        pdf.save(lib.docs / 'chapters.pdf')
    sections = summary_plan('chapters.pdf', 'lesson')
    data = lib.read_pages('chapters.pdf', plan_id=sections['plan_id'])
    assert data['pages'][0]['topic'] == 'Chapter 1 Sound speed'
    omitted = check(sections)
    assert omitted['blocked'] and omitted['missing_sections'][0]['first'] == 2, omitted
    assert check(sections, point + ' p.1 Apple orchards p.2')['complete']

    (lib.docs / 'checklist.txt').write_text('定义：温度影响声音的传播速度。\n例题：计算空气中的传播距离。', encoding='utf8')
    topics = summary_plan('checklist.txt', '学习', 'lite')
    page = lib.read_pages('checklist.txt', plan_id=topics['plan_id'])['pages'][0]
    assert len(page['checklist']) == 2
    incomplete = check(topics, '温度影响声音的传播速度。p.1')
    assert incomplete['blocked'] and incomplete['missing_topics']
    assert check(topics, '温度影响声音的传播速度。计算空气中的传播距离。p.1')['complete']

    # Compare every suffix to the original majority rule, including ties and badges.
    def icons(path, pages):
        return {n: dict(flags=['star_icon'] if n <= 7 else [], badges=['重点'] if n == 7 else [])
                for n in pages}

    with patch.object(pages3, 'raw_cues', side_effect=icons):
        window = page_reader.cue_window('demo', 'v1', 1, 10)
        for first in range(1, 11):
            for last in range(first, 11):
                pages = range(first, last + 1)
                suppress = window.suppress(first, last)
                assert suppress == (len(pages) >= 6 and sum(n <= 6 for n in pages)*2 > len(pages))
                assert {n: window.get(n, suppress) for n in pages} == lib.bulk_cues('demo', pages)
        window.get(1, False)['flags'].clear()
        assert window.get(1, False)['flags'] == ['star_icon']
        assert page_reader.cue_window('demo', 'v2', 1, 10) is not window

    with pymupdf.open() as pdf:
        for i in range(30):
            pdf.new_page().insert_textbox((30, 30, 560, 800), ('The final mass is 30 mg. ' if i == 29 else f'{i}. ') + (point + ' ') * 19, fontsize=10)
        pdf.save(lib.docs / 'long.pdf')
    long_plan = summary_plan('long.pdf', 'paging', 'lite')
    with patch.object(pages3, 'raw_cues', wraps=pages3.raw_cues) as scanned:
        cursor = 1
        received = []
        while cursor:
            batch = lib.read_pages('long.pdf', start_page=cursor, limit_chars=2000, plan_id=long_plan['plan_id'])
            received.extend(e['page'] for e in batch['pages'])
            cursor = batch['next_page']
        assert received == list(range(1, 31))
        assert sum(len(args[1]) for args, _ in scanned.call_args_list) == 30
    assert check(long_plan)['complete']
    late = check(long_plan, point + ' p.1-30' + '\nThe final mass is 30 g. p.30')
    assert late['blocked'] and late['fact_conflicts'][0]['source']['page'] == 30, late
    (lib.docs / 'long.pdf').write_bytes((lib.docs / file).read_bytes())
    assert check(long_plan)['blocked']
    with patch.object(pages3, 'raw_cues', wraps=pages3.raw_cues) as scanned:
        assert lib.read_pages('long.pdf')['total_pages'] == 3
        assert scanned.call_count == 1

    for folder, sentence in [('a', point), ('b', 'Apples grow on trees in the orchard.')]:
        path = lib.docs / 'course' / folder
        path.mkdir(parents=True)
        (path / 'same.txt').write_text(sentence, encoding='utf8')
    assert summary_plan('course', 'lesson')['mode'] == 'lite'
    many = summary_plan('course', 'disambiguate', 'lite')
    preview = lib.read_pages('course', plan_id=many['plan_id'], plan_only=True)
    assert len(preview['files']) == 2 and check(many)['unread'] == [[1, 2]]
    read = lib.read_pages('course', plan_id=many['plan_id'])
    assert [entry['idx'] for entry in read['pages']] == [1, 2]
    assert check(many, point + ' p.1')['invalid_references']
    assert check(many, point + ' [same.txt] p.1')['invalid_references']
    assert check(many, point + ' [course/a/same.txt] p.1')['complete']
    assert check(many, point + ' [course/b/same.txt] p.1')['blocked']
    assert check(many, point + ' 单元1')['complete']

    original = '在其他条件不变时，温度升高，反应速率通常增大。样品质量为10 mg。'
    (lib.docs / 'facts.txt').write_text(original, encoding='utf8')
    facts = summary_plan('facts.txt', '对照', 'lite')
    lib.read_pages('facts.txt', plan_id=facts['plan_id'])
    strict_result = summary_check(facts['plan_id'], original + ' p.1', output_format=facts['style']['format'], fact_mode='full')
    assert strict_result['complete'] and strict_result['checks']['semantic']['supported'] == 2, strict_result
    assert strict_result['checks']['facts'] == 'extracted_claims_supported'
    assert strict_result['checks']['fact_coverage']['supported'] == 2
    def full_facts(text):
        return summary_check(facts['plan_id'], text + ' p.1', output_format=facts['style']['format'], fact_mode='full')
    marked = full_facts('补充知识：课外说明。' + original)
    assert marked['complete'] and marked['checks']['facts'] == 'supported_except_supplements', marked
    assert marked['checks']['fact_coverage']['supplements'] == 1
    pending = full_facts('## 光合作用产生氧气\n' + original)
    assert pending['blocked'] and pending['checks']['facts'] == 'needs_review', pending
    assert pending['checks']['fact_coverage']['needs_review'] == 1
    assert full_facts('## 样品质量为20 mg\n' + original)['blocked']
    assert full_facts('补充知识：课外说明。样品质量为20 mg。' + original)['blocked']
    assert full_facts(original + ' [other.txt] 单元1')['invalid_references']
    good = check(facts, original.replace('10 mg', '0.01 g') + ' p.1')
    assert good['complete'] and good['checks']['fact_comparisons'] >= 2, good
    for wrong in [original.replace('增大', '减小'), original.replace('10 mg', '10 g')]:
        bad = check(facts, wrong + ' p.1', omissions={'fact_conflicts:1': 'cannot waive this'})
        assert bad['blocked'] and bad['fact_conflicts'], bad
        assert check(facts, wrong + '（第1段）')['fact_conflicts']
    strict = summary_plan('facts.txt', 'strict audit', 'strict')['job']
    from summary_flow import _references
    strict_plan = dict(target='facts.txt', start_page=1, end_page=1, media_files=0,
                       job=strict, snapshot=[('facts.txt',)])
    assert not _references(strict_plan, '[facts.txt] 单元1', 1)[1]
    assert _references(strict_plan, '[other.txt] 单元1', 1)[1]
    assert lib.full_prepare(strict)['prepare']['pending'] == 0
    lib.full_read(strict, 1)
    wrong = original.replace('增大', '减小')
    assert lib.save_batch(strict, 'analysis', [dict(unit=1, note=wrong, points=[wrong])])['saved']
    second = lib.full_read(strict, 1, stage='review')['units'][0]
    assert second['cross_check']['fact_conflicts']
    assert lib.save_batch(strict, 'review', [dict(unit=1, accept=True)])['retry']
    assert lib.save_batch(strict, 'review', [dict(unit=1, note=original, points=[original])])['saved']
    lite = summary_plan(file, 'lesson')
    assert lite['mode'] == 'lite'
    args = dict(target=file, limit_chars=2000, plan_id=lite['plan_id'])
    lib.read_pages(**args, plan_only=True)
    assert check(lite)['unread'] == [[1, 3]]
    part = lib.read_pages(**args)
    assert part['next_page'] == 2 and check(lite)['unread'] == [[2, 3]]
    while part['next_page']:
        part = lib.read_pages(**args, start_page=part['next_page'])
    assert check(lite)['complete']
    assert check(lite)['checks']['facts'] == 'unverified'
    assert check(lite, '声速由温度和介质决定。原文 speed of sound depends on temperature p.1')['complete']
    raw = 'E_eff = (q²z₊z₋N_B B)/(r₊ + r₋) (1 - 1/m)'
    pretty = r'$$E_{\mathrm{eff}}=\frac{q^2z_+z_-N_B B}{r_++r_-}\left(1-\frac{1}{m}\right)$$'
    assert check(lite, 'p.1\n' + raw)['formula_layout'][0]['line'] == 2
    assert check(lite, 'p.1\n' + pretty)['blocked']  # unrelated formula
    assert check(lite, point + ' p.1\n' + pretty)['complete']
    for body in ('p.1', '第1页', 'Apples grow on trees. p.1', '苹果长在树上。单元1'):
        assert check(lite, body)['blocked'], body
    for ref in ('p.1 p.999', '单元999', '单元1 p.0', '第1至999页', 'p.3-1', '段1-999', 'p.10000'):
        assert check(lite, point + ' ' + ref)['invalid_references'], ref
    assert check(lite, 'Temperature affects sound speed. 第1-3页')['complete']
    assert check(lite, point + ' 单元3')['complete']
    (lib.docs / 'sound.txt').write_text('声音的传播速度取决于介质和温度。', encoding='utf8')
    chinese = summary_plan('sound.txt', '声速', 'lite')
    lib.read_pages('sound.txt', plan_id=chinese['plan_id'])
    assert check(chinese, '温度和介质会影响声速。第1段')['complete']
    assert check(chinese, '苹果长在树上。第1段')['blocked']
    assert check(chinese, '温度和介质会影响声速。第1段至第99段')['blocked']
    with pymupdf.open() as pdf:
        for sentence in (point, 'Apples grow on trees in the orchard.'):
            pdf.new_page().insert_textbox((30, 30, 560, 800), (sentence + ' ') * 15, fontsize=10)
        pdf.save(lib.docs / 'distinct.pdf')
    distinct = summary_plan('distinct.pdf', 'lesson', 'lite')
    lib.read_pages('distinct.pdf', plan_id=distinct['plan_id'])
    assert check(distinct, point + ' p.1')['complete']
    assert check(distinct, point + ' p.2')['blocked']
    free = summary_plan(file, 'optional', 'lite', style={'addons': []})
    lib.read_pages(file, plan_id=free['plan_id'])
    assert check(free, point)['complete']
    assert check(free, 'Apples grow on trees.')['blocked']
    assert check(free, point + ' p.999')['blocked']
    assert check(lite, 'p.1\n' + pretty.strip('$'))['blocked']
    assert not lib.policy.check_typesetting('v = s/t, 10 m/s. U = -ΔH')
    assert not check(lite, stars=['absent'])['complete']
    assert not summary_check(lite['plan_id'], point, output_format='wrong')['complete']
    assert summary_plan(file, 'lesson', style={'scope': '第 1-3 章'})['blocked']
    assert not check(lite, point + ' 第1章')['complete']
    assert check(lite, point + ' 第1页')['complete']
    assert not check(lite, point)['complete']
    assert not check(lite, point + ' p.99')['complete']
    import rag
    with patch.object(lib.rounds, 'preferred', return_value=({'body': raw, 'state': 'verified'}, None)), \
            patch.object(lib.rounds, 'tags', return_value=[]):
        formula_plan = summary_plan(file, 'formula', 'lite', 1, 1)
        page = lib.read_pages(file, plan_id=formula_plan['plan_id'])
        assert not page['image_pages'] and page['pages'][0]['formula_level'] == 'R1'
        assert check(formula_plan, 'p.1 ' + pretty)['complete']
        wrong = pretty.replace('1-', '1+')
        assert check(formula_plan, 'p.1 ' + wrong)['formula_conflicts']
        job = summary_plan(file, 'formula', 'balanced', 1, 1)['job']
        assert lib.full_prepare(job)['routes'] == {'text': 1}
        lib.full_read(job, 1)
        assert lib.save_batch(job, 'analysis', [dict(unit=1, points=[point], note=point, formulas=[pretty])])['saved']
        assert not lib.full_status(job)['review']['pending']
        plain = summary_plan(file, 'formula', 'balanced', 1, 1,
                             style={'addons': [], 'studio': {'images': '仅文字解释'}})
        assert plain['job'] == job
        assert lib.full_report(job, point + ' p.1')['blocked']
        assert lib.full_report(job, point + ' ![](photo.png)')['blocked']
        report = lib.full_report(job, point)
        body = Path(report['path']).read_text('utf8')
        assert point in body and all(k not in body for k in ['逐页分析与来源', '〔单元', '来源单元', file])
        assert '未勾选来源标注' in check(plain, point + ' p.1 ' + pretty, stars=[])['reason']
        assert '未勾选保留重要原图' in check(plain, point + ' ![](img.png) ' + pretty, stars=[])['reason']
        deep = summary_plan(file, 'formula', 'balanced', 1, 1, style={'addons': ['来源标注']})
        assert '逐页分析与来源' in Path(lib.full_report(job, point, plan_id=deep['plan_id'])['path']).read_text('utf8')
        assert '逐页分析与来源' not in Path(lib.full_report(job, point, plan_id=plain['plan_id'])['path']).read_text('utf8')
        assert check(deep, point + ' p.1 ' + pretty, stars=[])['complete']
        assert check(deep, point + ' p.1 ' + wrong, stars=[])['formula_conflicts']
    for expr, expected in [('PV=nRT','R0'), ('a/(b+c)','R1'), (raw,'R1'), ('1/2x','R2'),
                           ('k=Ae-Ea/RT','R2'), ('SO42-','R2'), ('√a+b','R2'), ('∫0∞f(x)dx','R2'),
                           ('(a+b)/(c+d','R3'), ('ΔG=ΔH-□ΔS','R3')]:
        assert lib.policy.formula_risk(expr) == expected, expr
    assert lib.policy.equations(raw) == lib.policy.equations(pretty.replace('N_B',r'N_{\mathrm B}'))
    assert lib.policy.transcription_risk({'text': 'y=x²'}, {'body':'y=x_2'}, None) == 'R3'
    assert lib.policy.transcription_risk({'text': 'y=x+2'}, {'body':'y=x-2'}, None) == 'R3'
    assert lib.policy.changed_equations(lib.policy.equation_ids('U=-ΔH'), r'$U=\Delta H$')
    assert not lib.policy.changed_equations(lib.policy.equation_ids('U=-ΔH\nU=ΔH'), r'$U=\Delta H$')
    assert lib.policy.changed_equations(lib.policy.equation_ids('z=x^2'), 'z=x_2')
    quote = 'The denominator is twice the value of x'
    for code, expr in [('R2', 'y=1/2x'), ('R3', 'y=(a+b)/(c+d')]:
        v = {'body': expr + '\n' + quote, 'state': 'verified'}
        with patch.object(lib.rounds, 'preferred', return_value=(v, None)), patch.object(lib.rounds, 'tags', return_value=[]):
            plan = summary_plan(file, code, 'lite', 1, 1)
            data = lib.read_pages(file, plan_id=plan['plan_id'])
            assert data['pages'][0]['formula_level'] == code
            assert check(plan)['blocked']
            assert check(plan, formula_context={'1':'Not in the original material'})['blocked']
            assert check(plan, quote + ' p.1', formula_context={'1':quote})['complete'] == (code == 'R2')
            rag.original_image(file, 1)
            lib.visual_cache.save_visual_check(file, 1, 'Checked the denominator on this page', 'resolved')
            assert check(plan, quote + ' p.1')['complete']
            j = summary_plan(file, code, 'balanced', 1, 1)['job']
            lib.full_prepare(j)
            lib.full_read(j,1)
            card = dict(unit=1, points=[point], note=point, formulas=['y=1/(2x)'])
            assert lib.save_batch(j,'analysis',[card])['retry']
            if code == 'R2':
                card['reason'] = quote
            else:
                lib.page_image(j,1)
            with patch.object(lib.structure, 'details', return_value=v):
                assert lib.save_batch(j,'analysis',[card])['saved']
    # An ambiguous source can instead be resolved by one whole-page review.
    with patch.object(lib.rounds, 'preferred', return_value=({'body': 'y=1/2x', 'state': 'verified', 'version': 1}, None)):
        j = summary_plan(file, 'explicit image', 'balanced', 1, 1)['job']
        lib.full_prepare(j)
        lib.full_read(j, 1)
        lib.page_image(j, 1)
        assert lib.save_batch(j, 'analysis', [dict(unit=1, note=point, points=[point], formulas=['y=1/(2x)'])])['saved']
        assert not lib.full_status(j)['review']['pending']
    with patch.object(lib.rounds, 'preferred', return_value=({'body': 'y=1/2x', 'state': 'verified', 'version': 1}, None)):
        multi = summary_plan(file, 'multi', 'lite')
        lib.read_pages(file, plan_id=multi['plan_id'])
        with patch.object(lib, 'bulk_cues', wraps=lib.bulk_cues) as scanned:
            assert check(multi)['formula_context_pages'] == [1, 2, 3]
            assert scanned.call_count == 1
    for expr in ('y=1/2x', 'y=(a+b)/(c+d'):
        (lib.docs / 'no-image.txt').write_text(expr, encoding='utf8')
        txt = summary_plan('no-image.txt', 'math', 'lite')
        data = lib.read_pages('no-image.txt', plan_id=txt['plan_id'])
        assert not data['image_pages']
        state = check(txt)
        assert state['blocked'] and state['unresolved'] == [1], state
    for action, basis, field in [('local', '待提取', 'pending_local'), ('image', '提取失败', 'image_pages')]:
        risk = summary_plan(file, 'risk', 'lite', 1, 1)
        decision = dict(basis=basis, action=action, reason='test')
        with patch.object(lib.policy, 'decide', return_value=decision):
            lib.read_pages(file, plan_id=risk['plan_id'])
            assert check(risk)[field] == [1], check(risk)
            rag.original_image(file, 1)
            lib.visual_cache.save_visual_check(file, 1, 'Title and all lines of text checked', 'resolved')
            assert check(risk)['complete'], check(risk)
            lib.visual_cache.save_visual_check(file, 1, 'Withdraw prior observation', 'revoke')
            assert check(risk)['blocked']
    section = summary_plan(file, 'lesson', style={'scope': 'p.2-3'})
    assert [x['page'] for x in lib.read_pages(file, plan_id=section['plan_id'])['pages']] == [2, 3]
    assert check(section, point + ' p.1 p.2')['blocked']
    assert check(section, point + ' p.2')['complete']
    lib.save_style(dict(mode='轻量直读'))
    with unittest.TestCase().assertRaises(ValueError):
        lib.full_start(file, 'default')
    lib.save_style(dict(mode='严格全图'))
    assert lib.full_start(file, 'default')['mode'] == 'strict'
    assert summary_plan(file, 'override', mode='轻量直读')['mode'] == 'lite'
    for mode in ('balanced', 'strict'):
        p = summary_plan(file, 'summary', mode='深度全量' if mode == 'balanced' else '')
        assert p['mode'] == mode
        j = p['job']
        lib.full_prepare(j)
        status = lib.full_status(j)
        assert status['duplicates'] == (2 if mode == 'balanced' else 0)
        assert lib.full_report(j, 'premature')['blocked']
        assert not check(p)['complete']
        for stage in ('analysis', 'review'):
            for n in lib.full_status(j)[stage]['next']:
                lib.full_read(j, n, amount=1, stage=stage)
                card = dict(unit=n, note=point, points=[point]) if stage == 'analysis' else dict(unit=n, accept=True)
                if mode == 'strict':
                    assert lib.save_batch(j, stage, [card])['retry']
                    lib.page_image(j, n)
                assert lib.save_batch(j, stage, [card])['saved'] == [n]
        assert not check(p)['complete']
        assert lib.full_report(j, point)['final']
        lib.full_report(j)
        saved = lib.guide_save(j, point + ' p.1')
        before = Path(saved['path']).read_bytes()
        with unittest.TestCase().assertRaisesRegex(ValueError, '冲突'):
            lib.guide_save(j, point.replace('depends on', 'does not depend on') + ' p.1')
        assert Path(saved['path']).read_bytes() == before
        assert check(p, point + ' 单元4 p.1')['blocked']
        assert check(p, point + ' 单元1 p.4')['blocked']
        mismatch = check(p, 'Unrelated subject p.1')
        assert mismatch['blocked'] and mismatch['missing_points'] == [point]
        assert check(p, 'Apples grow on trees. p.1', omissions={'missing_points:1': 'intentionally omitted'})['blocked']
        short = summary_plan(file, 'summary', mode, style={'detail':'精炼摘要'})
        assert check(short, point + ' p.1')['complete']
        assert check(short, 'Unrelated subject p.1')['blocked']
        assert check(p, 'Unrelated subject p.1', omissions={'wrong': 'not applicable here'})['blocked']
        assert check(p, point + ' p.1 ' + raw)['formula_layout']
        assert check(p, point + ' p.1 ' + pretty)['complete']
        assert check(p)['complete'], check(p)
        lib.revisit(j, 1, 1)
        assert not check(p)['complete']
    limited = summary_plan(file, 'range', 'strict', 2, 3)
    assert lib.full_status(limited['job'])['total'] == 2
    import asyncio
    asyncio.run(mcp_contract(file, point))
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_textbox((20, 20, 540, 780), 'Q=a-b\n' + (point + ' ') * 10, fontsize=10)
        pdf.save(lib.docs / 'math.pdf')
    for mode in ('lite', 'balanced', 'strict'):
        plan = summary_plan('math.pdf', 'equation check', mode)
        images = 0
        if mode == 'lite':
            data = lib.read_pages('math.pdf', plan_id=plan['plan_id'])
            assert not data['image_pages']
        else:
            job = plan['job']
            lib.full_prepare(job)
            for stage in ('analysis', 'review'):
                for unit in lib.full_status(job)[stage]['next']:
                    item = lib.full_read(job, unit, stage=stage)['units'][0]
                    if item.get('required'):
                        lib.page_image(job, unit)
                        images += 1
                    card = dict(unit=unit, accept=True) if stage == 'review' else dict(
                        unit=unit, note=point, points=[point, 'secondary observation'], formulas=['Q=a-b'])
                    assert lib.save_batch(job, stage, [card])['saved']
            assert lib.full_report(job, point)['final']
        assert images == (2 if mode == 'strict' else 0)
        body = point + ' p.1 $$Q=a-b$$'
        bad = check(plan, body.replace('a-b','a+b'), stars=[])
        assert bad['blocked'] and bad['formula_conflicts'], bad
        passed = check(plan, body + ' secondary observation', stars=[])
        assert passed['complete']
        if mode != 'lite':
            assert passed['checks']['coverage']['covered_formulas'] == 1
        if mode != 'lite':
            assert check(plan, body, stars=[])['blocked']
            compact = summary_plan('math.pdf', 'equation check', mode, style={'detail':'精炼摘要'})
            assert check(compact, body, stars=[])['complete']
            assert check(compact, body.replace('a-b','a+b'), stars=[])['blocked']
    # Same complete scope can keep non-portable context, including both strict image passes.
    copied = summary_plan('math.pdf', 'new presentation', 'strict')
    j = copied['job']
    status = lib.full_prepare(j)
    assert status['reused']==1 and not status['analysis']['pending'] and not status['review']['pending']
    assert not lib.full_read(j, 1)['units']
    assert lib.full_read(j, 1, stage='cards')['units'][0]['card']['formulas']==['Q=a-b']
    exported = lib.full_report(j, point)
    assert exported['final']
    assert '复用重复页 0' not in Path(exported['path']).read_text('utf8')
    assert check(copied, body + ' secondary observation', stars=[])['complete']
    assert check(copied, body.replace('a-b','a+b'), stars=[])['blocked']
    # Machine flags remain available but do not override a later strict image review.
    import control
    with lib.db() as db:
        path = lib.docs / 'math.pdf'
        uid = lib.get_unit(db,plan['job'],1)['uid']
        db.execute('insert or replace into source_page values(?,?,?,?,1)',(str(path),lib.key(path),1,uid))
        db.execute("insert or replace into outline values(?,'test','candidate','',1)",(uid,))
        db.execute("insert or replace into second_pass values(?,1,'test','','flag','risk',1)",(uid,))
        pending, covered, raw = control._review_pages(db)
        key = ('math.pdf',1)
        assert raw and key in covered and key not in pending
        db.execute("update second_pass set ts=9999999999 where uid=?",(uid,))
        assert key in control._review_pages(db)[0]
        db.execute("update second_pass set ts=1,state='failed' where uid=?",(uid,))
        assert key in control._review_pages(db)[0]
        db.execute("update second_pass set state='risk' where uid=?",(uid,))
        db.execute("update source_page set uid='changed' where path=?",(str(path),))
        assert key not in control._review_pages(db)[1]
    fresh = summary_plan('math.pdf', 'new presentation', 'balanced', force_recheck=True)
    assert fresh['job'] != j and fresh['mode']=='strict'
    assert not lib.full_prepare(fresh['job'])['reused']
    assert lib.full_read(fresh['job'], 1)['units'][0]['required']=='page_image'
    lib.revisit(plan['job'], 1, 1)
    assert lib.full_status(j)['stale_reuse']==[1]
    assert lib.full_report(j, point)['blocked']
    assert check(copied, body + ' secondary observation', stars=[])['blocked']
    assert lib.revisit(j,1,1)['review']['pending']==1
    assert not lib.full_status(j)['reused']
    (lib.docs / file).write_bytes(b'changed')
    assert check(lite)['blocked']


if __name__ == '__main__' and sys.argv[1:] == ['--isolated']:
    exercise()
