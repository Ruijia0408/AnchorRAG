"""Original course cards. Never reads any user document."""
from pathlib import Path
import os
import re
from run import case


def topics():
    rows = [line.split('|') for line in Path(__file__).with_name('topics.tsv').read_text('utf8').splitlines()]
    if len(rows) != 100 or any(len(r) != 4 for r in rows):
        raise ValueError('Invalid topic file')
    return rows


ABSENT = '莫扎特出生地 唐朝长安人口 南美洲面积 珠穆朗玛峰海拔 唐诗作者 恐龙灭绝年代 细胞有丝分裂阶段 线粒体功能 南极常驻人口 马里亚纳海沟深度 明朝首都迁移年份 巴西官方语言 北宋开国皇帝 川菜代表菜品 云南省会 长江源头 哈姆雷特作者 水稻原产地 明代科举流程 两栖动物呼吸器官 汉字甲骨文年代 雅典奥运会开幕日期 北极熊日常食物 咖啡豆烘焙温度 红楼梦回目数'.split()


def generate(folder):
    import docx
    import pymupdf as fitz
    rows = topics()
    refs, cases, pdfs = {}, [], {}
    for i, (title, equation, explanation, problem) in enumerate(rows):
        # Distribute across formats independently of prompts. Never include the question.
        body = f'{title}。{explanation}。关系式 {equation}'
        kind = ('txt','md','docx','pdf')[i % 4]
        page = 1
        path = folder / f'card{i:03}.{kind}'
        if kind == 'docx':
            doc = docx.Document()
            doc.add_paragraph(title + '。' + explanation + '。')
            doc.add_table(rows=1,cols=1).cell(0,0).text = '关系式 ' + equation
            doc.save(path)
        elif kind == 'pdf':
            path = folder / f'group{i//20}.pdf'
            if path not in pdfs:
                pdfs[path] = fitz.open()
            paper = pdfs[path]
            sheet = paper.new_page()
            page = len(paper)
            for j, text in enumerate((title+'。', explanation+'。', '关系式')):
                sheet.insert_text((36,70+j*44),text,fontname='china-s',fontsize=13)
            font = Path(os.environ['WINDIR'])/'Fonts'/'arial.ttf'
            x = 86
            for part in re.findall(r'[^-]+|-', equation):
                opts = dict(fontname='helv') if part == '-' else dict(fontfile=str(font),fontname='MathArial')
                sheet.insert_text((x,158),part,fontsize=13,**opts)
                face = fitz.Font('helv') if part == '-' else fitz.Font(fontfile=str(font))
                x += face.text_length(part,fontsize=13)
        else:
            path.write_text(body, encoding='utf8')
        refs[i] = f'{path.name}#{page}'
    for path, paper in pdfs.items():
        paper.subset_fonts()
        paper.save(path,garbage=4,deflate=True)
        paper.close()
        with fitz.open(path) as check:
            for page in check:
                idx = next(i for i,ref in refs.items() if ref==f'{path.name}#{page.number+1}')
                native = page.get_text()
                if any(x not in native for x in rows[idx][:3]):
                    raise ValueError(f'Generated PDF text mismatch at {idx}')
    split = lambda i: 'holdout' if i % 5 == 0 else 'dev'
    for i, (title, eq, desc, problem) in enumerate(rows):
        gold = [refs[i]]
        for group, query in [('literal', desc[:14]), ('application', problem+'？'),
                             ('formula', f'请定位使用 {eq} 的知识点及其物理或数学含义')]:
            cases.append(case(f'{group}-{i:03}', group, query, gold,
                              [eq] if group == 'formula' else [title], split(i)))
    for i in range(50):
        j = i+50
        a, b = rows[i], rows[j]
        if i % 2:
            query = f'需要两条独立依据。{a[3]}？另外，{b[3]}？'
        else:
            query = f'请分别查出{a[0]}与{b[0]}的关系式，并列出对应依据。'
        cases.append(case(f'pair-{i:02}', 'cross', query, [refs[i],refs[j]], split=split(i)))
    for i, x in enumerate(ABSENT):
        cases.append(case(f'outside-{i}', 'outside', f'{x}在资料里是怎么介绍的？', [], split=split(i)))
        cases.append(case(f'near-{i}', 'missing', f'{rows[i][0]}课堂实验记录中，第三组实测的误差百分比是多少？',
                          [], split=split(i)))
    return cases


def contrast(folder, cases):
    """Fresh pairings plus nearly identical supported and unsupported questions."""
    cards = {int(c['id'].split('-')[1]):c for c in cases if c['group']=='application'}
    probes = []
    for i, name in enumerate('松柏 流云 清溪 金泉 绿洲 海风 橡木 北岭 南湖 梅花'.split()):
        a, b = cards[3*i+2], cards[91-2*i]
        probes.append(case(f'double-{i}', 'fresh_pairs', a['query']+'还有，'+b['query'], a['gold']+b['gold']))
        file = f'log{i}.txt'
        label = f'{name}站'
        (folder/file).write_text(f'{label}传感器校验。第{i+1}轮的读数偏差为{12+i}%。', encoding='utf8')
        for known,round_no in [(True,i+1),(False,(i+1)%10+1)]:
            q = f'{label}第{round_no}轮的读数偏差百分比是多少？'
            probes.append(case(f'round-{i}-{known}', 'recorded' if known else 'unrecorded',
                               q, [file+'#1'] if known else [], [f'{12+i}%'] if known else []))
    return probes
