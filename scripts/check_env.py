"""Check Python packages, llama.cpp engine, and local models for LocalRAG."""
import importlib, os, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / 'packages'))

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

def check_files(paths):
    return all((ROOT / p).is_file() and (ROOT / p).stat().st_size > 0 for p in paths)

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
                legacy = ROOT / 'V1/asr/Scripts/python.exe'
                py = os.environ.get('LOCALRAG_ASR_PYTHON') or (str(legacy) if legacy.exists() else sys.executable)
                subprocess.run([py, '-c', 'import sherpa_onnx'], check=True, capture_output=True, timeout=20)
            else:
                importlib.import_module(mod)
            print(f'  [OK]   {label}')
        except Exception:
            print(f'  [OPT]  {label} (未安装，不影响文档/PDF/图片功能)')

    print('\n--- 3. 本地推理引擎与模型 ---')
    models = [
        ('必选', 'BGE-M3 语义向量', ['models/bge.onnx', 'models/bge.json'],
         '导出或下载 BAAI/bge-m3 ONNX 模型至 models/bge.onnx 与 models/bge.json'),
        ('必选', 'BGE-reranker-v2-m3 重排', ['models/rank.onnx', 'models/rank.json'],
         '导出或下载 BAAI/bge-reranker-v2-m3 ONNX 模型至 models/rank.onnx 与 models/rank.json'),
        ('推荐', 'llama.cpp 视觉推理引擎 (Vulkan/CUDA)', ['engine/llama-server.exe'],
         '从 https://github.com/ggml-org/llama.cpp/releases 下载 Windows 预编译包解压至 engine/'),
        ('推荐', 'Qwen3.5-9B 视觉模型 (Q4_K_M + mmproj)', [
            'models/Qwen3.5-9B/Qwen3.5-9B-Q4_K_M.gguf',
            'models/Qwen3.5-9B/mmproj-F16.gguf',
        ], '下载 Qwen3.5-9B-Q4_K_M.gguf 与 mmproj-F16.gguf 放至 models/Qwen3.5-9B/'),
        ('可选', 'Silero VAD 语音活动检测', ['models/silero-vad/silero_vad.onnx'],
         '下载 silero_vad.onnx 放至 models/silero-vad/'),
    ]
    missing_models = []
    for level, name, paths, hint in models:
        ok = check_files(paths)
        if not ok and level == '必选':
            missing_models.append(name)
        tag = 'OK  ' if ok else ('MISS' if level == '必选' else 'OPT ')
        print(f'  [{tag}] ({level}) {name}')
        if not ok:
            print(f'          -> {hint}')

    asr_ok = any(
        (d / 'encoder.int8.onnx').is_file() and (d / 'decoder.int8.onnx').is_file()
        for d in (ROOT / 'models').glob('sherpa-onnx-qwen3-asr-*')
    )
    print(f"  [{'OK  ' if asr_ok else 'OPT '}] (可选) Qwen3-ASR 语音转写模型")
    if not asr_ok:
        print('          -> 如需转写本地录音/网课，下载 sherpa-onnx-qwen3-asr-0.6B-int8 解压至 models/')

    ff = all((ROOT / f'engine/{tool}.exe').is_file() or shutil.which(tool)
             for tool in ('ffmpeg', 'ffprobe'))
    print(f"  [{'OK  ' if ff else 'OPT '}] (可选) FFmpeg / FFprobe")
    if not ff:
        print('          -> 如需处理音视频，安装 FFmpeg 并加入 PATH 或将 ffmpeg.exe/ffprobe.exe 放入 engine/')

    if missing_core:
        print('\n[提示] 存在缺失的核心依赖，请运行: pip install -r requirements.txt')
        sys.exit(1)
    if missing_models:
        print('请启动管理中心下载必选模型：' + '、'.join(missing_models))
        sys.exit(2)
    print('\n环境检查完成。纯文本/PDF 检索需 BGE 模型；扫描件/拍照 PPT 需 llama-server + Qwen3.5-9B。')

if __name__ == '__main__':
    main()
