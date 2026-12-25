"""YouTube Downloader — Удобный современный интерфейс"""

import customtkinter as ctk
import tkinter as tk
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
    BG = "#0d0d12"
    BG_ELEVATED = "#12121a"
    BG_CARD = "#17171f"
    BG_CARD_HOVER = "#1d1d28"
    BG_INPUT = "#1c1c26"
    BG_CHIP = "#1c1c26"
    BG_CHIP_ACTIVE = "#262636"

    BORDER = "#252530"
    BORDER_HOVER = "#333340"

    TEXT_PRIMARY = "#f2f2f7"
    TEXT_SECONDARY = "#9a9aa8"
    TEXT_MUTED = "#5e5e70"

    ACCENT = "#ff6b35"
    ACCENT_HOVER = "#ff8555"
    ACCENT_DIM = "#2a1a12"

    SUCCESS = "#10b981"
    SUCCESS_HOVER = "#0d9668"
    SUCCESS_DIM = "#12241e"

    ERROR = "#ef4444"
    ERROR_HOVER = "#dc2626"
    ERROR_DIM = "#2a1515"

    WARNING = "#f59e0b"
    WARNING_DIM = "#2a2010"

    INFO = "#3b82f6"
    INFO_DIM = "#152035"


DEFAULT_QUALITIES = ["auto", "1080p", "720p", "480p", "360p"]

PLATFORM_COLORS = {
    "YouTube": "#ef4444",
    "TikTok": "#ec4899",
    "Pinterest": "#e60023",
    "Видео": "#6366f1",
}

PLATFORM_EMOJI = {
    "YouTube": "▶",
    "TikTok": "♪",
    "Pinterest": "📌",
    "Видео": "🎬",
}


class QueueItem:
    def __init__(self, url, title, audio_only, merge, pref, max_height):
        self.url = url
        self.title = title
        self.audio_only = audio_only
        self.merge = merge
        self.pref = pref
        self.max_height = max_height
        self.status = "pending"
        self.progress = 0.0
        self.stage = "Ожидание"
        self.task = None
        self.file = None
        self.error = ""
        self.widgets = {}


class App:
    def __init__(self, root: ctk.CTk):
        self.root = root
        self.root.title("Phoenix Save")
        self.root.geometry("900x740")
        self.root.minsize(760, 640)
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
        self._url_trace_id = None
        self._current_page = "home"

        self._queue_items = []
        self._queue_lock = threading.Lock()
        self._queue_running = False

        self._toasts = []
        self._thumb_cache = {}

        self._ensure_defaults()
        self._load_history()
        self._load_settings()
        self._build()
        self._check_ytdlp_version_bg()
        self._check_updates_bg()

        self.root.bind('<Control-h>', lambda e: self._show_page("history"))
        self.root.bind('<Control-s>', lambda e: self._show_page("settings"))
        self.root.after(100, lambda: self.url.focus())

    # ============ THUMBNAILS ============

    def _load_thumb(self, url: str, label: ctk.CTkLabel, size=(80, 45)):
        if not url or not PILLOW_OK:
            return
        if url in self._thumb_cache:
            try:
                label.configure(image=self._thumb_cache[url], text="")
            except Exception:
                pass
            return

        def worker():
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = resp.read()
                from io import BytesIO
                img = Image.open(BytesIO(data)).resize(size, Image.Resampling.LANCZOS)
                ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=size)
                self._thumb_cache[url] = ctk_img
                self.root.after(0, lambda: self._apply_thumb(label, ctk_img))
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _apply_thumb(self, label, ctk_img):
        try:
            if label.winfo_exists():
                label.configure(image=ctk_img, text="")
        except Exception:
            pass

    def _get_thumb_url(self, url: str) -> str:
        u = url.lower()
        if any(x in u for x in ['youtube.com', 'youtu.be']):
            vid = self._extract_yt_id(url)
            if vid:
                return f"https://img.youtube.com/vi/{vid}/mqdefault.jpg"
        return ""

    # ============ TOAST ============

    def _toast(self, message: str, kind: str = "info"):
        palette = {
            "info": T.INFO,
            "success": T.SUCCESS,
            "error": T.ERROR,
            "warning": T.WARNING,
        }
        icons = {
            "info": "ℹ",
            "success": "✓",
            "error": "✕",
            "warning": "!",
        }
        color = palette.get(kind, T.INFO)
        icon = icons.get(kind, "•")

        try:
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.configure(bg=T.BG_CARD)

            outer = tk.Frame(win, bg=T.BG_CARD, highlightbackground=color, highlightthickness=1)
            outer.pack(fill="both", expand=True)

            bar = tk.Frame(outer, bg=color, width=4)
            bar.pack(side="left", fill="y")

            inner = tk.Frame(outer, bg=T.BG_CARD)
            inner.pack(side="left", fill="both", expand=True, padx=14, pady=10)

            tk.Label(inner, text=icon, bg=T.BG_CARD, fg=color,
                     font=("Segoe UI", 12, "bold")).pack(side="left", padx=(0, 10))
            tk.Label(inner, text=message, bg=T.BG_CARD, fg=T.TEXT_PRIMARY,
                     font=("Segoe UI", 11)).pack(side="left")

            win.update_idletasks()
            self._toasts.append(win)
            self._reposition_toasts()
            win.after(3000, lambda: self._dismiss_toast(win))
        except Exception as e:
            self._log(f"toast error: {e}")

    def _dismiss_toast(self, win):
        try:
            if win in self._toasts:
                self._toasts.remove(win)
        except Exception:
            pass
        try:
            win.destroy()
        except Exception:
            pass
        self._reposition_toasts()

    def _reposition_toasts(self):
        try:
            base_x = self.root.winfo_rootx() + self.root.winfo_width()
            base_y = self.root.winfo_rooty() + self.root.winfo_height() - 60
        except Exception:
            return

        y_offset = 0
        for win in reversed(self._toasts):
            try:
                win.update_idletasks()
                w = win.winfo_reqwidth()
                h = win.winfo_reqheight()
                x = base_x - w - 20
                y = base_y - h - y_offset
                win.geometry(f"{w}x{h}+{x}+{y}")
                y_offset += h + 8
            except Exception:
                pass

    # ============ CLIPBOARD (RU LAYOUT FIX) ============

    def _get_clipboard(self) -> str:
        for t in ("UTF8_STRING", "STRING"):
            try:
                val = self.root.clipboard_get(type=t)
                if val:
                    return val.strip()
            except Exception:
                continue
        try:
            return self.root.clipboard_get().strip()
        except Exception:
            return ""

    def _entry_selected_text(self, widget) -> str:
        entry = widget._entry if hasattr(widget, "_entry") else widget
        try:
            if entry.selection_present():
                return entry.get(entry.index("sel.first"), entry.index("sel.last"))
        except Exception:
            pass
        return ""

    def _insert_clipboard(self, widget):
        text = self._get_clipboard()
        if not text:
            return
        entry = widget._entry if hasattr(widget, "_entry") else widget
        try:
            if entry.selection_present():
                entry.delete("sel.first", "sel.last")
            entry.insert(entry.index("insert"), text)
        except Exception:
            try:
                widget.delete(0, "end")
                widget.insert(0, text)
            except Exception:
                pass

    def _on_entry_ctrl_key(self, event, widget):
        if not (event.state & 0x4):
            return None
        kc = event.keycode
        entry = widget._entry if hasattr(widget, "_entry") else widget
        try:
            if kc == 86 or event.keysym.lower() in ("v", "м"):
                self._insert_clipboard(widget)
                return "break"
            if kc == 67 or event.keysym.lower() in ("c", "с"):
                txt = self._entry_selected_text(widget)
                if txt:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(txt)
                return "break"
            if kc == 88 or event.keysym.lower() in ("x", "ч"):
                txt = self._entry_selected_text(widget)
                if txt:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(txt)
                    entry.delete("sel.first", "sel.last")
                return "break"
            if kc == 65 or event.keysym.lower() in ("a", "ф"):
                entry.selection_range(0, "end")
                entry.icursor("end")
                return "break"
        except Exception:
            return "break"
        return None

    def _show_entry_menu(self, event, widget):
        menu = tk.Menu(
            self.root, tearoff=0,
            bg=T.BG_CARD, fg=T.TEXT_PRIMARY,
            activebackground=T.ACCENT, activeforeground="white",
            bd=0, relief="flat"
        )
        menu.add_command(label="Вставить", command=lambda: self._insert_clipboard(widget))
        menu.add_command(label="Копировать", command=lambda: self._copy_selected(widget))
        menu.add_command(label="Вырезать", command=lambda: self._cut_selected(widget))
        menu.add_separator()
        menu.add_command(label="Очистить", command=lambda: self._clear_entry(widget))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _copy_selected(self, widget):
        txt = self._entry_selected_text(widget)
        if txt:
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)

    def _cut_selected(self, widget):
        txt = self._entry_selected_text(widget)
        if txt:
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)
            entry = widget._entry if hasattr(widget, "_entry") else widget
            entry.delete("sel.first", "sel.last")

    def _clear_entry(self, widget):
        try:
            entry = widget._entry if hasattr(widget, "_entry") else widget
            entry.delete(0, "end")
        except Exception:
            pass

    def _setup_entry(self, widget):
        widget.bind("<Control-KeyPress>", lambda e, w=widget: self._on_entry_ctrl_key(e, w))
        widget.bind("<Button-3>", lambda e, w=widget: self._show_entry_menu(e, w))

    # ============ STYLING HELPERS ============

    def _style_btn(self, btn, bg, hover, fg="white", border=None):
        def on_enter(e):
            btn.configure(fg_color=hover)
            if border:
                btn.configure(border_color=hover)
        def on_leave(e):
            btn.configure(fg_color=bg)
            if border:
                btn.configure(border_color=border)
        btn.bind("<Enter>", on_enter)
        btn.bind("<Leave>", on_leave)

    def _make_badge(self, parent, text: str, color: str):
        return ctk.CTkLabel(
            parent, text=text,
            font=ctk.CTkFont(size=9, weight="bold"),
            text_color="white",
            fg_color=color,
            corner_radius=6,
            height=18,
            padx=8,
        )

    def _bind_focus_glow(self, entry, frame):
        def on_focus(e):
            try:
                frame.configure(border_color=T.ACCENT)
            except Exception:
                pass
        def on_blur(e):
            try:
                frame.configure(border_color=T.BORDER)
            except Exception:
                pass
        entry.bind("<FocusIn>", on_focus)
        entry.bind("<FocusOut>", on_blur)

    # ============ BUILD ============

    def _build(self):
        self._build_topbar()
        self._build_bottom()
        self._build_content()

    def _build_topbar(self):
        bar = ctk.CTkFrame(self.root, fg_color=T.BG_ELEVATED, height=58, corner_radius=0)
        bar.pack(fill="x", side="top")
        bar.pack_propagate(False)

        brand = ctk.CTkFrame(bar, fg_color="transparent")
        brand.pack(side="left", padx=20)

        ctk.CTkLabel(
            brand, text="🎬",
            font=ctk.CTkFont(size=20),
            text_color=T.TEXT_PRIMARY
        ).pack(side="left")

        ctk.CTkLabel(
            brand, text="Phoenix Save",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=T.TEXT_PRIMARY
        ).pack(side="left", padx=(8, 0))

        ctk.CTkLabel(
            brand, text=f"v{APP_VERSION}",
            font=ctk.CTkFont(size=10),
            text_color=T.TEXT_MUTED
        ).pack(side="left", padx=(10, 0))

        self._nav_frame = ctk.CTkFrame(bar, fg_color="transparent")
        self._nav_frame.pack(side="right", padx=16)

        self._nav_btns = {}
        for key, icon, label in [
            ("home", "🏠", "Главная"),
            ("queue", "📋", "Очередь"),
            ("history", "🕐", "История"),
            ("settings", "⚙", "Настройки"),
        ]:
            btn = ctk.CTkButton(
                self._nav_frame, text=f"{icon}  {label}", height=36, corner_radius=10,
                font=ctk.CTkFont(size=11, weight="bold"),
                fg_color="transparent", hover_color=T.BG_CARD_HOVER,
                text_color=T.TEXT_SECONDARY,
                command=lambda k=key: self._show_page(k)
            )
            btn.pack(side="left", padx=3)
            self._nav_btns[key] = btn

    def _build_bottom(self):
        bottom = ctk.CTkFrame(self.root, fg_color=T.BG_ELEVATED, height=34, corner_radius=0)
        bottom.pack(fill="x", side="bottom")
        bottom.pack_propagate(False)

        self.status_label = ctk.CTkLabel(
            bottom, text="Готово",
            font=ctk.CTkFont(size=10),
            text_color=T.TEXT_MUTED
        )
        self.status_label.pack(side="left", padx=20)

        self.ytdlp_label = ctk.CTkLabel(
            bottom, text="",
            font=ctk.CTkFont(size=10),
            text_color=T.TEXT_MUTED
        )
        self.ytdlp_label.pack(side="right", padx=20)

    def _build_content(self):
        self._content = ctk.CTkFrame(self.root, fg_color=T.BG)
        self._content.pack(fill="both", expand=True)

        self._pages = {
            "home": self._build_home_page(),
            "queue": self._build_queue_page(),
            "history": self._build_history_page(),
            "settings": self._build_settings_page(),
        }
        self._show_page("home")

    # ============ HOME PAGE ============

    def _build_home_page(self):
        page = ctk.CTkFrame(self._content, fg_color=T.BG)

        inner = ctk.CTkFrame(page, fg_color="transparent")
        inner.pack(fill="both", expand=True, pady=(16, 0))

        ctk.CTkLabel(
            inner, text="🎬",
            font=ctk.CTkFont(size=48),
            text_color=T.TEXT_PRIMARY
        ).pack(pady=(0, 4))

        ctk.CTkLabel(
            inner, text="Вставь ссылку и скачай видео",
            font=ctk.CTkFont(size=13),
            text_color=T.TEXT_SECONDARY
        ).pack(pady=(0, 16))

        # URL input
        url_frame = ctk.CTkFrame(
            inner, fg_color=T.BG_INPUT,
            corner_radius=16, border_width=2, border_color=T.BORDER,
            height=56
        )
        url_frame.pack(fill="x", padx=90)
        url_frame.pack_propagate(False)
        url_frame.grid_columnconfigure(0, weight=1)
        url_frame.grid_rowconfigure(0, weight=1)
        self._url_frame = url_frame

        self.url = ctk.CTkEntry(
            url_frame,
            font=ctk.CTkFont(size=14),
            placeholder_text="YouTube, TikTok, Pinterest...",
            textvariable=self._url_var,
            fg_color="transparent",
            border_width=0,
            text_color=T.TEXT_PRIMARY,
            placeholder_text_color=T.TEXT_MUTED,
            height=44
        )
        self.url.grid(row=0, column=0, sticky="ew", padx=(18, 8))
        self.url.bind('<Return>', lambda e: self.start())
        self._setup_entry(self.url)
        self._bind_focus_glow(self.url, url_frame)
        self._url_var.trace_add('write', self._url_changed_trace)

        ctk.CTkButton(
            url_frame, text="📋", width=38, height=38,
            fg_color="transparent", hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=15),
            corner_radius=10, command=self._paste
        ).grid(row=0, column=1, padx=(0, 4))

        ctk.CTkButton(
            url_frame, text="✕", width=36, height=36,
            fg_color="transparent", hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_MUTED, font=ctk.CTkFont(size=13),
            corner_radius=10, command=lambda: self._url_var.set("")
        ).grid(row=0, column=2, padx=(0, 8))

        # Options row
        opts = ctk.CTkFrame(inner, fg_color="transparent")
        opts.pack(pady=(12, 0))

        ctk.CTkLabel(
            opts, text="Качество",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=T.TEXT_MUTED
        ).pack(side="left", padx=(0, 8))

        self.quality_menu = ctk.CTkOptionMenu(
            opts, values=DEFAULT_QUALITIES,
            variable=self.quality,
            width=110, height=32,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=T.BG_INPUT,
            button_color=T.BG_CHIP,
            button_hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_PRIMARY,
            dropdown_fg_color=T.BG_CARD,
            dropdown_text_color=T.TEXT_PRIMARY,
            dropdown_hover_color=T.ACCENT,
            corner_radius=8,
        )
        self.quality_menu.pack(side="left", padx=(0, 18))

        ctk.CTkCheckBox(
            opts, text="Только аудио", variable=self.audio_only,
            font=ctk.CTkFont(size=11),
            text_color=T.TEXT_SECONDARY,
            fg_color=T.ACCENT,
            hover_color=T.ACCENT_HOVER,
            border_color=T.BORDER_HOVER,
            checkbox_width=18, checkbox_height=18,
            corner_radius=5,
            command=self._on_audio_toggle
        ).pack(side="left")

        # Preview card — bigger
        self.preview_frame = ctk.CTkFrame(
            inner, fg_color=T.BG_CARD,
            corner_radius=16, border_width=1, border_color=T.BORDER
        )
        self.preview_frame.pack(fill="x", padx=90, pady=(16, 0))

        self.preview_inner = ctk.CTkFrame(self.preview_frame, fg_color="transparent")
        self.preview_inner.pack(padx=18, pady=14, fill="x")

        self.thumb_label = ctk.CTkLabel(
            self.preview_inner, text="🎬",
            font=ctk.CTkFont(size=48),
            width=240, height=135,
            text_color=T.TEXT_MUTED,
            fg_color=T.BG_INPUT,
            corner_radius=10
        )
        self.thumb_label.pack(side="left", padx=(0, 18))

        info_frame = ctk.CTkFrame(self.preview_inner, fg_color="transparent")
        info_frame.pack(side="left", fill="both", expand=True)

        self.title_label = ctk.CTkLabel(
            info_frame, text="Вставь ссылку для предпросмотра",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=T.TEXT_SECONDARY, anchor="w",
            wraplength=380, justify="left"
        )
        self.title_label.pack(anchor="w", fill="x")

        badges_row = ctk.CTkFrame(info_frame, fg_color="transparent")
        badges_row.pack(anchor="w", pady=(8, 0))

        self.platform_badge = self._make_badge(badges_row, "—", T.TEXT_MUTED)
        self.platform_badge.pack(side="left", padx=(0, 6))

        self.info_label = ctk.CTkLabel(
            badges_row, text="",
            font=ctk.CTkFont(size=11),
            text_color=T.TEXT_MUTED, anchor="w"
        )
        self.info_label.pack(side="left", padx=(4, 0))

        # Action buttons
        self.action_frame = ctk.CTkFrame(inner, fg_color="transparent")
        self.action_frame.pack(pady=(18, 0))

        self.download_btn = ctk.CTkButton(
            self.action_frame, text="⬇  Скачать", width=150, height=48,
            fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
            text_color="white", font=ctk.CTkFont(size=14, weight="bold"),
            corner_radius=24, command=self.start,
            border_width=0
        )
        self.download_btn.pack(side="left", padx=4)
        self._style_btn(self.download_btn, T.ACCENT, T.ACCENT_HOVER)

        self.queue_btn = ctk.CTkButton(
            self.action_frame, text="➕  В очередь", width=160, height=48,
            fg_color=T.BG_CARD, hover_color=T.BG_CARD_HOVER,
            text_color=T.TEXT_PRIMARY, font=ctk.CTkFont(size=13, weight="bold"),
            corner_radius=24, command=self._add_to_queue,
            border_width=1, border_color=T.BORDER
        )
        self.queue_btn.pack(side="left", padx=4)

        self.cancel_btn = ctk.CTkButton(
            self.action_frame, text="⬛  Отмена", width=150, height=48,
            fg_color=T.ERROR, hover_color=T.ERROR_HOVER,
            text_color="white", font=ctk.CTkFont(size=14, weight="bold"),
            corner_radius=24, command=self.cancel
        )

        self.edit_btn = ctk.CTkButton(
            self.action_frame, text="✂  Нарезать", width=140, height=48,
            fg_color=T.BG_CARD, hover_color=T.BG_CARD_HOVER,
            text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=13),
            corner_radius=24, command=self._open_preview,
            border_width=1, border_color=T.BORDER
        )
        self.edit_btn.pack(side="left", padx=4)

        self.open_folder_btn = ctk.CTkButton(
            self.action_frame, text="📂  Открыть папку", width=180, height=48,
            fg_color=T.SUCCESS, hover_color=T.SUCCESS_HOVER,
            text_color="white", font=ctk.CTkFont(size=13, weight="bold"),
            corner_radius=24, command=self._open_folder
        )

        # Progress frame
        self.progress_frame = ctk.CTkFrame(inner, fg_color="transparent")
        self.progress_frame.pack(fill="x", padx=90, pady=(16, 0))
        self.progress_frame.pack_forget()
        self.progress_frame.grid_columnconfigure(0, weight=1)

        self.progress_bar = ctk.CTkProgressBar(
            self.progress_frame, height=8,
            fg_color=T.BG_INPUT, progress_color=T.SUCCESS,
            corner_radius=4
        )
        self.progress_bar.grid(row=0, column=0, sticky="ew")
        self.progress_bar.set(0)

        self.progress_percent = ctk.CTkLabel(
            self.progress_frame, text="0%",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=T.SUCCESS, width=56
        )
        self.progress_percent.grid(row=0, column=1, padx=(12, 0))

        self.progress_label = ctk.CTkLabel(
            self.progress_frame, text="",
            font=ctk.CTkFont(size=11),
            text_color=T.TEXT_SECONDARY, anchor="w"
        )
        self.progress_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))

        return page

    # ============ QUEUE PAGE ============

    def _build_queue_page(self):
        page = ctk.CTkFrame(self._content, fg_color=T.BG)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 12))

        ctk.CTkLabel(
            header, text="📋  Очередь загрузок",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=T.TEXT_PRIMARY
        ).pack(side="left")

        btn_frame = ctk.CTkFrame(header, fg_color="transparent")
        btn_frame.pack(side="right")

        ctk.CTkButton(
            btn_frame, text="Очистить выполненные", width=180, height=32,
            fg_color=T.BG_CARD, hover_color=T.BG_CARD_HOVER,
            text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=11),
            corner_radius=10, border_width=1, border_color=T.BORDER,
            command=self._clear_done_queue
        ).pack(side="left", padx=3)

        ctk.CTkButton(
            btn_frame, text="Очистить всё", width=120, height=32,
            fg_color=T.BG_CARD, hover_color=T.ERROR_DIM,
            text_color=T.ERROR, font=ctk.CTkFont(size=11),
            corner_radius=10, border_width=1, border_color=T.BORDER,
            command=self._clear_all_queue
        ).pack(side="left", padx=3)

        self.queue_scroll = ctk.CTkScrollableFrame(page, fg_color=T.BG)
        self.queue_scroll.pack(fill="both", expand=True, padx=20, pady=(0, 16))

        empty_frame = ctk.CTkFrame(self.queue_scroll, fg_color="transparent")
        empty_frame.pack(pady=80)
        self.queue_empty_frame = empty_frame

        ctk.CTkLabel(
            empty_frame, text="📭",
            font=ctk.CTkFont(size=48),
            text_color=T.TEXT_MUTED
        ).pack()
        ctk.CTkLabel(
            empty_frame, text="Очередь пуста",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color=T.TEXT_SECONDARY
        ).pack(pady=(12, 4))
        ctk.CTkLabel(
            empty_frame, text="Нажми «➕ В очередь» на главной,\nчтобы добавить ссылку",
            font=ctk.CTkFont(size=12),
            text_color=T.TEXT_MUTED, justify="center"
        ).pack()

        return page

    def _build_queue_row(self, item: QueueItem):
        card = ctk.CTkFrame(
            self.queue_scroll, fg_color=T.BG_CARD,
            corner_radius=12, border_width=1, border_color=T.BORDER
        )
        card.pack(fill="x", pady=5)

        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(12, 6))

        dot = ctk.CTkLabel(row, text="●", font=ctk.CTkFont(size=14),
                           text_color=T.TEXT_MUTED, width=20)
        dot.pack(side="left", padx=(0, 8))

        info = ctk.CTkFrame(row, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)

        title_text = item.title[:60] + ("..." if len(item.title) > 60 else "")
        title_lbl = ctk.CTkLabel(
            info, text=title_text,
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=T.TEXT_PRIMARY, anchor="w"
        )
        title_lbl.pack(anchor="w", fill="x")

        stage_lbl = ctk.CTkLabel(
            info, text=item.stage,
            font=ctk.CTkFont(size=10),
            text_color=T.TEXT_MUTED, anchor="w"
        )
        stage_lbl.pack(anchor="w", fill="x", pady=(3, 0))

        btns = ctk.CTkFrame(row, fg_color="transparent")
        btns.pack(side="right")

        cancel_btn = ctk.CTkButton(
            btns, text="✕", width=32, height=32,
            fg_color="transparent", hover_color=T.BG_CARD_HOVER,
            text_color=T.WARNING, font=ctk.CTkFont(size=13, weight="bold"),
            corner_radius=8, command=lambda: self._cancel_queue_item(item)
        )
        cancel_btn.pack(side="left", padx=2)

        remove_btn = ctk.CTkButton(
            btns, text="🗑", width=32, height=32,
            fg_color="transparent", hover_color=T.ERROR_DIM,
            text_color=T.ERROR, font=ctk.CTkFont(size=12),
            corner_radius=8, command=lambda: self._remove_queue_item(item)
        )
        remove_btn.pack(side="left", padx=2)

        prog = ctk.CTkProgressBar(
            card, height=6, fg_color=T.BG_INPUT,
            progress_color=T.SUCCESS, corner_radius=3
        )
        prog.pack(fill="x", padx=16, pady=(2, 12))
        prog.set(0)

        item.widgets = {
            "card": card,
            "dot": dot,
            "title": title_lbl,
            "stage": stage_lbl,
            "progress": prog,
            "cancel": cancel_btn,
            "remove": remove_btn,
        }

    def _update_queue_row(self, item: QueueItem):
        w = item.widgets
        if not w:
            return
        try:
            if not w["card"].winfo_exists():
                return
        except Exception:
            return

        try:
            if item.status == "pending":
                w["dot"].configure(text_color=T.TEXT_MUTED)
                w["stage"].configure(text="⏸ Ожидание", text_color=T.TEXT_MUTED)
                w["progress"].configure(progress_color=T.TEXT_MUTED)
                w["progress"].set(0)
                w["cancel"].configure(text_color=T.WARNING)
            elif item.status == "downloading":
                w["dot"].configure(text_color=T.WARNING)
                stage = item.stage or "Скачивание..."
                w["stage"].configure(text=stage, text_color=T.WARNING)
                w["progress"].configure(progress_color=T.WARNING)
                w["progress"].set(item.progress)
                w["cancel"].configure(text_color=T.WARNING)
            elif item.status == "done":
                w["dot"].configure(text_color=T.SUCCESS)
                fname = item.file.name if item.file else ""
                w["stage"].configure(text=f"✓ Готово: {fname}", text_color=T.SUCCESS)
                w["progress"].configure(progress_color=T.SUCCESS)
                w["progress"].set(1.0)
                w["cancel"].configure(text_color=T.TEXT_MUTED)
            elif item.status == "error":
                w["dot"].configure(text_color=T.ERROR)
                err = (item.error or "ошибка")[:70]
                w["stage"].configure(text=f"✕ {err}", text_color=T.ERROR)
                w["progress"].configure(progress_color=T.ERROR)
                w["progress"].set(0)
                w["cancel"].configure(text_color=T.TEXT_MUTED)
            elif item.status == "cancelled":
                w["dot"].configure(text_color=T.TEXT_MUTED)
                w["stage"].configure(text="⏹ Отменено", text_color=T.TEXT_MUTED)
                w["progress"].configure(progress_color=T.TEXT_MUTED)
                w["progress"].set(0)
                w["cancel"].configure(text_color=T.TEXT_MUTED)
        except Exception as e:
            self._log(f"queue row update: {e}")

    def _refresh_queue_empty(self):
        has_items = bool(self._queue_items)
        try:
            if has_items:
                self.queue_empty_frame.pack_forget()
            else:
                if not self.queue_empty_frame.winfo_ismapped():
                    self.queue_empty_frame.pack(pady=80)
        except Exception:
            pass

    def _add_to_queue(self):
        url = self.url.get().strip()
        if not url:
            self._toast("Вставь ссылку", "warning")
            return

        title = self.title_label.cget("text")
        if title == "Вставь ссылку для предпросмотра":
            title = url

        item = QueueItem(
            url=url,
            title=title,
            audio_only=self.audio_only.get(),
            merge=self.merge.get(),
            pref=self.pref.get().strip(),
            max_height=self._get_max_height(),
        )

        with self._queue_lock:
            self._queue_items.append(item)

        try:
            self.queue_empty_frame.pack_forget()
        except Exception:
            pass

        self._build_queue_row(item)
        self._update_queue_row(item)
        self._toast("Добавлено в очередь", "success")
        self._start_queue()

    def _start_queue(self):
        with self._queue_lock:
            if self._queue_running:
                return
            if not any(it.status == "pending" for it in self._queue_items):
                return
            self._queue_running = True

        threading.Thread(target=self._queue_worker, daemon=True).start()

    def _queue_worker(self):
        while True:
            with self._queue_lock:
                if not self._queue_running:
                    return
                item = next((it for it in self._queue_items if it.status == "pending"), None)
                if not item:
                    self._queue_running = False
                    return
                item.status = "downloading"
                item.stage = "Запуск..."

            self.root.after(0, lambda it=item: self._update_queue_row(it))

            try:
                engine = DownloadEngine(cookies=self.cookies.get().strip() or None)
                task = DownloadTask(engine)
                item.task = task

                def on_progress_value(f, s, it=item):
                    it.progress = f
                    if s:
                        it.stage = s
                    self.root.after(0, lambda: self._update_queue_row(it))

                def on_progress_msg(m, it=item):
                    if m.startswith("dl:"):
                        it.stage = f"Скачивание • {m[3:].strip()}"
                        self.root.after(0, lambda: self._update_queue_row(it))

                def on_done(ok, msg, it=item):
                    it.status = "done" if ok else "error"
                    if ok:
                        it.progress = 1.0
                        it.stage = "Готово"
                        out = Path(self.outdir.get())
                        files = [f for f in out.iterdir()
                                 if f.is_file()
                                 and f.suffix in ('.mp4', '.webm', '.mkv', '.m4a', '.mp3')
                                 and not f.name.startswith('.')]
                        if files:
                            it.file = max(files, key=lambda x: x.stat().st_mtime)
                    else:
                        it.error = msg
                        it.stage = msg[:70]
                    self.root.after(0, lambda: self._update_queue_row(it))
                    self.root.after(0, lambda: self._on_queue_item_done(it, ok, msg))

                task.on_progress = on_progress_msg
                task.on_progress_value = on_progress_value
                task.on_done = on_done

                out = Path(self.outdir.get())
                tmp = out / ".temp"
                out.mkdir(parents=True, exist_ok=True)
                tmp.mkdir(parents=True, exist_ok=True)

                task.run(
                    item.url, item.audio_only, item.merge,
                    item.pref, "best", out, tmp, item.max_height
                )
            except Exception as e:
                item.status = "error"
                item.error = str(e)
                item.stage = f"✕ {e}"
                self.root.after(0, lambda it=item: self._update_queue_row(it))
                self.root.after(0, lambda it=item: self._on_queue_item_done(it, False, str(e)))

    def _on_queue_item_done(self, item: QueueItem, ok: bool, msg: str):
        thumb_url = self._get_thumb_url(item.url)
        if ok:
            fname = item.file.name if item.file else "файл"
            self._toast(f"Скачано: {fname}", "success")
            self._add_history(item.title, item.url, item.file, "OK", thumb_url)
        else:
            if "cancel" not in msg.lower():
                self._toast(f"Ошибка: {msg[:60]}", "error")
                self._add_history(item.title, item.url, None, "FAIL", thumb_url)

    def _cancel_queue_item(self, item: QueueItem):
        if item.status == "pending":
            item.status = "cancelled"
            item.stage = "Отменено"
            self._update_queue_row(item)
        elif item.status == "downloading":
            if item.task:
                item.task.cancel()

    def _remove_queue_item(self, item: QueueItem):
        if item.status == "downloading" and item.task:
            item.task.cancel()
        with self._queue_lock:
            if item in self._queue_items:
                self._queue_items.remove(item)
        try:
            if item.widgets.get("card"):
                item.widgets["card"].destroy()
        except Exception:
            pass
        item.widgets = {}
        self._refresh_queue_empty()

    def _clear_done_queue(self):
        to_remove = [it for it in self._queue_items if it.status in ("done", "error", "cancelled")]
        for it in to_remove:
            self._remove_queue_item(it)
        if to_remove:
            self._toast(f"Удалено {len(to_remove)} записей", "info")

    def _clear_all_queue(self):
        if not self._queue_items:
            return
        if not messagebox.askyesno("Очистить очередь", "Удалить все задачи, включая активные?"):
            return
        for it in list(self._queue_items):
            if it.status == "downloading" and it.task:
                it.task.cancel()
        with self._queue_lock:
            self._queue_items.clear()
        for w in self.queue_scroll.winfo_children():
            if w is not self.queue_empty_frame:
                try:
                    w.destroy()
                except Exception:
                    pass
        self._refresh_queue_empty()
        self._toast("Очередь очищена", "info")

    # ============ HISTORY PAGE ============

    def _build_history_page(self):
        page = ctk.CTkFrame(self._content, fg_color=T.BG)

        header = ctk.CTkFrame(page, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 12))

        ctk.CTkLabel(
            header, text="🕐  История загрузок",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=T.TEXT_PRIMARY
        ).pack(side="left")

        ctk.CTkButton(
            header, text="🔄 Обновить", width=120, height=32,
            fg_color=T.BG_CARD, hover_color=T.BG_CARD_HOVER,
            text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=11),
            corner_radius=10, border_width=1, border_color=T.BORDER,
            command=self._refresh_history_page
        ).pack(side="right")

        self.history_scroll = ctk.CTkScrollableFrame(page, fg_color=T.BG)
        self.history_scroll.pack(fill="both", expand=True, padx=20, pady=(0, 16))

        return page

    def _refresh_history_page(self):
        for w in self.history_scroll.winfo_children():
            w.destroy()

        if not self._history:
            empty = ctk.CTkFrame(self.history_scroll, fg_color="transparent")
            empty.pack(pady=80)
            ctk.CTkLabel(empty, text="📭", font=ctk.CTkFont(size=48),
                        text_color=T.TEXT_MUTED).pack()
            ctk.CTkLabel(empty, text="Пока нет загрузок",
                        font=ctk.CTkFont(size=15, weight="bold"),
                        text_color=T.TEXT_SECONDARY).pack(pady=(12, 4))
            ctk.CTkLabel(empty, text="Скачай первое видео, чтобы оно появилось здесь",
                        font=ctk.CTkFont(size=12),
                        text_color=T.TEXT_MUTED).pack()
            return

        for entry in self._history[:50]:
            card = ctk.CTkFrame(
                self.history_scroll, fg_color=T.BG_CARD,
                corner_radius=12, border_width=1, border_color=T.BORDER
            )
            card.pack(fill="x", pady=5)

            def make_hover(c):
                def on_enter(e):
                    try:
                        c.configure(fg_color=T.BG_CARD_HOVER, border_color=T.BORDER_HOVER)
                    except Exception:
                        pass
                def on_leave(e):
                    try:
                        c.configure(fg_color=T.BG_CARD, border_color=T.BORDER)
                    except Exception:
                        pass
                c.bind("<Enter>", on_enter)
                c.bind("<Leave>", on_leave)
            make_hover(card)

            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=10)

            # === Thumbnail ===
            thumb_url = entry.get('thumb', '')
            url = entry.get('url', '')
            platform = self._detect_platform(url)
            emoji = PLATFORM_EMOJI.get(platform, "🎬")

            thumb_label = ctk.CTkLabel(
                row, text=emoji,
                font=ctk.CTkFont(size=22),
                width=80, height=45,
                fg_color=T.BG_INPUT,
                text_color=T.TEXT_MUTED,
                corner_radius=6
            )
            thumb_label.pack(side="left", padx=(0, 12))

            if thumb_url and PILLOW_OK:
                self._load_thumb(thumb_url, thumb_label, size=(80, 45))

            # === Info ===
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True)

            ctk.CTkLabel(
                info, text=entry.get('title', '?')[:60],
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=T.TEXT_PRIMARY, anchor="w"
            ).pack(anchor="w", fill="x")

            meta_row = ctk.CTkFrame(info, fg_color="transparent")
            meta_row.pack(anchor="w", pady=(4, 0))

            status = entry.get('status', '?')
            badge_text = "✓ OK" if status == 'OK' else "✕ Ошибка"
            badge_color = T.SUCCESS if status == 'OK' else T.ERROR
            self._make_badge(meta_row, badge_text, badge_color).pack(side="left", padx=(0, 8))

            ctk.CTkLabel(
                meta_row, text=entry.get('date', '?'),
                font=ctk.CTkFont(size=10),
                text_color=T.TEXT_MUTED
            ).pack(side="left")

            # === Copy button ===
            ctk.CTkButton(
                row, text="📋", width=34, height=34,
                fg_color=T.BG_INPUT, hover_color=T.BG_CHIP_ACTIVE,
                text_color=T.TEXT_SECONDARY, font=ctk.CTkFont(size=13),
                corner_radius=8,
                command=lambda u=url: self._copy_url(u)
            ).pack(side="right", padx=(6, 0))

    # ============ SETTINGS PAGE ============

    def _build_settings_page(self):
        page = ctk.CTkFrame(self._content, fg_color=T.BG)

        scroll = ctk.CTkScrollableFrame(page, fg_color=T.BG)
        scroll.pack(fill="both", expand=True, padx=20, pady=16)

        card = ctk.CTkFrame(scroll, fg_color=T.BG_CARD, corner_radius=16,
                            border_width=1, border_color=T.BORDER)
        card.pack(fill="x", padx=24, pady=(4, 14))

        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=28, pady=24)

        ctk.CTkLabel(
            inner, text="⚙  Основные настройки",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=T.TEXT_PRIMARY
        ).pack(anchor="w", pady=(0, 18))

        ctk.CTkLabel(inner, text="ПАПКА ДЛЯ СОХРАНЕНИЯ",
                    font=ctk.CTkFont(size=9, weight="bold"),
                    text_color=T.TEXT_MUTED).pack(anchor="w")

        out_row = ctk.CTkFrame(inner, fg_color="transparent")
        out_row.pack(fill="x", pady=(6, 16))
        out_row.grid_columnconfigure(0, weight=1)

        outdir_wrap = ctk.CTkFrame(out_row, fg_color=T.BG_INPUT,
                                   corner_radius=10, border_width=1, border_color=T.BORDER)
        outdir_wrap.grid(row=0, column=0, sticky="ew")

        outdir_entry = ctk.CTkEntry(
            outdir_wrap, textvariable=self.outdir,
            font=ctk.CTkFont(size=12),
            fg_color="transparent", border_width=0,
            text_color=T.TEXT_PRIMARY, height=38
        )
        outdir_entry.pack(fill="x", padx=12)
        self._setup_entry(outdir_entry)
        self._bind_focus_glow(outdir_entry, outdir_wrap)

        ctk.CTkButton(
            out_row, text="Обзор", width=90, height=40,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=T.BG_CHIP, hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_PRIMARY, corner_radius=10,
            border_width=1, border_color=T.BORDER,
            command=lambda: self.outdir.set(filedialog.askdirectory() or self.outdir.get())
        ).grid(row=0, column=1, padx=(10, 0))

        ctk.CTkLabel(inner, text="ЯЗЫК АУДИО",
                    font=ctk.CTkFont(size=9, weight="bold"),
                    text_color=T.TEXT_MUTED).pack(anchor="w")

        pref_wrap = ctk.CTkFrame(inner, fg_color=T.BG_INPUT,
                                 corner_radius=10, border_width=1, border_color=T.BORDER)
        pref_wrap.pack(fill="x", pady=(6, 4))

        pref_entry = ctk.CTkEntry(
            pref_wrap, textvariable=self.pref,
            placeholder_text="ru, en, ja...",
            font=ctk.CTkFont(size=12),
            fg_color="transparent", border_width=0,
            text_color=T.TEXT_PRIMARY,
            placeholder_text_color=T.TEXT_MUTED,
            height=38
        )
        pref_entry.pack(fill="x", padx=12)
        self._setup_entry(pref_entry)
        self._bind_focus_glow(pref_entry, pref_wrap)

        ctk.CTkLabel(inner, text="Пусто = выбрать автоматически",
                    font=ctk.CTkFont(size=9),
                    text_color=T.TEXT_MUTED).pack(anchor="w", pady=(0, 16))

        ctk.CTkLabel(inner, text="COOKIES (ОБХОД BOT-CHECK)",
                    font=ctk.CTkFont(size=9, weight="bold"),
                    text_color=T.TEXT_MUTED).pack(anchor="w")

        ctk.CTkComboBox(
            inner, values=["", "chrome", "firefox", "edge", "brave"],
            variable=self.cookies,
            font=ctk.CTkFont(size=12),
            fg_color=T.BG_INPUT, border_color=T.BORDER,
            text_color=T.TEXT_PRIMARY,
            button_color=T.BG_CHIP, button_hover_color=T.BG_CHIP_ACTIVE,
            dropdown_fg_color=T.BG_CARD, dropdown_text_color=T.TEXT_PRIMARY,
            corner_radius=10, height=38
        ).pack(fill="x", pady=(6, 4))

        ctk.CTkLabel(inner, text="Пусто = без cookies (по умолчанию)",
                    font=ctk.CTkFont(size=9),
                    text_color=T.TEXT_MUTED).pack(anchor="w", pady=(0, 16))

        ctk.CTkCheckBox(
            inner, text="Склеивать аудио с видео в один файл",
            variable=self.merge,
            font=ctk.CTkFont(size=12),
            text_color=T.TEXT_SECONDARY,
            fg_color=T.ACCENT,
            hover_color=T.ACCENT_HOVER,
            border_color=T.BORDER_HOVER,
            checkbox_width=20, checkbox_height=20,
            corner_radius=6
        ).pack(anchor="w", pady=(0, 18))

        ctk.CTkButton(
            inner, text="💾  Сохранить настройки", width=220, height=44,
            fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
            text_color="white", font=ctk.CTkFont(size=13, weight="bold"),
            corner_radius=22, command=self._save_settings
        ).pack(anchor="w")

        tools = ctk.CTkFrame(scroll, fg_color=T.BG_CARD, corner_radius=16,
                             border_width=1, border_color=T.BORDER)
        tools.pack(fill="x", padx=24, pady=(0, 14))

        t_inner = ctk.CTkFrame(tools, fg_color="transparent")
        t_inner.pack(fill="x", padx=28, pady=24)

        ctk.CTkLabel(
            t_inner, text="🛠  Инструменты",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color=T.TEXT_PRIMARY
        ).pack(anchor="w", pady=(0, 14))

        self.settings_ytdlp_label = ctk.CTkLabel(
            t_inner, text="Версия yt-dlp: проверка...",
            font=ctk.CTkFont(size=11),
            text_color=T.TEXT_SECONDARY
        )
        self.settings_ytdlp_label.pack(anchor="w", pady=(0, 12))

        ctk.CTkButton(
            t_inner, text="⟳  Обновить yt-dlp", width=200, height=40,
            fg_color=T.BG_CHIP, hover_color=T.BG_CHIP_ACTIVE,
            text_color=T.TEXT_PRIMARY, font=ctk.CTkFont(size=12, weight="bold"),
            corner_radius=10, border_width=1, border_color=T.BORDER,
            command=self._update_ytdlp
        ).pack(anchor="w")

        self.settings_update_label = ctk.CTkLabel(
            t_inner, text="",
            font=ctk.CTkFont(size=11),
            text_color=T.TEXT_MUTED
        )
        self.settings_update_label.pack(anchor="w", pady=(10, 0))

        return page

    # ============ NAVIGATION ============

    def _show_page(self, name: str):
        if name not in self._pages:
            return
        for key, page in self._pages.items():
            page.pack_forget()
        self._pages[name].pack(fill="both", expand=True)
        self._current_page = name

        for key, btn in self._nav_btns.items():
            if key == name:
                btn.configure(fg_color=T.BG_CARD_HOVER, text_color=T.TEXT_PRIMARY)
            else:
                btn.configure(fg_color="transparent", text_color=T.TEXT_SECONDARY)

        if name == "history":
            self._refresh_history_page()
        elif name == "settings":
            self._refresh_settings_version()
        elif name == "queue":
            self._refresh_queue_empty()
            for it in self._queue_items:
                self._update_queue_row(it)

    # ============ QUALITY ============

    def _get_max_height(self) -> Optional[int]:
        q = self.quality.get()
        if q == "auto":
            return None
        m = re.match(r"(\d+)p", q)
        if m:
            return int(m.group(1))
        return None

    def _update_quality_options(self, values):
        current = self.quality.get()
        if len(values) > 8:
            values = values[:8]
        try:
            self.quality_menu.configure(values=values)
        except Exception:
            pass
        if current not in values:
            self.quality.set("auto")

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
            if not info:
                return

            if info.title:
                t = info.title[:60] + ("..." if len(info.title) > 60 else "")
                self.root.after(0, lambda: self.title_label.configure(
                    text=t, text_color=T.TEXT_PRIMARY
                ))

            heights = sorted({vf.height for vf in info.video_formats if vf.height}, reverse=True)
            if heights:
                values = ["auto"] + [f"{h}p" for h in heights]
                self.root.after(0, lambda v=values: self._update_quality_options(v))
        except Exception:
            pass

    def _show_preview(self, title, platform, thumb):
        self.title_label.configure(text=title, text_color=T.TEXT_PRIMARY)

        color = PLATFORM_COLORS.get(platform, T.INFO)
        try:
            self.platform_badge.configure(text=platform, fg_color=color)
        except Exception:
            pass

        self.info_label.configure(text="")

        if thumb and PILLOW_OK:
            try:
                req = urllib.request.Request(thumb, headers={'User-Agent': 'Mozilla/5.0'})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = resp.read()
                from io import BytesIO
                img = Image.open(BytesIO(data)).resize((240, 135), Image.Resampling.LANCZOS)
                self._preview_img = ctk.CTkImage(light_image=img, dark_image=img, size=(240, 135))
                self.thumb_label.configure(image=self._preview_img, text="")
            except:
                self.thumb_label.configure(text="🎬", image="")
        else:
            self.thumb_label.configure(text="🎬", image="")

    def _clear_preview(self):
        self._preview_img = None
        self.thumb_label.configure(text="🎬", image="")
        self.title_label.configure(text="Вставь ссылку для предпросмотра", text_color=T.TEXT_SECONDARY)
        try:
            self.platform_badge.configure(text="—", fg_color=T.TEXT_MUTED)
        except Exception:
            pass
        self.info_label.configure(text="")

    # ============ DOWNLOAD (single) ============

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
        self.queue_btn.pack_forget()
        self.cancel_btn.pack(side="left", padx=4, before=self.edit_btn)

        self.progress_frame.pack(fill="x", padx=90, pady=(16, 0))
        self.progress_bar.configure(mode="determinate", progress_color=T.WARNING)
        self.progress_bar.set(0)
        self.progress_percent.configure(text="0%", text_color=T.WARNING)
        self.progress_label.configure(text="Получение информации...")
        self.status_label.configure(text="Получение информации...", text_color=T.WARNING)

        max_height = self._get_max_height()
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
        if fraction >= 1.0:
            try:
                self.progress_bar.configure(progress_color=T.SUCCESS)
                self.progress_percent.configure(text_color=T.SUCCESS)
            except Exception:
                pass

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
        if state in (TaskState.MERGING, TaskState.CONVERTING):
            try:
                self.progress_bar.configure(progress_color=T.ACCENT)
                self.progress_percent.configure(text_color=T.ACCENT)
            except Exception:
                pass

    def cancel(self):
        if self.task:
            self.task.cancel()

    def _done(self, ok, msg):
        self.cancel_btn.pack_forget()
        self.download_btn.pack(side="left", padx=4, before=self.edit_btn)
        self.queue_btn.pack(side="left", padx=4, before=self.edit_btn)

        if ok:
            self._on_progress_value(1.0, "Готово")
            out = Path(self.outdir.get())
            files = [f for f in out.iterdir() if f.is_file() and f.suffix in ('.mp4', '.webm', '.mkv', '.m4a', '.mp3') and not f.name.startswith('.')]
            if files:
                self._last_downloaded_file = max(files, key=lambda x: x.stat().st_mtime)
                self.progress_label.configure(
                    text=f"✓ Сохранено: {self._last_downloaded_file.name}",
                    text_color=T.SUCCESS
                )
                self.open_folder_btn.pack(side="left", padx=4)
                self._toast(f"Скачано: {self._last_downloaded_file.name}", "success")
            self.root.after(10000, lambda: self.progress_frame.pack_forget())
        else:
            self.status_label.configure(text=f"✕ {msg}", text_color=T.ERROR)
            try:
                self.progress_bar.configure(progress_color=T.ERROR)
                self.progress_percent.configure(text_color=T.ERROR)
            except Exception:
                pass
            if "cancel" not in msg.lower():
                self._toast(f"Ошибка: {msg[:60]}", "error")
                messagebox.showerror("Ошибка", msg)

        url = self.url.get().strip()
        title = self.title_label.cget("text")
        if title == "Вставь ссылку для предпросмотра":
            title = url
        thumb_url = self._get_thumb_url(url)
        self._add_history(title, url, self._last_downloaded_file if ok else None,
                          "OK" if ok else "FAIL", thumb_url)

    # ============ HELPERS ============

    def _on_audio_toggle(self):
        try:
            state = "disabled" if self.audio_only.get() else "normal"
            self.quality_menu.configure(state=state)
        except Exception:
            pass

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
        text = self._get_clipboard()
        if text:
            self._url_var.set(text)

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

    def _copy_url(self, url):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self._toast("URL скопирован", "success")
        except Exception:
            pass

    def _log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {msg}")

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

    # ============ VERSIONS / UPDATES ============

    def _refresh_settings_version(self):
        def worker():
            try:
                engine = DownloadEngine(cookies=None)
                ver = engine.get_ytdlp_version()
                text = f"Версия yt-dlp: {ver}" if ver else "Версия yt-dlp: не найдена"
                self.root.after(0, lambda: self.settings_ytdlp_label.configure(text=text))
                if ver:
                    self.root.after(0, lambda: self.ytdlp_label.configure(text=f"yt-dlp {ver}"))
            except:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _check_ytdlp_version_bg(self):
        self._refresh_settings_version()

    def _check_updates_bg(self):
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
        self.settings_update_label.configure(text="Обновление yt-dlp...", text_color=T.WARNING)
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
            self.settings_update_label.configure(text=f"✓ {msg}", text_color=T.SUCCESS)
            self.status_label.configure(text=f"✓ yt-dlp: {msg}", text_color=T.SUCCESS)
            self._toast(f"yt-dlp: {msg}", "success")
            self._refresh_settings_version()
        else:
            self.settings_update_label.configure(text=f"✕ {msg}", text_color=T.ERROR)
            self.status_label.configure(text=f"✕ {msg}", text_color=T.ERROR)
            self._toast(f"Ошибка обновления: {msg[:60]}", "error")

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
            self._toast("Настройки сохранены", "success")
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
        if self._current_page == "history":
            self._refresh_history_page()


if __name__ == "__main__":
    root = ctk.CTk()
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (app._save_settings(), root.destroy()))
    root.mainloop()