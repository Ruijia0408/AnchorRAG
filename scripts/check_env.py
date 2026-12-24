"""Check Python packages, llama.cpp engine, and local models for LocalRAG."""
import importlib, os, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / 'packages'))

sys.path.insert(0, str(ROOT))
from dbcore import DATA, ENGINE, MODELS
import components

CORE_PKGS = [
    ('mcp.server.mcpserver', 'mcp>=2.3,<3'),
    ('cryptography', 'cryptography'),
    ('pymupdf', 'pymupdf'),
    ('PIL', 'Pillow'),
    ('numpy', 'numpy'),
    ('onnxruntime', 'onnxruntime'),
    ('tokenizers', 'tokenizers'),
    ('rank_bm25', 'rank-bm25'),
    ('tiktoken', 'tiktoken'),
    ('docx', 'python-docx'),
    ('psutil', 'psutil'),
    ('cv2', 'opencv-python-headless'),
]

OPTIONAL_PKGS = [
    ('sherpa_onnx', 'sherpa-onnx (音视频转写)'),
    ('yt_dlp', 'yt-dlp (在线课程下载)'),
]

def main():
    print(f'LocalRAG Root: {ROOT}')
    print(f'Python: {sys.executable} ({sys.version.split()[0]})\n')

    print('--- 1. 核心 Python 依赖 ---')
    missing_core = []
    for mod, pkg in CORE_PKGS:
        try:
            module = importlib.import_module(mod)
            if mod == 'tokenizers' and not hasattr(module.Tokenizer, 'enable_truncation'):
                raise ImportError('需要 tokenizers 0.22.2')
            print(f'  [OK]   {pkg}')
        except Exception:
            print(f'  [MISS] {pkg}')
            missing_core.append(pkg)

    print('\n--- 2. 可选音视频依赖 ---')
    for mod, label in OPTIONAL_PKGS:
        try:
            if mod == 'sherpa_onnx':
                legacy = DATA / 'V1/asr/Scripts/python.exe'
                py = os.environ.get('LOCALRAG_ASR_PYTHON') or (str(legacy) if legacy.exists() else sys.executable)
                subprocess.run([py, '-c', 'import sherpa_onnx'], check=True, capture_output=True, timeout=20)
            else:
                importlib.import_module(mod)
            print(f'  [OK]   {label}')
        except Exception:
            print(f'  [OPT]  {label} (未安装，不影响文档/PDF/图片功能)')

    print('\n--- 3. 本地推理引擎与模型 ---')
    missing_models = []
    print(f'模型：{MODELS} · 引擎：{ENGINE}')
    for key in components.FILES:
        ok = components.installed(key, verify=True)
        required = key in ('bge', 'rank')
        if required and not ok:
            missing_models.append(key)
        print(f"  [{'OK' if ok else 'MISS' if required else 'OPT'}] {key}")

    if missing_core:
        print('\n[提示] 存在缺失的核心依赖，请运行: pip install -r requirements.txt')
        sys.exit(1)
    if missing_models:
        print('请启动管理中心下载必选模型：' + '、'.join(missing_models))
        sys.exit(2)
    print('\n环境检查完成。纯文本/PDF 检索需 BGE 模型；扫描件/拍照 PPT 需 llama-server + Qwen3.5-9B。')

if __name__ == '__main__':
    main()
