"""Exercise the real index and models without touching the user's library."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def check(models):
    with tempfile.TemporaryDirectory(prefix='AnchorRAG-') as data:
        result = subprocess.run(
            [sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve())],
            env=dict(os.environ, ANCHORRAG_DATA=data, ANCHORRAG_MODELS=str(models)),
            capture_output=True, encoding='utf8', errors='replace', timeout=180,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode:
            raise ValueError('E_PROBE 检索自检失败：' + (result.stderr.strip()[-350:] or str(result.returncode)))
        return result.stdout.strip()


if __name__ == '__main__':
    from dbcore import DOCS, DB_PATH
    import rag
    if DB_PATH.exists() or any(DOCS.iterdir()) or not Path(os.environ['ANCHORRAG_DATA']).name.startswith('AnchorRAG-'):
        raise RuntimeError('请通过管理中心运行自检')
    query = '水在标准大气压下的沸点是多少？'
    samples = ['标准大气压下，水的沸点是 100 摄氏度。', '光合作用将光能转化为化学能。']
    for i, body in enumerate(samples):
        (DOCS / f'示例{i}.txt').write_text(body, encoding='utf8')
    a, b = rag.rank_batch(query, samples)
    if a <= b or rag.vector(query).shape != (1024,):
        raise ValueError('模型输出异常')
    result = rag.search_index(query, refresh=True, text_only=True, batch_rank=True)
    if not result['hits'] or result['hits'][0]['file'] != '示例0.txt' or result['warnings']:
        raise ValueError(str(result['warnings']) or '示例未命中')
    print(query, result['hits'][0]['text'])
