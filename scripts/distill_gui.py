# -*- coding: utf-8 -*-
"""
资料蒸馏工作台 · 苹果极简风格桌面客户端 (CustomTkinter)
整合：第一步（环境检测与一键安装蒸馏工具） -> 第二步（资料蒸馏工作区，就绪前自动锁定灰显）
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

# 路径兼容：源码运行 vs PyInstaller 打包运行
if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent.parent
    BUNDLE_DIR = Path(__file__).resolve().parent

SCRIPTS_DIR = BUNDLE_DIR if (BUNDLE_DIR / "distill.py").exists() else (APP_DIR / "scripts")
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import tool_installer

CONFIG_PATH = APP_DIR / "scripts" / "config.json"
if not CONFIG_PATH.exists():
    CONFIG_PATH = APP_DIR / "config.json"

SUPPORTED_EXTS = {".pdf", ".dwg", ".dxf"}

# Apple Design System Palette (Light, Dark)
PALETTE = {
    "bg": ("#F5F5F7", "#141416"),
    "card": ("#FFFFFF", "#1F1F23"),
    "card_border": ("#E5E5EA", "#2E2E34"),
    "sub_card": ("#F9F9FB", "#27272C"),
    "text": ("#1D1D1F", "#F5F5F7"),
    "muted": ("#86868B", "#98989D"),
    "accent": ("#007AFF", "#0A84FF"),
    "accent_hover": ("#0062CC", "#0070E0"),
    "green": ("#34C759", "#30D158"),
    "green_soft": ("#E9F9EE", "#173322"),
    "red": ("#FF3B30", "#FF453A"),
    "orange": ("#FF9500", "#FF9F0A"),
    "btn_sec": ("#EFEFF4", "#2C2C32"),
    "btn_sec_hover": ("#E2E2EA", "#3A3A42"),
    "disabled_bg": ("#E5E5EA", "#2C2C30"),
    "disabled_text": ("#AEAEB2", "#636366"),
    "warn_bg": ("#FFF8EB", "#2E2517"),
    "warn_border": ("#FFD68A", "#5C4720"),
    "warn_text": ("#9A5B00", "#FFD080"),
    "ok_bg": ("#ECFDF3", "#152B1E"),
}


class StreamRedirector:
    def __init__(self, q: queue.Queue, tag: str = "INFO") -> None:
        self.q = q
        self.tag = tag

    def write(self, text: str) -> None:
        if text:
            self.q.put(("log", text))

    def flush(self) -> None:
        pass


class ShutdownDialog(ctk.CTkToplevel):
    """30 秒自动关机倒计时弹窗，点击按钮可随时取消。"""

    def __init__(self, parent: ctk.CTk) -> None:
        super().__init__(parent)
        self.title("自动关机确认")
        self.geometry("400x210")
        self.resizable(False, False)
        self.configure(fg_color=PALETTE["card"])
        self.transient(parent)
        self.grab_set()
        self.cancelled = False
        self.remaining = 30

        ctk.CTkLabel(
            self,
            text="蒸馏已全部完成并入库",
            font=ctk.CTkFont("Microsoft YaHei UI", 17, "bold"),
            text_color=PALETTE["text"],
        ).pack(pady=(24, 6))

        self.lbl_count = ctk.CTkLabel(
            self,
            text="系统将在 30 秒后自动关机",
            font=ctk.CTkFont("Microsoft YaHei UI", 13),
            text_color=PALETTE["muted"],
        )
        self.lbl_count.pack(pady=(0, 14))

        self.prog = ctk.CTkProgressBar(self, width=320, height=6, progress_color=PALETTE["orange"])
        self.prog.set(1.0)
        self.prog.pack(pady=(0, 20))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack()
        ctk.CTkButton(
            btn_row,
            text="取消关机",
            width=140,
            height=36,
            corner_radius=10,
            fg_color=PALETTE["accent"],
            hover_color=PALETTE["accent_hover"],
            font=ctk.CTkFont("Microsoft YaHei UI", 13, "bold"),
            command=self.cancel,
        ).pack(side="left", padx=8)

        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self._tick()

    def cancel(self) -> None:
        self.cancelled = True
        self.destroy()

    def _tick(self) -> None:
        if self.cancelled:
            return
        if self.remaining <= 0:
            self.destroy()
            shutdown = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "shutdown.exe"
            subprocess.Popen([str(shutdown), "/s", "/t", "0"])
            return
        self.lbl_count.configure(text=f"系统将在 {self.remaining} 秒后自动关机")
        self.prog.set(self.remaining / 30.0)
        self.remaining -= 1
        self.after(1000, self._tick)


class DistillApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("light")
        self.title("资料蒸馏工作台")
        self.geometry("1180x820")
        self.minsize(1020, 700)
        self.configure(fg_color=PALETTE["bg"])

        self.cfg = self._load_config()
        self.selected_files: list[Path] = []
        self.msg_queue: queue.Queue = queue.Queue()
        self.running = False
        self.installing = False
        self.tools_ready = False
        self.tool_status: dict | None = None

        self.distill_buttons: list[ctk.CTkButton] = []
        self.setup_buttons: list[ctk.CTkButton] = []
        self.tool_tiles: dict[str, dict] = {}

        self._build_ui()
        self._refresh_inbox_preview()
        self._apply_ui_state()
        self._poll_queue()
        self._check_environment_async()

    def _load_config(self) -> dict:
        base = tool_installer.default_config(APP_DIR)
        if CONFIG_PATH.exists():
            try:
                loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    return tool_installer.merge_config(base, loaded)
            except Exception:
                pass
        return base

    def _save_config(self) -> None:
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _emit_log(self, text: str) -> None:
        self.msg_queue.put(("log", text))

    # ------------------------------------------------------------------ UI 构建
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=5, minsize=460)
        self.grid_columnconfigure(1, weight=6, minsize=480)
        self.grid_rowconfigure(2, weight=1)

        # ── 顶部 Header ──
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, columnspan=2, sticky="ew", padx=28, pady=(18, 10))
        header.grid_columnconfigure(0, weight=1)

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            title_box,
            text="资料蒸馏工作台",
            font=ctk.CTkFont("Microsoft YaHei UI", 24, "bold"),
            text_color=PALETTE["text"],
        ).pack(anchor="w")
        ctk.CTkLabel(
            title_box,
            text="本地 GPU · PDF / DWG / DXF 智能提炼与 Obsidian 知识库同步",
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
            text_color=PALETTE["muted"],
        ).pack(anchor="w", pady=(2, 0))

        right_hdr = ctk.CTkFrame(header, fg_color="transparent")
        right_hdr.grid(row=0, column=1, sticky="e")

        self.env_pill = ctk.CTkLabel(
            right_hdr,
            text="  ● 正在检测环境…  ",
            height=30,
            corner_radius=15,
            fg_color=PALETTE["btn_sec"],
            text_color=PALETTE["muted"],
            font=ctk.CTkFont("Microsoft YaHei UI", 12, "bold"),
        )
        self.env_pill.pack(side="left", padx=(0, 12))

        self.theme_switch = ctk.CTkSegmentedButton(
            right_hdr,
            values=["浅色", "深色"],
            width=110,
            height=30,
            corner_radius=8,
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
            command=self._toggle_theme,
        )
        self.theme_switch.set("浅色")
        self.theme_switch.pack(side="right")

        # ── 第一步：安装蒸馏工具（通栏卡片） ──
        card_setup = ctk.CTkFrame(
            self, fg_color=PALETTE["card"], corner_radius=14, border_width=1, border_color=PALETTE["card_border"]
        )
        card_setup.grid(row=1, column=0, columnspan=2, sticky="ew", padx=28, pady=(0, 14))
        card_setup.grid_columnconfigure(0, weight=1)

        s_hdr = ctk.CTkFrame(card_setup, fg_color="transparent")
        s_hdr.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 10))
        s_hdr.grid_columnconfigure(0, weight=1)

        s_title_box = ctk.CTkFrame(s_hdr, fg_color="transparent")
        s_title_box.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            s_title_box,
            text="第一步 · 安装蒸馏工具",
            font=ctk.CTkFont("Microsoft YaHei UI", 15, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")
        ctk.CTkLabel(
            s_title_box,
            text="   核心工具全部安装就绪后，下方蒸馏功能自动解锁",
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
            text_color=PALETTE["muted"],
        ).pack(side="left")

        s_btn_box = ctk.CTkFrame(s_hdr, fg_color="transparent")
        s_btn_box.grid(row=0, column=1, sticky="e")

        self.btn_recheck = ctk.CTkButton(
            s_btn_box,
            text="重新检测",
            width=88,
            height=32,
            corner_radius=8,
            fg_color=PALETTE["btn_sec"],
            hover_color=PALETTE["btn_sec_hover"],
            text_color=PALETTE["text"],
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
            command=self._check_environment_async,
        )
        self.btn_recheck.pack(side="left", padx=(0, 8))
        self.setup_buttons.append(self.btn_recheck)

        self.btn_install_all = ctk.CTkButton(
            s_btn_box,
            text="一键安装缺失工具",
            width=142,
            height=32,
            corner_radius=8,
            fg_color=PALETTE["accent"],
            hover_color=PALETTE["accent_hover"],
            font=ctk.CTkFont("Microsoft YaHei UI", 12, "bold"),
            command=self._install_all_async,
        )
        self.btn_install_all.pack(side="left")
        self.setup_buttons.append(self.btn_install_all)

        # 4 列工具状态卡片
        tiles_row = ctk.CTkFrame(card_setup, fg_color="transparent")
        tiles_row.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 14))
        for col in range(4):
            tiles_row.grid_columnconfigure(col, weight=1, uniform="tools")

        target_model = self.cfg.get("ollama", {}).get("vision_model", "qwen3-vl:8b-instruct")
        specs = [
            ("ollama", "Ollama 引擎", "必需 · 本地 AI 服务", "安装", self._install_ollama_async),
            ("model", "视觉模型", f"必需 · {target_model}", "拉取模型", self._pull_model_async),
            ("oda", "ODA 转换器", "必需 · DWG 转 DXF", "安装", self._install_oda_async),
            ("obsidian", "Obsidian", "推荐 · 知识库软件", "去下载", self._open_obsidian),
        ]
        for idx, (key, title, subtitle, action_text, cmd) in enumerate(specs):
            tile = ctk.CTkFrame(tiles_row, fg_color=PALETTE["sub_card"], corner_radius=10)
            tile.grid(row=0, column=idx, sticky="ew", padx=4)
            tile.grid_columnconfigure(0, weight=1)

            top_line = ctk.CTkFrame(tile, fg_color="transparent")
            top_line.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 2))
            ctk.CTkLabel(
                top_line,
                text=title,
                font=ctk.CTkFont("Microsoft YaHei UI", 13, "bold"),
                text_color=PALETTE["text"],
            ).pack(side="left")

            lbl_badge = ctk.CTkLabel(
                top_line,
                text="检测中",
                font=ctk.CTkFont("Microsoft YaHei UI", 11, "bold"),
                text_color=PALETTE["muted"],
            )
            lbl_badge.pack(side="right")

            lbl_sub = ctk.CTkLabel(
                tile,
                text=subtitle,
                font=ctk.CTkFont("Microsoft YaHei UI", 11),
                text_color=PALETTE["muted"],
                anchor="w",
            )
            lbl_sub.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))

            btn_act = ctk.CTkButton(
                tile,
                text=action_text,
                height=28,
                corner_radius=7,
                fg_color=PALETTE["accent"],
                hover_color=PALETTE["accent_hover"],
                font=ctk.CTkFont("Microsoft YaHei UI", 11, "bold"),
                command=cmd,
            )
            btn_act.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 10))
            self.setup_buttons.append(btn_act)

            self.tool_tiles[key] = {
                "badge": lbl_badge,
                "sub": lbl_sub,
                "btn": btn_act,
                "default_btn_text": action_text,
                "default_sub": subtitle,
            }

        # ── 第二步：左列蒸馏工作区 ──
        left = ctk.CTkFrame(self, fg_color="transparent")
        left.grid(row=2, column=0, sticky="nsew", padx=(28, 12), pady=(0, 22))
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        # 未就绪锁定提示条（工具全部就绪后自动隐藏）
        self.lock_banner = ctk.CTkFrame(
            left,
            fg_color=PALETTE["warn_bg"],
            corner_radius=10,
            border_width=1,
            border_color=PALETTE["warn_border"],
        )
        self.lock_banner.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        ctk.CTkLabel(
            self.lock_banner,
            text="🔒 蒸馏功能已锁定：请先完成上方「第一步」中的必需工具（Ollama / 视觉模型 / ODA 转换器）",
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
            text_color=PALETTE["warn_text"],
            anchor="w",
        ).pack(fill="x", padx=14, pady=8)

        # 卡片 1：待蒸馏文件
        card_files = ctk.CTkFrame(
            left, fg_color=PALETTE["card"], corner_radius=14, border_width=1, border_color=PALETTE["card_border"]
        )
        card_files.grid(row=1, column=0, sticky="nsew", pady=(0, 12))
        card_files.grid_columnconfigure(0, weight=1)
        card_files.grid_rowconfigure(2, weight=1)

        f_hdr = ctk.CTkFrame(card_files, fg_color="transparent")
        f_hdr.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 8))
        ctk.CTkLabel(
            f_hdr,
            text="第二步 · 待处理文件",
            font=ctk.CTkFont("Microsoft YaHei UI", 15, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")
        self.lbl_file_count = ctk.CTkLabel(
            f_hdr,
            text="0 份",
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
            text_color=PALETTE["muted"],
        )
        self.lbl_file_count.pack(side="right")

        btn_row = ctk.CTkFrame(card_files, fg_color="transparent")
        btn_row.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 10))
        for text, cmd in [
            ("+ 添加文件", self._add_files),
            ("+ 添加文件夹", self._add_folder),
            ("读取待蒸馏目录", self._refresh_inbox_preview),
            ("清空", self._clear_files),
        ]:
            b = ctk.CTkButton(
                btn_row,
                text=text,
                height=30,
                corner_radius=8,
                fg_color=PALETTE["btn_sec"],
                hover_color=PALETTE["btn_sec_hover"],
                text_color=PALETTE["text"],
                font=ctk.CTkFont("Microsoft YaHei UI", 12),
                command=cmd,
            )
            b.pack(side="left", padx=(0, 6))
            self.distill_buttons.append(b)

        self.file_box = ctk.CTkTextbox(
            card_files,
            fg_color=PALETTE["sub_card"],
            text_color=PALETTE["text"],
            corner_radius=10,
            border_width=0,
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
            activate_scrollbars=True,
        )
        self.file_box.grid(row=2, column=0, sticky="nsew", padx=18, pady=(0, 14))
        self.file_box.configure(state="disabled")

        # 卡片 2：参数与选项
        card_cfg = ctk.CTkFrame(
            left, fg_color=PALETTE["card"], corner_radius=14, border_width=1, border_color=PALETTE["card_border"]
        )
        card_cfg.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        card_cfg.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card_cfg,
            text="任务设置",
            font=ctk.CTkFont("Microsoft YaHei UI", 15, "bold"),
            text_color=PALETTE["text"],
        ).grid(row=0, column=0, columnspan=3, sticky="w", padx=18, pady=(14, 8))

        # 批次名
        ctk.CTkLabel(card_cfg, text="批次名称", font=ctk.CTkFont("Microsoft YaHei UI", 12), text_color=PALETTE["muted"]).grid(
            row=1, column=0, sticky="w", padx=(18, 10), pady=5
        )
        self.ent_batch = ctk.CTkEntry(
            card_cfg, height=34, corner_radius=8, font=ctk.CTkFont("Microsoft YaHei UI", 12)
        )
        self.ent_batch.insert(0, f"蒸馏_{datetime.now().strftime('%m%d')}")
        self.ent_batch.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(0, 18), pady=5)

        # 知识库路径
        ctk.CTkLabel(card_cfg, text="知识库目录", font=ctk.CTkFont("Microsoft YaHei UI", 12), text_color=PALETTE["muted"]).grid(
            row=2, column=0, sticky="w", padx=(18, 10), pady=5
        )
        self.ent_vault = ctk.CTkEntry(
            card_cfg, height=34, corner_radius=8, font=ctk.CTkFont("Microsoft YaHei UI", 12)
        )
        self.ent_vault.insert(0, self.cfg.get("obsidian_vault", r"D:\你的Obsidian知识库"))
        self.ent_vault.grid(row=2, column=1, sticky="ew", padx=(0, 6), pady=5)
        self.btn_browse_vault = ctk.CTkButton(
            card_cfg,
            text="浏览",
            width=60,
            height=34,
            corner_radius=8,
            fg_color=PALETTE["btn_sec"],
            hover_color=PALETTE["btn_sec_hover"],
            text_color=PALETTE["text"],
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
            command=self._browse_vault,
        )
        self.btn_browse_vault.grid(row=2, column=2, padx=(0, 18), pady=5)

        # 开关行
        sw_row = ctk.CTkFrame(card_cfg, fg_color="transparent")
        sw_row.grid(row=3, column=0, columnspan=3, sticky="ew", padx=18, pady=(8, 14))
        self.var_clean = ctk.BooleanVar(value=True)
        self.var_shutdown = ctk.BooleanVar(value=False)
        self.sw_clean = ctk.CTkSwitch(
            sw_row,
            text="入库后自动清理临时产物",
            variable=self.var_clean,
            progress_color=PALETTE["accent"],
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
        )
        self.sw_clean.pack(side="left", padx=(0, 18))
        self.sw_shutdown = ctk.CTkSwitch(
            sw_row,
            text="完成后 30 秒自动关机",
            variable=self.var_shutdown,
            progress_color=PALETTE["orange"],
            font=ctk.CTkFont("Microsoft YaHei UI", 12),
        )
        self.sw_shutdown.pack(side="left")

        # 主按钮
        act_row = ctk.CTkFrame(left, fg_color="transparent")
        act_row.grid(row=3, column=0, sticky="ew")
        act_row.grid_columnconfigure(0, weight=1)

        self.btn_start = ctk.CTkButton(
            act_row,
            text="请先安装蒸馏工具",
            height=44,
            corner_radius=12,
            fg_color=PALETTE["disabled_bg"],
            hover_color=PALETTE["disabled_bg"],
            text_color=PALETTE["disabled_text"],
            font=ctk.CTkFont("Microsoft YaHei UI", 15, "bold"),
            command=self._start_distill,
        )
        self.btn_start.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.btn_open_vault = ctk.CTkButton(
            act_row,
            text="打开知识库",
            width=110,
            height=44,
            corner_radius=12,
            fg_color=PALETTE["btn_sec"],
            hover_color=PALETTE["btn_sec_hover"],
            text_color=PALETTE["text"],
            font=ctk.CTkFont("Microsoft YaHei UI", 13),
            command=self._open_vault,
        )
        self.btn_open_vault.grid(row=0, column=1)

        # ── 右侧面板：运行日志与进度 ──
        right = ctk.CTkFrame(
            self, fg_color=PALETTE["card"], corner_radius=14, border_width=1, border_color=PALETTE["card_border"]
        )
        right.grid(row=2, column=1, sticky="nsew", padx=(12, 28), pady=(0, 22))
        right.grid_rowconfigure(2, weight=1)
        right.grid_columnconfigure(0, weight=1)

        r_hdr = ctk.CTkFrame(right, fg_color="transparent")
        r_hdr.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 8))
        ctk.CTkLabel(
            r_hdr,
            text="运行日志",
            font=ctk.CTkFont("Microsoft YaHei UI", 15, "bold"),
            text_color=PALETTE["text"],
        ).pack(side="left")

        r_right = ctk.CTkFrame(r_hdr, fg_color="transparent")
        r_right.pack(side="right")

        self.lbl_status = ctk.CTkLabel(
            r_right,
            text="● 检测环境中",
            font=ctk.CTkFont("Microsoft YaHei UI", 12, "bold"),
            text_color=PALETTE["muted"],
        )
        self.lbl_status.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            r_right,
            text="清空日志",
            width=68,
            height=26,
            corner_radius=7,
            fg_color=PALETTE["btn_sec"],
            hover_color=PALETTE["btn_sec_hover"],
            text_color=PALETTE["text"],
            font=ctk.CTkFont("Microsoft YaHei UI", 11),
            command=self._clear_log,
        ).pack(side="left")

        self.progress = ctk.CTkProgressBar(right, height=5, corner_radius=3, progress_color=PALETTE["accent"])
        self.progress.set(0)
        self.progress.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 10))

        self.log_box = ctk.CTkTextbox(
            right,
            fg_color=PALETTE["sub_card"],
            text_color=PALETTE["text"],
            corner_radius=10,
            border_width=0,
            font=ctk.CTkFont("Consolas", 12),
            activate_scrollbars=True,
        )
        self.log_box.grid(row=2, column=0, sticky="nsew", padx=18, pady=(0, 14))
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------------ 状态与门禁
    def _apply_ui_state(self) -> None:
        busy = self.running or self.installing
        can_distill = (not busy) and self.tools_ready

        # 锁定横幅显隐
        if self.tools_ready:
            self.lock_banner.grid_remove()
        else:
            self.lock_banner.grid()

        # 第二步：蒸馏相关控件统一启用/灰显禁用
        w_state = "normal" if can_distill else "disabled"
        btn_fg = PALETTE["btn_sec"] if can_distill else PALETTE["disabled_bg"]
        btn_tc = PALETTE["text"] if can_distill else PALETTE["disabled_text"]
        for b in self.distill_buttons:
            b.configure(state=w_state, fg_color=btn_fg, text_color=btn_tc)
        self.btn_browse_vault.configure(state=w_state, fg_color=btn_fg, text_color=btn_tc)

        for entry in (self.ent_batch, self.ent_vault):
            entry.configure(
                state=w_state,
                text_color=PALETTE["text"] if can_distill else PALETTE["disabled_text"],
            )
        self.sw_clean.configure(
            state=w_state,
            text_color=PALETTE["text"] if can_distill else PALETTE["disabled_text"],
        )
        self.sw_shutdown.configure(
            state=w_state,
            text_color=PALETTE["text"] if can_distill else PALETTE["disabled_text"],
        )

        # 主「开始蒸馏」按钮
        if self.running:
            self.btn_start.configure(
                state="disabled",
                text="正在蒸馏中…",
                fg_color=PALETTE["disabled_bg"],
                hover_color=PALETTE["disabled_bg"],
                text_color=PALETTE["disabled_text"],
            )
        elif not self.tools_ready:
            self.btn_start.configure(
                state="disabled",
                text="请先安装蒸馏工具",
                fg_color=PALETTE["disabled_bg"],
                hover_color=PALETTE["disabled_bg"],
                text_color=PALETTE["disabled_text"],
            )
        elif self.installing:
            self.btn_start.configure(
                state="disabled",
                text="正在安装工具…",
                fg_color=PALETTE["disabled_bg"],
                hover_color=PALETTE["disabled_bg"],
                text_color=PALETTE["disabled_text"],
            )
        else:
            self.btn_start.configure(
                state="normal",
                text="开始蒸馏",
                fg_color=PALETTE["accent"],
                hover_color=PALETTE["accent_hover"],
                text_color="#FFFFFF",
            )

        self.btn_open_vault.configure(
            state="disabled" if busy else "normal",
            fg_color=PALETTE["disabled_bg"] if busy else PALETTE["btn_sec"],
            text_color=PALETTE["disabled_text"] if busy else PALETTE["text"],
        )

        # 第一步按钮：忙碌时全部禁用，否则按检测状态恢复
        self.btn_recheck.configure(state="disabled" if busy else "normal")
        if self.tool_status is not None:
            self._render_tool_tiles(self.tool_status, busy=busy)
        else:
            for b in self.setup_buttons:
                if b is not self.btn_recheck:
                    b.configure(state="disabled" if busy else "normal")

    def _render_tool_tiles(self, status: dict, busy: bool = False) -> None:
        required_keys = ("ollama", "model", "oda")
        ok_count = sum(1 for k in required_keys if status[k]["ok"])

        if status["all_required_ok"]:
            self.env_pill.configure(
                text=f"  ● 核心环境已就绪 ({ok_count}/3)  ",
                fg_color=PALETTE["ok_bg"],
                text_color=PALETTE["green"],
            )
            self.btn_install_all.configure(
                state="disabled",
                text="✓ 核心工具已就绪",
                fg_color=PALETTE["green_soft"],
                hover_color=PALETTE["green_soft"],
                text_color=PALETTE["green"],
            )
        else:
            self.env_pill.configure(
                text=f"  ● 待安装工具 ({ok_count}/3)  ",
                fg_color=PALETTE["warn_bg"],
                text_color=PALETTE["orange"],
            )
            self.btn_install_all.configure(
                state="disabled" if busy else "normal",
                text="一键安装缺失工具",
                fg_color=PALETTE["disabled_bg"] if busy else PALETTE["accent"],
                hover_color=PALETTE["disabled_bg"] if busy else PALETTE["accent_hover"],
                text_color=PALETTE["disabled_text"] if busy else "#FFFFFF",
            )

        for key in ("ollama", "model", "oda", "obsidian"):
            tile = self.tool_tiles[key]
            info = status[key]
            is_ok = bool(info["ok"])
            if is_ok:
                tile["badge"].configure(text="● 已就绪", text_color=PALETTE["green"])
                if key == "model" and info.get("name"):
                    tile["sub"].configure(text=f"已安装 · {info['name']}")
                else:
                    tile["sub"].configure(text=tile["default_sub"])
                tile["btn"].configure(
                    state="disabled",
                    text="✓ 已安装" if key != "model" else "✓ 已就绪",
                    fg_color=PALETTE["green_soft"],
                    hover_color=PALETTE["green_soft"],
                    text_color=PALETTE["green"],
                )
            else:
                req_tag = "未安装" if info.get("required") else "未检测"
                tile["badge"].configure(
                    text=f"● {req_tag}",
                    text_color=PALETTE["orange"] if info.get("required") else PALETTE["muted"],
                )
                if key == "model":
                    tile["sub"].configure(text=f"必需 · {info.get('target', 'qwen3-vl:8b-instruct')}")
                else:
                    tile["sub"].configure(text=tile["default_sub"])
                tile["btn"].configure(
                    state="disabled" if busy else "normal",
                    text=tile["default_btn_text"],
                    fg_color=PALETTE["disabled_bg"] if busy else (PALETTE["accent"] if info.get("required") else PALETTE["btn_sec"]),
                    hover_color=PALETTE["disabled_bg"] if busy else (PALETTE["accent_hover"] if info.get("required") else PALETTE["btn_sec_hover"]),
                    text_color=PALETTE["disabled_text"] if busy else ("#FFFFFF" if info.get("required") else PALETTE["text"]),
                )

    def _apply_tool_status(self, status: dict) -> None:
        self.tool_status = status
        self.tools_ready = bool(status.get("all_required_ok"))
        self._apply_ui_state()
        if not self.running and not self.installing:
            if self.tools_ready:
                self.lbl_status.configure(text="● 就绪", text_color=PALETTE["green"])
            else:
                self.lbl_status.configure(text="● 待安装工具", text_color=PALETTE["orange"])

    # ------------------------------------------------------------------ 工具检测与安装
    def _check_environment_async(self) -> None:
        if self.running or self.installing:
            return
        self.installing = True
        self.env_pill.configure(text="  ● 正在检测环境…  ", fg_color=PALETTE["btn_sec"], text_color=PALETTE["muted"])
        self.lbl_status.configure(text="● 检测环境中", text_color=PALETTE["muted"])
        self.progress.configure(mode="indeterminate")
        self.progress.start()
        self._apply_ui_state()

        def worker() -> None:
            try:
                status = tool_installer.check_all_tools(self.cfg, start_ollama=True)
            except Exception as ex:
                self._emit_log(f"[检测异常] {ex}\n")
                status = {
                    "ollama": {"ok": False, "path": None, "required": True},
                    "model": {"ok": False, "name": None, "target": "qwen3-vl:8b-instruct", "required": True, "error": str(ex)},
                    "oda": {"ok": False, "path": None, "required": True},
                    "obsidian": {"ok": False, "path": None, "required": False},
                    "all_required_ok": False,
                }
            self.msg_queue.put(("env_status", status))

        threading.Thread(target=worker, daemon=True).start()

    def _run_install_task(self, title: str, fn) -> None:
        if self.running or self.installing:
            return
        self.installing = True
        self.lbl_status.configure(text=f"● {title}…", text_color=PALETTE["accent"])
        self.progress.configure(mode="indeterminate")
        self.progress.start()
        self._apply_ui_state()
        self._emit_log(f"\n>>> 开始：{title}\n")

        def worker() -> None:
            try:
                fn(self._emit_log)
            except Exception as ex:
                self._emit_log(f"[错误] {title}失败：{ex}\n")
            finally:
                try:
                    status = tool_installer.check_all_tools(self.cfg, start_ollama=True)
                except Exception as ex:
                    self._emit_log(f"[检测异常] {ex}\n")
                    status = self.tool_status or {
                        "ollama": {"ok": False, "path": None, "required": True},
                        "model": {"ok": False, "name": None, "target": "qwen3-vl:8b-instruct", "required": True, "error": str(ex)},
                        "oda": {"ok": False, "path": None, "required": True},
                        "obsidian": {"ok": False, "path": None, "required": False},
                        "all_required_ok": False,
                    }
                self.msg_queue.put(("env_status", status))

        threading.Thread(target=worker, daemon=True).start()

    def _install_all_async(self) -> None:
        self._run_install_task(
            "一键安装缺失工具",
            lambda log: tool_installer.install_all_missing(APP_DIR, self.cfg, log),
        )

    def _install_ollama_async(self) -> None:
        self._run_install_task("安装 Ollama 引擎", tool_installer.install_ollama)

    def _pull_model_async(self) -> None:
        self._run_install_task(
            "拉取视觉模型",
            lambda log: tool_installer.pull_vision_model(self.cfg, log),
        )

    def _install_oda_async(self) -> None:
        self._run_install_task(
            "安装 ODA 转换器",
            lambda log: tool_installer.install_oda(APP_DIR, self.cfg, log),
        )

    def _open_obsidian(self) -> None:
        tool_installer.open_obsidian_download(self._emit_log)

    # ------------------------------------------------------------------ 交互操作
    def _toggle_theme(self, val: str) -> None:
        ctk.set_appearance_mode("light" if val == "浅色" else "dark")

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _browse_vault(self) -> None:
        d = filedialog.askdirectory(title="选择 Obsidian 知识库文件夹")
        if d:
            self.ent_vault.delete(0, "end")
            self.ent_vault.insert(0, d)

    def _open_vault(self) -> None:
        p = Path(self.ent_vault.get().strip())
        if p.exists():
            os.startfile(str(p))
        else:
            messagebox.showwarning("提示", f"目录不存在：{p}")

    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(
            title="选择待蒸馏文件",
            filetypes=[("支持的文件", "*.pdf *.dwg *.dxf"), ("所有文件", "*.*")],
        )
        for p in paths:
            fp = Path(p)
            if fp.suffix.lower() in SUPPORTED_EXTS and fp not in self.selected_files:
                self.selected_files.append(fp)
        self._render_file_list()

    def _add_folder(self) -> None:
        d = filedialog.askdirectory(title="选择包含 PDF/DWG/DXF 的文件夹")
        if not d:
            return
        for fp in sorted(Path(d).rglob("*")):
            if fp.is_file() and fp.suffix.lower() in SUPPORTED_EXTS and fp not in self.selected_files:
                self.selected_files.append(fp)
        self._render_file_list()

    def _clear_files(self) -> None:
        self.selected_files.clear()
        self._render_file_list()

    def _refresh_inbox_preview(self) -> None:
        inbox = Path(self.cfg.get("input_dir") or (APP_DIR / "01_待蒸馏文件"))
        self.selected_files.clear()
        if inbox.exists():
            for fp in sorted(inbox.rglob("*")):
                if fp.is_file() and fp.suffix.lower() in SUPPORTED_EXTS:
                    self.selected_files.append(fp)
        self._render_file_list()

    def _render_file_list(self) -> None:
        self.file_box.configure(state="normal")
        self.file_box.delete("1.0", "end")
        if not self.selected_files:
            self.file_box.insert("end", "暂无文件。\n请点击上方「+ 添加文件」或把文件放入 01_待蒸馏文件 后点「读取待蒸馏目录」。")
            self.lbl_file_count.configure(text="0 份")
        else:
            for i, p in enumerate(self.selected_files, 1):
                self.file_box.insert("end", f"{i:02d}. [{p.suffix[1:].upper()}] {p.name}\n")
            self.lbl_file_count.configure(text=f"共 {len(self.selected_files)} 份")
        self.file_box.configure(state="disabled")

    def _append_log(self, text: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", text)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------------ 运行蒸馏
    def _start_distill(self) -> None:
        if self.running or self.installing or not self.tools_ready:
            return
        if not self.selected_files:
            messagebox.showinfo("提示", "请先添加要蒸馏的 PDF / DWG / DXF 文件。")
            return
        batch = self.ent_batch.get().strip() or f"蒸馏_{datetime.now().strftime('%m%d')}"
        vault = self.ent_vault.get().strip()
        if not vault:
            messagebox.showwarning("提示", "请先设置 Obsidian 知识库目录。")
            return

        self.cfg["obsidian_vault"] = vault
        self.cfg.setdefault("cad", {})["unit"] = "auto"
        self._save_config()

        self.running = True
        self.lbl_status.configure(text="● 蒸馏运行中", text_color=PALETTE["accent"])
        self.progress.configure(mode="indeterminate")
        self.progress.start()
        self._clear_log()
        self._apply_ui_state()

        files_copy = list(self.selected_files)
        clean_after = self.var_clean.get()
        shutdown_after = self.var_shutdown.get()

        threading.Thread(
            target=self._worker,
            args=(files_copy, batch, clean_after, shutdown_after),
            daemon=True,
        ).start()

    def _worker(self, files: list[Path], batch: str, clean_after: bool, shutdown_after: bool) -> None:
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = StreamRedirector(self.msg_queue)
        sys.stderr = StreamRedirector(self.msg_queue)
        status = 1
        try:
            import shutil
            from types import SimpleNamespace
            from filelock import FileLock
            import distill as core

            cfg = dict(self.cfg)
            out_root = Path(cfg.get("parsed_dir") or (APP_DIR / "02_解析中间产物"))
            out_root.mkdir(parents=True, exist_ok=True)
            batch_dir = out_root / "蒸馏批次" / batch
            batch_dir.mkdir(parents=True, exist_ok=True)
            cfg["batch_name"] = batch
            cfg["parsed_dir"] = str(batch_dir)
            if any(p.suffix.lower() != ".pdf" for p in files):
                from distill_cad import DEFAULT_CAD_CFG
                cfg["cad"] = {**DEFAULT_CAD_CFG, **cfg.get("cad", {})}

            args = SimpleNamespace(
                parse_only=False,
                no_sync=False,
                no_check=False,
                keep_parsed=not clean_after,
                unit="auto",
                no_preview=False,
                domain="auto",
                max_pages=None,
            )
            inbox = Path(cfg.get("input_dir") or (APP_DIR / "01_待蒸馏文件")).resolve()
            print(f"[批次] {batch}\n[知识库] {cfg['obsidian_vault']}\n[文件数] {len(files)} 份\n")
            with FileLock(out_root / ".distill.lock", timeout=0):
                status = core.run(args, cfg, files, inbox)
                if status == 0 and clean_after and batch_dir.exists():
                    shutil.rmtree(batch_dir, ignore_errors=True)
                    print(f"\n[清理] 已自动删除本次解析产物：{batch_dir}")
        except Exception as ex:
            print(f"\n[错误] {ex}")
            status = 1
        finally:
            sys.stdout, sys.stderr = old_out, old_err
            self.msg_queue.put(("done", (status, shutdown_after)))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "log":
                    self._append_log(payload)
                elif kind == "env_status":
                    self.installing = False
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    self.progress.set(1.0 if payload.get("all_required_ok") else 0.0)
                    self._apply_tool_status(payload)
                elif kind == "done":
                    status, shutdown_after = payload
                    self.running = False
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    self.progress.set(1.0 if status == 0 else 0.0)
                    self._apply_ui_state()
                    if status == 0:
                        self.lbl_status.configure(text="● 已完成", text_color=PALETTE["green"])
                        if shutdown_after:
                            ShutdownDialog(self)
                    else:
                        self.lbl_status.configure(text="● 有失败项", text_color=PALETTE["red"])
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)


if __name__ == "__main__":
    app = DistillApp()
    app.mainloop()
