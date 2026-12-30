"""Optional local-model fact checks on synthetic data. No indexing or downloads."""
from collections import Counter
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fact_review import review
from fact_sources import Evidence
import vision_session

cases=[
('植物叶片通过光合作用合成有机物。','光合作用能帮助叶片制造有机物','supported'),
('在无摩擦条件下，机械能保持不变。','无论是否存在摩擦，机械能都保持不变','missing_condition'),
('元代建立于1271年。','元朝的建立时间是1368年','contradicted'),
('该算法使用队列存储待处理的节点。','这个算法的时间复杂度是线性的','insufficient'),
('需求上升会引起价格上涨。','价格上涨是需求上升的原因','contradicted'),
('The heart pumps blood through the circulatory system.','心脏推动血液在循环系统中流动','supported')]

def run():
    counts = Counter()
    for i, (text, query, expected) in enumerate(cases, 1):
        start = time.monotonic()
        evidence = Evidence(text, dict(file='example.txt', page=i, unit=i, basis='page_text'))
        report = review(query, [evidence], ['benchmark'])
        item = report['items'][0]
        counts['matched' if item['status']==expected else 'mismatched'] += 1
        print(i, expected, item['status'], report['model'], report['cache_hits'],
              round(time.monotonic()-start, 2), report['warnings'], flush=True)
    print(dict(counts))
    return int(bool(counts['mismatched']))


if __name__ == '__main__':
    try:
        raise SystemExit(run())
    finally:
        vision_session.shutdown()
