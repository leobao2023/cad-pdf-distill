"""Check Ollama installation/service and pull the configured vision model."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def find_ollama_exe() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    default_path = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    if default_path.is_file():
        return str(default_path)
    return None


def main() -> int:
    from local_ollama import installed_models, local_url

    cfg_path = Path(__file__).resolve().parent / "config.json"
    cfg = json.loads(cfg_path.read_text("utf-8"))
    base_url = local_url(cfg["ollama"]["base_url"])
    model = cfg["ollama"]["vision_model"]

    print("=" * 60)
    print("  Ollama 环境检查与视觉模型拉取")
    print("=" * 60)

    ollama_exe = find_ollama_exe()
    if not ollama_exe:
        print("[1/3] 未检测到 Ollama，开始从官网下载安装包（支持断点续传）...")
        installer = Path(os.environ.get("TEMP", ".")) / "OllamaSetup.exe"
        ret = subprocess.call(
            ["curl.exe", "-C", "-", "-L", "-o", str(installer), "https://ollama.com/download/OllamaSetup.exe"]
        )
        if ret != 0 or not installer.is_file():
            print("[错误] 下载中断，请检查网络或开启代理后重新运行。")
            return 1
        print("[2/3] 正在静默安装 Ollama...")
        subprocess.call([str(installer), "/VERYSILENT", "/NORESTART"])
        ollama_exe = find_ollama_exe()
        if not ollama_exe:
            print(f"[提示] 请手动双击完成安装：{installer}")
            return 1
    else:
        print(f"[1/3] 已检测到 Ollama：{ollama_exe}")

    try:
        installed = installed_models(base_url)
    except Exception as error:
        print(f'[错误] {error}')
        return 1

    print(f"[2/3] Ollama 服务运行正常 ({base_url})。")
    if model in {item['name'] for item in installed}:
        print(f'[3/3] 已找到本机视觉模型 {model}')
    else:
        print(f"[3/3] 正在拉取视觉模型 {model}（约 6 GB，支持断点续传）...\n")
        ret = subprocess.call([ollama_exe, "pull", model], env={**os.environ, 'OLLAMA_HOST': base_url})
        if ret != 0:
            print(f"\n[错误] 拉取 {model} 失败，请检查网络后重新运行。")
            return ret

    print("\n" + "=" * 60)
    print(f"  全部就绪！已安装视觉模型：{model}")
    print("  双击【一键蒸馏.bat】开始蒸馏 PDF、DWG 和 DXF。")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
