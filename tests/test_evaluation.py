"""No model or daily data required for benchmark regression tests."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1] / 'benchmarks'
sys.path.insert(0, str(HERE))
try:
    import run
    import course
    from media import cleaned, distance
    from report import GROUPS, details, latency, load_run
    from vision import norm
finally:
    sys.path.remove(str(HERE))


class Evaluation(unittest.TestCase):
    def test_multiple_sources(self):
        m = run.metrics(['A','B'], ['x','B','B','y','A'])
        self.assertEqual((m['hit1'],m['hit3'],m['recall5'],m['complete5']), (0,1,1,1))
        self.assertEqual(m['mrr5'], .5)
        self.assertAlmostEqual(m['ndcg5'], .62405052, places=6)
        m = run.metrics(['A','B'], ['A']*5+['B'])
        self.assertEqual((m['hit5'],m['complete5'],m['recall5']), (1,0,.5))
        with self.assertRaises(ValueError):
            run.metrics(['A','A'], ['A'])

    def test_no_evidence(self):
        self.assertEqual(run.metrics([], []), dict(empty=1))
        self.assertEqual(run.metrics([], ['A']), dict(empty=0))
        self.assertEqual(run.metrics(['A'], [] )['ndcg5'], 0)

    def test_transcription(self):
        self.assertEqual(distance(cleaned('测验，Ａ１２。'), '测验a12'), 0)
        self.assertEqual(distance('ABCD','AXCDE'),2)
        self.assertEqual(distance('', '两个'),2)
        self.assertEqual(norm('x^2 − y'), 'x²-y')
        self.assertNotEqual(norm('X'), norm('x'))

    def test_statistics(self):
        self.assertEqual(latency([dict(seconds=i, peak=2**20) for i in range(1,21)]),[10.5,19,1])

    def test_guard(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'Documents').mkdir()
            with patch.object(run,'ROOT',root), self.assertRaises(RuntimeError):
                run.isolated('probe')
            self.assertEqual(list((root/'Documents').iterdir()),[])

    def test_corruption(self):
        with TemporaryDirectory() as temp:
            folder=Path(temp)
            rows=folder/'rows.jsonl'
            rows.write_text((json.dumps(dict(group='cmrc'))+'\n')*100,encoding='utf8')
            run.save(folder/'complete.json',dict(rows=100,sha='wrong'))
            with self.assertRaisesRegex(ValueError,'altered'):
                load_run(folder,'cmrc')

    def test_output_escape(self):
        row=dict(group='tts',file='a',split='dev',errors=1,chars=2,hypothesis='<script>')
        self.assertNotIn('<script>',details([row]))

    @unittest.skipUnless(os.name=='nt','Windows font fixtures')
    def test_course(self):
        with TemporaryDirectory() as temp:
            folder=Path(temp)
            cases=course.generate(folder)
            self.assertEqual(Counter(x['group'] for x in cases),GROUPS['course'])
            self.assertEqual(len({x['id'] for x in cases}),400)
            self.assertEqual(len(list(folder.iterdir())),80)
            self.assertEqual(sum(x['split']=='holdout' for x in cases),80)
            groups={}
            for item in cases:
                for key in item['gold']:
                    self.assertTrue((folder/key.split('#')[0]).is_file())
                    self.assertEqual(groups.setdefault(key,item['split']),item['split'])
            self.assertEqual(len(groups),100)


class EvidenceTests(unittest.TestCase):
    def test_chart_ids_and_ties(self):
        from anchor_qa import chart_facts
        facts, text = chart_facts('表中编号8与3的差值和平均值',
                                  '{"labels":[8,1,3],"values":[-1.5,9,9]}')
        self.assertEqual(facts['max_ids'], [1,3])
        self.assertEqual(facts['differences'], [[8,3,10.5]])
        self.assertIn('算术平均 5.5', text)

    def test_invalid_chart_data(self):
        from anchor_qa import chart_facts
        for labels,values in [([1,1],[1,2]), ([1,2],[3]), ([1,2],[0,True]),
                              ([1,2],[1,float('nan')]),([1,2],[1,'2']), ([],[])]:
            with self.assertRaises(ValueError):
                chart_facts('',json.dumps(dict(labels=labels,values=values)))
        with self.assertRaises(ValueError):
            chart_facts('编号2和3的差值','{"labels":[1,2],"values":[3,5]}')

    def test_question_boundaries(self):
        from anchor_qa import subqueries, interleave
        self.assertEqual(subqueries('分别说明动能和势能的定义。'), ['动能','势能'])
        self.assertEqual(subqueries('水位下降怎么办？另外，温度过高怎么办？'),
                         ['水位下降怎么办？','温度过高怎么办？'])
        for query in ['请比较电压和电流','为什么要换电池？它可以充电吗？','“概念甲”和“概念乙”是什么？',
                      '电流和电压的关系是什么？']:
            self.assertEqual(subqueries(query), [])
        self.assertEqual(interleave([[2,3,4],[2,6]]), [2,3,6,4])

    @staticmethod
    def answer(query,*texts):
        from anchor_qa import prepare
        return prepare(query, dict(hits=[dict(text=t,file='a.txt',page=1) for t in texts]))

    def test_candidate_is_not_support(self):
        from anchor_qa import INSUFFICIENT, messages
        q = '海棠站第二轮的读数偏差百分比是多少？'
        result = self.answer(q,'海棠站第1轮的读数偏差为15%。','雪松站第二轮的读数偏差为7%。')
        self.assertEqual(result['evidence']['status'],'needs_review')
        self.assertIn(INSUFFICIENT, messages(q,result)[0]['content'])
        self.assertEqual(len(result['hits']),2)
        self.assertEqual(result['hits'][1]['source_id'],'S2')
        found = self.answer(q,'海棠站第2轮的读数偏差为6.5％。')
        self.assertEqual(found['evidence']['status'],'unverified')
        self.assertEqual(found['evidence']['checks'][0]['constraint_matches'],['S1'])

    def test_application_and_no_source(self):
        self.assertEqual(self.answer('谁是作者？')['evidence']['status'],'needs_review')
        self.assertEqual(self.answer('第五次才投中概率多少？','几何分布')['evidence']['status'],'unverified')
        self.assertEqual(self.answer('赛车在课件中如何介绍？','帆船运动')['evidence']['status'],'needs_review')
        self.assertEqual(self.answer('“苹果”和“橘子”的区别','苹果','橘子')['evidence']['status'],'unverified')

    def test_chart_check_path_and_fallback(self):
        import anchor_qa
        from types import SimpleNamespace
        from unittest.mock import Mock
        with TemporaryDirectory() as temp:
            batch = Mock(model='test')
            batch.qwen.return_value = '{"series":"single","labels":[1,2],"values":[25,30]}'
            lib = SimpleNamespace(visual=lambda p: True, display=lambda *a: b'page')
            rag_stub = SimpleNamespace(docs=Path(temp),lib=lib)
            page = dict(file='chart.png',page=2,source_id='S1')
            result = dict(check_page=page,warnings=[])
            anchor_qa.inspect_page('表中编号1与2的差值',result,batch,rag_stub)
            self.assertEqual(result['vision']['chart']['differences'],[[1,2,5]])
            self.assertEqual(result['vision']['source_id'],'S1')
            batch.request.assert_not_called()
            for series in ('multiple','unclear',None):
                batch.qwen.return_value=json.dumps(dict(series=series,labels=[1,2],values=[25,30]))
                result=dict(check_page=page,warnings=[],evidence={},hits=[])
                anchor_qa.inspect_page('表中编号1与2的差值',result,batch,rag_stub)
                self.assertEqual(result['evidence']['status'],'needs_review')
                self.assertNotIn('原图机器观察',anchor_qa.messages('差值',result)[1]['content'])
                self.assertEqual(result['vision']['verification'],'ambiguous')
                self.assertNotIn('chart',result['vision'])
                batch.request.assert_not_called()
            batch.qwen.return_value = '{"series":"single","labels":[1,1],"values":[25,30]}'
            batch.request.return_value = dict(choices=[dict(message=dict(content='核图'),finish_reason='stop')])
            result = dict(check_page=page,warnings=[])
            anchor_qa.inspect_page('表中编号1与2的差值',result,batch,rag_stub)
            self.assertNotIn('chart',result['vision'])
            self.assertTrue(result['warnings'])
            self.assertEqual(batch.qwen.call_count,5)
            batch.reset_mock()
            result = dict(check_page=dict(page,file='../external.png'),warnings=[])
            anchor_qa.inspect_page('表中编号1与2的差值',result,batch,rag_stub)
            self.assertNotIn('vision',result)
            batch.qwen.assert_not_called()
            batch.request.assert_not_called()

    def test_field_and_subject(self):
        q='松柏站第1轮的读数偏差百分比是多少？'
        for text in ['松柏站第1轮的出勤率为95%。','松柏站第1轮的读数偏差未知。北站第1轮的读数偏差为6%。']:
            self.assertEqual(self.answer(q,text)['evidence']['status'],'needs_review')
        who='苹果公司的创始人是谁？'
        for body in ['苹果公司的营业额为三亿。','苹果公司的创始人尚未公布。']:
            self.assertEqual(self.answer(who,body)['evidence']['status'],'needs_review')
        for body in ['林海是苹果公司的创始人。','苹果公司的创办人是林海。']:
            self.assertEqual(self.answer(who,body)['evidence']['status'],'unverified')
        self.assertEqual(self.answer('已知总人数和男生人数，男生占比多少？','占比=部分/总体')['evidence']['status'],'unverified')

    def test_three_questions(self):
        from anchor_qa import subqueries
        self.assertEqual(subqueries('请分别说明离心机、天平和气压计的用途。'),['离心机','天平','气压计'])
        self.assertFalse(subqueries('如何测定旋转速度？这会不会造成偏差？如何纠正偏差？'))

    def test_missing_subject_and_distributed_sources(self):
        r = self.answer('电阻在课件中如何介绍？','本章讲电阻')
        self.assertEqual(r['evidence']['status'],'unverified')
        r = self.answer('“氧气”和“氢气”的区别','氧气')
        self.assertEqual(r['evidence']['status'],'needs_review')
        self.assertEqual(len(r['hits']),1)

    def test_assessment_boundaries(self):
        import anchor_qa
        def assess(q, texts, **extra):
            results = dict(hits=[dict(file='demo.txt',page=i,text=t) for i,t in enumerate(texts,1)], **extra)
            return anchor_qa.prepare(q, results)['evidence']
        q = '请定位原文“不得开启”'
        self.assertEqual(assess(q,['紧急状态不得开启'])['direct_sources'], ['S1'])
        self.assertEqual(assess(q,['紧急状态可以开启'])['assessment'], 'insufficient')
        self.assertEqual(assess('为何不得开启？',['不得开启'])['assessment'], 'partial')
        self.assertEqual(assess('图中最大值是多少？',['有一张图'])['assessment'], 'verify_image')
        self.assertEqual(assess(q,['不得开启'],possible_conflicts=[{'type':'否定词'}])['assessment'], 'conflict')
        parts=['请定位原文“不得开启”','请定位原文“电路图”']
        self.assertEqual(assess('请分别查找', ['不得开启'],subqueries=parts)['assessment'], 'partial')


class FusionTests(unittest.TestCase):
    def test_fusion_ignores_zero_lexical_scores(self):
        pools = run.fusion_pools([.3,.9,.6],[0,0,0],2)
        self.assertEqual(pools,dict(fixed=[1,2],rrf=[1,2],union=[1,2]))
        with self.assertRaises(ValueError):
            run.fusion_pools([1],[])

    def test_fusion_reuses_scores(self):
        import sqlite3
        import struct
        from types import SimpleNamespace
        from unittest.mock import Mock
        import numpy as np
        with TemporaryDirectory() as temp, closing(sqlite3.connect(':memory:')) as conn:
            root=Path(temp)
            doc=root/'Documents'
            db=SimpleNamespace(DOCS=doc,open_db=lambda:conn)
            conn.executescript('create table origin(id,path,page); create table vec(id,body,v);')
            for i in range(100):
                conn.execute('insert into origin values(?,?,1)',(i,str(doc/'Eval'/f'{i}.txt')))
                conn.execute('insert into vec values(?,?,?)',(i,f'sample{i}',struct.pack('<f',i/100)))
            score=Mock(side_effect=lambda q,t: float(t=='sample95'))
            rag=SimpleNamespace(terms=str.split,_query_vector=lambda q:np.array([1.0]),_score=score)
            with patch.object(run,'budget'), patch('builtins.print'):
                run.fusion_probe(root,db,rag,[run.case('a','application','sample95',['95.txt#1'])])
            arms=json.loads((root/'rows.jsonl').read_bytes())['arms']
            self.assertEqual(arms['rrf']['scores']['hit1'],1)
            self.assertEqual(score.call_count,arms['union']['pool_size'])
            self.assertTrue((root/'complete.json').is_file())


class RetrievalQuality(unittest.TestCase):
    def test_rank_guards(self):
        import anchor_qa as qa
        ranked=list(range(7))
        dense=[.1,.2,.4,.5,.3,.9,.8]
        lex=[0,0,0,0,1,0,0]
        for q in ('定位原文？','U=IR？','普通词条','“电压”的解释？'):
            self.assertEqual(qa.balance_tail(q,ranked,dense,lex,5),ranked)
        actual=qa.balance_tail('如何改变读数？',ranked,dense,lex,5)
        self.assertEqual(actual[:2],[0,1])
        self.assertIn(4,actual[:5])
        self.assertEqual(sorted(actual),ranked)

    def test_independent_question_ids(self):
        cards=[run.case(f'application-{i:03}','application','q',[str(i)]) for i in range(100)]
        rows=course.independent_probes(cards,'semantic')+course.independent_probes(cards,'transfer')
        self.assertEqual({c['gold'][0] for c in rows},{str(i) for i in range(100)})
        self.assertEqual(len({c['query'] for c in rows}),100)

    def test_unit_boundaries(self):
        from anchor_qa import quantities
        self.assertEqual(quantities('信号频率12兆赫兹，电压0.5毫伏'),{('12','MHz'),('1/2','mV')})
        self.assertEqual(quantities('12 MHz'),quantities('12兆赫'))
        self.assertEqual(quantities('−12毫安'),{('-12','mA')})
        for other in ['120MHz','12mHz','0.12MHz','12MHz/s','-12MHz','12kHz','12MHz2']:
            self.assertFalse(quantities('12MHz') & quantities(other))
        self.assertFalse(quantities('12毫秒') & quantities('12秒'))

    def test_dimensioned_values(self):
        from anchor_qa import quantities
        for a,b in [('12小时','720 min'),('100摄氏度','100°C'),('1kΩ','1e3 欧姆'),
                    ('36 km/h','10米每秒'),('3300mV','3.3伏'),('1微法','1000 nF')]:
            self.assertTrue(quantities(a))
            self.assertEqual(quantities(a),quantities(b))
        self.assertNotEqual(quantities('1千瓦时'),quantities('1千瓦'))
        self.assertNotEqual(quantities('1mΩ'),quantities('1MΩ'))

    def test_repetitions(self):
        from anchor_qa import distinct_pages
        text='工作温度不超过三十摄氏度。额定电流必须严格低于指定安全值。'
        rows=[(i,t,None) for i,t in enumerate([text,text+'\n第 3 页',text.replace('不',''),text+'1'])]
        self.assertEqual(distinct_pages(range(4),rows),[0,2,3,1])

    def test_neighbor_revision_scope_and_overlap(self):
        from anchor_qa import nearby
        from retrieval_evidence import Scope
        import sqlite3
        with TemporaryDirectory() as temp,closing(sqlite3.connect(':memory:')) as db:
            root=Path(temp)
            path=root/'book.pdf'
            path.touch()
            db.executescript('create table origin(path,h,page,part,id);create table vec(id,body);')
            for n in range(1,4):
                db.execute('insert into origin values(?,?,?,?,?)',(str(path),'revision',n,1,n))
                db.execute('insert into vec values(?,?)',(n,str(n)))
            hits=[dict(file='book.pdf',page=2,part=1,text='2')]
            key=lambda _: 'revision'
            # The index stores the original path spelling. Retrieval resolves the scope.
            folder = Scope.resolve(root, '', key).folder
            self.assertEqual([p['page'] for p in nearby(db,root,folder,hits,key)],[1,3])
            self.assertEqual(nearby(db,root,folder/'other',hits,key),[])
            self.assertEqual(nearby(db,root,folder,hits,lambda _: 'changed'),[])
            hits.append(dict(file='book.pdf',page=3,part=1,text='3'))
            self.assertEqual([p['page'] for p in nearby(db,root,folder,hits,key)],[1])


class FormulaAudit(unittest.TestCase):
    def test_notation_is_conservative(self):
        from vision import notation
        self.assertEqual(notation(r'\Delta E=mg\Delta h'),notation('ΔE=mgΔh'))
        self.assertEqual(notation(r'\pi r^{2}'),notation('πr²'))
        self.assertNotEqual(notation(r'\rhogh'),notation('ρgh'))
        self.assertNotEqual(notation('N_0'),notation('N0'))
        self.assertNotEqual(notation('x^20'),notation('x²0'))
        self.assertNotEqual(notation('n!/(k!(n-k)!)!'),notation('n!/(k!(n-k)!)'))


class MultimodalTests(unittest.TestCase):
    def test_formula_check_stays_on_cited_page(self):
        import anchor_qa as qa
        page=dict(file='paper.pdf',page=1,source_id='S1')
        for text,observed,expected in [
            ('已知y=x²','y=x^{2}','machine_only'),
            ('y=x²','y=x_2','conflict'),
            ('y=x²0','y=x^20','conflict'),
            ('y=x_2','y=x_{2}','machine_only'),
            ('x + y=1','y=2','machine_only'),
            ('U=-3.5','U=3.5','conflict'),
            ('y=√2','y=√3','conflict'),
            ('a=1/2','a=1/3','conflict'),
            ('a=1/2','b=1/3','machine_only'),
            ('a=1/2','','unreadable')]:
            r=dict(vision=dict(**page,text=observed),warnings=[],evidence={},
                   hits=[dict(page,page=2,text='y=0'),dict(page,text=text)])
            qa.check_observation(r)
            self.assertEqual(r['vision']['verification'],expected)
            if expected=='conflict':
                self.assertEqual(r['evidence']['assessment'],'conflict')
                self.assertTrue(r['warnings'])

    def test_chart_decode_and_legacy_server(self):
        from unittest.mock import Mock
        import localvision
        import anchor_qa as qa
        detail=dict(prompt=qa.CHART_PROMPT, grammar=qa.CHART_GRAMMAR, schema=qa.CHART_SCHEMA)
        raw='{"series":"multiple"}'
        response=dict(choices=[dict(message=dict(content=raw),finish_reason='stop')])
        for legacy in (False,True):
            batch=localvision.Batch(model='4B',cpu=True)
            batch._ensure_server=Mock()
            batch.request=Mock(side_effect=[RuntimeError('400'),response] if legacy else [response])
            self.assertEqual(batch.qwen(b'image',detail,guard=Mock() if legacy else None),raw)
            calls=batch.request.call_args_list
            self.assertEqual(len(calls),2 if legacy else 1)
            self.assertEqual(calls[0].args[1]['grammar'],qa.CHART_GRAMMAR)
            self.assertNotIn('response_format',calls[0].args[1])
            if legacy:
                self.assertNotIn('grammar',calls[1].args[1])
                self.assertEqual(calls[1].args[1]['response_format']['schema'],qa.CHART_SCHEMA)

    def test_chart_incomplete(self):
        import anchor_qa as qa
        for q in ('表中编号4的值','表中编号1、2、4的值'):
            with self.assertRaises(ValueError):
                qa.chart_facts(q,'{"labels":[1,2],"values":[12,14]}')
        for q in ('多系列图表的最大值','表中编号-1与2的差值','图中两条折线的最大值',
                  '图表中 A、B 两个系列的最大值','图表中左右轴的最小值','双纵轴图中编号1和2的差值',
                  '图中甲乙两组数据的平均值','柱状图中三组数据的平均值','图中编号1与-2的差值'):
            self.assertFalse(qa.chart_query(q))
            with self.assertRaises(ValueError):
                qa.chart_facts(q,'{"labels":[1,2],"values":[3,7]}')
        for q in ('图表中编号10与40的差值','表中编号1、2、3的平均值','折线图的最大值对应的编号','柱状图中编号42的值'):
            self.assertTrue(qa.chart_query(q))

    def test_region_is_not_a_page_review(self):
        import io
        from PIL import Image
        from unittest.mock import MagicMock
        import library3 as lib
        import pages3
        buf=io.BytesIO()
        Image.new('RGB',(400,200),'white').save(buf,'PNG')
        conn=MagicMock()
        with patch.object(lib,'db',return_value=conn), patch.object(lib,'get_unit',return_value={'page':1}), \
                patch.object(lib,'source_path',return_value=Path('test.png')) as path, \
                patch.object(lib,'visual',return_value=True), patch.object(lib.usage3,'record'), \
                patch.object(pages3,'display',return_value=buf.getvalue()):
            for bad in ([0,0,1,2],[0,0,0,1],[0,0,True,1],[0,0,float('nan'),1],[]):
                with self.assertRaises(ValueError):
                    lib.page_image('test',1,bad)
            pic=lib.page_image('test',1,[0,0,.5,.5])
            with Image.open(io.BytesIO(pic.data)) as image:
                self.assertEqual(image.size,(600,300))
            self.assertNotIn('update unit',str(conn.mock_calls))
            path.side_effect=[Path('test.png'),ValueError('changed')]
            with self.assertRaises(ValueError):
                lib.page_image('test',1,[0,0,.5,.5])

    def test_audio_sign_and_window(self):
        import audio_local as a
        import speech
        text='测得值，-3.5 mV。'
        tokens=[(i,i+1,1000+n*100,1100+n*100) for n,i in enumerate([0,1,2,5,7,9,10])]
        entry=(a.signature(text),tokens)
        self.assertEqual(a.phrases(text,1000,2000,entry),[(1000,1300,'测得值，'),(1300,1700,'-3.5 mV。')])
        self.assertEqual(a.phrases(text,1000,1500,entry),[(1000,1500,text)])
        with self.assertRaises(ValueError):
            next(speech.windows(0,5000,900))
        spans=list(speech.windows(0,7200000))
        self.assertEqual((spans[0][0],spans[-1][1]),(0,7200000))
        self.assertTrue(all(i<j<k<l and k-j==900 for (i,k),(j,l) in zip(spans,spans[1:])))

    def test_earlier_slide_requires_terms_units_and_continuity(self):
        import video_align as av
        slide='激光干涉仪条纹间隔 18 毫米'
        query='激光干涉仪的条纹间隔为18毫米。'
        frame=(0,0,'frame',slide,slide,'','')
        def groups(text, extra=()):
            speech=(72000,73000,'asr',text,text,'','')
            return list(av.groups([frame,*extra,speech]))
        self.assertEqual(len(groups(query)),1)
        self.assertIn('待核',av._link(72000,[0,'数值'])[2])
        for bad in ('18厘米','-18毫米','18米','19毫米','18'):
            self.assertFalse(groups(query.replace('18毫米',bad)))
        self.assertFalse(groups(query,[(46000,46000,'frame','','[无正文]','','')]))
        self.assertFalse(av.earlier_slide(query,(0,slide,'存疑'),72000))
        self.assertFalse(av.earlier_slide(query,(0,slide,''),180001))

    def test_broadband_noise_warning(self):
        import audio_local
        import numpy as np
        noise = np.random.default_rng(42).normal(0,.02,64000).astype('<f4')
        tone = (.1*np.sin(np.arange(64000)*.25)).astype('<f4')
        quiet = np.zeros_like(noise)
        self.assertTrue(audio_local.broadband_noise(noise.tobytes()))
        for sample in (quiet, tone, noise[:15000], tone + noise*.1):
            self.assertFalse(audio_local.broadband_noise(sample.tobytes()))

    def test_boundary_retry_requires_both_contexts(self):
        import speech
        left='实验人员记录环境温度。'
        right='记环境温度和压力。'
        proof=json.dumps(['实验人员记录环境温度和压力。'])
        self.assertFalse(speech._shifted_prefix('室内只有一台电脑。','只有一台电脑连上网络。'))
        self.assertEqual(speech._confirmed_shift(left,right,proof),'环境温度')
        for bad in ('[]','bad',json.dumps(['环境温度和压力。']),
                    json.dumps(['实验人员记录记环境温度和压力。']),
                    json.dumps(['实验人员记录环境温度和湿度。'])):
            self.assertFalse(speech._confirmed_shift(left,right,bad))
        for protected in ('不','负','五'):
            self.assertFalse(speech._confirmed_shift(left,protected+right[1:],proof))

    def test_overlap_needs_matching_word_times(self):
        import audio_local, speech, sqlite3
        with closing(sqlite3.connect(':memory:')) as c:
            audio_local.schema(c)
            def replay(offset=0, stale=False, head='实验器材', flag=''):
                rows=[]
                for a,b,s,index,shift in [(0,24000,'准备'+head+'。',2,0),
                                           (23100,47100,head+'，开始实验。',0,offset)]:
                    items=[[j+index,j+index+1,23200+j*100+shift,23300+j*100+shift]
                           for j in range(len(head))]
                    sig='old' if stale else audio_local.signature(s)
                    c.execute('insert or replace into word_time values(?,?,?,?,?,?)',
                              ('test',a,b,sig,'aligned',json.dumps(items)))
                    rows.append((a,b,'asr',s,s,flag,''))
                return speech.compact(rows,connection=c,job='test').count(head)
            self.assertEqual(replay(40),1)
            self.assertEqual(replay(500),2)
            self.assertEqual(replay(stale=True),2)
            self.assertEqual(replay(head='禁止通行'),2)
            self.assertEqual(replay(flag='存疑'),2)

    def test_aligned_repeat_across_blocks_and_clipped_sentences(self):
        import audio_local, speech, sqlite3
        with closing(sqlite3.connect(':memory:')) as c:
            audio_local.schema(c)
            def display(prefix,head,rest,delay=0):
                rows=[]
                for a,b,s,offset,dt in [(0,40000,prefix+head+'。',len(prefix),0),
                                         (39100,63000,head+rest,0,delay)]:
                    items=[[offset+j,offset+j+1,39200+100*j+dt,39300+100*j+dt]
                           for j in range(len(head))]
                    c.execute('insert or replace into word_time values(?,?,?,?,?,?)',
                              ('job',a,b,audio_local.signature(s),'aligned',json.dumps(items)))
                    rows.append((a,b,'asr',s,s,'',''))
                return speech.compact(rows,connection=c,job='job')
            self.assertEqual(display('记录。','将','数据归档。').count('将'),1)
            self.assertEqual(display('记录。','将','数据归档。',90).count('将'),2)
            self.assertEqual(display('记录。','不','要断电。').count('不'),2)
            self.assertEqual(display('记录','结果','及时归档。').count('结果'),2)
            data=display('整理','实验器材','，清点工具。')
            self.assertEqual(data.count('实验器材'),1)
            self.assertIn('语音 清点工具。',data)
            self.assertEqual(len(data.splitlines()),2)

    def test_spoken_measurements_and_title_cache(self):
        import sqlite3, video_align as av
        from anchor_qa import quantities
        for spoken,numeric in [('十五毫安','15mA'),('负三点五毫伏','-3.5mV'),
                               ('两毫米','2mm'),('九十九秒','99s')]:
            self.assertEqual(av.spoken_quantities(spoken),quantities(numeric))
        for unsupported in ('一百二十毫安','十几毫安','三四毫安','第三秒'):
            self.assertFalse(av.spoken_quantities(unsupported))
        title='电流校准时，'
        def events(number):
            line=title+'测量值为'+number+'毫安。'
            return [(0,0,'frame','','电流校准 12 毫安','',''),
                    (0,5000,'asr',line,line,'','')]
        def split(text,*args):
            return [(300,1000,title),(1200,4000,text[len(title):])]
        with closing(sqlite3.connect(':memory:')) as c, patch('audio_local.phrases',side_effect=split):
            av.schema(c)
            key=next(av.groups([events('十二')[0],(300,1000,'phrase:0:0','',title,'','')]))[1]
            c.execute('insert into av_match values(?,?)',(key,json.dumps([0,'术语'])))
            for number in ('12','十二'):
                self.assertIn('量值相符',str(av.resolve(c,events(number))))
            for number in ('15','十五'):
                self.assertFalse(av.resolve(c,events(number)))

    def test_spoken_measurements_keep_existing_cache_signature(self):
        import sqlite3, video_align as av
        frames=[(0,0,'frame','','间隔 18 毫米','',''),
                (3200,3200,'frame','','间隔 29 毫米','','')]
        with closing(sqlite3.connect(':memory:')) as c:
            av.schema(c)
            for n,expected in [('十八',True),('十九',False)]:
                text=f'条纹间隔为{n}毫米。'
                events=frames+[(200,2200,'asr',text,text,'','')]
                _,sig,_,cand=next(av.groups(events))
                self.assertEqual(len(cand),2)
                c.execute('insert into av_match values(?,?)',(sig,json.dumps([0,'术语'])))
                self.assertEqual(bool(av.resolve(c,events)),expected)

    def test_measured_slide_conflicts(self):
        import video_align as av
        def choices(body, flag='', t=0):
            query='放电电流为15毫安'
            return list(av.groups([(t,t,'frame',body,body,flag,''),
                                   (12000,13000,'asr',query,query,'','')]))
        self.assertFalse(choices('放电电流15安培'))
        self.assertTrue(choices('放电电流15mA'))
        self.assertTrue(choices('放电电流15毫安','模糊',11000))
        self.assertFalse(choices('放电电流15毫安','模糊'))

    def test_visual_subject_is_not_transcribed_text(self):
        import video3
        mixed='电压 12 伏\n[视觉主体：电路图]'
        rows=[(0,0,'frame',mixed,mixed,'',''),
              (3000,3000,'frame','','[视觉主体:转动的叶片]','','')]
        out=video3.render_rows(rows,{})
        self.assertIn('电压 12 伏',out['text'])
        self.assertNotIn('电路图',out['text'])
        self.assertEqual([h['time_ms'] for h in out['visual_hints']],[0,3000])
        raw=dict(segments=[dict(start_ms=0,source='frame',text=mixed),
                           dict(start_ms=1,source='asr',text=mixed)])
        video3.annotate_raw(raw)
        self.assertEqual(raw['segments'][0]['text'],mixed)
        self.assertIn('visual_warning',raw['segments'][0])
        self.assertNotIn('visual_warning',raw['segments'][1])

    def test_video_frame_uses_only_verified_exact_cache_hits(self):
        import rag,video3,hashlib,io,sqlite3
        from PIL import Image
        from contextlib import nullcontext
        with TemporaryDirectory() as temp, closing(sqlite3.connect(':memory:')) as c:
            c.row_factory=sqlite3.Row
            root=Path(temp).resolve()
            (root/'lesson.mp4').write_bytes(b'fixture')
            c.execute('create table media_info(path,h,body)')
            video3.schema(c)
            def picture(color):
                dst=io.BytesIO()
                Image.new('RGB',(8,8),color).save(dst,format='PNG')
                return dst.getvalue()
            old,new=picture('red'),picture('blue')
            digest=hashlib.sha256(new).hexdigest()
            with patch.object(rag,'docs',root), patch.object(rag,'key',return_value='h'), \
                    patch.object(rag.lib,'db',return_value=nullcontext(c)), patch.object(video3,'STORE',root), \
                    patch.object(video3.media_v1,'probe',return_value=dict(video=[dict(index=0)],seconds=10)), \
                    patch.object(video3,'displayed_frame',return_value=old) as decode:
                fp=video3.image_path(digest)
                fp.parent.mkdir()
                fp.write_bytes(new)
                c.execute('insert into video_event values(?,?,?,?)',(video3.key('h'),7000,digest,'change'))
                self.assertEqual(rag.video_frame('lesson.mp4',7000).data,new)
                decode.assert_not_called()
                self.assertEqual(rag.video_frame('lesson.mp4',6999).data,old)
                fp.write_bytes(b'bad')
                self.assertEqual(rag.video_frame('lesson.mp4',7000).data,old)
                self.assertEqual(decode.call_count,2)
                with self.assertRaises(ValueError):
                    rag.video_frame('lesson.mp4',10000)

    def test_duplicate_frames(self):
        import video3
        from PIL import Image,ImageDraw
        with TemporaryDirectory() as t:
            p=Path(t)
            im=Image.new('RGB',(512,288),'white')
            draw=ImageDraw.Draw(im)
            draw.rectangle((40,40,200,180),outline='black',width=5)
            im.save(p/'a.png')
            draw.line((60,80,102,80),fill='black',width=2)
            im.save(p/'b.png')
            events=[(0,'a.png'),(8000,'a.png'),(17000,'b.png'),(24000,'b.png'),(32000,'a.png')]
            with patch.object(video3,'image_path',side_effect=lambda x:p/x):
                self.assertEqual(video3.representatives(events),events[::2])
