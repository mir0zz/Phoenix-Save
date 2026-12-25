"""YouTube Downloader — Удобный современный интерфейс"""

import customtkinter as ctk
from tkinter import messagebox, filedialog
from datetime import datetime
from pathlib import Path
import threading, urllib.request, json, os, re, sys, subprocess, shutil, traceback
from typing import Optional
from version import APP_VERSION, GITHUB_REPO

try:
    from PIL import Image
    PILLOW_OK = True
except ImportError:
    PILLOW_OK = False

from core import DownloadEngine, DownloadTask, TaskState, DownloadError, get_app_dir, get_embedded_dir

try:
    import preview_editor
    PREVIEW_EDITOR_OK = True
except ImportError:
    PREVIEW_EDITOR_OK = False

ctk.set_appearance_mode("dark")


class T:
    BG = "#0a0a0a"
    BG_CARD = "#141414"
    BG_INPUT = "#1e1e1e"
    BG_INPUT_FOCUS = "#252525"
    BG_CHIP = "#1a1a1a"
    BG_CHIP_ACTIVE = "#2a2a2a"
    BORDER = "#2a2a2a"
    TEXT_PRIMARY = "#ffffff"
    TEXT_SECONDARY = "#999999"
    TEXT_MUTED = "#555555"
    ACCENT = "#ff6b35"
    ACCENT_HOVER = "#ff8555"
    SUCCESS = "#10b981"
    ERROR = "#ef4444"
    WARNING = "#f59e0b"


QUALITY_MAP = {
    "auto": None,
    "1080p": 1080,
    "720p": 720,
    "480p": 480,
    "360p": 360,
}


class App:
    def __init__(self, root: ctk.CTk):
        self.root = root
        self.root.title("Phoenix Save — YouTube Downloader")
        self.root.geometry("820x680")
        self.root.minsize(680, 580)
        self.root.configure(fg_color=T.BG)

        self.outdir = ctk.StringVar(value=str(Path.home() / "Downloads"))
        self.pref = ctk.StringVar()
        self.cookies = ctk.StringVar()
        self.merge = ctk.BooleanVar(value=True)
        self.audio_only = ctk.BooleanVar(value=False)
        self.quality = ctk.StringVar(value="auto")
        self._url_var = ctk.StringVar()

        self.engine = None
        self.task = None
        self._current_url = ""
        self._history = []
        self._data_dir = get_app_dir()
        self._settings_file = self._data_dir / "settings.json"
        self._history_file = self._data_dir / "history.json"
        self._preview_img = None
        self._last_downloaded_file: Optional[Path] = None
        self._ytdlp_version = ""
        self._url_trace_id = None

        self._ensure_defaults()
        self._load_history()
        self._load_settings()
        self._build()
        self._check_ytdlp_version_bg()
        self._check_updates_bg()

        self.root.bind('<Control-h>', lambda e: self._show_history())
        self.root.after(100, lambda: self.url.focus())

    # ============ BUILD ============

    def _build(self):
        self._build_topbar()
        self._build_bottom()
        self._build_center()

    def _build_topbar(self):
        bar = ctk.CTkFrame(self.root, fg_color=T.BG_CARD, height=52, corner_radius=0)
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)

        ctk.CTkLabel(
            bar, text="🎬  Phoenix Save",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=T.TEXT_PRIMARY
        ).pack(side="left", padx=16)

        btns = ctk.CTkFrame(bar, fg_color="transparent")
        btns.pack(side="right", padx=12)

        self._topbar_btn(btns, "🕐 История", self._show_history)
        self._topbar_btn(btns, "⚙ Настройки", self._show_settings)
        self._topbar_btn(btns, "⟳ Обновить yt-dlp", self._update_ytdlp, color=T.ACCENT)

    def _topbar_btn(self, parent, text, command, color=None):
        ctk.CTkButton(
            parent, text=text, height=32, corner_radius=8,
            font=ctk.CTkFont(size=11),
            fg_color=color or T.BG_CHIP,
            hover_color=T.ACCENT_HOVER if color else T.BG_CHIP_ACTIVE,
            text_color="white" if color else T.TEXT_SECONDARY,
            command=command
        ).pack(side="left", padx=4)

    def _build_center(self):
        center = ctk.CTkFrame(self.root, fg_color=T.BG)
        center.pack(fill="both", expand=True)

        inner = ctk.CTkFrame(center, fg_color="transparent")
        inner.pack(fill="both", expand=True, pady=(20, 0))

        ctk.CTkLabel(
            inner, text="🎬",
            font=ctk.CTkFont(size=44),
            text_color=T.TEXT_PRIMARY
        ).pack(pady=(0, 16))

        # URL input
        url_frame = ctk.CTkFrame(
            inner, fg_color=T.BG_INPUT,
            corner_radius=14, border_width=1, border_color=T.BORDER
        )
        url_frame.pack(fill="x", padx=80)
        url_frame.grid_columnconfigure(0, weight=1)

        self.url = ctk.CTkEntry(
            url_frame,
            font=ctk.CTkFont(size=14),
            placeholder_text="Вставь ссылку сюда (YouTube, TikTok, Pinterest)",
            textvariable=self._url_var,
            fg_color="transparent",
            border_width=0,
            text_color=T.TEXT_PRIMARY,
            placeholder_text_color=T.TEXT_MUTED,
            height=50
        )
        self.url.grid(row=0, column=0, sticky="ew", padx=(16, 8))
        self.url.bind('<Return>', lambda e: self.start())
        self._url_var.trace_add('write', self._url_changed_trace)

        ctk.CTkButton(
            url_frame, text="📋", width=40, height=34,
            fg_color="transparent", hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=14),
            command=self._paste
        ).grid(row=0, column=1, padx=(0, 4))

        ctk.CTkButton(
            url_frame, text="✕", width=34, height=34,
            fg_color="transparent", hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_MUTED, font=ctk.CTkFont(size=12),
            command=lambda: self._url_var.set("")
        ).grid(row=0, column=2, padx=(0, 8))

        # Options row
        opts = ctk.CTkFrame(inner, fg_color="transparent")
        opts.pack(pady=(12, 0))

        ctk.CTkLabel(
            opts, text="Качество:",
            font=ctk.CTkFont(size=11),
            text_color=T.TEXT_SECONDARY
        ).pack(side="left", padx=(0, 6))

        self.quality_menu = ctk.CTkOptionMenu(
            opts, values=list(QUALITY_MAP.keys()),
            variable=self.quality,
            width=100, height=28,
            font=ctk.CTkFont(size=11),
            fg_color=T.BG_CHIP, button_color=T.BG_CHIP_ACTIVE,
            button_hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_PRIMARY,
            dropdown_fg_color=T.BG_CARD,
            dropdown_text_color=T.TEXT_PRIMARY,
            corner_radius=8,
        )
        self.quality_menu.pack(side="left", padx=(0, 16))

        ctk.CTkCheckBox(
            opts, text="Только аудио", variable=self.audio_only,
            font=ctk.CTkFont(size=11),
            text_color=T.TEXT_SECONDARY,
            fg_color=T.ACCENT,
            checkbox_width=18, checkbox_height=18,
            corner_radius=4,
            command=self._on_audio_toggle
        ).pack(side="left")

        # Preview card
        self.preview_frame = ctk.CTkFrame(
            inner, fg_color=T.BG_CARD,
            corner_radius=14, border_width=1, border_color=T.BORDER
        )
        self.preview_frame.pack(fill="x", padx=80, pady=(16, 0))

        self.preview_inner = ctk.CTkFrame(self.preview_frame, fg_color="transparent")
        self.preview_inner.pack(padx=16, pady=12, fill="x")

        self.thumb_label = ctk.CTkLabel(
            self.preview_inner, text="🎬",
            font=ctk.CTkFont(size=28),
            width=100, height=60,
            text_color=T.TEXT_MUTED,
            fg_color=T.BG_INPUT,
            corner_radius=8
        )
        self.thumb_label.pack(side="left", padx=(0, 14))

        info_frame = ctk.CTkFrame(self.preview_inner, fg_color="transparent")
        info_frame.pack(side="left", fill="both", expand=True)

        self.title_label = ctk.CTkLabel(
            info_frame, text="Вставь ссылку для предпросмотра",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=T.TEXT_SECONDARY, anchor="w",
            wraplength=420, justify="left"
        )
        self.title_label.pack(anchor="w", fill="x")

        self.info_label = ctk.CTkLabel(
            info_frame, text="",
            font=ctk.CTkFont(size=11),
            text_color=T.TEXT_MUTED, anchor="w"
        )
        self.info_label.pack(anchor="w", pady=(2, 0))

        # Action buttons
        action_frame = ctk.CTkFrame(inner, fg_color="transparent")
        action_frame.pack(pady=(20, 0))

        self.edit_btn = ctk.CTkButton(
            action_frame, text="✂️ Нарезать", width=140, height=46,
            fg_color=T.BG_CHIP, hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=13),
            corner_radius=23, command=self._open_preview
        )
        self.edit_btn.pack(side="left", padx=4)

        self.download_btn = ctk.CTkButton(
            action_frame, text="⬇  Скачать", width=180, height=46,
            fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
            text_color="white", font=ctk.CTkFont(size=14, weight="bold"),
            corner_radius=23, command=self.start
        )
        self.download_btn.pack(side="left", padx=4, before=self.edit_btn)

        self.cancel_btn = ctk.CTkButton(
            action_frame, text="⬛  Отмена", width=180, height=46,
            fg_color=T.ERROR, hover_color="#c0392b",
            text_color="white", font=ctk.CTkFont(size=14, weight="bold"),
            corner_radius=23, command=self.cancel
        )
        self.cancel_btn.pack(side="left", padx=4, before=self.edit_btn)
        self.cancel_btn.pack_forget()

        # Progress frame: bar + % справа, текст снизу
        self.progress_frame = ctk.CTkFrame(inner, fg_color="transparent")
        self.progress_frame.pack(fill="x", padx=80, pady=(16, 0))
        self.progress_frame.pack_forget()
        self.progress_frame.grid_columnconfigure(0, weight=1)

        self.progress_bar = ctk.CTkProgressBar(
            self.progress_frame, height=6,
            fg_color=T.BG_INPUT, progress_color=T.SUCCESS,
            corner_radius=3
        )
        self.progress_bar.grid(row=0, column=0, sticky="ew", pady=(4, 0))
        self.progress_bar.set(0)

        self.progress_percent = ctk.CTkLabel(
            self.progress_frame, text="0%",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=T.SUCCESS, width=48
        )
        self.progress_percent.grid(row=0, column=1, padx=(10, 0))

        self.progress_label = ctk.CTkLabel(
            self.progress_frame, text="",
            font=ctk.CTkFont(size=10),
            text_color=T.TEXT_SECONDARY, anchor="w"
        )
        self.progress_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _build_bottom(self):
        bottom = ctk.CTkFrame(self.root, fg_color=T.BG_CARD, height=32, corner_radius=0)
        bottom.pack(fill="x", side="bottom")
        bottom.pack_propagate(False)

        self.status_label = ctk.CTkLabel(
            bottom, text="Готово",
            font=ctk.CTkFont(size=10),
            text_color=T.TEXT_MUTED
        )
        self.status_label.pack(side="left", padx=16)

        self.ytdlp_label = ctk.CTkLabel(
            bottom, text="",
            font=ctk.CTkFont(size=10),
            text_color=T.TEXT_MUTED
        )
        self.ytdlp_label.pack(side="right", padx=16)

        self.open_folder_btn = ctk.CTkButton(
            bottom, text="📂 Открыть папку", width=110, height=22,
            font=ctk.CTkFont(size=10),
            fg_color="transparent", hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.ACCENT, command=self._open_folder
        )

    # ============ URL / PREVIEW ============

    def _url_changed_trace(self, *args):
        url = self._url_var.get().strip()
        if self._url_trace_id:
            self.root.after_cancel(self._url_trace_id)
        if not url:
            self._clear_preview()
            return
        self._url_trace_id = self.root.after(500, self._fetch_preview_fast)

    def _fetch_preview_fast(self):
        url = self.url.get().strip()
        if not url:
            return
        threading.Thread(target=self._preview_worker, args=(url,), daemon=True).start()

    def _preview_worker(self, url):
        try:
            platform = self._detect_platform(url)
            if platform == "YouTube":
                vid = self._extract_yt_id(url)
                thumb = f"https://img.youtube.com/vi/{vid}/mqdefault.jpg" if vid else ""
                self.root.after(0, lambda: self._show_preview(f"YouTube • {vid or '?'}", platform, thumb))
                self._fetch_title_bg(url)
            elif platform == "TikTok":
                vid = url.rstrip("/").split("/")[-1][:20]
                self.root.after(0, lambda: self._show_preview(f"TikTok • {vid}", platform, ""))
                self._fetch_title_bg(url)
            elif platform == "Pinterest":
                self.root.after(0, lambda: self._show_preview("Pinterest", platform, ""))
            else:
                self.root.after(0, lambda: self._show_preview("Видео", platform, ""))
        except Exception as e:
            self._log(f"preview error: {e}")

    def _fetch_title_bg(self, url):
        try:
            engine = DownloadEngine(cookies=self.cookies.get().strip() or None)
            info = engine.fetch_sync(url)
            if info and info.title:
                t = info.title[:60] + ("..." if len(info.title) > 60 else "")
                self.root.after(0, lambda: self.title_label.configure(
                    text=t, text_color=T.TEXT_PRIMARY
                ))
        except:
            pass

    def _show_preview(self, title, platform, thumb):
        self.title_label.configure(text=title, text_color=T.TEXT_PRIMARY)
        self.info_label.configure(text=platform)

        if thumb and PILLOW_OK:
            try:
                req = urllib.request.Request(thumb, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = resp.read()
                from io import BytesIO
                img = Image.open(BytesIO(data)).resize((100, 60), Image.Resampling.LANCZOS)
                self._preview_img = ctk.CTkImage(light_image=img, dark_image=img, size=(100, 60))
                self.thumb_label.configure(image=self._preview_img, text="")
            except:
                self.thumb_label.configure(text="🎬", image="")
        else:
            self.thumb_label.configure(text="🎬", image="")

    def _clear_preview(self):
        self._preview_img = None
        self.thumb_label.configure(text="🎬", image="")
        self.title_label.configure(text="Вставь ссылку для предпросмотра", text_color=T.TEXT_SECONDARY)
        self.info_label.configure(text="")

    # ============ DOWNLOAD ============

    def start(self):
        url = self.url.get().strip()
        if not url:
            messagebox.showwarning("Внимание", "Вставь ссылку")
            return
        if self.task and self.task.state not in (TaskState.DONE, TaskState.CANCELLED, TaskState.ERROR):
            return

        try:
            self.engine = DownloadEngine(cookies=self.cookies.get().strip() or None)
            errs = self.engine.validate()
            if errs:
                messagebox.showerror("Ошибка", "\n".join(errs))
                return
        except DownloadError as e:
            messagebox.showerror("Ошибка", str(e))
            return

        out = Path(self.outdir.get())
        tmp = out / ".temp"
        try:
            out.mkdir(parents=True, exist_ok=True)
            tmp.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не могу создать папку: {e}")
            return

        self.open_folder_btn.pack_forget()
        self.download_btn.pack_forget()
        self.cancel_btn.pack(side="left", padx=4, before=self.edit_btn)

        self.progress_frame.pack(fill="x", padx=80, pady=(16, 0))
        self.progress_bar.configure(mode="determinate")
        self.progress_bar.set(0)
        self.progress_percent.configure(text="0%")
        self.progress_label.configure(text="Получение информации...")
        self.status_label.configure(text="Получение информации...", text_color=T.WARNING)

        max_height = QUALITY_MAP.get(self.quality.get())
        dl_audio = self.audio_only.get()

        self.task = DownloadTask(self.engine)
        self.task.on_progress = lambda m: self.root.after(0, lambda: self._on_progress(m))
        self.task.on_progress_value = lambda f, s: self.root.after(0, lambda: self._on_progress_value(f, s))
        self.task.on_state = lambda s: self.root.after(0, lambda: self._on_state(s))
        self.task.on_done = lambda ok, msg: self.root.after(0, lambda: self._done(ok, msg))

        threading.Thread(
            target=self.task.run,
            args=(url, dl_audio, self.merge.get(), self.pref.get().strip(),
                  "best", out, tmp, max_height),
            daemon=True
        ).start()

    def _on_progress(self, msg):
        if msg.startswith("dl:"):
            self.progress_label.configure(text=f"Скачивание • {msg[3:].strip()}")
        elif msg:
            self.progress_label.configure(text=msg)
        self._log(msg)

    def _on_progress_value(self, fraction: float, stage: str = ""):
        self.progress_bar.set(fraction)
        pct = int(round(fraction * 100))
        self.progress_percent.configure(text=f"{pct}%")
        if stage:
            self.progress_label.configure(text=stage)
            self.status_label.configure(
                text=stage,
                text_color=T.SUCCESS if fraction >= 1.0 else T.WARNING
            )

    def _on_state(self, state):
        names = {
            TaskState.FETCHING: "Получение информации...",
            TaskState.DOWNLOADING: "Скачивание...",
            TaskState.MERGING: "Склейка аудио и видео...",
            TaskState.CONVERTING: "Конвертация...",
            TaskState.DONE: "Готово",
            TaskState.CANCELLED: "Отменено",
            TaskState.ERROR: "Ошибка",
        }
        self.status_label.configure(text=names.get(state, str(state)))

    def cancel(self):
        if self.task:
            self.task.cancel()

    def _done(self, ok, msg):
        self.cancel_btn.pack_forget()
        self.download_btn.pack(side="left", padx=4, before=self.edit_btn)

        if ok:
            self._on_progress_value(1.0, "Готово")
            self.root.after(4000, lambda: self.progress_frame.pack_forget())

            out = Path(self.outdir.get())
            files = [f for f in out.iterdir() if f.is_file() and f.suffix in ('.mp4', '.webm', '.mkv', '.m4a', '.mp3') and not f.name.startswith('.')]
            if files:
                self._last_downloaded_file = max(files, key=lambda x: x.stat().st_mtime)
                self.open_folder_btn.pack(side="right", padx=(0, 12))
        else:
            self.status_label.configure(text=f"❌ {msg}", text_color=T.ERROR)
            if "cancel" not in msg.lower():
                messagebox.showerror("Ошибка", msg)

        url = self.url.get().strip()
        title = self.title_label.cget("text")
        if title == "Вставь ссылку для предпросмотра":
            title = url
        self._add_history(title, url, self._last_downloaded_file if ok else None,
                          "OK" if ok else "FAIL", "")

    # ============ SETTINGS MODAL ============

    def _show_settings(self):
        win = ctk.CTkToplevel(self.root)
        win.title("Настройки")
        win.geometry("480x540")
        win.configure(fg_color=T.BG)
        win.transient(self.root)
        win.grab_set()

        temp_outdir = ctk.StringVar(value=self.outdir.get())
        temp_pref = ctk.StringVar(value=self.pref.get())
        temp_cookies = ctk.StringVar(value=self.cookies.get())
        temp_merge = ctk.BooleanVar(value=self.merge.get())

        ctk.CTkLabel(
            win, text="⚙ Настройки",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=T.TEXT_PRIMARY
        ).pack(anchor="w", padx=24, pady=(20, 16))

        ctk.CTkLabel(win, text="Папка для сохранения",
                    font=ctk.CTkFont(size=11), text_color=T.TEXT_SECONDARY).pack(anchor="w", padx=24)

        out_row = ctk.CTkFrame(win, fg_color="transparent")
        out_row.pack(fill="x", padx=24, pady=(4, 12))
        out_row.grid_columnconfigure(0, weight=1)

        ctk.CTkEntry(
            out_row, textvariable=temp_outdir,
            font=ctk.CTkFont(size=12),
            fg_color=T.BG_INPUT, border_color=T.BORDER,
            text_color=T.TEXT_PRIMARY, height=36
        ).grid(row=0, column=0, sticky="ew")

        ctk.CTkButton(
            out_row, text="Обзор", width=80, height=36,
            font=ctk.CTkFont(size=11),
            fg_color=T.BG_CHIP, hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_PRIMARY,
            command=lambda: temp_outdir.set(filedialog.askdirectory() or temp_outdir.get())
        ).grid(row=0, column=1, padx=(8, 0))

        ctk.CTkLabel(win, text="Язык аудио (например: ru, en)",
                    font=ctk.CTkFont(size=11), text_color=T.TEXT_SECONDARY).pack(anchor="w", padx=24)

        ctk.CTkEntry(
            win, textvariable=temp_pref,
            placeholder_text="Оставь пустым для авто",
            font=ctk.CTkFont(size=12),
            fg_color=T.BG_INPUT, border_color=T.BORDER,
            text_color=T.TEXT_PRIMARY, height=36
        ).pack(fill="x", padx=24, pady=(4, 12))

        ctk.CTkLabel(win, text="Cookies (для обхода bot-check)",
                    font=ctk.CTkFont(size=11), text_color=T.TEXT_SECONDARY).pack(anchor="w", padx=24)

        ctk.CTkComboBox(
            win, values=["", "chrome", "firefox", "edge", "brave"],
            variable=temp_cookies,
            font=ctk.CTkFont(size=12),
            fg_color=T.BG_INPUT, border_color=T.BORDER,
            text_color=T.TEXT_PRIMARY,
            button_color=T.BG_CHIP, button_hover_color=T.BG_CHIP_ACTIVE,
            dropdown_fg_color=T.BG_CARD, dropdown_text_color=T.TEXT_PRIMARY,
            height=36
        ).pack(fill="x", padx=24, pady=(4, 8))

        ctk.CTkLabel(win, text="Пусто = без cookies (по умолчанию)",
                    font=ctk.CTkFont(size=9), text_color=T.TEXT_MUTED).pack(anchor="w", padx=24, pady=(0, 12))

        ctk.CTkCheckBox(
            win, text="Склеивать аудио с видео в один файл",
            variable=temp_merge,
            font=ctk.CTkFont(size=12),
            text_color=T.TEXT_SECONDARY,
            fg_color=T.ACCENT,
            checkbox_width=18, checkbox_height=18,
            corner_radius=4
        ).pack(anchor="w", padx=24, pady=8)

        btn_row = ctk.CTkFrame(win, fg_color="transparent")
        btn_row.pack(fill="x", side="bottom", padx=24, pady=20)

        ctk.CTkButton(
            btn_row, text="Отмена", width=120, height=40,
            fg_color=T.BG_CHIP, hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=12),
            corner_radius=20, command=win.destroy
        ).pack(side="right", padx=(8, 0))

        def save():
            self.outdir.set(temp_outdir.get())
            self.pref.set(temp_pref.get())
            self.cookies.set(temp_cookies.get())
            self.merge.set(temp_merge.get())
            self._save_settings()
            win.destroy()

        ctk.CTkButton(
            btn_row, text="💾 Сохранить", width=140, height=40,
            fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
            text_color="white", font=ctk.CTkFont(size=12, weight="bold"),
            corner_radius=20, command=save
        ).pack(side="right")

    # ============ HISTORY MODAL ============

    def _show_history(self):
        win = ctk.CTkToplevel(self.root)
        win.title("История")
        win.geometry("700x500")
        win.configure(fg_color=T.BG)
        win.transient(self.root)

        ctk.CTkLabel(
            win, text="🕐 История загрузок",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=T.TEXT_PRIMARY
        ).pack(anchor="w", padx=20, pady=(20, 12))

        scroll = ctk.CTkScrollableFrame(win, fg_color=T.BG)
        scroll.pack(fill="both", expand=True, padx=16, pady=8)

        if not self._history:
            ctk.CTkLabel(
                scroll, text="Пока нет загрузок",
                font=ctk.CTkFont(size=14),
                text_color=T.TEXT_MUTED
            ).pack(pady=40)
            return

        for entry in self._history[:30]:
            card = ctk.CTkFrame(scroll, fg_color=T.BG_CARD, corner_radius=10)
            card.pack(fill="x", pady=4)

            status = entry.get('status', '?')
            dot_color = T.SUCCESS if status == 'OK' else T.ERROR

            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=10)

            ctk.CTkLabel(
                row, text="●", font=ctk.CTkFont(size=14),
                text_color=dot_color
            ).pack(side="left", padx=(0, 8))

            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True)

            ctk.CTkLabel(
                info, text=entry.get('title', '?')[:60],
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=T.TEXT_PRIMARY, anchor="w"
            ).pack(anchor="w", fill="x")

            ctk.CTkLabel(
                info, text=entry.get('date', '?'),
                font=ctk.CTkFont(size=10),
                text_color=T.TEXT_MUTED, anchor="w"
            ).pack(anchor="w", fill="x")

            ctk.CTkButton(
                row, text="📋", width=32, height=28,
                fg_color="transparent", hover_color=T.BG_CHIP_ACTIVE,
                text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=12),
                command=lambda u=entry.get('url', ''): self._copy_url(u)
            ).pack(side="right", padx=2)

    def _copy_url(self, url):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.status_label.configure(text="✅ URL скопирован", text_color=T.SUCCESS)
            self.root.after(2000, lambda: self.status_label.configure(text="Готово", text_color=T.TEXT_MUTED))
        except:
            pass

    # ============ PREVIEW EDITOR ============

    def _open_preview(self):
        url = self.url.get().strip() or self._current_url
        if not url:
            messagebox.showinfo("Нарезка", "Сначала вставь ссылку")
            return
        if not PREVIEW_EDITOR_OK:
            messagebox.showerror("Ошибка", "preview_editor не найден")
            return
        title = self.title_label.cget("text") or "Preview"
        try:
            preview_editor.run_editor(
                url, title, self.outdir.get(),
                master=self.root, cookie_args=self._cookie_cmd()
            )
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не могу открыть редактор: {e}")

    # ============ HELPERS ============

    def _on_audio_toggle(self):
        self.quality_menu.configure(state="disabled" if self.audio_only.get() else "normal")

    def _cookie_cmd(self) -> list:
        c = self.cookies.get().strip()
        if not c:
            return []
        p = Path(c).expanduser()
        if p.suffix.lower() == ".txt" and p.exists():
            return ["--cookies", str(p)]
        return ["--cookies-from-browser", c]

    def _detect_platform(self, url):
        u = url.lower()
        if any(x in u for x in ['youtube.com', 'youtu.be']): return 'YouTube'
        if 'tiktok.com' in u: return 'TikTok'
        if 'pinterest' in u or 'pin.it' in u: return 'Pinterest'
        return 'Видео'

    def _extract_yt_id(self, url):
        patterns = [
            r'(?:youtube\.com\/watch\?v=|youtu\.be\/|youtube\.com\/embed\/|youtube\.com\/v\/|youtube\.com\/shorts\/)([a-zA-Z0-9_-]{11})',
        ]
        for p in patterns:
            m = re.search(p, url)
            if m: return m.group(1)
        if 'v=' in url:
            return url.split('v=')[-1].split('&')[0][:11]
        return ''

    def _paste(self):
        try:
            self._url_var.set(self.root.clipboard_get().strip())
        except:
            pass

    def _open_folder(self):
        target = None
        if self._last_downloaded_file and self._last_downloaded_file.exists():
            target = str(self._last_downloaded_file.parent)
        else:
            out = self.outdir.get()
            if Path(out).exists():
                target = out
        if target:
            if sys.platform == "win32":
                os.startfile(target)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])

    def _log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {msg}")

    def _check_ytdlp_version_bg(self):
        def worker():
            try:
                engine = DownloadEngine(cookies=None)
                ver = engine.get_ytdlp_version()
                if ver:
                    self.root.after(0, lambda: self.ytdlp_label.configure(text=f"yt-dlp {ver}"))
            except:
                pass
        threading.Thread(target=worker, daemon=True).start()

        def _check_updates_bg(self):
            """Фоновая проверка обновлений через GitHub Releases."""
            def worker():
                try:
                    import urllib.request, json
                    from packaging import version

                    url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
                    req = urllib.request.Request(
                        url, headers={"User-Agent": f"PhoenixSave/{APP_VERSION}"}
                    )
                    with urllib.request.urlopen(req, timeout=8) as resp:
                        data = json.loads(resp.read().decode("utf-8"))

                    latest = (data.get("tag_name") or "").lstrip("v")
                    if latest and version.parse(latest) > version.parse(APP_VERSION):
                        html_url = data.get(
                            "html_url",
                            f"https://github.com/{GITHUB_REPO}/releases/latest"
                        )
                        self.root.after(0, lambda: self._notify_update(latest, html_url))
                except Exception:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def _notify_update(self, latest: str, url: str):
        if messagebox.askyesno(
            "Доступно обновление",
            f"Вышла новая версия {latest}.\n\nОткрыть страницу загрузки?"
        ):
            import webbrowser
            webbrowser.open(url)
    
    def _update_ytdlp(self):
        self.status_label.configure(text="Обновление yt-dlp...", text_color=T.WARNING)
        def worker():
            try:
                engine = DownloadEngine(cookies=None)
                ok, msg = engine.update_ytdlp()
                self.root.after(0, lambda: self._update_done(ok, msg))
            except Exception as e:
                self.root.after(0, lambda: self._update_done(False, str(e)))
        threading.Thread(target=worker, daemon=True).start()

    def _update_done(self, ok, msg):
        self._log(f"yt-dlp update: {msg}")
        if ok:
            self.status_label.configure(text=f"✅ yt-dlp: {msg}", text_color=T.SUCCESS)
            self._check_ytdlp_version_bg()
        else:
            self.status_label.configure(text=f"❌ {msg}", text_color=T.ERROR)
            messagebox.showerror("Ошибка обновления", msg)

    # ============ STORAGE ============

    def _ensure_defaults(self):
        if not self._settings_file.exists():
            try:
                with open(self._settings_file, 'w', encoding='utf-8') as f:
                    json.dump({
                        "outdir": str(Path.home() / "Downloads"),
                        "pref": "", "dl_audio": False,
                        "merge": True, "cookies": ""
                    }, f, indent=2, ensure_ascii=False)
            except:
                pass
        if not self._history_file.exists():
            try:
                with open(self._history_file, 'w', encoding='utf-8') as f:
                    json.dump([], f)
            except:
                pass

    def _load_settings(self):
        try:
            if self._settings_file.exists():
                with open(self._settings_file, 'r', encoding='utf-8') as f:
                    s = json.load(f)
                self.outdir.set(s.get('outdir', str(Path.home() / "Downloads")))
                self.pref.set(s.get('pref', ''))
                self.merge.set(s.get('merge', True))
                self.cookies.set(s.get('cookies', ''))
                self.audio_only.set(s.get('dl_audio', False))
        except:
            pass

    def _save_settings(self):
        try:
            with open(self._settings_file, 'w', encoding='utf-8') as f:
                json.dump({
                    'outdir': self.outdir.get(),
                    'pref': self.pref.get(),
                    'dl_audio': self.audio_only.get(),
                    'merge': self.merge.get(),
                    'cookies': self.cookies.get().strip(),
                }, f, indent=2, ensure_ascii=False)
            self.status_label.configure(text="💾 Настройки сохранены", text_color=T.SUCCESS)
            self.root.after(2000, lambda: self.status_label.configure(text="Готово", text_color=T.TEXT_MUTED))
        except:
            pass

    def _load_history(self):
        try:
            if self._history_file.exists():
                with open(self._history_file, 'r', encoding='utf-8') as f:
                    self._history = json.load(f)
        except:
            self._history = []

    def _save_history(self):
        try:
            with open(self._history_file, 'w', encoding='utf-8') as f:
                json.dump(self._history, f, indent=2, ensure_ascii=False)
        except:
            pass

    def _add_history(self, title, url, filepath, status, thumb):
        entry = {
            'date': datetime.now().strftime('%Y-%m-%d %H:%M'),
            'title': title[:80] + '...' if len(title) > 80 else title,
            'url': url,
            'file': str(filepath) if filepath else '',
            'status': status,
            'thumb': thumb,
        }
        self._history.insert(0, entry)
        self._history = self._history[:50]
        self._save_history()


if __name__ == "__main__":
    root = ctk.CTk()
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (app._save_settings(), root.destroy()))
    root.mainloop()