"""Video Preview & Editor — Professional Dark UI

Optimized: Fast startup with lazy loading, background init, and caching.
"""

import os, sys, subprocess, json, time, threading, urllib.request, shutil, re, traceback
from pathlib import Path
from typing import Optional, List, Dict, Tuple
from dataclasses import dataclass

# ============ VLC SETUP ============

def get_app_dir() -> Path:
    """Постоянная папка рядом с .exe — сюда пишем settings, history, VLC, yt-dlp."""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


def get_embedded_dir() -> Path:
    """Папка с вшитыми ресурсами (--onefile распаковывает их в _MEIPASS)."""
    if getattr(sys, 'frozen', False):
        if hasattr(sys, '_MEIPASS'):
            return Path(sys._MEIPASS)
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

def find_vlc_dir() -> Optional[Path]:
    app_dir = get_app_dir()
    for check in [app_dir / "vlc", app_dir]:
        if (check / "libvlc.dll").exists():
            return check
    for path in [
        Path(r"C:\Program Files\VideoLAN\VLC"),
        Path(r"C:\Program Files (x86)\VideoLAN\VLC"),
    ]:
        if (path / "libvlc.dll").exists():
            return path
    return None


def setup_vlc_path() -> bool:
    vlc_dir = find_vlc_dir()
    if vlc_dir:
        os.environ["PATH"] = str(vlc_dir) + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, 'add_dll_directory'):
            try:
                os.add_dll_directory(str(vlc_dir))
            except:
                pass
        return True
    return False


vlc_available = False
vlc = None

if setup_vlc_path():
    try:
        import vlc
        vlc_available = True
    except Exception as e:
        print(f"vlc import failed: {e}")


# ============ LOGGING ============

LOG_FILE = Path(os.environ.get("TEMP", "/tmp")) / "preview_editor_debug.log"


def log(msg):
    try:
        ts = time.strftime("%H:%M:%S")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except:
        pass


# ============ YT-DLP HELPERS ============

def find_ytdlp() -> Optional[str]:
    app_dir = get_app_dir()
    embedded = get_embedded_dir()
    for p in [app_dir / "yt-dlp.exe", embedded / "yt-dlp.exe", embedded / "yt-dlp"]:
        if p.exists():
            return str(p)
    return shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")


def find_ffmpeg() -> Optional[str]:
    app_dir = get_app_dir()
    embedded = get_embedded_dir()
    for base in [app_dir, embedded]:
        for sub in ["ffmpeg", "ffmpeg/bin", "bin"]:
            check = (base / sub).resolve()
            if check.is_dir() and any((check / e).exists() for e in ["ffmpeg.exe", "ffmpeg"]):
                return str(check)
        if any((base / e).exists() for e in ["ffmpeg.exe", "ffmpeg"]):
            return str(base)
    for name in ["ffmpeg.exe", "ffmpeg"]:
        p = shutil.which(name)
        if p:
            return str(Path(p).parent)
    return None

def find_deno() -> Optional[str]:
    app_dir = get_app_dir()
    embedded = get_embedded_dir()
    for p in [app_dir / "deno.exe", embedded / "deno.exe", embedded / "deno"]:
        if p.exists():
            return str(p)
    return shutil.which("deno") or shutil.which("deno.exe")

_url_cache: Dict[str, tuple] = {}
_cache_lock = threading.Lock()
_CACHE_TTL = 600


def get_cached_direct_url(url: str) -> Optional[str]:
    with _cache_lock:
        if url in _url_cache:
            direct_url, ts = _url_cache[url]
            if time.time() - ts < _CACHE_TTL:
                return direct_url
            del _url_cache[url]
        return None


def set_cached_direct_url(url: str, direct_url: str):
    with _cache_lock:
        _url_cache[url] = (direct_url, time.time())


def get_direct_url(url: str, cookie_args: Optional[List[str]] = None) -> Tuple[Optional[str], Optional[str], Optional[float]]:
    ytdlp = find_ytdlp()
    if not ytdlp:
        return None, None, None

    cached = get_cached_direct_url(url)
    if cached:
        return cached, None, None

    try:
        deno = find_deno()
        cmd = [ytdlp, *(cookie_args or []), "-g", "--no-warnings", "--dump-json", "--no-download", url]
        if deno:
            cmd[1:1] = ["--js-runtimes", f"deno:{deno}"]
        result = subprocess.run(
            cmd,
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        )
        if result.returncode == 0 and result.stdout.strip():
            lines = result.stdout.strip().split("\n")
            direct = lines[0] if lines else None
            title, duration = None, None
            if len(lines) > 1:
                try:
                    data = json.loads(lines[1])
                    title = data.get("title")
                    duration = data.get("duration")
                except:
                    pass
            if direct:
                set_cached_direct_url(url, direct)
            return direct, title, duration
    except Exception as e:
        log(f"get_direct_url error: {e}")
    return None, None, None


# ============ COLOR UTILS ============

def _adjust_color(color: str, delta: int) -> str:
    if not color.startswith("#"):
        return color
    r = max(0, min(255, int(color[1:3], 16) + delta))
    g = max(0, min(255, int(color[3:5], 16) + delta))
    b = max(0, min(255, int(color[5:7], 16) + delta))
    return f"#{r:02x}{g:02x}{b:02x}"


def _blend_color(hex_color: str, bg_color: str, alpha: float) -> str:
    def _rgb(h):
        return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)
    r, g, b = _rgb(hex_color)
    bg_r, bg_g, bg_b = _rgb(bg_color)
    r = int(r * alpha + bg_r * (1 - alpha))
    g = int(g * alpha + bg_g * (1 - alpha))
    b = int(b * alpha + bg_b * (1 - alpha))
    return f"#{r:02x}{g:02x}{b:02x}"


# ============ SEGMENT EDITOR UI ============

@dataclass
class Segment:
    start: float
    end: float


class SegmentEditor:
    # === COLOR SCHEME ===
    BG = "#0a0a0a"
    BG_PANEL = "#141414"
    BG_CARD = "#1a1a1a"
    BG_INPUT = "#252525"
    BORDER = "#2a2a2a"

    TEXT_PRIMARY = "#f0f0f0"
    TEXT_SECONDARY = "#888888"
    TEXT_MUTED = "#555555"

    ACCENT = "#ff6b35"
    ACCENT_HOVER = "#ff8555"

    SEGMENT_COLORS = [
        "#ff6b35", "#10b981", "#3b82f6", "#ec4899",
        "#8b5cf6", "#06b6d4", "#f59e0b", "#ef4444",
    ]

    def __init__(self, url: str, title: str, outdir: str, master=None, cookie_args: Optional[List[str]] = None):
        self.url = url
        self.title = title
        self.outdir = outdir
        self.master = master
        self.cookie_args = cookie_args or []
        self.segments: List[Segment] = []
        self.current_start: Optional[float] = None
        self.duration: float = 0.0
        self.player = None
        self.instance = None
        self.is_playing = False
        self.volume = 100
        self.is_muted = False
        self.timeline_dragging = False
        self._closing = False
        self._direct_url: Optional[str] = None
        self._vlc_ready = threading.Event()
        self._init_error: Optional[str] = None

        log(f"SegmentEditor created: url={url[:60]}, master={'YES' if master else 'NO'}")

    def run(self) -> int:
        """Fast startup: show UI immediately, load everything in background."""
        log("=== run() started ===")

        import tkinter as tk
        from tkinter import messagebox

        # === PHASE 1: Create window immediately ===
        if self.master:
            # Use Toplevel for modal behavior - prevents issues with multiple Tk()
            self.root = tk.Toplevel(self.master)
            self.root.transient(self.master)
            self.root.grab_set()
        else:
            self.root = tk.Tk()

        self.root.title(f"🎬 Preview Editor — {self.title[:50]}")
        self.root.geometry("1000x720")
        self.root.minsize(800, 600)
        self.root.configure(bg=self.BG)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Build skeleton UI with loading state
        self._build_ui_loading()
        self.root.update_idletasks()
        self.root.update()

        # === PHASE 2: Start background workers ===
        self._init_error = None
        self._bg_threads: List[threading.Thread] = []

        # Worker 1: Fetch URL
        t_url = threading.Thread(target=self._bg_fetch_url, daemon=True)
        t_url.start()
        self._bg_threads.append(t_url)

        # Worker 2: Prepare VLC
        t_vlc = threading.Thread(target=self._bg_prepare_vlc, daemon=True)
        t_vlc.start()
        self._bg_threads.append(t_vlc)

        # === PHASE 3: Poll completion and init player ===
        self._poll_init()
        self.root.mainloop()

        log("=== run() ended ===")
        return 0

    def _build_ui_loading(self):
        """Build minimal UI that shows immediately while loading."""
        import tkinter as tk

        # Header
        header = tk.Frame(self.root, bg=self.BG_PANEL, height=48)
        header.pack(fill="x", side="top")
        header.pack_propagate(False)

        tk.Label(header, text="🎬", bg=self.BG_PANEL, fg=self.TEXT_PRIMARY,
                font=("Segoe UI", 16)).pack(side="left", padx=12)

        self.header_title = tk.Label(header, text=self.title[:60],
                                      bg=self.BG_PANEL, fg=self.TEXT_PRIMARY,
                                      font=("Segoe UI", 12, "bold"))
        self.header_title.pack(side="left")

        self.header_info = tk.Label(header, text="Loading...",
                                     bg=self.BG_PANEL, fg=self.TEXT_SECONDARY,
                                     font=("Segoe UI", 10))
        self.header_info.pack(side="right", padx=16)

        # Loading spinner in center
        self.loading_frame = tk.Frame(self.root, bg=self.BG)
        self.loading_frame.pack(fill="both", expand=True)

        self.loading_label = tk.Label(self.loading_frame, text="⏳ Loading video...",
                                       bg=self.BG, fg=self.TEXT_SECONDARY,
                                       font=("Segoe UI", 14))
        self.loading_label.pack(expand=True)

        self.loading_detail = tk.Label(self.loading_frame, text="",
                                        bg=self.BG, fg=self.TEXT_MUTED,
                                        font=("Segoe UI", 10))
        self.loading_detail.pack()

    def _set_loading(self, text: str, detail: str = ""):
        """Update loading text from any thread."""
        def _update():
            self.loading_label.configure(text=text)
            if detail:
                self.loading_detail.configure(text=detail)
        self.root.after(0, _update)

    def _bg_fetch_url(self):
        """Background worker: fetch direct URL."""
        try:
            self._set_loading("⏳ Fetching video info...", "Contacting server...")
            direct_url, fetched_title, duration = get_direct_url(self.url, self.cookie_args)
            log(f"direct_url={'OK' if direct_url else 'FAIL'}, title={fetched_title}, duration={duration}")

            if fetched_title:
                self.title = fetched_title
                self.root.after(0, lambda: self.header_title.configure(text=self.title[:60]))
            if duration:
                self.duration = duration

            self._direct_url = direct_url
            if not direct_url:
                self._init_error = "Cannot get video URL. Check yt-dlp."
        except Exception as e:
            log(f"bg_fetch_url error: {e}")
            self._init_error = f"Fetch error: {e}"

    def _bg_prepare_vlc(self):
        """Background worker: ensure VLC is available."""
        try:
            if not vlc_available:
                vlc_dir = find_vlc_dir()
                if not vlc_dir:
                    self._set_loading("⏳ VLC not found...", "Checking for portable VLC...")
                    # Will handle download in main thread if needed
                    pass
            self._vlc_ready.set()
        except Exception as e:
            log(f"bg_prepare_vlc error: {e}")
            self._vlc_ready.set()

    def _poll_init(self):
        """Poll background workers and init player when ready."""
        if self._closing:
            return

        # Check if URL fetch is done
        if self._direct_url is None and self._init_error is None:
            # Still loading
            self.root.after(100, self._poll_init)
            return

        if self._init_error:
            self._show_error("Preview Error", self._init_error)
            self.root.after(100, self._on_close)
            return

        # Check VLC
        if not vlc_available and not self._vlc_ready.is_set():
            self.root.after(100, self._poll_init)
            return

        if not vlc_available:
            vlc_dir = find_vlc_dir()
            if not vlc_dir:
                self._set_loading("⏳ Downloading VLC...", "~40 MB, please wait...")
                self.root.update()
                result = self._download_vlc_dialog()
                if not result:
                    self._show_error("Preview Error", "VLC is required for preview.")
                    self.root.after(100, self._on_close)
                    return
            else:
                self._show_error("Preview Error", "VLC found but cannot load. Try reinstall.")
                self.root.after(100, self._on_close)
                return

        # All ready - build full UI and init player
        self._set_loading("⏳ Initializing player...", "")
        self.root.after(0, self._finish_init)

    def _finish_init(self):
        """Build full UI and start player. Called from main thread."""
        try:
            # Remove loading frame
            self.loading_frame.destroy()

            # Build full UI
            self._build_ui_full()
            self.root.update_idletasks()

            # Init player
            self._init_player(self._direct_url)
            self.header_info.configure(text=f"Duration: {self._fmt_time(self.duration)}")
        except Exception as e:
            log(f"ERROR finishing init: {e}")
            traceback.print_exc()
            self._show_error("Preview Error", f"Failed to initialize: {e}")
            self.root.after(100, self._on_close)

    def _build_ui_full(self):
        """Build the full editor UI (replaces loading screen)."""
        import tkinter as tk

        # === VIDEO AREA ===
        video_container = tk.Frame(self.root, bg=self.BG)
        video_container.pack(fill="both", expand=True, padx=16, pady=10)

        video_wrapper = tk.Frame(video_container, bg=self.BORDER, bd=1)
        video_wrapper.pack(fill="both", expand=True)

        self.video_frame = tk.Frame(video_wrapper, bg="black")
        self.video_frame.pack(fill="both", expand=True, padx=1, pady=1)

        # === CONTROLS ===
        controls_panel = tk.Frame(self.root, bg=self.BG_PANEL)
        controls_panel.pack(fill="x", side="bottom", padx=16, pady=12)

        # Timeline
        timeline_frame = tk.Frame(controls_panel, bg=self.BG_PANEL)
        timeline_frame.pack(fill="x", pady=6)

        self.time_label = tk.Label(timeline_frame, text="00:00.00",
                                    bg=self.BG_PANEL, fg=self.TEXT_PRIMARY,
                                    font=("JetBrains Mono", 11, "bold"), width=10)
        self.time_label.pack(side="left", padx=6)

        self.timeline_canvas = tk.Canvas(timeline_frame, bg=self.BG_INPUT, height=32,
                                          highlightthickness=0, cursor="hand2")
        self.timeline_canvas.pack(side="left", fill="x", expand=True)
        self.timeline_canvas.bind("<Button-1>", self._on_timeline_click)
        self.timeline_canvas.bind("<B1-Motion>", self._on_timeline_drag)
        self.timeline_canvas.bind("<ButtonRelease-1>", self._on_timeline_release)

        self.duration_label = tk.Label(timeline_frame, text="00:00",
                                      bg=self.BG_PANEL, fg=self.TEXT_SECONDARY,
                                      font=("JetBrains Mono", 11), width=10)
        self.duration_label.pack(side="right", padx=6)

        # Buttons
        buttons_row = tk.Frame(controls_panel, bg=self.BG_PANEL)
        buttons_row.pack(fill="x")

        # Left group
        left_group = tk.Frame(buttons_row, bg=self.BG_PANEL)
        left_group.pack(side="left")

        self.play_btn = self._styled_button(left_group, "▶", self._toggle_play,
                                            bg=self.ACCENT, fg="white",
                                            font=("Segoe UI", 14), width=3)
        self.play_btn.pack(side="left", padx=4)

        self._styled_button(left_group, "⏮ -5s", lambda: self._seek(-5),
                           bg=self.BG_CARD, fg=self.TEXT_PRIMARY).pack(side="left", padx=2)
        self._styled_button(left_group, "+5s ⏭", lambda: self._seek(5),
                           bg=self.BG_CARD, fg=self.TEXT_PRIMARY).pack(side="left", padx=2)

        tk.Frame(left_group, bg=self.BORDER, width=1).pack(side="left", fill="y", padx=12, pady=4)

        self._styled_button(left_group, "⏺  Mark Start", self._mark_start,
                           bg="#2563eb", fg="white", font=("Segoe UI", 10, "bold")).pack(side="left", padx=2)

        self._styled_button(left_group, "⏹  Mark End", self._mark_end,
                           bg="#dc2626", fg="white", font=("Segoe UI", 10, "bold")).pack(side="left", padx=2)

        # Center: Volume
        center_group = tk.Frame(buttons_row, bg=self.BG_PANEL)
        center_group.pack(side="left", padx=10)

        self.mute_btn = self._styled_button(center_group, "🔊", self._toggle_mute,
                                             bg=self.BG_CARD, fg=self.TEXT_PRIMARY, width=3)
        self.mute_btn.pack(side="left")

        self.vol_canvas = tk.Canvas(center_group, bg=self.BG_INPUT, height=20, width=100,
                                     highlightthickness=0, cursor="hand2")
        self.vol_canvas.pack(side="left", padx=8)
        self.vol_canvas.bind("<Button-1>", self._on_vol_click)
        self.vol_canvas.bind("<B1-Motion>", self._on_vol_drag)
        self._draw_volume()

        self.vol_label = tk.Label(center_group, text="100%", bg=self.BG_PANEL, fg=self.TEXT_SECONDARY,
                                   font=("JetBrains Mono", 9), width=5)
        self.vol_label.pack(side="left")

        # Right group
        right_group = tk.Frame(buttons_row, bg=self.BG_PANEL)
        right_group.pack(side="right")

        self._styled_button(right_group, "⬇  Download Segments", self._download_segments,
                           bg=self.ACCENT, fg="white", font=("Segoe UI", 10, "bold")).pack(side="left", padx=2)

        self._styled_button(right_group, "✕", self._on_close,
                           bg=self.BG_CARD, fg=self.TEXT_SECONDARY, width=3).pack(side="left", padx=4)

        # Status + Segments
        bottom_row = tk.Frame(controls_panel, bg=self.BG_PANEL)
        bottom_row.pack(fill="x", pady=6)

        self.status_label = tk.Label(bottom_row, text="Ready", bg=self.BG_PANEL,
                                      fg=self.TEXT_MUTED, font=("Segoe UI", 9))
        self.status_label.pack(side="left")

        seg_container = tk.Frame(bottom_row, bg=self.BG_CARD, bd=1, relief="solid")
        seg_container.pack(side="right", fill="y", padx=10)

        seg_header = tk.Frame(seg_container, bg=self.BG_CARD, height=28)
        seg_header.pack(fill="x")
        seg_header.pack_propagate(False)

        tk.Label(seg_header, text="Segments", bg=self.BG_CARD, fg=self.TEXT_SECONDARY,
                font=("Segoe UI", 9, "bold")).pack(side="left", padx=8)

        self._styled_button(seg_header, "🗑", self._clear_segments,
                           bg=self.BG_CARD, fg="#dc2626", width=3, font=("Segoe UI", 9)).pack(side="right", padx=4)

        self.segments_list = tk.Listbox(seg_container, bg=self.BG_CARD, fg=self.TEXT_PRIMARY,
                                         font=("JetBrains Mono", 10), relief="flat",
                                         selectbackground=self.ACCENT, selectforeground="white",
                                         height=4, width=35, borderwidth=0, highlightthickness=0)
        self.segments_list.pack(fill="both", expand=True, padx=4, pady=4)

    def _styled_button(self, parent, text, command, bg=None, fg=None,
                       font=("Segoe UI", 10), width=None):
        import tkinter as tk

        btn = tk.Button(parent, text=text, command=command,
                       bg=bg or self.BG_CARD, fg=fg or self.TEXT_PRIMARY,
                       activebackground=_adjust_color(bg or self.BG_CARD, -20),
                       activeforeground=fg or self.TEXT_PRIMARY,
                       relief="flat", font=font, width=width,
                       cursor="hand2", borderwidth=0, highlightthickness=0)

        btn.bind("<Enter>", lambda e: btn.configure(bg=_adjust_color(bg or self.BG_CARD, 15)))
        btn.bind("<Leave>", lambda e: btn.configure(bg=bg or self.BG_CARD))

        return btn

    def _init_player(self, direct_url: str):
        log("_init_player() starting...")

        self.instance = vlc.Instance([
            "--no-video-title-show", "--no-snapshot-preview",
            "--quiet", "--intf", "dummy",
        ])

        self.player = self.instance.media_player_new()

        if sys.platform == "win32":
            self.video_frame.update()
            hwnd = self.video_frame.winfo_id()
            log(f"HWND={hwnd}")
            self.player.set_hwnd(hwnd)

        media = self.instance.media_new(direct_url)
        self.player.set_media(media)
        self.player.audio_set_volume(self.volume)

        log("Playing video...")
        self.player.play()
        self.is_playing = True

        if not getattr(self, '_closing', False):
            self.root.after(500, self._check_duration)
            self.root.after(50, self._update_position)

    def _check_duration(self):
        if getattr(self, '_closing', False):
            return
        if self.player:
            length_ms = self.player.get_length()
            log(f"get_length()={length_ms}")
            if length_ms > 0:
                self.duration = length_ms / 1000.0
                self.duration_label.configure(text=self._fmt_time(self.duration))
                self.header_info.configure(text=f"Duration: {self._fmt_time(self.duration)}")
            elif not getattr(self, '_closing', False):
                self.root.after(500, self._check_duration)

    # ============ TIMELINE ============

    def _draw_timeline(self):
        if getattr(self, '_closing', False):
            return
        if not hasattr(self, 'timeline_canvas'):
            return

        canvas = self.timeline_canvas
        canvas.delete("all")

        w = canvas.winfo_width()
        h = canvas.winfo_height()
        if w < 10 and not getattr(self, '_closing', False):
            self.root.after(50, self._draw_timeline)
            return

        canvas.create_rectangle(0, 0, w, h, fill=self.BG_INPUT, outline="", tags="bg")

        if self.duration <= 0:
            return

        for i, seg in enumerate(self.segments):
            x1 = max(0, (seg.start / self.duration) * w)
            x2 = min(w, (seg.end / self.duration) * w)
            if x2 > x1:
                color = self.SEGMENT_COLORS[i % len(self.SEGMENT_COLORS)]
                canvas.create_rectangle(x1, 6, x2, h - 6, fill=color, outline="", tags="segment")
                canvas.create_line(x1, 6, x1, h - 6, fill="white", width=2, tags="seg_start")
                canvas.create_line(x2, 6, x2, h - 6, fill="white", width=2, tags="seg_end")

        pos_ms = self.player.get_time() if self.player else 0
        if pos_ms >= 0:
            x = (pos_ms / 1000.0 / self.duration) * w
            canvas.create_rectangle(0, h - 4, x, h, fill=self.ACCENT, outline="", tags="progress")
            canvas.create_oval(x - 6, 4, x + 6, h - 4, fill="white", outline=self.ACCENT, width=2, tags="cursor")

        if self.current_start is not None:
            x = (self.current_start / self.duration) * w
            canvas.create_line(x, 0, x, h, fill="#2563eb", width=2, dash=(4, 4), tags="start_mark")

    def _on_timeline_click(self, event):
        self.timeline_dragging = True
        self._seek_to_x(event.x)

    def _on_timeline_drag(self, event):
        if self.timeline_dragging:
            self._seek_to_x(event.x)

    def _on_timeline_release(self, event):
        self.timeline_dragging = False

    def _seek_to_x(self, x):
        if self.duration <= 0 or not self.player:
            return
        w = self.timeline_canvas.winfo_width()
        if w <= 0:
            return
        x = max(0, min(x, w))
        pct = x / w
        target_ms = int(pct * self.duration * 1000)
        self.player.set_time(target_ms)

    # ============ VOLUME ============

    def _draw_volume(self):
        if getattr(self, '_closing', False):
            return
        canvas = self.vol_canvas
        canvas.delete("all")

        w = canvas.winfo_width()
        h = canvas.winfo_height()
        if w < 10 and not getattr(self, '_closing', False):
            self.root.after(50, self._draw_volume)
            return

        canvas.create_rectangle(0, h // 2 - 3, w, h // 2 + 3, fill=self.BG_INPUT, outline="")

        fill_w = (self.volume / 150) * w
        color = self.TEXT_MUTED if self.is_muted else self.ACCENT
        canvas.create_rectangle(0, h // 2 - 3, fill_w, h // 2 + 3, fill=color, outline="")

    def _on_vol_click(self, event):
        self._set_volume_from_x(event.x)

    def _on_vol_drag(self, event):
        self._set_volume_from_x(event.x)

    def _set_volume_from_x(self, x):
        w = self.vol_canvas.winfo_width()
        if w <= 0:
            return
        x = max(0, min(x, w))
        self.volume = int((x / w) * 150)
        if self.player:
            self.player.audio_set_volume(self.volume)
        self.vol_label.configure(text=f"{self.volume}%")
        self._draw_volume()

    # ============ POSITION UPDATE ============

    def _update_position(self):
        if getattr(self, '_closing', False):
            return
        if self.player and self.is_playing:
            pos_ms = self.player.get_time()
            if pos_ms >= 0 and self.duration > 0:
                pos_sec = pos_ms / 1000.0
                self.time_label.configure(text=self._fmt_time_precise(pos_sec))
                self._draw_timeline()

        if not getattr(self, '_closing', False):
            self.root.after(50, self._update_position)

    def _fmt_time(self, seconds: float) -> str:
        m = int(seconds // 60)
        s = int(seconds % 60)
        return f"{m:02d}:{s:02d}"

    def _fmt_time_precise(self, seconds: float) -> str:
        m = int(seconds // 60)
        s = int(seconds % 60)
        ms = int((seconds % 1) * 100)
        return f"{m:02d}:{s:02d}.{ms:02d}"

    # ============ CONTROLS ============

    def _toggle_play(self):
        if not self.player:
            return
        if self.is_playing:
            self.player.pause()
            self.is_playing = False
            self.play_btn.configure(text="▶")
        else:
            self.player.play()
            self.is_playing = True
            self.play_btn.configure(text="⏸")

    def _seek(self, delta: float):
        if not self.player or self.duration <= 0:
            return
        pos_ms = self.player.get_time()
        if pos_ms < 0:
            return
        new_ms = max(0, min(int(pos_ms + delta * 1000), int(self.duration * 1000)))
        self.player.set_time(new_ms)

    def _toggle_mute(self):
        if not self.player:
            return
        self.is_muted = not self.is_muted
        self.player.audio_set_mute(self.is_muted)
        if self.is_muted:
            self.mute_btn.configure(text="🔇")
            self.vol_label.configure(text="MUTE", fg="#dc2626")
        else:
            self.mute_btn.configure(text="🔊")
            self.vol_label.configure(text=f"{self.volume}%", fg=self.TEXT_SECONDARY)
        self._draw_volume()

    def _mark_start(self):
        if not self.player:
            return
        pos_ms = self.player.get_time()
        if pos_ms < 0:
            return
        self.current_start = pos_ms / 1000.0
        self.status_label.configure(
            text=f"⏺ Start: {self._fmt_time_precise(self.current_start)} — press Mark End",
            fg="#2563eb"
        )
        self._draw_timeline()

    def _mark_end(self):
        if self.current_start is None:
            self.status_label.configure(text="⚠ Press Mark Start first!", fg="#dc2626")
            return

        if not self.player:
            return
        pos_ms = self.player.get_time()
        if pos_ms < 0:
            return

        end_pos = pos_ms / 1000.0
        if end_pos <= self.current_start:
            self.status_label.configure(text="⚠ End must be after start!", fg="#dc2626")
            return

        seg = Segment(start=self.current_start, end=end_pos)
        self.segments.append(seg)
        self.current_start = None

        self._refresh_segments_list()
        self.status_label.configure(
            text=f"✓ Segment {len(self.segments)}: {self._fmt_time(seg.start)} — {self._fmt_time(seg.end)}",
            fg="#10b981"
        )
        self._draw_timeline()

    def _refresh_segments_list(self):
        self.segments_list.delete(0, "end")

        if not self.segments:
            self.segments_list.insert("end", " No segments created yet")
            return

        for i, seg in enumerate(self.segments, 1):
            color = self.SEGMENT_COLORS[(i - 1) % len(self.SEGMENT_COLORS)]
            text = f"  {i}. {self._fmt_time(seg.start)} — {self._fmt_time(seg.end)}  ({seg.end - seg.start:.1f}s)"
            self.segments_list.insert("end", text)
            self.segments_list.itemconfig(i - 1, {
                'bg': _blend_color(color, self.BG_CARD, 0.15),
                'fg': color
            })

    def _clear_segments(self):
        self.segments = []
        self.current_start = None
        self.segments_list.delete(0, "end")
        self.segments_list.insert("end", " No segments created yet")
        self.status_label.configure(text="🗑 All segments cleared", fg=self.TEXT_MUTED)
        self._draw_timeline()

    # ============ DOWNLOAD ============

    def _download_segments(self):
        if not self.segments:
            self.status_label.configure(text="⚠ No segments to download!", fg="#dc2626")
            return

        ytdlp = find_ytdlp()
        if not ytdlp:
            self._show_error("Error", "yt-dlp not found")
            return

        ffmpeg_dir = find_ffmpeg()
        log(f"ffmpeg_dir={ffmpeg_dir}")
        if not ffmpeg_dir:
            self._show_error("Error", "ffmpeg not found. Required for segment download.")
            return

        outdir = Path(self.outdir)
        outdir.mkdir(parents=True, exist_ok=True)

        self.status_label.configure(text=f"⬇ Preparing {len(self.segments)} segments...", fg="#f59e0b")

        log(f"Download segments: url={self.url[:60]}, outdir={outdir}")
        log(f"ffmpeg: {ffmpeg_dir}")

        thread = threading.Thread(
            target=self._download_worker,
            args=(ytdlp, ffmpeg_dir, outdir),
            daemon=True
        )
        thread.start()

    def _download_worker(self, ytdlp: str, ffmpeg_dir: str, outdir: Path):
        import re as _re
        downloaded_files = []
        errors = []
        total = len(self.segments)
        ts = time.strftime("%H%M%S")

        def fmt_ydl(t):
            h = int(t // 3600)
            m = int((t % 3600) // 60)
            s = t % 60
            return f"{h}:{m:02d}:{s:06.3f}" if h > 0 else f"{m}:{s:06.3f}"

        def update_status(msg):
            if not getattr(self, '_closing', False):
                self.root.after(0, lambda: self.status_label.configure(text=msg, fg="#f59e0b"))

        for i, seg in enumerate(self.segments, 1):
            section = f"*{fmt_ydl(seg.start)}-{fmt_ydl(seg.end)}"
            out_template = str(outdir / f"segment_{i}_{ts}_%(id)s.%(ext)s")

            base_msg = f"⬇ {i}/{total} | {self._fmt_time(seg.start)}—{self._fmt_time(seg.end)}"
            update_status(base_msg + " | starting...")

            try:
                deno = find_deno()
                dl_cmd = [ytdlp]
                if deno:
                    dl_cmd += ["--js-runtimes", f"deno:{deno}"]
                dl_cmd += [
                    *(self.cookie_args or []),
                    "--no-cache-dir", "--ffmpeg-location", ffmpeg_dir,
                    "--download-sections", section, "-o", out_template,
                    "--force-keyframes-at-cuts", "--no-warnings",
                    "--merge-output-format", "mp4", "--newline", self.url
                ]

                log(f"cmd: {' '.join(dl_cmd)}")

                proc = subprocess.Popen(
                    dl_cmd,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )

                start_time = time.time()
                last_ui_update = 0
                dots = 0
                buf = b""

                while True:
                    chunk = proc.stdout.read(1024)
                    if not chunk:
                        break
                    buf += chunk

                    while b"\n" in buf or b"\r" in buf:
                        if b"\n" in buf:
                            idx = buf.find(b"\n")
                            line = buf[:idx].decode('utf-8', errors='replace').rstrip()
                            buf = buf[idx + 1:]
                        else:
                            idx = buf.find(b"\r")
                            line = buf[:idx].decode('utf-8', errors='replace').rstrip()
                            buf = buf[idx + 1:]

                        if not line:
                            continue

                        now = time.time()

                        fm = _re.search(
                            r'frame=\s*(\d+)\s+fps=[\d.]+\s+q=[\d.]+\s+(?:L)?size=\s*([\d.]+\w+)\s+time=(\S+)',
                            line
                        )
                        if fm and now - last_ui_update > 0.5:
                            last_ui_update = now
                            elapsed = int(now - start_time)
                            update_status(f"⬇ {i}/{total} | frame {fm.group(1)} | {fm.group(3)} | {fm.group(2)} | {elapsed}s")
                            continue

                        dm = _re.search(
                            r'\[download\]\s+(\d+(?:\.\d+)?%)\s+of\s+(?:~\s+)?([\d.]+\w+)',
                            line
                        )
                        if dm and now - last_ui_update > 0.5:
                            last_ui_update = now
                            elapsed = int(now - start_time)
                            update_status(f"⬇ {i}/{total} | {dm.group(1)} of {dm.group(2)} | {elapsed}s")
                            continue

                        if "[Merger]" in line:
                            update_status(f"⬇ {i}/{total} | merging...")

                    now = time.time()
                    if now - last_ui_update > 2.0:
                        last_ui_update = now
                        dots = (dots + 1) % 4
                        elapsed = int(now - start_time)
                        update_status(f"⬇ {i}/{total} | working{'.' * dots}{' ' * (3 - dots)} | {elapsed}s")

                proc.wait(timeout=300)
                rc = proc.returncode

                log(f"Segment {i}: rc={rc}")

                if rc == 0:
                    found = self._find_downloaded_files(outdir, i, ts)
                    if found:
                        downloaded_files.extend(found)
                        log(f"Segment {i}: FOUND files: {[f.name for f in found]}")
                    else:
                        errors.append(f"Segment {i}: file not found after download")
                else:
                    errors.append(f"Segment {i}: yt-dlp failed (rc={rc})")

            except Exception as e:
                log(f"Segment {i} error: {e}")
                traceback.print_exc()
                errors.append(f"Segment {i}: {e}")

        def on_done():
            if errors:
                self.status_label.configure(
                    text=f"❌ {len(errors)}/{total} failed. Check log.",
                    fg="#dc2626"
                )
            else:
                self.status_label.configure(
                    text=f"✅ Downloaded {len(downloaded_files)} files to {outdir}",
                    fg="#10b981"
                )

        if not getattr(self, '_closing', False):
            self.root.after(0, on_done)

        log(f"Download complete. Files: {len(downloaded_files)}, Errors: {len(errors)}")
        log(f"Files: {[f.name for f in downloaded_files]}")
        log(f"Errors: {errors}")

    def _find_downloaded_files(self, outdir: Path, index: int, ts: str) -> List[Path]:
        pattern = f"segment_{index}_{ts}_*"
        found = list(outdir.glob(pattern))
        if found:
            return found
        all_files = [f for f in outdir.iterdir() if f.is_file() and f.suffix in ('.mp4', '.webm', '.mkv')]
        recent = [f for f in all_files if ts in f.name]
        return recent

    def _on_close(self):
        """Safely close the editor and exit mainloop."""
        if getattr(self, '_closing', False):
            return
        self._closing = True

        # Cancel all pending after callbacks
        try:
            for after_id in getattr(self, '_after_ids', []):
                try:
                    self.root.after_cancel(after_id)
                except Exception:
                    pass
        except Exception:
            pass

        # Stop VLC
        try:
            if self.player:
                self.player.stop()
        except Exception:
            pass
        finally:
            self.player = None

        try:
            if self.instance:
                self.instance.release()
        except Exception:
            pass
        finally:
            self.instance = None

        # Destroy window - for Toplevel this just closes it, for Tk it exits mainloop
        try:
            self.root.destroy()
        except Exception:
            pass

        # If standalone (no master), also quit mainloop
        if not self.master:
            try:
                self.root.quit()
            except Exception:
                pass

    def _download_vlc_dialog(self) -> bool:
        import tkinter as tk
        from tkinter import messagebox

        result = messagebox.askyesno(
            "VLC Required",
            "VLC media player is required for preview.\n\n"
            "Download VLC portable now? (~40 MB)\n"
            "Or install VLC from videolan.org and restart."
        )

        if not result:
            return False

        progress_win = tk.Toplevel(self.root if hasattr(self, 'root') else None)
        progress_win.title("Downloading VLC...")
        progress_win.geometry("300x100")
        progress_win.configure(bg=self.BG)

        lbl = tk.Label(progress_win, text="Downloading VLC portable...",
                        bg=self.BG, fg=self.TEXT_PRIMARY, font=("Segoe UI", 10))
        lbl.pack(pady=20)
        progress_win.update()

        vlc_dir = self._download_vlc_portable(lambda msg: (lbl.configure(text=msg), progress_win.update()))
        progress_win.destroy()

        if vlc_dir:
            global vlc_available, vlc
            setup_vlc_path()
            try:
                import vlc
                vlc_available = True
                return True
            except:
                messagebox.showerror("Error", "VLC downloaded but cannot load. Restart app.")
                return False
        else:
            messagebox.showerror("Error", "Failed to download VLC. Please install manually.")
            return False

    def _download_vlc_portable(self, progress_cb: Optional[callable] = None) -> Optional[Path]:
        app_dir = get_app_dir()
        vlc_dir = app_dir / "vlc"
        if vlc_dir.exists() and (vlc_dir / "libvlc.dll").exists():
            return vlc_dir

        url = "https://get.videolan.org/vlc/3.0.21/win64/vlc-3.0.21-win64.zip"
        zip_path = app_dir / "vlc_temp.zip"

        if progress_cb:
            progress_cb("Downloading VLC portable...")

        try:
            vlc_dir.mkdir(exist_ok=True)
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                with open(zip_path, "wb") as f:
                    total = int(resp.headers.get("Content-Length", 0))
                    downloaded = 0
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0 and progress_cb and downloaded % (65536 * 10) == 0:
                            progress_cb(f"Downloading VLC... {downloaded / total * 100:.0f}%")

            if progress_cb:
                progress_cb("Extracting VLC...")

            ps_cmd = [
                "powershell", "-Command",
                f"Expand-Archive -Path '{zip_path}' -DestinationPath '{app_dir}' -Force"
            ]
            subprocess.run(ps_cmd, capture_output=True, timeout=60)

            extracted = app_dir / "vlc-3.0.21"
            if extracted.exists():
                if vlc_dir.exists():
                    shutil.rmtree(vlc_dir)
                extracted.rename(vlc_dir)

            zip_path.unlink(missing_ok=True)

            if (vlc_dir / "libvlc.dll").exists():
                if progress_cb:
                    progress_cb("VLC ready!")
                return vlc_dir

        except Exception as e:
            if progress_cb:
                progress_cb(f"VLC download failed: {e}")

        return None

    def _show_error(self, title: str, msg: str):
        import tkinter as tk
        from tkinter import messagebox

        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(title, msg)
            root.destroy()
        except Exception as e:
            log(f"_show_error failed: {e}")
            print(f"ERROR: {title}\n{msg}")


def run_editor(url: str, title: str, outdir: str, master=None, cookie_args: Optional[List[str]] = None) -> int:
    log(f"\n=== run_editor === url={url[:60] if url else 'EMPTY'}")
    log(f"title={title[:40]}, outdir={outdir}")
    log(f"thread={threading.current_thread().name}")

    if not url:
        editor = SegmentEditor("", "", "", master=master)
        editor._show_error("Preview Error", "No URL provided!")
        return 1

    try:
        editor = SegmentEditor(url, title, outdir, master=master, cookie_args=cookie_args)
        return editor.run()
    except Exception as e:
        log(f"FATAL in run_editor: {e}")
        traceback.print_exc()
        try:
            import tkinter as tk
            from tkinter import messagebox
            if master:
                messagebox.showerror("Preview Error", f"Fatal error: {e}\n\nCheck log: {LOG_FILE}", parent=master)
            else:
                root = tk.Tk()
                root.withdraw()
                messagebox.showerror("Preview Error", f"Fatal error: {e}\n\nCheck log: {LOG_FILE}")
                root.destroy()
        except:
            pass
        return 1


def prefetch(url: str, cookie_args: Optional[List[str]] = None):
    ytdlp = find_ytdlp()
    if ytdlp and any(x in url.lower() for x in ['youtube.com', 'youtu.be', 'tiktok.com']):
        def _worker():
            get_direct_url(url, cookie_args)
        threading.Thread(target=_worker, daemon=True).start()
