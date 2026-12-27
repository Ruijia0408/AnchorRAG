import io
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, Mock

import dbcore
import index_state
from scripts.snapshot import transfer

try:
    import rag
    import structure
    import pages3
    import vision_session
except ImportError:
    rag = None


class DatabaseTests(unittest.TestCase):
    def test_batch_keeps_progress_and_rejects_ambiguous_units(self):
        import library3
        def save(job, unit, stage, **kwargs):
            if unit == 2:
                raise sqlite3.OperationalError('locked')
        with patch.object(library3, 'full_save', side_effect=save) as save_one:
            result = library3.save_batch('test', 'analysis', [
                {'unit': 1}, None, {'unit': 1}, {'unit': 2}, {'unit': 3},
                {'unit': 4, 'accept': 'false'}, {'unit': 5.4}, {'unit': True}])
        self.assertEqual(result['saved'], [1, 3])
        self.assertEqual(len(result['retry']), 6)
        self.assertEqual(save_one.call_count, 3)

    def test_atomic_flush_failure_keeps_previous_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'settings.json'
            path.write_bytes(b'previous')
            with patch.object(dbcore.os, 'fsync', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    dbcore.atomic_write(path, b'new')
            self.assertEqual(path.read_bytes(), b'previous')
            self.assertEqual(list(Path(tmp).iterdir()), [path])


    def test_other_connections_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'knowledge.sqlite'
            with closing(dbcore.connect(db)) as a, closing(dbcore.connect(db)) as b:
                for table in ('vec','source_page','branch','origin'):
                    a.execute(f'create table {table}(name text)')
                index_state.install(a)
                for table in ('vec','source_page','branch','origin'):
                    old = index_state.generation(a)
                    b.execute(f"insert into {table} values('new')")
                    b.rollback()
                    self.assertEqual(old, index_state.generation(a))
                    b.execute(f"insert into {table} values('new')")
                    b.commit()
                    self.assertNotEqual(old, index_state.generation(a))
                snap = Path(tmp) / 'backup'
                transfer(Path(tmp), snap)
                transfer(snap, Path(tmp) / 'recovered', True)
                with closing(sqlite3.connect(Path(tmp) / 'recovered' / db.name)) as c:
                    self.assertEqual(c.execute('select * from origin').fetchall(), [('new',)])
                with self.assertRaises(FileExistsError):
                    transfer(snap, Path(tmp), True)


@unittest.skipUnless(rag, 'requires runtime dependencies')
class SearchTests(unittest.TestCase):
    def test_insert_replace_delete_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'data.db'
            for body in ('桃花', '蓝鲸', '河流', None):
                with closing(dbcore.connect(db)) as write:
                    structure.schema(write)
                    with write:
                        write.execute('delete from vec')
                        if body:
                            write.execute('insert into vec values(?,?,?)', ('p',body,bytes(4)))
                with closing(dbcore.connect(db,readonly=True)) as read:
                    for kind in ('origin','branch'):
                        rows = rag._cached_corpus(read,kind,'A','select * from vec')[0]
                        self.assertEqual([r[1] for r in rows], [body] if body else [])
                        self.assertFalse(rag._cached_corpus(read,kind,'B','select * from vec where 0')[0])

    def test_model_change_off_and_reuse(self):
        import localvision
        with patch.object(localvision,'qa_model',side_effect=['9B','9B','4B','off']), patch.object(localvision,'Batch') as make:
            make.side_effect = lambda model: Mock(model=model, llm=Mock(**{'poll.return_value': None}))
            with vision_session.session() as first:
                self.assertEqual(first.model, '9B')
            with vision_session.session() as second:
                self.assertIs(first, second)
            with vision_session.session() as third:
                self.assertEqual(third.model,'4B')
                first.reset_server.assert_called_once()
            with vision_session.session() as disabled:
                self.assertIsNone(disabled)
                third.reset_server.assert_called_once()

    def test_visual_fallback(self):
        import policy
        from PIL import Image
        raw = io.BytesIO()
        Image.new('RGB',(100,200)).save(raw,format='PNG')
        def predict(*args, **kw):
            if args[1] == 'structure':
                batch.failed.add('qwen')
                batch.errors.append('长度上限')
                return None
            if batch.qwen.call_count == 2:
                return 'invalid json'
            return '{"lines":["上半页"]}' if batch.qwen.call_count == 3 else '{"lines":["下半页"]}'
        batch = Mock(model='9B',errors=[],failed=set())
        batch.qwen.side_effect = predict
        with tempfile.TemporaryDirectory() as tmp, patch.object(pages3,'store',Path(tmp)), patch.object(pages3,'display',return_value=raw.getvalue()):
            for _ in range(2):
                result = pages3.first_pass(None,1,'test',batch)
                self.assertIsInstance(result,pages3.SplitOutline)
                self.assertEqual(result, '- 上半页\n- 下半页')
            self.assertEqual(batch.qwen.call_count,4)
            dec = policy.decide(None,None,1,{'uid':'123','visual':True},{'state':'candidate','reason':'分区转录'},None)
            self.assertEqual(dec['action'],'image')

    def test_practice_does_not_change_evidence(self):
        import library3 as lib
        from study_review import practice
        with tempfile.TemporaryDirectory() as tmp, patch.object(lib,'DB_PATH',Path(tmp)/'data.db'), patch.object(lib,'docs',Path(tmp)):
            path = Path(tmp)/'chapter.txt'
            path.write_text('hello','utf8')
            with lib.db() as c:
                c.execute("insert into job(id) values('j')")
                c.execute("insert into unit(j,n,name,h,card) values('j',1,?,?,?)",(path.name,lib.key(path),'{}'))
            self.assertEqual(practice('j')['practiced'],0)
            self.assertEqual(practice('j',1,'wrong','符号')['due'],1)
            self.assertEqual(practice('j',1,'right')['wrong'],0)
            with lib.db() as c:
                self.assertEqual(lib.get_unit(c,'j',1)['checked'],0)

    def test_model_preference_and_off(self):
        import localvision as lv
        with patch.object(lv,'configured_model',return_value='off'), patch.dict(lv.os.environ,{'LOCALRAG_QA_MODEL':'4B'}):
            self.assertEqual(lv.qa_model(),'off')
        with patch.object(lv,'configured_model',return_value='9B'), patch.object(lv,'available',return_value=True), patch.dict(lv.os.environ,{'LOCALRAG_QA_MODEL':''}):
            self.assertEqual(lv.qa_model(),'9B')
