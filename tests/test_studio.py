"""Synthetic studio checks. Run the full workflow in a disposable data directory."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StudyStudio(unittest.TestCase):
    def test_local_workflow(self):
        with tempfile.TemporaryDirectory() as folder:
            # Exercise an alias even when the Windows runner supplies a canonical TEMP path.
            root = Path(folder)
            alias = root / '..' / root.name
            env = dict(os.environ, ANCHORRAG_DATA=str(alias), ANCHORRAG_MODELS=str(root / 'models'))
            subprocess.run([sys.executable, '-X', 'utf8', __file__, '--exercise'], env=env, check=True)


def exercise():
    sys.path.insert(0, str(ROOT))
    import pymupdf
    import library3 as lib
    import study_studio as studio
    import summary_flow
    check = unittest.TestCase()
    expected = Path(os.environ['ANCHORRAG_DATA']).resolve(strict=True) / 'Documents'
    if lib.docs.resolve() != expected:
        raise AssertionError('Expected the isolated Documents directory')
    folder = lib.docs/'demo'
    folder.mkdir(parents=True)
    file = 'demo/book.pdf'
    with pymupdf.open() as pdf:
        for title in ['Speed','Review','Wave','Recap']:
            pdf.new_page().insert_textbox((40,40,450,760),title+'\n'+('Sound propagates through the medium. '*10))
        pdf.set_toc([[1,'Speed',1],[1,'Wave',3]])
        pdf.save(lib.docs/file)
    def call(op, **kw):
        return studio.dispatch(dict(op=op,**kw))
    assert call('files',course='demo')['files'][0]['path']==file
    with lib.db() as c:
        c.executemany('insert into unit(j,n,name,h,page,checked,card) values(?,?,?,?,?,?,?)',
                      [('test', n, str(Path(file)), lib.key(lib.docs/file) if n!=4 else 'older', n, int(n!=3),
                        '{"portable":true,"doubts":"pending"}' if n==2 else '{"portable":true}') for n in range(1,5)])
    for mode in ('严格全图','深度全量','轻量直读'):
        pages = call('plan',path=file,range='全部内容',mode=mode,goal='test')['pages']
        assert [sum(p[k] for p in pages) for k in ('analyzed','reviewed','portable')] == [3,2,1]
        assert not any(p['reusable'] for p in pages)  # No original job or review evidence.
    with lib.db() as c:
        c.execute("delete from unit where j='test'")
    assert call('outline',path=file,query='Wave')['hits']==[3]
    assert call('count',path=file)['total']==4
    assert call('topic',paths=[file],query='Wave')['results'][0]['hits'][0]['page']==3
    assert call('validate',path=file,range='1-2,2-3')['jobs']==[dict(first=1,last=3)]
    with check.assertRaises(ValueError):
        call('validate',path=file,range='1-5')
    assert len(lib.clean_style({'custom':'字'*3200})['custom'])==3000
    import summary_validation as checks
    assert checks.format_matches('自动选择','PDF 文档 (.pdf)')
    assert not checks.format_matches('自动选择','自动选择')
    assert not checks.format_matches('自动选择','')
    assert not checks.format_matches('Word 文档 (.docx)','PDF 文档 (.pdf)')
    outline=call('outline',path=file)['chapters']
    fake = ['第1章 运动', '1.1 速度', '1.1.1 速度测定','练习','1.2 加速度']
    outline2 = studio.chapters(fake,[[1, f'幻灯片 {i}', i] for i in range(1,6)])
    assert len(outline2)==4 and outline2[1]['last']==4 and outline2[2]['last']==4
    assert studio.ranges('前一半章节',4,outline)==[[1,2]]
    assert studio.ranges('第 2 章',4,outline)==[[3,4]]
    assert studio.ranges('3,1-2,2,4',4,outline)==[[1,4]]
    for spec in ('0','1-10','3-1','7','第 1-3 章'):
        with check.assertRaises(ValueError):
            studio.ranges(spec,4,outline)
    with check.assertRaises(ValueError):
        call('outline',path='../x')
    plan=call('plan',path=file,range='1,3-4',mode='自动判断',goal='learn')
    assert [p['n'] for p in plan['pages']]==[1,3,4]
    assert len(plan['jobs'])==2
    with lib.db() as c:
        assert not c.execute('select count(*) from job').fetchone()[0]
    for op in ('preview','sample','word','trial_start','trial_paste','thumb'):
        with check.assertRaises(ValueError):
            call(op,path=file)
    custom=dict(mode='严格全图',studio={'scene':'精确还原'},addons=[str(i) for i in range(17)])
    call('save',name='Science',course='demo',bind=True,style=custom)
    old=lib.load_style()
    p=summary_flow.summary_plan(file,'goal')
    assert p['mode']=='strict' and len(p['style']['addons'])==17
    assert summary_flow.summary_plan(file,'goal',mode='lite')['mode']=='lite'
    assert lib.load_style()==old
    call('delete',name='Science')
    assert not studio.profiles()['bindings']
    assert summary_flow.summary_plan(file,'goal')['mode']=='lite'
    for i in range(10):
        call('recent',course='demo',custom=str(i))
    assert call('recent',course='demo',custom='7')['recent']['demo']==['7','9','8','6','5','4','3','2']
    call('course',course='demo',style=dict(mode='严格全图',custom='course test'))
    assert studio.bound_style(file,old)['custom']=='course test'
    assert summary_flow.summary_plan(file,'goal',mode='lite')['mode']=='lite'
    call('course',course='demo',clear=True)
    assert studio.bound_style(file,old)==old
    import speech
    clip = folder/'sample.mp3'
    clip.write_bytes(b'test fixture')
    stamp, size, side = speech.stamp(clip)
    key = lib.key(clip)
    with lib.db() as c:
        c.execute("insert into media_info values(?,?,?,?,?)",(str(clip),key,stamp,size,'{}'))
        c.execute("insert into media_slot values(?, '音频', 90, '', '', 'done')",(str(clip),))
        c.execute("insert into speech_link values(?, 'test', ?, ?, '')",(str(clip),key,side))
        c.execute("insert into speech_job values('test',90000,'test','test','done','')")
        for n in [1000,4000,8000]:
            c.execute("insert into speech_part values('test',?,?,'demo',?,?,'','[]')",
                      (n,n+500,str(n),str(n)))
    assert call('topic',paths=['demo/sample.mp3'],query='4000')['results'][0]['hits'][0]['start']==4000
    assert call('plan',path='demo/sample.mp3',start=4000,end=8000)['media']
    with check.assertRaises(ValueError):
        call('plan',path='demo/sample.mp3',start=6000,end=4000)


if __name__=='__main__' and '--exercise' in sys.argv:
    exercise()
