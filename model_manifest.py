# Destination, bytes, SHA-256 and pinned download URL.
FILES = {
    "asr_gpu": [
        ["ASR-Vulkan/speech-0.20.1.zip", 21354414,
         "a90f76ba7594bdb220557a745602df0082bc1742bcba5fee61fd108233b4ffc9",
         "https://github.com/nyosegawa/speech.cpp/releases/download/v0.20.1/speech-0.20.1-windows-x64-vulkan.zip"],
        ["ASR-Vulkan/Qwen3-ASR-0.6B-Q8_0.gguf", 841502336,
         "416e10c15b4a3d9002bd337d18fc450233fdf68502b6e10d1379d2789838afd0",
         "https://huggingface.co/sakasegawa/Qwen3-ASR-0.6B-GGUF/resolve/e6744a19008a6296a361d58868077101e85d210b/Qwen3-ASR-0.6B-Q8_0.gguf"],
    ],
    "bge": [
        [
            "bge.onnx",
            568479395,
            "2237f770aad5c71bbc1fc2d361a57f9a37400574cc9eff32626f0cdb49234730",
            "https://huggingface.co/onnx-community/bge-m3-ONNX/resolve/25b9af8e87a38eb120cfe87125383677b9cd309e/onnx/model_int8.onnx"
        ],
        [
            "bge.json",
            17082799,
            "249df0778f236f6ece390de0de746838ef25b9d6954b68c2ee71249e0a9d8fd4",
            "https://huggingface.co/onnx-community/bge-m3-ONNX/resolve/25b9af8e87a38eb120cfe87125383677b9cd309e/tokenizer.json"
        ]
    ],
    "rank": [
        [
            "rank.onnx",
            570727094,
            "912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d",
            "https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/resolve/6f5ff65298512715a1e669753bc754d2bc8f367b/onnx/model_int8.onnx"
        ],
        [
            "rank.json",
            17082900,
            "8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3",
            "https://huggingface.co/onnx-community/bge-reranker-v2-m3-ONNX/resolve/6f5ff65298512715a1e669753bc754d2bc8f367b/tokenizer.json"
        ]
    ],
    "qwen9b": [
        [
            "Qwen3.5-9B/Qwen3.5-9B-Q4_K_M.gguf",
            5680522464,
            "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8",
            "https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/resolve/3885219b6810b007914f3a7950a8d1b469d598a5/Qwen3.5-9B-Q4_K_M.gguf"
        ],
        [
            "Qwen3.5-9B/mmproj-F16.gguf",
            918166080,
            "f70dc3509053962b0d0d3ee8a7eacebf5d60aa560cad78254ae8698516ae029f",
            "https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/resolve/3885219b6810b007914f3a7950a8d1b469d598a5/mmproj-F16.gguf"
        ]
    ],
    "qwen4b": [
        [
            "Qwen3.5-4B/Qwen3.5-4B-Q5_K_M.gguf",
            3143656608,
            "8814232b85594dcd46c50e5b8b29324a7efe9e746edbe8a3d1df3d3fce7aad39",
            "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q5_K_M.gguf"
        ],
        [
            "Qwen3.5-4B/mmproj-F16.gguf",
            672423616,
            "cd88edcf8d031894960bb0c9c5b9b7e1fea6ebee02b9f7ce925a00d12891f864",
            "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/mmproj-F16.gguf"
        ]
    ],
    "asr": [
        [
            "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/conv_frontend.onnx",
            44148281,
            "d22dc4423e0940e49884e903d2ea2f7e5567c14fc1aed97e4e26d6b8f208ef9e",
            "https://huggingface.co/csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/resolve/68818b2313fe77bd06f6a7c5068ff3ef59d02b8a/conv_frontend.onnx"
        ],
        [
            "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/decoder.int8.onnx",
            755914231,
            "4f6885be5959ae26af3089d38ee7972c5fafbeeb1cf8d5e76eab6d8b61ca5771",
            "https://huggingface.co/csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/resolve/68818b2313fe77bd06f6a7c5068ff3ef59d02b8a/decoder.int8.onnx"
        ],
        [
            "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/encoder.int8.onnx",
            182491662,
            "60748d3e6744a57c9c91e1b17424a6c2990567e8adceb0783940c03ed98fa9d9",
            "https://huggingface.co/csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/resolve/68818b2313fe77bd06f6a7c5068ff3ef59d02b8a/encoder.int8.onnx"
        ],
        [
            "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/tokenizer/merges.txt",
            1671853,
            "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
            "https://huggingface.co/csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/resolve/68818b2313fe77bd06f6a7c5068ff3ef59d02b8a/tokenizer/merges.txt"
        ],
        [
            "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/tokenizer/tokenizer_config.json",
            12487,
            "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c",
            "https://huggingface.co/csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/resolve/68818b2313fe77bd06f6a7c5068ff3ef59d02b8a/tokenizer/tokenizer_config.json"
        ],
        [
            "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/tokenizer/vocab.json",
            2776833,
            "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
            "https://huggingface.co/csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/resolve/68818b2313fe77bd06f6a7c5068ff3ef59d02b8a/tokenizer/vocab.json"
        ]
    ],
    "vad": [
        [
            "silero-vad/silero_vad.onnx",
            2327524,
            "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3",
            "https://raw.githubusercontent.com/snakers4/silero-vad/v6.2/src/silero_vad/data/silero_vad.onnx"
        ]
    ],
    "llama": [
        [
            "llama.zip",
            31161518,
            "1ead5466700663b7229ec90b5634e68352a88eb206726462352778610ce95f3a",
            "https://github.com/ggml-org/llama.cpp/releases/download/b13683/llama-b13683-bin-win-vulkan-x64.zip"
        ]
    ],
    "ffmpeg": [
        [
            "ffmpeg.zip",
            179890925,
            "9d8b12805b3a937fa7e75cd507d7cc1a788ed84e3009693de4b8fb1e70354662",
            "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-12-23-12-40/ffmpeg-N-130592-g2f9b44c128-win64-lgpl.zip"
        ]
    ]
}
