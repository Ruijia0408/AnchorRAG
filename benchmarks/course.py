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

# Independent wording, mapped by topic order. The questions are never indexed.
SEMANTIC = """
给定端电压和流过导体的电流怎样反求阻值
电器的工作电压和电流怎样换算成瓦数
通过线圈的电流如何决定其磁场里存了多少能量
交流频率升高时电感对电流的阻碍怎样变化
电容经电阻充放电的特征时间取决于什么
两个电阻接在相同的两个节点之间时等效阻值怎么求
金属丝的长度和截面积如何影响其电阻
均匀电场强度如何从极板电势差和板间距得到
线圈匝数和磁通变化率怎样影响感应电动势
运动电荷在磁场里受到的力和运动方向有什么关系
质量一定时合外力和加速度有什么关系
物体提高一定高度时重力势能增加多少
弹簧弹力与伸长量之间的比例关系是什么
恒力在一段时间内对物体的作用累积怎样度量
知道转一圈的时间如何求每秒转过的弧度
小角度振荡时摆长怎样影响单次往返时间
力和速度不在同一方向时如何计算瞬时做功速率
静止的液体在某个深度产生的压强怎么算
怎样由物体质量和它占据的空间求单位体积质量
两种介质的折射率如何决定入射角与折射角
怎样把升温幅度和物质质量换算成吸收热量
理想气体的温度体积物质的量和压强满足什么约束
材料两侧温差与厚度怎样决定导热速率
质量亏损如何换算为释放的能量
怎样从衰变常数反求原子核数目减半所需时间
离散分布中各结果的概率怎样用来求均值
已知一个事件发生怎样更新另一个事件发生的概率
不互斥的两个事件的并集概率怎样计算
给定单位时间平均发生次数如何求该时间内恰有若干次事件的概率
泊松过程中从现在到下一次到达的等待时长服从什么分布
抽取更多独立样本时样本均值的标准差怎样改变
如何从协方差和两个标准差得到线性相关程度
从若干不同元素中不计顺序地选出若干个有多少种方法
相邻两项之差恒定时如何把前若干项加起来
公比绝对值小于一时无穷多个等比项的和是多少
直角三角形的两条直角边和斜边满足什么平方关系
如何用两条边长及其夹角求三角形所占面积
半径已知时如何求圆盘的面积
知道球的半径怎样求整个球面的面积
底面半径和柱高如何决定圆柱的容积
两点纵坐标之差除以横坐标之差能表示什么
怎样用两个向量的模及其夹角求内积
知道原函数如何算上下限之间的定积分
两个可导函数相乘后如何对乘积求导
以自然常数为底的对数函数的导函数是什么
怎样用溶质物质的量和溶液体积表示浓度
加水前后溶液的浓度和体积满足什么守恒关系
溶质质量除以溶液总质量表示什么
有噪声条件下带宽和信噪比确定的最大信息速率是多少
数据长度和链路速率怎样决定发送一帧需要多久
""".strip().splitlines()


def independent_probes(cases, group):
    cards = {int(c['id'].split('-')[1]):c for c in cases if c['group']=='application'}
    questions,offset = {'semantic':(SEMANTIC,0),'transfer':(TRANSFER,1)}[group]
    if len(questions)!=50 or len(set(questions))!=50:
        raise ValueError('Invalid independent probes')
    return [case(f'{group}-{n:03}', group, q+'？', cards[n]['gold'], split=cards[n]['split'])
            for i,q in enumerate(questions) for n in [2*i+offset]]

TRANSFER = """
两台取暖器用相同的电流通电一分钟，发热量之比怎么由电阻算出
相机闪光前电容两端电压降低一半，剩下的能量是原来的多少
音箱里串入电容后哪些频率的信号更难通过
无线充电装置用线圈和电容搭配，最大响应出现在哪个频率
电磁铁的绕组接直流电源后电流建立的快慢与哪些参数有关
三段不同阻值的电热丝首尾相接，万用表从两端测到的阻值怎么算
真空中两颗带电小球距离变成三倍，相斥作用怎样变化
矩形线圈在均匀磁场里转动一周，穿过线圈的磁场量怎样随角度变化
扬声器里有电流的导线垂直放在磁隙中，推动纸盆的力有多大
把交流市电降到安全低电压，原副边各绕多少圈才合适
同一辆车的速度降到原来三分之一，刹车要消耗的运动能量还剩多少
把发射器的弹簧压缩距离增大三倍，最多能多储存多少机械能
货车和轿车相向行驶，质量和速度都知道，怎样比较碰撞前各自的运动量
卫星绕地球做匀速圆周运动，指向中心的加速度怎么由轨道大小和速度得到
两颗行星之间距离翻倍后，引力是原来的多少倍
水平弹簧上挂的物体质量增加到四倍，振动一次要用原来几倍时间
同一个人换上细高跟鞋，地板单位面积承受的力为什么会变大
救生圈在水中排开一定体积的水，水对它向上的托力如何求
水面相邻波峰的间距与每秒经过岸边的波峰数已知，波向前移动有多快
投影仪镜头焦距不变，物体放置距离改变后屏幕应该移到哪里
一千克零度冰完全熔化为零度水需要吸收多少能量
给定锅炉与冷凝器绝对温度，理想热机能达到的效率上限是多少
红光和蓝光的频率已知，一个光量子分别携带多少能量
核素样品开始有若干个核，已知衰变常数，若干秒后预计还剩多少
电子的动量测出来以后，它表现出的波动尺度如何计算
一批零件长度的均值已知，各次测量与均值之差的平方平均能描述什么
两块芯片各自失效率已知且互不影响，同时失效的概率是多少
每个种子发芽的机会相同且互不影响，一包种子恰有六粒发芽的概率怎么算
每次抽奖都独立且中奖概率不变，首次中奖发生在第八次的机会有多大
两张试卷的平均分和标准差不同，怎么把分数变成可直接比较的相对位置
两组数据分别减掉各自均值再逐项相乘求平均，是在计算哪种共同波动指标
五个人里挑三人依次担任三个不同职位，一共能排出多少种方案
工人第一天完成二十件，往后每天比前一天多做三件，第十二天完成几件
培养皿中的菌落每小时变为原来的三倍，知道初始数量如何推到第七小时
一个二次方程还没求根，怎样只用三个系数判断实根有几个
测绘时从同一点测得两条路径的长度和所夹角度，两终点间距离怎么算
跑道为半径已知的正圆，沿着边缘跑一圈有多长
一个球形储气罐给出内径，最多能容纳多少立方米气体
圆锥形漏斗的底面半径和高度已知，装满时可以容纳多少液体
地图上两处位置都有平面直角坐标，如何求它们之间的直线距离
已知居民楼坐标和笔直公路的一般式方程，如何求楼到路的最短距离
一个二乘二矩阵主对角线乘积减去副对角线乘积是什么量
路程等于时间的五次幂，怎样得到瞬时速度函数
气压随高度变化，高度随时间变化，如何由两段变化率算出气压对时间的导数
某个量恰好等于自然常数的自变量次幂，它的瞬时增长率是什么
天平称出一份纯物质的克数，又知道每摩尔有多少克，样品里有几摩尔
实验得到水溶液中氢离子浓度，怎样把它表示成常用的酸碱性数值
离散信源每个符号出现的概率已知，平均每个符号包含多少比特信息
一段录音中最高频率是八千赫兹，为避免混叠每秒至少要采多少次
光缆长度和光在其中的速度已知，一个信号从这头到那头需要多长时间
""".strip().splitlines()
