"""Private Windows CPU fallback for installations without the optional ASR package."""
import importlib.util
import os
import shutil
import sys
import sysconfig
import tempfile
from pathlib import Path
import zipfile

from dbcore import DATA, ENGINE

ABI = f'cp{sys.version_info.major}{sys.version_info.minor}'
TARGET = ENGINE / ('sherpa-2.0.4-' + ABI)
LEGACY = DATA / 'V1/asr/Scripts/python.exe'
WHEELS = {
    "cp312": [
        "sherpa_onnx-2.0.4-cp312-cp312-win_amd64.whl",
        2838263,
        "ede4c032ce527c953138c226e91228ed987c790987b7ac8c11b37da37ef66779",
        "https://files.pythonhosted.org/packages/3a/a0/496e2d83b04c884fe992bcccce93fc586b11769de85df724111fac96cfec/sherpa_onnx-2.0.4-cp312-cp312-win_amd64.whl"
    ],
    "cp313": [
        "sherpa_onnx-2.0.4-cp313-cp313-win_amd64.whl",
        2837009,
        "b2ebde323122c5fc999fc12c86c928366345821b919055b6b46e5d172fea17c8",
        "https://files.pythonhosted.org/packages/2a/75/c07ceae87b318f2dd462fb43914a4311ec2b050897a3708b603a390b724e/sherpa_onnx-2.0.4-cp313-cp313-win_amd64.whl"
    ],
    "cp314": [
        "sherpa_onnx-2.0.4-cp314-cp314-win_amd64.whl",
        2920803,
        "750c9ebaddfb3de27e27dd78385d8a0dea9f8c333f4678e8aa05f959150983f5",
        "https://files.pythonhosted.org/packages/f1/4c/fe3f65b1b81153c3d986c2216cb30830baa1a1ba23546282e54937b5f57b/sherpa_onnx-2.0.4-cp314-cp314-win_amd64.whl"
    ],
    "cp315": [
        "sherpa_onnx-2.0.4-cp315-cp315-win_amd64.whl",
        2919971,
        "94c736abfe28d33497916e24a3dc8695b053a0b7a285cfd704c2d9ec60e72f85",
        "https://files.pythonhosted.org/packages/d6/db/1723d83d0c4884fd76412e4cea05137f0ed0169f5d6952e54f2cb29ee891/sherpa_onnx-2.0.4-cp315-cp315-win_amd64.whl"
    ],
    "py3": [
        "sherpa_onnx_core-2.0.4-py3-none-win_amd64.whl",
        18346926,
        "c4ae7a06bedc35b52f1278c2dbddd5d33758ae0573a11357bcf87577c8502574",
        "https://files.pythonhosted.org/packages/17/1c/c257f40d17c228c627961f7d65fbb2aa4397c7393cb6779b99eeb32f9947/sherpa_onnx_core-2.0.4-py3-none-win_amd64.whl"
    ]
}


def present():
    return (TARGET / 'sherpa_onnx/__init__.py').is_file() and (
        TARGET / 'sherpa_onnx/lib/onnxruntime.dll').is_file() and any(
        (TARGET / 'sherpa_onnx/lib').glob('_sherpa_onnx*.pyd'))


def needed():
    return not (os.environ.get('LOCALRAG_ASR_PYTHON') or LEGACY.is_file() or present()
                or importlib.util.find_spec('sherpa_onnx'))


def activate():
    if present() and not importlib.util.find_spec('sherpa_onnx'):
        sys.path.insert(0, str(TARGET))


def prepare(cancel, report):
    import components
    if not needed():
        return
    if (sysconfig.get_platform() != 'win-amd64' or ABI not in WHEELS
            or sysconfig.get_config_var('Py_GIL_DISABLED')):
        raise ValueError('当前 Python 架构缺少兼容的语音组件')
    ENGINE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ENGINE) as tmp:
        stage = Path(tmp) / 'bin'
        for spec in (WHEELS[ABI], WHEELS['py3']):
            if cancel.is_set():
                raise InterruptedError
            wheel = ENGINE / 'asr-wheels' / spec[0]
            report(spec[0])
            if not components.valid(wheel, spec, True):
                components.fetch(wheel, spec, False, cancel, lambda *_: None)
            with zipfile.ZipFile(wheel) as archive:
                for item in archive.infolist():
                    rel = Path(item.filename)
                    if (item.is_dir() or rel.is_absolute() or '..' in rel.parts
                            or rel.parts[0] != 'sherpa_onnx'):
                        continue
                    dest = stage / rel
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    with archive.open(item) as src, dest.open('wb') as out:
                        shutil.copyfileobj(src, out)
        if cancel.is_set():
            raise InterruptedError
        if not TARGET.exists():
            stage.rename(TARGET)
        else:
            for file in stage.rglob('*'):
                if file.is_file():
                    dest = TARGET / file.relative_to(stage)
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    file.replace(dest)
        if not present():
            raise ValueError('语音组件安装不完整')
