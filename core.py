"""YouTube Downloader Core — yt-dlp, ffmpeg, file ops, progress."""

import os, sys, re, json, shutil, subprocess, threading, urllib.request
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, List, Callable, Dict, Any, Tuple
from collections import defaultdict
from enum import Enum, auto


class TaskState(Enum):
    IDLE = auto(); FETCHING = auto(); DOWNLOADING = auto(); MERGING = auto()
    CONVERTING = auto(); DONE = auto(); CANCELLED = auto(); ERROR = auto()


@dataclass
class AudioTrack:
    format_id: str; language: str; format_note: str; abr: Optional[float]; ext: str
    @property
    def display(self) -> str:
        abr = f"{self.abr}kbps" if self.abr else "?kbps"
        return f"{self.format_id} — {self.format_note or 'unknown'} ({abr}, .{self.ext})"


@dataclass
class VideoFormat:
    format_id: str; height: int; fps: float; vcodec: str; ext: str
    @property
    def display(self) -> str: return f"{self.format_id} ({self.height}p, {self.fps}fps, {self.vcodec})"


@dataclass
class VideoInfo:
    id: str; title: str; formats: List[Dict[str, Any]]
    audio_tracks: List[AudioTrack] = field(default_factory=list)
    video_formats: List[VideoFormat] = field(default_factory=list)


class DownloadError(Exception): pass
class CancelledError(Exception): pass


# ============ PATH HELPERS ============

def get_app_dir() -> Path:
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


def get_embedded_dir() -> Path:
    if getattr(sys, 'frozen', False):
        if hasattr(sys, '_MEIPASS'):
            return Path(sys._MEIPASS)
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


# ============ SUBPROCESS UTILS ============

def _subprocess_kwargs() -> Dict[str, Any]:
    kw = {'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, 'text': True,
          'encoding': 'utf-8', 'errors': 'replace'}
    if sys.platform == 'win32':
        kw['creationflags'] = subprocess.CREATE_NO_WINDOW
    return kw


# ============ DOWNLOAD TASK ============

class DownloadTask:
    """Cancellable download task with progress reporting and auto cleanup."""

    def __init__(self, engine: 'DownloadEngine'):
        self.engine = engine
        self._cancel = threading.Event()
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self.state = TaskState.IDLE
        self.error_msg: Optional[str] = None
        self._temps: List[Path] = []
        self._tempdir: Optional[Path] = None
        self.on_progress_value: Optional[Callable[[float, str], None]] = None
        self.on_state: Optional[Callable[[TaskState], None]] = None
        self.on_done: Optional[Callable[[bool, str], None]] = None

    def _st(self, s: TaskState):
        self.state = s
        if self.on_state:
            self.on_state(s)

    def _log(self, msg: str):
        if self.on_progress:
            self.on_progress(msg)
    
    def _emit_prog(self, fraction: float, stage: str = ""):
        if self.on_progress_value:
            self.on_progress_value(max(0.0, min(1.0, fraction)), stage)

    def _run_ffmpeg_with_progress(self, cmd: List[str], duration: float,
                                  prog_range: Tuple[float, float], stage: str) -> bool:
        full_cmd = cmd[:1] + ["-progress", "pipe:1", "-nostats", "-loglevel", "error"] + cmd[1:]
        self._check()
        kw = {**_subprocess_kwargs(), 'bufsize': 1}
        with self._lock:
            self._proc = subprocess.Popen(full_cmd, **kw)
        s_p, e_p = prog_range
        if duration > 0:
            self._emit_prog(s_p, stage)
        if self._proc.stdout:
            for line in self._proc.stdout:
                if self._cancel.is_set():
                    self._proc.terminate()
                    break
                line = line.strip()
                if line.startswith("out_time="):
                    t_str = line.split("=", 1)[1]
                    try:
                        parts = t_str.split(":")
                        if len(parts) == 3:
                            sec = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
                            if duration > 0:
                                frac = min(1.0, sec / duration)
                                self._emit_prog(s_p + (e_p - s_p) * frac, stage)
                    except:
                        pass
        try:
            self._proc.wait(timeout=600)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait()
        rc = self._proc.returncode
        self._proc = None
        self._check()
        if rc == 0:
            self._emit_prog(e_p, stage)
        return rc == 0

    def _make_ffmpeg_runner(self, duration: float, prog_range: Tuple[float, float], stage: str):
        def runner(cmd):
            ok = self._run_ffmpeg_with_progress(cmd, duration, prog_range, stage)
            return (0 if ok else 1), "", ""
        return runner

    def cancel(self):
        self._cancel.set()
        with self._lock:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()

    def _check(self):
        if self._cancel.is_set():
            raise CancelledError("cancelled")

    def _add_temp(self, p: Path): 
        self._temps.append(p)

    def _cleanup(self):
        for f in self._temps:
            try:
                shutil.rmtree(f) if f.is_dir() else f.unlink()
            except Exception as e: 
                self._log(f"cleanup warn: {e}")
        try:
            if self._tempdir and self._tempdir.exists() and not any(self._tempdir.iterdir()):
                self._tempdir.rmdir()
                self._log("temp cleaned")
        except Exception: 
            pass

    def _run_cmd(self, cmd: List[str], **kw) -> tuple:
        self._check()
        kw = {**_subprocess_kwargs(), **kw}
        with self._lock:
            self._proc = subprocess.Popen(cmd, **kw)
        try:
            out, err = self._proc.communicate()
        except Exception:
            with self._lock:
                if self._proc and self._proc.poll() is None:
                    self._proc.kill()
                    self._proc.wait()
            raise
        rc = self._proc.returncode
        self._proc = None
        self._check()
        return rc, out, err

    def _stream_cmd(self, cmd: List[str],
                prog_range: Optional[Tuple[float, float]] = None,
                prog_stage: str = "", **kw) -> tuple:
        self._check()
        # Извлекаем наши кастомные параметры, чтобы не передавать их в Popen
        kw.pop('prog_range', None)
        kw.pop('prog_stage', None)

        kw = {**_subprocess_kwargs(), **kw, 'bufsize': 1}
        with self._lock:
            self._proc = subprocess.Popen(cmd, **kw)

        out_lines, last_msg, cnt = [], "", 0
        if self._proc.stdout:
            for line in self._proc.stdout:
                if self._cancel.is_set():
                    self._proc.terminate()
                    break
                line = line.rstrip()
                out_lines.append(line)
                if line.startswith("[download]") and "%" in line:
                    cnt += 1
                    m_pct = re.search(r'(\d+(?:\.\d+)?)%', line)
                    if m_pct and prog_range:
                        try:
                            pct = float(m_pct.group(1))
                            s, e = prog_range
                            self._emit_prog(s + (e - s) * (pct / 100.0), prog_stage)
                        except:
                            pass
                    m = re.search(
                        r'(\d+(?:\.\d+)?%)\s+of\s+([\d.]+\w+)(?:\s+at\s+([\d.]+\w+/s)\s+ETA\s+(\S+))?',
                        line
                    )
                    if (cnt % 10 == 0 or "100%" in line) and m:
                        msg = (f"dl: {m.group(1)} of {m.group(2)} @ {m.group(3)} ETA {m.group(4)}"
                            if m.group(3) else f"dl: {m.group(1)} of {m.group(2)}")
                        if msg != last_msg:
                            self._log(msg)
                            last_msg = msg
                    elif "100%" in line:
                        self._log("download complete")

        try:
            self._proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait()

        err_lines = self._proc.stderr.readlines() if self._proc.stderr else []
        rc = self._proc.returncode
        self._proc = None
        self._check()
        if rc == 0 and prog_range:
            self._emit_prog(prog_range[1], prog_stage)
        return rc, "\n".join(out_lines), "\n".join(err_lines)

    def run(self, url: str, dl_audio: bool, merge: bool, pref: str,
            sel_audio: str, outdir: Path, tempdir: Path,
            max_height: Optional[int] = None):
        self._tempdir = tempdir
        try:
            self._emit_prog(0.02, "Получение информации...")
            self._st(TaskState.FETCHING)
            info = self._fetch(url)
            if not info:
                raise DownloadError("no video info")
            self._log(f"title: {info.title}")

            # === РЕЖИМ «ТОЛЬКО АУДИО» ===
            if dl_audio:
                self._st(TaskState.DOWNLOADING)
                self._log("Режим: только аудио (MP3)")

                out_template = str(outdir / "%(title)s.%(ext)s")
                stage = "Скачивание аудио..."
                rc, _, err = self._stream_cmd(
                    self.engine.ytdl_cmd([
                        "-x", "--audio-format", "mp3", "--audio-quality", "0",
                        "-o", out_template, url
                    ]),
                    prog_range=(0.05, 0.95),
                    prog_stage=stage
                )
                if rc != 0:
                    if "cookies" in err.lower() and self.engine.cookies:
                        self._log("cookies failed, retry without...")
                        rc, _, err = self._stream_cmd(
                            [str(self.engine.ytdlp), "-x", "--audio-format", "mp3",
                             "--audio-quality", "0", "-o", out_template, url],
                            prog_range=(0.05, 0.95),
                            prog_stage=stage
                        )
                    if rc != 0:
                        raise DownloadError(f"audio dl failed: {err[:500]}")

                self._cleanup()
                self._emit_prog(1.0, "Готово")
                self._st(TaskState.DONE)
                if self.on_done:
                    self.on_done(True, "done")
                return

            # === ОБЫЧНЫЙ РЕЖИМ: ВИДЕО (+ АУДИО) ===
            vfmt = self._pick_video(info, max_height)
            if not vfmt:
                raise DownloadError("no video format")
            self._log(f"video: {vfmt.display}")

            vid_range = (0.05, 0.62)
            conv_range = (0.62, 0.76)

            self._st(TaskState.DOWNLOADING)
            vfile = self._dl_video(url, vfmt.format_id, outdir, prog_range=vid_range)
            if not vfile:
                raise DownloadError("video dl failed")
            self._log(f"saved: {vfile.name}")

            converted = False
            codec = self.engine.codec(vfile)
            if codec and codec.lower() not in ('h264', 'avc1', 'h.264'):
                self._st(TaskState.CONVERTING)
                self._log(f"converting {codec} → h264...")
                if self._convert(vfile, tempdir, prog_range=conv_range):
                    converted = True
                else:
                    self._log("conv failed, using original")

            # Всегда обрабатываем аудио для видео-режима (склейка или отдельно)
            a_start = 0.76 if converted else 0.62
            self._handle_audio(
                url, info, vfile, merge, pref, sel_audio, outdir, tempdir,
                audio_range=(a_start, 0.90),
                merge_range=(0.90, 0.98)
            )

            self._cleanup()
            self._emit_prog(1.0, "Готово")
            self._st(TaskState.DONE)
            if self.on_done:
                self.on_done(True, "done")
        except CancelledError:
            self._cleanup()
            self._st(TaskState.CANCELLED)
            if self.on_done:
                self.on_done(False, "cancelled")
        except DownloadError as e:
            self._cleanup()
            self._st(TaskState.ERROR)
            self.error_msg = str(e)
            if self.on_done:
                self.on_done(False, str(e))
        except Exception as e:
            self._cleanup()
            self._st(TaskState.ERROR)
            self.error_msg = str(e)
            if self.on_done:
                self.on_done(False, f"error: {e}")

    def _fetch(self, url: str) -> Optional[VideoInfo]:
        self._log("fetching info...")
        rc, out, err = self._run_cmd(self.engine.ytdl_cmd(["--dump-json", "--no-download", url]))
        if rc != 0:
            if "cookies" in err.lower() and self.engine.cookies:
                self._log("cookies failed, retry without...")
                rc, out, err = self._run_cmd([str(self.engine.ytdlp), "--dump-json", "--no-download", url])
            if rc != 0:
                hint = err[:500]
                if "not a bot" in err.lower():
                    hint += ("\n\nYouTube требует вход (bot-check). "
                             "Обнови yt-dlp (кнопка в сайдбаре) и/или включи cookies в настройках.")
                raise DownloadError(f"info failed: {hint}")
        try:
            data = json.loads(out)
        except:
            raise DownloadError("bad json")
        return self._parse_info(data)

    def _parse_info(self, data: Dict) -> VideoInfo:
        formats = data.get('formats', [])
        return VideoInfo(
            id=data.get('id', '?'),
            title=data.get('title', '?'),
            formats=formats,
            audio_tracks=sorted([
                AudioTrack(
                    f.get('format_id', '?'),
                    f.get('language') or 'unknown',
                    f.get('format_note', ''),
                    float(f.get('abr') or f.get('tbr') or 0) or None,
                    f.get('ext', '?')
                )
                for f in formats
                if f.get('acodec') != 'none' and f.get('vcodec') == 'none'
            ], key=lambda x: x.abr or 0, reverse=True),
            video_formats=[
                VideoFormat(
                    f.get('format_id', '?'),
                    f.get('height') or 0,
                    f.get('fps') or 0,
                    f.get('vcodec', 'unknown'),
                    f.get('ext', 'mp4')
                )
                for f in formats
                if f.get('vcodec') != 'none' and f.get('acodec') == 'none'
            ]
        )

    def _pick_video(self, info: VideoInfo, max_height: Optional[int] = None) -> Optional[VideoFormat]:
        # Try separate video formats first
        candidates = info.video_formats or [
            VideoFormat(f.get('format_id', '?'), f.get('height', 0),
                    f.get('fps') or 0, f.get('vcodec', 'unknown'), f.get('ext', 'mp4'))
            for f in info.formats
            if f.get('vcodec') != 'none' and f.get('acodec') != 'none'
        ]
        if not candidates:
            return None

        # Filter by max_height (quality selection from UI)
        if max_height:
            filtered = [c for c in candidates if c.height and c.height <= max_height]
            if filtered:
                candidates = filtered

        by_height = defaultdict(list)
        for vf in candidates:
            by_height[vf.height].append(vf)

        best_height = max(by_height.keys())
        pool = by_height[best_height]

        # Prefer MP4
        mp4_pool = [c for c in pool if c.ext == 'mp4']
        pool = mp4_pool or pool

        # Prefer H.264/AVC
        avc_pool = [c for c in pool if c.vcodec.startswith(('avc1', 'h264'))]
        pool = avc_pool or pool

        return max(pool, key=lambda x: (x.fps, x.format_id))

    def _dl_video(self, url: str, fmt: str, outdir: Path,
                  prog_range: Optional[Tuple[float, float]] = None) -> Optional[Path]:
        stage = "Скачивание видео..."
        rc, _, err = self._stream_cmd(
            self.engine.ytdl_cmd([
                "-f", fmt, "-o", str(outdir / "%(title).180s.%(ext)s"), url
            ]),
            prog_range=prog_range, prog_stage=stage
        )
        if rc != 0:
            if "cookies" in err.lower() and self.engine.cookies:
                self._log("cookies failed, retry without...")
                rc, _, err = self._stream_cmd(
                    [str(self.engine.ytdlp), "-f", fmt,
                     "-o", str(outdir / "%(title).180s.%(ext)s"), url],
                    prog_range=prog_range, prog_stage=stage
                )
            if rc != 0:
                raise DownloadError(f"video dl failed: {err[:500]}")
        return self._find_file(outdir, url)

    def _find_file(self, d: Path, url: str) -> Optional[Path]:
        prefix = url.split("v=")[-1].split("&")[0] if "v=" in url else url.rstrip("/").split("/")[-1]
        for f in sorted(d.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if f.name.startswith(prefix) and not f.name.endswith(('.part', '.ytdl', '.tmp')):
                return f
        files = [f for f in d.iterdir() if f.is_file() and not f.name.endswith(('.part', '.ytdl', '.tmp'))]
        return max(files, key=lambda x: x.stat().st_mtime) if files else None

    def _handle_audio(self, url, info, vfile, merge, pref, sel, outdir, tempdir,
                      audio_range=(0.76, 0.90), merge_range=(0.90, 0.98)):
        if info.audio_tracks:
            afmt = self._select_audio_format(info, pref, sel)
        else:
            self._log("combined format — audio already in video")
            if not merge:
                self._move_to_subdir(vfile, info.id, outdir)
            return

        if merge:
            self._download_and_merge_audio(
                url, info, vfile, afmt, tempdir,
                audio_range=audio_range, merge_range=merge_range
            )
        else:
            self._download_audio_separate(
                url, info, vfile, afmt, outdir,
                audio_range=audio_range
            )

    def _select_audio_format(self, info: VideoInfo, pref: str, sel: str) -> str:
        if sel and sel != "best":
            return sel
        if pref:
            matches = [t for t in info.audio_tracks if t.language.lower() == pref.lower()]
            if matches:
                self._log(f"auto pref: {matches[0].format_id}")
                return matches[0].format_id
        self._log(f"auto best: {info.audio_tracks[0].format_id}")
        return info.audio_tracks[0].format_id

    def _download_and_merge_audio(self, url, info, vfile, afmt, tempdir,
                                  audio_range=(0.76, 0.90), merge_range=(0.90, 0.98)):
        tmp = str(tempdir / f"audio_{info.id}.%(ext)s")
        stage = "Скачивание аудио..."
        rc, _, err = self._stream_cmd(
            self.engine.ytdl_cmd(["-f", afmt, "-o", tmp, url]),
            prog_range=audio_range, prog_stage=stage
        )
        if rc != 0:
            if "cookies" in err.lower() and self.engine.cookies:
                self._log("cookies failed, retry without...")
                rc, _, err = self._stream_cmd(
                    [str(self.engine.ytdlp), "-f", afmt, "-o", tmp, url],
                    prog_range=audio_range, prog_stage=stage
                )
            if rc != 0:
                self._log(f"audio dl failed: {err[:500]}")
                raise DownloadError(f"audio dl failed: {err[:500]}")

        afile = self._find_file(tempdir, f"audio_{info.id}")
        if not afile:
            self._log("audio file not found")
            raise DownloadError("audio file not found")

        self._add_temp(afile)
        self._st(TaskState.MERGING)
        merged = tempdir / f"merged_{info.id}.mp4"
        self._add_temp(merged)

        dur = self.engine.get_duration(vfile)
        runner = self._make_ffmpeg_runner(dur, merge_range, "Склейка видео и аудио...")
        if self.engine.merge(vfile, afile, merged, runner):
            vfile.unlink()
            shutil.move(str(merged), str(vfile))
            self._log("merged ok")
        else:
            self._log("merge failed")

    def _download_audio_separate(self, url, info, vfile, afmt, outdir,
                                 audio_range=(0.76, 0.95)):
        sub = outdir / info.id
        sub.mkdir(exist_ok=True)
        new = sub / vfile.name
        shutil.move(str(vfile), str(new))
        vfile = new
        self._log(f"video → {info.id}/")

        stage = "Скачивание аудио..."
        rc, _, err = self._stream_cmd(
            self.engine.ytdl_cmd([
                "-f", afmt, "-o", str(sub / f"%(id)s_audio.%(ext)s"), url
            ]),
            prog_range=audio_range, prog_stage=stage
        )
        if rc != 0:
            if "cookies" in err.lower() and self.engine.cookies:
                self._log("cookies failed, retry without...")
                rc, _, err = self._stream_cmd(
                    [str(self.engine.ytdlp), "-f", afmt,
                     "-o", str(sub / f"%(id)s_audio.%(ext)s"), url],
                    prog_range=audio_range, prog_stage=stage
                )
            if rc != 0:
                self._log(f"audio failed: {err[:500]}")
                raise DownloadError(f"audio failed: {err[:500]}")
        else:
            self._log("audio → same folder")

    def _move_to_subdir(self, vfile: Path, vid: str, outdir: Path):
        sub = outdir / vid
        sub.mkdir(exist_ok=True)
        new = sub / vfile.name
        shutil.move(str(vfile), str(new))
        self._log(f"video → {vid}/")

    def _convert(self, vfile: Path, tempdir: Path,
                 prog_range: Tuple[float, float] = (0.90, 0.98)) -> bool:
        tmp = tempdir / f"{vfile.stem}.tmp.mp4"
        self._add_temp(tmp)
        dur = self.engine.get_duration(vfile)
        runner = self._make_ffmpeg_runner(dur, prog_range, "Конвертация в H.264...")
        for codec, preset in [("h264_nvenc", "p2"), ("libx264", "fast")]:
            self._log(f"try {codec}...")
            if self.engine.convert(vfile, tmp, codec, preset, runner):
                vfile.unlink()
                shutil.move(str(tmp), str(vfile))
                self._log(f"conv ok: {codec}")
                return True
        return False


# ============ DOWNLOAD ENGINE ============

class DownloadEngine:
    """yt-dlp + ffmpeg paths, validation, tool wrappers."""

    YTDLP_DOWNLOAD_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"

    def __init__(self, ytdlp: Optional[str] = None, ffmpeg: Optional[str] = None, cookies: Optional[str] = None):
        self.ytdlp = self._find_ytdlp(ytdlp)
        self.ffmpeg_dir = self._find_ffmpeg_dir(ffmpeg)
        self.ffmpeg = self._find_exe("ffmpeg")
        self.ffprobe = self._find_exe("ffprobe")
        self.deno = self._find_deno()
        self.cookies = cookies

    def _search_dirs(self) -> List[Path]:
        dirs = []
        for get_dir in [lambda: Path(__file__).resolve().parent,
                       lambda: Path(os.getcwd()).resolve(),
                       lambda: Path(sys.argv[0]).resolve().parent]:
            try:
                d = get_dir()
                if d not in dirs:
                    dirs.append(d)
            except:
                pass
        return dirs

    def _find_ytdlp(self, explicit: Optional[str]) -> Path:
        if explicit:
            p = Path(explicit)
            if p.exists():
                return p
            raise DownloadError(f"yt-dlp not found: {explicit}")

        # Priority: app_dir > embedded > script_dir > PATH
        search_paths = [
            get_app_dir() / "yt-dlp.exe",
            *(get_embedded_dir() / n for n in ["yt-dlp.exe", "yt-dlp"]),
            *(d / n for d in self._search_dirs() for n in ["yt-dlp.exe", "yt-dlp"]),
        ]
        for path in search_paths:
            if path.exists():
                return path

        for n in ["yt-dlp", "yt-dlp.exe"]:
            f = shutil.which(n)
            if f:
                return Path(f)
        raise DownloadError("yt-dlp not found. Place next to script or install to PATH.")

    def _find_ffmpeg_dir(self, explicit: Optional[str]) -> Optional[Path]:
        if explicit:
            p = Path(explicit)
            if p.is_file():
                return p.parent
            if p.is_dir():
                for sub in [".", "bin"]:
                    sd = (p / sub).resolve()
                    if sd.is_dir() and any((sd / e).exists() for e in ["ffmpeg.exe", "ffmpeg"]):
                        return sd
                return p
            raise DownloadError(f"ffmpeg not found: {explicit}")

        for d in self._search_dirs():
            for sub in ["ffmpeg", "ffmpeg/bin", "bin"]:
                check = (d / sub).resolve()
                if check.is_dir() and any((check / e).exists() for e in ["ffmpeg.exe", "ffmpeg"]):
                    return check
            if any((d / e).exists() for e in ["ffmpeg.exe", "ffmpeg"]):
                return d
        return None
    
    def _find_deno(self) -> Optional[Path]:
        search_paths = [
            get_app_dir() / "deno.exe",
            *(get_embedded_dir() / n for n in ["deno.exe", "deno"]),
            *(d / n for d in self._search_dirs() for n in ["deno.exe", "deno"]),
        ]
        for path in search_paths:
            if path.exists():
                return path
        for n in ["deno", "deno.exe"]:
            f = shutil.which(n)
            if f:
                return Path(f)
        return None
    
    def _find_exe(self, name: str) -> Path:
        dirs = []
        if self.ffmpeg_dir:
            dirs.append(self.ffmpeg_dir.resolve())
            b = (self.ffmpeg_dir / "bin").resolve()
            if b.is_dir():
                dirs.append(b)
        dirs.extend(d for d in self._search_dirs() if d not in dirs)

        for d in dirs:
            for e in [f"{name}.exe", name]:
                c = (d / e).resolve()
                if c.exists():
                    return c
        for e in [name, f"{name}.exe"]:
            f = shutil.which(e)
            if f:
                return Path(f).resolve()
        raise DownloadError(f"{name} not found. Place ffmpeg folder next to script or install to PATH.")

    def validate(self) -> List[str]:
        errs = []
        if not self.ytdlp.exists():
            errs.append(f"yt-dlp missing: {self.ytdlp}")
        if not self.ffmpeg.exists():
            errs.append(f"ffmpeg missing: {self.ffmpeg}")
        if not self.ffprobe.exists():
            errs.append(f"ffprobe missing: {self.ffprobe}")

        try:
            r = subprocess.run([str(self.ytdlp), "--version"], **_subprocess_kwargs(), timeout=10)
            if r.returncode != 0:
                errs.append("yt-dlp --version failed")
        except Exception as e:
            errs.append(f"yt-dlp check: {e}")
        return errs

    def get_ytdlp_version(self) -> Optional[str]:
        try:
            r = subprocess.run([str(self.ytdlp), "--version"], **_subprocess_kwargs(), timeout=10)
            if r.returncode == 0:
                return r.stdout.strip()
        except:
            pass
        return None

    def get_latest_ytdlp_version(self) -> Optional[str]:
        try:
            req = urllib.request.Request(
                "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest",
                headers={"User-Agent": "YouTubeDownloader/1.0"}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode('utf-8'))
                return data.get("tag_name")
        except:
            pass
        return None

    def update_ytdlp(self, progress_callback: Optional[Callable[[str], None]] = None) -> tuple:
        app_dir = get_app_dir()
        target = app_dir / "yt-dlp.exe"

        def log(msg):
            if progress_callback:
                progress_callback(msg)

        try:
            log("Checking latest version...")
            latest = self.get_latest_ytdlp_version()
            if not latest:
                return False, "Cannot fetch latest version from GitHub"

            current = self.get_ytdlp_version()
            if current and current == latest:
                return True, f"Already up to date: {current}"

            log(f"Current: {current or 'unknown'}, Latest: {latest}")
            log("Downloading...")

            tmp = target.with_suffix(".tmp")
            req = urllib.request.Request(self.YTDLP_DOWNLOAD_URL, headers={"User-Agent": "YouTubeDownloader/1.0"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                with open(tmp, "wb") as f:
                    total = int(resp.headers.get("Content-Length", 0))
                    downloaded = 0
                    chunk_size = 8192
                    while True:
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0 and downloaded % (chunk_size * 64) == 0:
                            log(f"Downloading... {downloaded / total * 100:.1f}%")

            # Atomic replace
            backup = target.with_suffix(".exe.bak")
            if target.exists():
                try:
                    shutil.move(str(target), str(backup))
                except:
                    pass
            shutil.move(str(tmp), str(target))

            # Remove backup
            if backup.exists():
                try:
                    backup.unlink()
                except:
                    pass

            self.ytdlp = target
            new_ver = self.get_ytdlp_version()
            return True, f"Updated to {new_ver or latest}"

        except Exception as e:
            # Rollback
            if tmp.exists():
                try:
                    tmp.unlink()
                except:
                    pass
            backup = target.with_suffix(".exe.bak")
            if backup.exists() and not target.exists():
                try:
                    shutil.move(str(backup), str(target))
                except:
                    pass
            return False, f"Update failed: {e}"

    def _cookie_args(self) -> List[str]:
        """Cookies: browser name ('firefox', 'chrome', 'edge', 'brave')
        or path to a cookies.txt file. Empty/None = anonymous download."""
        if not self.cookies:
            return []
        c = self.cookies.strip()
        if not c:
            return []
        p = Path(c).expanduser()
        if p.suffix.lower() == ".txt":
            if p.exists():
                return ["--cookies", str(p)]
            return []  # missing file -> skip rather than break everything
        return ["--cookies-from-browser", c]

    def ytdl_cmd(self, args: List[str]) -> List[str]:
        cmd = [str(self.ytdlp)]
        cmd += self._cookie_args()
        if self.ffmpeg_dir:
            cmd += ["--ffmpeg-location", str(self.ffmpeg_dir)]
        if self.deno:
            cmd += ["--js-runtimes", f"deno:{self.deno}"]
        return cmd + args

    def codec(self, path: Path) -> Optional[str]:
        try:
            r = subprocess.run(
                [str(self.ffprobe), "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=codec_name", "-of", "default=noprint_wrappers=1:nokey=1",
                 str(path)],
                **_subprocess_kwargs(), timeout=30
            )
            return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else None
        except:
            return None

    def get_duration(self, path: Path) -> float:
        try:
            r = subprocess.run(
                [str(self.ffprobe), "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                **_subprocess_kwargs(), timeout=15
            )
            if r.returncode == 0 and r.stdout.strip():
                return float(r.stdout.strip().splitlines()[0])
        except:
            pass
        return 0.0
        
    def merge(self, video: Path, audio: Path, out: Path, runner: Callable) -> bool:
        rc, _, _ = runner([
            str(self.ffmpeg), "-i", str(video), "-i", str(audio),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-map", "0:v:0", "-map", "1:a:0",
            "-movflags", "+faststart", "-y", str(out)
        ])
        return rc == 0 and out.exists()

    def convert(self, inp: Path, out: Path, codec: str, preset: str, runner: Callable) -> bool:
        cmd = [
            str(self.ffmpeg), "-i", str(inp),
            "-c:v", codec, "-preset", preset,
            "-c:a", "copy", "-movflags", "+faststart", "-y"
        ]
        if codec == "h264_nvenc":
            cmd += ["-cq", "18", "-b:v", "0"]
        elif codec == "libx264":
            cmd += ["-crf", "18"]
        cmd.append(str(out))
        rc, _, _ = runner(cmd)
        return rc == 0 and out.exists()

    def fetch_sync(self, url: str) -> Optional[VideoInfo]:
        try:
            r = subprocess.run(
                self.ytdl_cmd(["--dump-json", "--no-download", url]),
                **_subprocess_kwargs(), timeout=60
            )
            if r.returncode != 0:
                if "cookies" in r.stderr.lower() and self.cookies:
                    r = subprocess.run(
                        [str(self.ytdlp), "--dump-json", "--no-download", url],
                        **_subprocess_kwargs(), timeout=60
                    )
                if r.returncode != 0:
                    return None
            data = json.loads(r.stdout)
            return self._parse_info(data)
        except:
            return None

    def _parse_info(self, data: Dict) -> VideoInfo:
        formats = data.get('formats', [])
        return VideoInfo(
            id=data.get('id', '?'),
            title=data.get('title', '?'),
            formats=formats,
            audio_tracks=sorted([
                AudioTrack(
                    f.get('format_id', '?'),
                    f.get('language') or 'unknown',
                    f.get('format_note', ''),
                    float(f.get('abr') or f.get('tbr') or 0) or None,
                    f.get('ext', '?')
                )
                for f in formats
                if f.get('acodec') != 'none' and f.get('vcodec') == 'none'
            ], key=lambda x: x.abr or 0, reverse=True),
            video_formats=[
                VideoFormat(
                    f.get('format_id', '?'),
                    f.get('height') or 0,
                    f.get('fps') or 0,
                    f.get('vcodec', 'unknown'),
                    f.get('ext', 'mp4')
                )
                for f in formats
                if f.get('vcodec') != 'none' and f.get('acodec') == 'none'
            ]
        )
