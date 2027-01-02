"""Contracts for task transitions, reading receipts, and isolated personal stores."""
import ast
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import course_report
import course_review
import course_styles
import library3 as lib
import lite_receipts
import personal


class ReviewPolicy(unittest.TestCase):
    def test_strict_requires_both_rounds(self):
        row = dict(uid='u', alias=None, route='image', card=None, seen=1, picture=1,
                   review=1, why='')
        self.assertFalse(course_review.check_receipts(row, 'analysis'))
        self.assertEqual(course_review.decide(row, strict=True, is_review=False,
                         doubts='', formulas=[], portable=False), (1, 0, False))
        row.update(card='{}', seen=2)
        with self.assertRaises(ValueError):
            course_review.check_receipts(row, 'review')
        row['picture'] = 2
        self.assertTrue(course_review.check_receipts(row, 'review'))
        self.assertEqual(course_review.decide(row, strict=True, is_review=True,
                         doubts='unresolved', formulas=[], portable=False), (1, 1, False))

    def test_review_requires_draft_and_matching_stage(self):
        row = dict(uid='u', alias=None, route='text', card=None, seen=2, picture=0)
        for stage in ('review', 'analysis', 'cards'):
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                course_review.check_receipts(row, stage)

    def test_balanced_image_exceptions(self):
        row = dict(route='image', picture=1, review=1)
        for why, portable, doubts, checked in [
            ('', False, '', 1), ('抽检', False, '', 0), ('主动回查', False, '', 0),
            ('', True, '', 0), ('', False, 'unclear', 0),
        ]:
            with self.subTest(why=why, portable=portable, doubts=doubts):
                decision = course_review.decide(dict(row, why=why), strict=False,
                                                is_review=False, doubts=doubts,
                                                formulas=[], portable=portable)
                self.assertEqual(decision.checked, checked)
                self.assertEqual(decision.review, 1 - checked)

    def test_formula_escalation_excludes_media(self):
        for route in ('media', 'text'):
            decision = course_review.decide(dict(route=route, picture=0, why='', review=0),
                                            strict=False, is_review=False, doubts='',
                                            formulas=['Q=a-b'], portable=False)
            self.assertEqual(decision.request_image, route == 'text')
            self.assertEqual(decision.review, 1)

    def test_services_do_not_import_tool_entry_points(self):
        root = Path(__file__).resolve().parents[1]
        for module in ('course_review', 'course_store', 'course_prepare', 'course_read',
                       'course_cards', 'course_report', 'course_styles', 'lite_receipts',
                       'personal_store'):
            tree = ast.parse((root / (module + '.py')).read_text('utf8'))
            imports = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            imports.update(a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
                           for a in n.names)
            self.assertFalse(imports & {'library3', 'control', 'rag', 'mcp_tools', 'personal'}, module)


class TaskCheckpoint(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(lib, DB_PATH=self.root / 'test.db', docs=self.root))
        self.enterContext(patch.object(course_styles, 'root', self.root))
        self.card = dict(note='sample', points=['sample'], doubts='uncertain')
        self.path = self.root / 'sample.txt'
        self.path.write_text('sample', encoding='utf8')
        with lib.db() as db:
            db.execute("insert into job(id,mode,scope) values('j','balanced','sample.txt')")
            db.executemany("""insert into unit(j,n,name,h,page,uid,route,why,review,card,checked)
                values('j',?,'sample.txt',?,1,?,'text','',1,?,1)""",
                [(i, lib.key(self.path), str(i), json.dumps(self.card)) for i in (1, 2)])

    def test_revisit_reopens_draft_and_removes_intersecting_chapter(self):
        lib.chapter_save('j', 1, 1, 'first', 'one')
        lib.chapter_save('j', 2, 2, 'second', 'two')
        with self.assertRaises(ValueError):
            lib.chapter_save('j', 1, 2, 'overlap', 'invalid')
        status = lib.revisit('j', 1, 1)
        self.assertEqual(status['review']['next'], [1])
        self.assertEqual(status['unresolved']['count'], 2)
        with lib.db() as db:
            self.assertEqual(json.loads(lib.get_unit(db, 'j', 1)['card']), self.card)
            self.assertEqual([r['title'] for r in db.execute('select title from chapter')], ['second'])

    def test_revisit_rolls_back_when_later_source_changed(self):
        lib.chapter_save('j', 1, 2, 'all', 'body')
        with lib.db() as db:
            db.execute("update unit set h='changed' where n=2")
        with self.assertRaises(ValueError):
            lib.revisit('j', 1, 2)
        with lib.db() as db:
            self.assertTrue(lib.get_unit(db, 'j', 1)['checked'])
            self.assertEqual(db.execute('select count(*) from chapter').fetchone()[0], 1)

    def test_reopened_source_invalidates_reuse(self):
        with lib.db() as db:
            db.execute("update unit set uid='1',reuse=1 where n=2")
            db.execute("insert into reuse_origin values('j',2,'j',1)")
            self.assertEqual(lib.stale_reuse(db, 'j'), [])
        self.assertEqual(lib.revisit('j', 1, 1)['stale_reuse'], [2])

    def test_lite_receipt_replaces_previous_points_without_writing_deep_state(self):
        import course_store
        with lib.db() as db:
            course_store.plan_schema(db)
            for item in ('old', 'new'):
                lite_receipts.record(db, 'plan', 1, dict(text=item, checklist=[item]))
            self.assertEqual([r[0] for r in db.execute('select point from summary_point')], ['new'])
            self.assertEqual(db.execute('select count(*) from summary_read').fetchone()[0], 1)
            self.assertEqual(lib.get_unit(db, 'j', 1)['seen'], 0)

    def test_report_tracks_gaps_aliases_and_unresolved_pages(self):
        card = dict(self.card, formulas=['Q=a-b'], links=[], reason='', chapter='lesson')
        row = dict(n=1, name='sample.txt', page=1, card=json.dumps(card), alias=None,
                   checked=1, review=1, route='text', reuse=0)
        rows = [row, dict(row, n=2, page=2, alias=1, card=None)]
        sections = [dict(first=1, last=1, title='title', body='content')]
        coverage = course_report.collect_coverage(
            rows, sections, {}, source_path=lambda r: self.path,
            bulk_cues=lambda path, pages: {}, show_sources=True)
        self.assertEqual(coverage.gaps, [2])
        self.assertEqual(coverage.missing, [])
        self.assertEqual(len(coverage.uncertain), 1)
        self.assertEqual(len(coverage.aliases), 1)
        self.assertEqual(coverage.formulas, {'Q=a-b': ['1']})
        self.assertEqual(coverage.key_pages[0]['reasons'], ['formula', 'doubts'])

    def test_media_report_preserves_time_and_risk(self):
        clip = dict(risks='sample risk')
        row = dict(n=1, name='lesson.wav', page=1, card=None, alias=None, route='media')
        with patch.object(course_report.course5, 'interval', return_value='00:15–00:30') as interval:
            coverage = course_report.collect_coverage(
                [row], [], {1: clip}, source_path=lambda r: self.root / r['name'],
                bulk_cues=lambda *_: self.fail('media must not read page cues'), show_sources=True)
        interval.assert_called_once_with(clip)
        self.assertEqual(coverage.missing, [1])
        self.assertIn('sample risk', coverage.uncertain[0])

    def test_style_defaults_do_not_leak_between_tasks(self):
        first = course_styles.load_style()
        first['addons'].clear()
        first['studio']['mode'] = 'example'
        second = course_styles.load_style()
        self.assertTrue(second['addons'])
        self.assertNotIn('mode', second['studio'])


class PersonalRecords(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(personal, 'ROOT', root))
        self.enterContext(patch.object(personal, 'embed', return_value=np.array([1., 0.], dtype='<f4')))

    def save(self, project='A', body='sample', **kwargs):
        return personal.memory_save('experience', 'synthetic', body, project=project, **kwargs)

    def test_project_and_kind_do_not_mix(self):
        a = self.save()['record']
        self.assertEqual(self.save('B')['status'], 'saved')
        personal.memory_save('memory', 'synthetic', 'sample', project='A')
        self.assertEqual(personal.memory_list()['total'], 0)
        self.assertEqual(personal.memory_list(project='A')['total'], 2)
        self.assertEqual(personal.memory_list(all_projects=True)['total'], 3)
        hits = personal.recall('sample', kind='experience', project='A')['hits']
        self.assertEqual([h['id'] for h in hits], [a['id']])

    def test_duplicate_and_similarity(self):
        self.save()
        self.assertEqual(self.save(keep_both=True)['status'], 'duplicate')
        self.assertEqual(self.save(body='different')['status'], 'check_similar')
        self.assertEqual(self.save(body='different', keep_both=True)['status'], 'saved')
        self.assertEqual(personal.memory_list(project='A')['total'], 2)

    def test_old_version_cannot_change_or_delete_record(self):
        record = self.save()['record']
        key = record['id']
        updated = personal.memory_update(key, 1, body='updated')['record']
        self.assertEqual(updated['version'], 2)
        with self.assertRaises(ValueError):
            personal.memory_update(key, 1, body='stale')
        with self.assertRaises(ValueError):
            personal.memory_delete(key, 1)
        self.assertEqual(personal.memory_get(key)['body'], 'updated')
        self.assertEqual(personal.memory_delete(key, 2)['status'], 'deleted')
