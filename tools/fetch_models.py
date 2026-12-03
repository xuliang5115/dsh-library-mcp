"""Pull the two library models from ModelScope into D:\\models (Windows box).

ModelScope serves Chinese CDN endpoints that are ~10x faster than huggingface
here, and both repos mirror the Hugging Face layout, so a plain file-by-file
copy is enough for transformers.

    & "$env:USERPROFILE\\.conda\\envs\\torch_env\\python.exe" -X utf8 -B tools\\fetch_models.py [--force]
"""
from __future__ import annotations

import argparse
import sys
import time
import urllib.request
import os
from pathlib import Path

DEST = Path(os.environ.get("LIBRARY_MODELS_DIR") or (Path.home() / "models"))
BASE = "https://modelscope.cn/models/{repo}/resolve/master/{path}"

REPOS = {
    "bge-m3": ("BAAI/bge-m3", [
        "config.json", "config_sentence_transformers.json", "configuration.json", "modules.json",
        "sentence_bert_config.json", "special_tokens_map.json", "tokenizer.json",
        "tokenizer_config.json", "sentencepiece.bpe.model", "1_Pooling/config.json",
        "pytorch_model.bin",
    ]),
    "bge-reranker-v2-m3": ("BAAI/bge-reranker-v2-m3", [
        "config.json", "configuration.json", "special_tokens_map.json", "tokenizer.json",
        "tokenizer_config.json", "sentencepiece.bpe.model", "model.safetensors",
    ]),
}


def download(url: str, target: Path) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "library-fetch/1.0"})
    written = 0
    started = time.time()
    with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as handle:
        total = int(response.headers.get("Content-Length") or 0)
        while True:
            chunk = response.read(1024 * 256)
            if not chunk:
                break
            handle.write(chunk)
            written += len(chunk)
            if total and time.time() - started > 2:
                rate = written / max(1e-6, time.time() - started) / 1e6
                sys.stdout.write(f"\r  {target.name}: {written/1e6:6.0f}/{total/1e6:.0f} MB  {rate:5.1f} MB/s")
                sys.stdout.flush()
    partial.replace(target)
    return written


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    for folder, (repo, files) in REPOS.items():
        print(f"== {repo} -> {DEST / folder}")
        for name in files:
            target = DEST / folder / name
            if target.is_file() and not args.force:
                print(f"  {name}: have ({target.stat().st_size/1e6:.1f} MB)")
                continue
            url = BASE.format(repo=repo, path=name)
            try:
                size = download(url, target)
                print(f"\r  {name}: {size/1e6:.1f} MB ok" + " " * 20)
            except Exception as exc:  # noqa: BLE001
                print(f"\r  {name}: FAILED {exc}")
                return 1
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
