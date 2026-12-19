# -*- coding: utf-8 -*-
"""
蒸馏工具检测与一键安装模块：
  - Ollama 引擎（必需）
  - 视觉模型 qwen3-vl:8b-instruct 等（必需）
  - ODA File Converter DWG→DXF 转换器（必需）
  - Obsidian 知识库软件（推荐）
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable

import requests

OLLAMA_SETUP_URL = "https://ollama.com/download/OllamaSetup.exe"
ODA_MSI_URL = "https://www.opendesign.com/guestfiles/get?filename=ODAFileConverter_QT6_vc16_amd64dll.msi"
OBSIDIAN_DOWNLOAD_URL = "https://obsidian.md/download"

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\([A-Z]|\x1b\].*?\x07")
LogFn = Callable[[str], None]


def default_config(app_dir: Path) -> dict[str, Any]:
    """返回完整的默认配置，避免 config.json 缺失或字段不全。"""
    return {
        "workspace_root": str(app_dir),
        "input_dir": str(app_dir / "01_待蒸馏文件"),
        "parsed_dir": str(app_dir / "02_解析中间产物"),
        "archived_pdf_dir": str(app_dir / "03_已归档PDF"),
        "obsidian_vault": r"D:\你的Obsidian知识库",
        "domains": {
            "planning": {
                "label": "规划与建筑方案",
                "source_prefix": "规划方案_",
                "articles_subdir": "raw/articles/规划与建筑方案",
                "assets_subdir": "raw/assets/规划与建筑方案",
                "playbook_dir": "wiki/design/规划与建筑方案规范库",
                "case_index_file": "04_标杆规划方案索引.md",
            },
            "interior": {
                "label": "室内设计方案",
                "source_prefix": "室内方案_",
                "articles_subdir": "raw/articles/室内设计方案",
                "assets_subdir": "raw/assets/室内设计方案",
                "playbook_dir": "wiki/design/室内设计实战规范库",
                "case_index_file": "04_标杆方案索引.md",
            },
        },
        "obsidian_sources_subdir": "wiki/sources",
        "ollama": {
            "base_url": "http://127.0.0.1:11434",
            "vision_model": "qwen3-vl:8b-instruct",
            "fallback_vision_models": ["qwen3-vl:8b", "qwen2.5vl:7b", "qwen3-vl:4b"],
            "request_timeout_sec": 240,
            "num_ctx": 8192,
            "temperature": 0.2,
        },
        "cad": {
            "oda_exe": "auto",
            "oda_output_version": "ACAD2018",
            "unit": "auto",
            "min_polyline_area_m2": 1.0,
            "preview_dpi": 180,
        },
        "pdf_render": {
            "render_dpi": 160,
            "vlm_max_edge": 1600,
            "obsidian_img_max_edge": 1800,
            "obsidian_jpg_quality": 85,
            "extract_embedded_min_px": 500,
        },
    }


def merge_config(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """递归合并配置字典。"""
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge_config(out[k], v)
        else:
            out[k] = v
    return out


def find_obsidian_exe() -> str | None:
    """检测本机 Obsidian 可执行文件。"""
    found = shutil.which("obsidian")
    if found:
        return found
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = [
        local_app / "Programs" / "obsidian" / "Obsidian.exe",
        local_app / "Obsidian" / "Obsidian.exe",
        Path(r"C:\Program Files\Obsidian\Obsidian.exe"),
        Path(r"C:\Program Files (x86)\Obsidian\Obsidian.exe"),
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def _match_vision_model(installed_names: set[str], candidates: list[str]) -> str | None:
    for cand in candidates:
        if cand in installed_names:
            return cand
        if ":" not in cand:
            for name in installed_names:
                if name.split(":")[0] == cand:
                    return name
    return None


def check_all_tools(cfg: dict[str, Any], start_ollama: bool = True) -> dict[str, Any]:
    """检测所有工具就绪状态。"""
    from distill_cad import find_oda
    from local_ollama import api, installed_models, local_url
    from setup_ollama import find_ollama_exe

    ollama_exe = find_ollama_exe()
    ollama_ok = bool(ollama_exe)

    ollama_cfg = cfg.get("ollama", {})
    base_url = local_url(ollama_cfg.get("base_url", "http://127.0.0.1:11434"))
    target_model = ollama_cfg.get("vision_model", "qwen3-vl:8b-instruct")
    fallbacks = ollama_cfg.get("fallback_vision_models", ["qwen3-vl:8b", "qwen2.5vl:7b", "qwen3-vl:4b"])
    model_ok = False
    matched_model: str | None = None
    model_error: str | None = None

    if ollama_ok:
        try:
            try:
                models = api(base_url, "tags", timeout=3).get("models", [])
            except requests.ConnectionError:
                if start_ollama:
                    models = installed_models(base_url)
                else:
                    raise
            names = {m.get("name", "") for m in models if m.get("name")}
            matched_model = _match_vision_model(names, [target_model, *fallbacks])
            model_ok = bool(matched_model)
            if not model_ok:
                model_error = f"未检测到视觉模型 {target_model}"
        except Exception as ex:
            model_error = str(ex)
    else:
        model_error = "请先安装 Ollama 引擎"

    oda_path = find_oda(cfg.get("cad", {}))
    oda_ok = bool(oda_path)

    obs_path = find_obsidian_exe()
    obs_ok = bool(obs_path)

    return {
        "ollama": {"ok": ollama_ok, "path": ollama_exe, "required": True},
        "model": {
            "ok": model_ok,
            "name": matched_model,
            "target": target_model,
            "required": True,
            "error": model_error,
        },
        "oda": {"ok": oda_ok, "path": str(oda_path) if oda_path else None, "required": True},
        "obsidian": {"ok": obs_ok, "path": obs_path, "required": False},
        "all_required_ok": ollama_ok and model_ok and oda_ok,
    }


def _download_file(url: str, dest: Path, log_cb: LogFn, label: str) -> bool:
    """支持断点续传的文件下载（保留系统代理环境变量）。"""
    part = dest.with_suffix(dest.suffix + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    downloaded = part.stat().st_size if part.is_file() else 0
    headers: dict[str, str] = {}
    if downloaded > 0:
        headers["Range"] = f"bytes={downloaded}-"
        log_cb(f"[下载] 发现未完成的 {label} 缓存（{downloaded / 1024 / 1024:.1f} MB），继续断点续传...\n")
    else:
        log_cb(f"[下载] 开始下载 {label}...\n")

    try:
        with requests.get(url, headers=headers, stream=True, timeout=(15, 60)) as resp:
            if resp.status_code == 416 and part.is_file():
                part.replace(dest)
                log_cb(f"[下载] {label} 已完成。\n")
                return True
            if resp.status_code == 200 and downloaded > 0:
                downloaded = 0
                mode = "wb"
            elif resp.status_code == 206:
                mode = "ab"
            elif resp.status_code == 200:
                mode = "wb"
            else:
                log_cb(f"[错误] 下载 {label} 失败，HTTP {resp.status_code}\n")
                return False

            content_len = int(resp.headers.get("Content-Length") or 0)
            total = downloaded + content_len if content_len > 0 else 0
            last_log_t = time.monotonic()
            last_pct = -5

            with open(part, mode) as f:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    f.write(chunk)
                    downloaded += len(chunk)
                    now = time.monotonic()
                    if total > 0:
                        pct = int(downloaded * 100 / total)
                        if pct >= last_pct + 5 or now - last_log_t >= 2.0:
                            log_cb(
                                f"  ↳ {label}：{pct}% ({downloaded / 1024 / 1024:.1f} / {total / 1024 / 1024:.1f} MB)\n"
                            )
                            last_pct = pct
                            last_log_t = now
                    elif now - last_log_t >= 2.0:
                        log_cb(f"  ↳ {label}：已下载 {downloaded / 1024 / 1024:.1f} MB\n")
                        last_log_t = now

        part.replace(dest)
        log_cb(f"[下载] {label} 下载完成：{dest}\n")
        return True
    except Exception as ex:
        log_cb(f"[错误] 下载 {label} 中断：{ex}\n")
        return False


def install_ollama(log_cb: LogFn) -> bool:
    """下载并静默安装 Ollama。"""
    from setup_ollama import find_ollama_exe

    existing = find_ollama_exe()
    if existing:
        log_cb(f"[跳过] 已检测到 Ollama：{existing}\n")
        return True

    installer = Path(os.environ.get("TEMP", ".")) / "OllamaSetup.exe"
    if not _download_file(OLLAMA_SETUP_URL, installer, log_cb, "Ollama 安装包"):
        return False

    log_cb("[安装] 正在静默安装 Ollama，请稍候...\n")
    try:
        res = subprocess.run([str(installer), "/VERYSILENT", "/NORESTART"], check=False)
        log_cb(f"[安装] 安装程序退出码：{res.returncode}\n")
    except Exception as ex:
        log_cb(f"[错误] 启动 Ollama 安装程序失败：{ex}\n")
        return False

    exe = find_ollama_exe()
    if exe:
        log_cb(f"[成功] Ollama 已安装：{exe}\n")
        return True

    log_cb(f"[提示] 未能自动检测到 Ollama，请尝试手动双击安装：{installer}\n")
    return False


def pull_vision_model(cfg: dict[str, Any], log_cb: LogFn) -> bool:
    """启动 Ollama 服务并拉取配置的视觉模型。"""
    from local_ollama import installed_models, local_url
    from setup_ollama import find_ollama_exe

    ollama_exe = find_ollama_exe()
    if not ollama_exe:
        log_cb("[错误] 未检测到 Ollama，请先安装 Ollama 引擎。\n")
        return False

    ollama_cfg = cfg.get("ollama", {})
    base_url = local_url(ollama_cfg.get("base_url", "http://127.0.0.1:11434"))
    model = ollama_cfg.get("vision_model", "qwen3-vl:8b-instruct")

    try:
        models = installed_models(base_url)
        names = {m.get("name", "") for m in models if m.get("name")}
        if model in names:
            log_cb(f"[跳过] 本机已存在视觉模型：{model}\n")
            return True
    except Exception as ex:
        log_cb(f"[错误] 无法启动或连接 Ollama 服务：{ex}\n")
        return False

    log_cb(f"[模型] 正在拉取视觉模型 {model}（约 6 GB，支持断点续传）...\n")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = {**os.environ, "OLLAMA_HOST": base_url}

    try:
        proc = subprocess.Popen(
            [ollama_exe, "pull", model],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=creationflags,
        )
    except Exception as ex:
        log_cb(f"[错误] 启动 ollama pull 失败：{ex}\n")
        return False

    saw_tun_error = False
    last_emit = 0.0
    last_line = ""
    buf = ""

    assert proc.stdout is not None
    while True:
        chunk = proc.stdout.read(256)
        if not chunk:
            break
        text = chunk.decode("utf-8", errors="replace")
        buf += text
        parts = re.split(r"[\r\n]+", buf)
        buf = parts.pop()
        for raw_line in parts:
            clean = _ANSI_RE.sub("", raw_line).strip()
            if not clean:
                continue
            if "198.18." in clean or "redirect target not allowed" in clean.lower():
                saw_tun_error = True
            now = time.monotonic()
            is_progress = ("%" in clean or "pulling " in clean) and "error" not in clean.lower()
            if is_progress:
                if now - last_emit >= 1.0 and clean != last_line:
                    log_cb(f"  {clean}\n")
                    last_emit = now
                    last_line = clean
            else:
                if clean != last_line:
                    log_cb(f"  {clean}\n")
                    last_emit = now
                    last_line = clean

    if buf.strip():
        clean = _ANSI_RE.sub("", buf).strip()
        if clean:
            if "198.18." in clean or "redirect target not allowed" in clean.lower():
                saw_tun_error = True
            log_cb(f"  {clean}\n")

    rc = proc.wait()
    if rc == 0:
        log_cb(f"[成功] 视觉模型 {model} 已就绪！\n")
        return True

    log_cb(f"[错误] 拉取 {model} 失败（退出码 {rc}）。\n")
    if saw_tun_error:
        log_cb("[提示] 检测到代理 TUN/Fake-IP 虚拟网卡拦截，请关闭代理的 TUN 模式后重试。\n")
    return False


def install_oda(app_dir: Path, cfg: dict[str, Any], log_cb: LogFn) -> bool:
    """安装 ODA File Converter（优先使用本地 tools/ODAFileConverter_x64.msi）。"""
    from distill_cad import find_oda

    existing = find_oda(cfg.get("cad", {}))
    if existing:
        log_cb(f"[跳过] 已检测到 ODA File Converter：{existing}\n")
        return True

    local_msi = app_dir / "tools" / "ODAFileConverter_x64.msi"
    if local_msi.is_file():
        msi_path = local_msi
        log_cb(f"[安装] 发现本地安装包：{msi_path}\n")
    else:
        msi_path = Path(os.environ.get("TEMP", ".")) / "ODAFileConverter_x64.msi"
        if not _download_file(ODA_MSI_URL, msi_path, log_cb, "ODA File Converter 安装包"):
            return False

    log_cb("[安装] 正在启动 ODA File Converter 安装向导（如弹出 UAC 请点“是”）...\n")
    try:
        res = subprocess.run(["msiexec.exe", "/i", str(msi_path), "/passive", "/norestart"], check=False)
        log_cb(f"[安装] msiexec 退出码：{res.returncode}\n")
    except Exception as ex:
        log_cb(f"[错误] 启动 ODA 安装程序失败：{ex}\n")
        return False

    found = find_oda(cfg.get("cad", {}))
    if found:
        log_cb(f"[成功] ODA File Converter 已安装：{found}\n")
        return True

    log_cb("[提示] 安装完成后仍未检测到 ODA File Converter，请确认安装成功或点「重新检测」。\n")
    return False


def open_obsidian_download(log_cb: LogFn) -> None:
    """打开 Obsidian 官方下载页。"""
    webbrowser.open(OBSIDIAN_DOWNLOAD_URL)
    log_cb(f"[提示] 已打开 Obsidian 下载页：{OBSIDIAN_DOWNLOAD_URL}\n")
    log_cb("[提示] 安装完成后请点击上方「重新检测」。\n")


def install_all_missing(app_dir: Path, cfg: dict[str, Any], log_cb: LogFn) -> bool:
    """按顺序一键安装所有缺失的必需工具（Ollama → 视觉模型 → ODA）。"""
    log_cb("=" * 48 + "\n")
    log_cb("  一键检测与安装必需蒸馏工具\n")
    log_cb("=" * 48 + "\n")

    status = check_all_tools(cfg, start_ollama=True)
    if not status["ollama"]["ok"]:
        if not install_ollama(log_cb):
            return False
    else:
        log_cb(f"[已就绪] Ollama：{status['ollama']['path']}\n")

    # 刷新模型状态
    status = check_all_tools(cfg, start_ollama=True)
    if not status["model"]["ok"]:
        if not pull_vision_model(cfg, log_cb):
            return False
    else:
        log_cb(f"[已就绪] 视觉模型：{status['model']['name']}\n")

    if not status["oda"]["ok"]:
        if not install_oda(app_dir, cfg, log_cb):
            return False
    else:
        log_cb(f"[已就绪] ODA 转换器：{status['oda']['path']}\n")

    final_status = check_all_tools(cfg, start_ollama=True)
    if final_status["all_required_ok"]:
        log_cb("\n[全部就绪] 所有必需工具均已安装，下方蒸馏功能已解锁！\n")
        return True
    log_cb("\n[未完成] 仍有必需工具未就绪，请查看上方日志提示。\n")
    return False
