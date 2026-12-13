"""PDF 和 CAD 共用的本机视觉推理。模型安装独立于资料处理。"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests


def local_url(url: str) -> str:
    parsed = urlsplit(url)
    if (parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost'}
            or parsed.username is not None or parsed.path.strip('/') or parsed.query or parsed.fragment):
        raise ValueError('只支持本机 Ollama，例如 http://127.0.0.1:11434')
    return f'http://127.0.0.1:{parsed.port or 11434}'


def api(base_url: str, path: str, payload: dict | None = None, timeout: int = 10) -> dict:
    with requests.Session() as session:
        session.trust_env = False
        response = session.request(
            'GET' if payload is None else 'POST', local_url(base_url) + '/api/' + path,
            json=payload, timeout=(3, timeout), allow_redirects=False,
        )
        if response.status_code != 200:
            raise RuntimeError(f'Ollama {path} 返回 {response.status_code}，{response.text[:200]}')
        data = response.json()
        if data.get('error'):
            raise RuntimeError(data['error'])
        return data


def installed_models(base_url: str) -> list[dict]:
    try:
        return api(base_url, 'tags')['models']
    except requests.ConnectionError:
        from setup_ollama import find_ollama_exe

        exe = find_ollama_exe()
        if not exe:
            raise RuntimeError('请先运行 00_安装Ollama并拉取模型.bat') from None
    print('[本地模型] 正在启动 Ollama ...', flush=True)
    subprocess.Popen(
        [exe, 'serve'], env={**os.environ, 'OLLAMA_HOST': local_url(base_url), 'OLLAMA_NO_CLOUD': '1'},
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(15):
        time.sleep(1)
        try:
            return api(base_url, 'tags')['models']
        except requests.ConnectionError:
            continue
    raise RuntimeError(f'Ollama 启动失败，请检查本机服务 {base_url}')


def gpu_bytes(base_url: str, model: str) -> int:
    for item in api(base_url, 'ps')['models']:
        if model in (item.get('model'), item.get('name')):
            used = int(item.get('size_vram') or 0)
            if used > 0:
                return used
    raise RuntimeError(f'{model} 未使用 GPU，已停止蒸馏。请检查 NVIDIA 驱动、可用显存和 ollama ps。')


def resolve_ollama_model(cfg: dict) -> str:
    opts = cfg['ollama']
    url = local_url(opts['base_url'])
    installed = {m['name']: m for m in installed_models(url)}
    for name in [opts['vision_model'], *opts.get('fallback_vision_models', [])]:
        item = installed.get(name)
        if not item or 'cloud' in name.lower() or item.get('remote_host') or item.get('remote_model'):
            continue
        info = api(url, 'show', {'model': name})
        if info.get('remote_host') or info.get('remote_model') or 'vision' not in info.get('capabilities', []):
            continue
        print(f'[本地模型] 加载 {name}，检查 GPU ...', flush=True)
        api(url, 'generate', {'model': name, 'stream': False, 'keep_alive': '10m',
                              'options': {'num_ctx': opts['num_ctx'], 'num_gpu': 999}},
            timeout=opts['request_timeout_sec'])
        used = gpu_bytes(url, name)
        print(f'[GPU] {name} 已使用 {used / 2**30:.2f} GiB 显存', flush=True)
        return name
    raise RuntimeError(f"缺少本地视觉模型 {opts['vision_model']}，请运行 00_安装Ollama并拉取模型.bat。")


def extract_json_object(raw_text: str) -> dict:
    text = re.sub(r'<think>.*?</think>', '', raw_text, flags=re.DOTALL).strip()
    data = json.loads(text[text.index('{'):text.rindex('}') + 1])
    if not isinstance(data, dict) or not data:
        raise ValueError('模型未返回有效的 JSON 对象')
    return data


def call_ollama(base_url: str, model: str, prompt: str, image_path: Path | None,
                timeout_sec: int, num_ctx: int, temperature: float) -> str:
    message = {'role': 'user', 'content': prompt}
    if image_path is not None:
        message['images'] = [base64.b64encode(image_path.read_bytes()).decode('ascii')]
    payload = {
        'model': model, 'messages': [message], 'stream': False, 'format': 'json',
        'keep_alive': '10m', 'think': False,
        'options': {'num_ctx': num_ctx, 'temperature': temperature, 'num_gpu': 999},
    }
    for attempt in range(2):
        try:
            data = api(base_url, 'chat', payload, timeout=timeout_sec)
            gpu_bytes(base_url, model)
            reply = data['message']['content']
            extract_json_object(reply)
            return reply
        except (ValueError, requests.RequestException) as error:
            if attempt:
                raise
            print(f'[重试] 本机模型响应异常，重试一次。{error}', flush=True)
