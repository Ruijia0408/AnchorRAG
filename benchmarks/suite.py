"""Run stages serially. Each stage uses a fresh interpreter and a separate sandbox."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from run import CMRC_SHA, ROOT, save, sha


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--cmrc',type=Path,required=True)
    ap.add_argument('--gpu',action='store_true')
    ap.add_argument('--extract',action='store_true')
    ap.add_argument('--compare',type=Path)
    args=ap.parse_args()
    if (ROOT/'.git').exists() or (ROOT/'Documents').exists():
        raise RuntimeError('Export a clean snapshot first')
    if sha(args.cmrc)!=CMRC_SHA:
        raise ValueError('Unexpected CMRC dev file')
    for key in ('ANCHORRAG_MODELS','BENCH_ENGINE','BENCH_ASR'):
        Path(os.environ[key]).resolve(strict=True)
    base=Path(os.environ['ANCHORRAG_BENCH']).resolve(strict=True)
    if base.is_relative_to(ROOT) or any((p/'.git').exists() or (p/'knowledge.sqlite').exists()
                                        for p in (base,*base.parents)):
        raise RuntimeError('Use an external output folder')
    session=Path(tempfile.mkdtemp(prefix='suite-',dir=base))
    env=dict(os.environ,ANCHORRAG_BENCH=str(session))
    print(session,flush=True)
    gpu=['--gpu'] if args.gpu else []
    stages={'workflow':['workflows.py'],'cmrc':['run.py','cmrc','--cmrc',str(args.cmrc.resolve())],
            'course':['run.py','course'],'media':['media.py'],'vision':['vision.py',*gpu]}
    if args.extract:
        stages['extract']=['vision.py',*gpu,'--extract']
    stages['report']=['report.py','--out',str(session/'report')]
    if args.compare:
        stages['report'].extend(['--compare',str(args.compare.resolve())])
    finished={}
    for name,cmd in stages.items():
        print(name,flush=True)
        subprocess.run([sys.executable,'-X','utf8',str(ROOT/'benchmarks'/cmd[0]),*cmd[1:]],
                       cwd=ROOT,env=env,check=True)
        if name!='report':
            candidates=[p.parent.name for p in session.glob('*/complete.json') if p.parent.name not in finished.values()]
            if len(candidates)!=1:
                raise RuntimeError('Expected one new completed stage')
            finished[name]=candidates[0]
            save(session/'runs.json',finished)
            stages['report'].extend(['--'+name,candidates[0]])
    print(session/'report/report.html')


if __name__=='__main__':
    main()
