"""资料蒸馏的统一入口。允许混放文件和整套图纸目录。"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import Counter
from ctypes import wintypes
from pathlib import Path

from filelock import FileLock, Timeout

from local_ollama import resolve_ollama_model

SCRIPT_DIR = Path(__file__).resolve().parent
SUPPORTED = {'.pdf', '.dwg', '.dxf'}


def collect(paths: list[Path], extensions: set[str]) -> list[Path]:
    files = set()
    for path in paths:
        if path.is_dir():
            files.update(p.resolve() for p in path.rglob('*') if p.suffix.lower() in extensions and p.is_file())
        elif path.is_file() and path.suffix.lower() in extensions:
            files.add(path.resolve())
        else:
            raise ValueError(f'请检查文件路径和格式 {path}')
    return sorted(files)


def project_name(path: Path, inbox: Path) -> str:
    name = re.sub(r'[\\/:*?"<>|#^\[\]]', '_', path.stem).strip(' .') or '未命名'
    # 保留收件目录下原来的 PDF 名称。嵌套路径和 CAD 扩展名参与标识，避免同名覆盖。
    if path.parent != inbox or path.suffix.lower() != '.pdf' or name != path.stem or len(name) > 110:
        key = path.relative_to(inbox) if path.is_relative_to(inbox) else path
        suffix = hashlib.sha256(key.as_posix().casefold().encode()).hexdigest()[:10]
        name = f'{name[:110]}_{suffix}'
    return name


def prompt_batch(files: list[Path]) -> str:
    counts = Counter(p.suffix[1:].upper() for p in files)
    print('支持 PDF、DWG、DXF。本次将处理 ' + '、'.join(f'{kind} {n} 份' for kind, n in sorted(counts.items())))
    while True:
        name = ' '.join(input('请输入本次蒸馏的名称（例如 图集），按回车开始：').split())
        if not name:
            print('名称不能为空。按 Ctrl+C 可退出。')
        elif len(name) > 60:
            print('请将名称缩短到 60 个字符以内。')
        elif (name.startswith('.') or name.endswith('.') or re.search(r'[\x00-\x1f\\/:*?"<>|#^\[\]]', name)
              or re.match(r'^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]) *(?:\.|$)', name, re.I)):
            print('请使用有效的文件夹名称，避开路径分隔符及 # ^ [ ] 等特殊符号。')
        else:
            return name


def prompt_shutdown() -> bool:
    while True:
        choice = input('请选择蒸馏完成后的操作：\n  1、蒸馏完成自动关机（倒计时 30 秒）\n  2、不执行关机\n请输入 1 或 2（默认 1）：').strip()
        if choice in ('', '1'):
            return True
        if choice == '2':
            return False
        print('输入无效，请输入 1 或 2。')


class LastInputInfo(ctypes.Structure):
    _fields_ = [('cbSize', wintypes.UINT), ('dwTime', wintypes.DWORD)]


def last_input_tick() -> int:
    # Windows 会话级输入时间戳，在其他窗口操作也能取消关机。
    state = LastInputInfo(ctypes.sizeof(LastInputInfo), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(state)):
        raise OSError('无法检测键盘和鼠标活动，已取消关机。')
    return state.dwTime


def shutdown_after_idle() -> None:
    if sys.platform != 'win32' or not sys.stdin.isatty() or not sys.stdout.isatty():
        print('当前窗口不支持交互倒计时，已跳过关机。')
        return
    initial = last_input_tick()
    print('\n蒸馏完成。按任意键或移动鼠标可取消本次关机。')
    deadline = time.monotonic() + 30
    shown = 0
    while True:
        if last_input_tick() != initial:
            print('\n检测到操作，已取消关机。')
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        seconds = math.ceil(remaining)
        if seconds != shown:
            print(f'\r距离自动关机还有 {seconds:2d} 秒', end='', flush=True)
            shown = seconds
        time.sleep(min(0.1, remaining))
    # 倒计时期间仅在程序内计时，关闭窗口即可中止。让 Windows 正常退出应用。
    shutdown = Path(os.environ['SystemRoot']) / 'System32' / 'shutdown.exe'
    print('\n正在请求 Windows 关机…', flush=True)
    subprocess.run([str(shutdown), '/s', '/t', '0'], check=True)


def check_vault(checker: Path, vault: Path, *, before: bool = False) -> set[str]:
    result = subprocess.run([sys.executable, '-X', 'utf8', str(checker), '--vault', str(vault)],
                            capture_output=True, encoding='utf-8', errors='replace')
    issues = {line for line in result.stdout.splitlines() if line.startswith('· ')}
    if not before or result.returncode:
        print(result.stdout.strip())
    if result.stderr:
        print(result.stderr.strip(), file=sys.stderr)
    if result.returncode and (result.returncode != 1 or not issues):
        raise RuntimeError(f'知识库巡检未能完成，退出码 {result.returncode}')
    return issues


def run(args, cfg: dict, files: list[Path], inbox: Path) -> int:
    vault = Path(cfg.get('obsidian_vault', r'F:\刘宝的知识库'))
    checker = vault / 'tools' / 'wiki_check.py'
    check = not (args.parse_only or args.no_sync or args.no_check) and checker.is_file()
    previous = set()
    if check:
        print('[巡检] 记录知识库已有的待复核项…', flush=True)
        previous = check_vault(checker, vault, before=True)
    model = None if args.parse_only else resolve_ollama_model(cfg)
    success = 0
    for index, path in enumerate(files, 1):
        print(f'\n[{index}/{len(files)}] {path}', flush=True)
        name = project_name(path, inbox)
        try:
            if path.suffix.lower() == '.pdf':
                from distill_pdf import process_single_pdf
                process_single_pdf(path, cfg, args.domain, args.parse_only, args.no_sync,
                                   args.max_pages, model=model, name=name, run_check=False)
            else:
                from distill_cad import process
                process(path, cfg, args, model=model, name=name)
            success += 1
        except Exception as error:
            print(f'[失败] {path.name}  {error}', file=sys.stderr, flush=True)
    print(f'\n完成 {success}/{len(files)} 个文件。', flush=True)
    if success and check:
        issues = check_vault(checker, vault)
        if issues - previous:
            print('[巡检] 知识库有待复核项，请查看上面的记录。')
            return 1
        if issues:
            print(f'[巡检] 本次没有新增问题。以上 {len(issues)} 项为已有记录。')
    return int(success != len(files))


def main(extensions: set[str] = SUPPORTED) -> int:
    parser = argparse.ArgumentParser(description='本地 GPU 蒸馏 PDF、DWG 和 DXF')
    parser.add_argument('files', type=Path, nargs='*', help='文件或目录，默认递归扫描 01_待蒸馏文件')
    parser.add_argument('--interactive', action='store_true', help='双击模式，输入批次名后蒸馏，成功后倒计时关机')
    parser.add_argument('--config', type=Path, default=SCRIPT_DIR / 'config.json')
    parser.add_argument('--parse-only', action='store_true', help='仅提取原始资料和预览')
    parser.add_argument('--no-sync', action='store_true', help='只将蒸馏结果保存到中间产物目录')
    parser.add_argument('--keep-parsed', action='store_true', help='入库成功后保留 02_解析中间产物 中的临时文件')
    parser.add_argument('--no-check', action='store_true', help='跳过知识库巡检')
    parser.add_argument('--unit', choices=['auto', 'mm', 'm'], help='CAD 模型空间单位')
    parser.add_argument('--no-preview', action='store_true', help='CAD 仅用原生数据提炼，跳过预览渲染')
    parser.add_argument('--domain', choices=['auto', 'planning', 'interior'], default='auto', help='PDF 方案类型')
    parser.add_argument('--max-pages', type=int, help='每份 PDF 只蒸馏前 N 页')
    args = parser.parse_args()
    if args.max_pages is not None and args.max_pages < 1:
        parser.error('--max-pages 应为正整数')
    if args.interactive and (args.parse_only or args.no_sync or args.no_check or args.max_pages):
        parser.error('双击模式用于完整蒸馏和入库，测试运行请去掉 --interactive')
    try:
        cfg = json.loads(args.config.read_text(encoding='utf-8-sig'))
        default_dir = SCRIPT_DIR.parent / '01_待蒸馏文件'
        inbox = Path(cfg.get('input_dir') or cfg.get('input_pdf_dir') or default_dir).resolve()
        if not args.files:
            inbox.mkdir(parents=True, exist_ok=True)
        files = collect(args.files or [inbox], extensions)
        if not files:
            print(f"请把 {' / '.join(sorted(extensions))} 文件或文件夹放进 {args.files or inbox}")
            return 1 if args.interactive else 0
        if any(p.suffix.lower() != '.pdf' for p in files):
            from distill_cad import DEFAULT_CAD_CFG
            cfg['cad'] = {**DEFAULT_CAD_CFG, **cfg.get('cad', {})}
            args.unit = args.unit or cfg['cad']['unit']
        out = Path(cfg['parsed_dir'])
        out.mkdir(parents=True, exist_ok=True)
        # 各批次共用输出根目录的锁，保护知识库索引，直到倒计时结束。
        with FileLock(out / '.distill.lock', timeout=0):
            auto_shutdown = False
            if args.interactive:
                batch = prompt_batch(files)
                auto_shutdown = prompt_shutdown()
                cfg['batch_name'] = batch
                batch_dir = out / '蒸馏批次' / batch
                batch_dir.mkdir(parents=True, exist_ok=True)
                cfg['parsed_dir'] = str(batch_dir)
                print(f"\n[批次] {batch}\n[保存位置] {cfg['parsed_dir']}", flush=True)
            status = run(args, cfg, files, inbox)
            if status == 0 and not args.no_sync and not args.parse_only and not args.keep_parsed:
                parsed_target = Path(cfg['parsed_dir'])
                if args.interactive and parsed_target.exists():
                    import shutil
                    shutil.rmtree(parsed_target, ignore_errors=True)
                    print(f'[清理] 已自动删除本次解析产物：{parsed_target}', flush=True)
            if args.interactive:
                if status:
                    print('[本批未全部通过] 已取消自动关机，请查看失败记录。')
                elif auto_shutdown:
                    shutdown_after_idle()
                else:
                    print('蒸馏完成（已选择不执行关机）。')
            return status
    except (KeyboardInterrupt, EOFError):
        print('\n已取消操作和自动关机。')
        return 130
    except Timeout:
        print('已有蒸馏任务正在运行。', file=sys.stderr)
    except Exception as error:
        print(f'[运行失败] {error}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
