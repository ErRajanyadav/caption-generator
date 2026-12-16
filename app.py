#!/usr/bin/env python3
"""
Caption Generator
1) Upload up to 50 sample videos -> the app estimates their caption style
   (position, text colour, highlight colour, size, box/outline, animation)
   from frames and maps it to the closest built-in preset + learned values.
2) Upload any video -> local Whisper transcription with word timestamps ->
   captions are burned into the video in the chosen/learned style.
   Download the captioned MP4, plus SRT / ASS / TXT.

Honest limits: style extraction is a frame-analysis estimate, not OCR and
not exact font identification. It cannot read the sample's exact font or
words-per-caption; those come from the closest preset and can be edited.
Transcription accuracy depends on audio clarity. No API key, no ads.
"""
import base64
import colorsys
import json
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request, send_file, abort
from werkzeug.utils import secure_filename

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR", BASE / "data"))
UPLOADS = DATA / "uploads"
OUTPUTS = DATA / "outputs"
for d in (UPLOADS, OUTPUTS):
    d.mkdir(parents=True, exist_ok=True)

MAX_SAMPLES = 50
CHUNK_SECONDS = int(os.environ.get("CHUNK_SECONDS", "600"))
MODELS = ("tiny", "base", "small")
# Whisper language code -> label shown in the UI. "auto" = detect.
LANGUAGE_LABELS = {
    "auto": "Auto detect (koi bhi language)",
    "hi": "Hindi (हिन्दी)", "en": "English", "gu": "Gujarati (ગુજરાતી)",
    "mr": "Marathi (मराठी)", "pa": "Punjabi (ਪੰਜਾਬੀ)",
    "bn": "Bengali (বাংলা)", "ta": "Tamil (தமிழ்)",
    "te": "Telugu (తెలుగు)", "kn": "Kannada (ಕನ್ನಡ)",
    "ml": "Malayalam (മലയാളം)", "or": "Odia (ଓଡ଼ିଆ)",
    "ur": "Urdu (اردو)", "as": "Assamese (অসমীয়া)",
    "ne": "Nepali (नेपाली)", "si": "Sinhala (සිංහල)",
    "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese",
    "it": "Italian", "ar": "Arabic (العربية)", "ru": "Russian",
    "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "id": "Indonesian",
}
LANGUAGES = {k: (None if k == "auto" else k) for k in LANGUAGE_LABELS}
# Script font auto-applied per language so captions render, not tofu boxes.
LANGUAGE_FONTS = {
    "hi": "Noto Sans Devanagari", "mr": "Noto Sans Devanagari",
    "ne": "Noto Sans Devanagari", "gu": "Noto Sans Gujarati",
    "pa": "Noto Sans Gurmukhi", "bn": "Noto Sans Bengali",
    "as": "Noto Sans Bengali", "ta": "Noto Sans Tamil",
    "te": "Noto Sans Telugu", "kn": "Noto Sans Kannada",
    "ml": "Noto Sans Malayalam", "or": "Noto Sans Oriya",
    "si": "Noto Sans Sinhala", "ur": "Noto Sans Arabic",
    "ar": "Noto Sans Arabic",
}
# Unicode block start -> font, for auto-detected language.
SCRIPT_FONTS = [
    ("\u0900", "\u097f", "Noto Sans Devanagari"),
    ("\u0a80", "\u0aff", "Noto Sans Gujarati"),
    ("\u0a00", "\u0a7f", "Noto Sans Gurmukhi"),
    ("\u0980", "\u09ff", "Noto Sans Bengali"),
    ("\u0b80", "\u0bff", "Noto Sans Tamil"),
    ("\u0c00", "\u0c7f", "Noto Sans Telugu"),
    ("\u0c80", "\u0cff", "Noto Sans Kannada"),
    ("\u0d00", "\u0d7f", "Noto Sans Malayalam"),
    ("\u0b00", "\u0b7f", "Noto Sans Oriya"),
    ("\u0d80", "\u0dff", "Noto Sans Sinhala"),
    ("\u0600", "\u06ff", "Noto Sans Arabic"),
]
FONTS = ("DejaVu Sans", "Noto Sans", "Liberation Sans",
         "Noto Sans Devanagari", "Noto Sans Gujarati", "Noto Sans Gurmukhi",
         "Noto Sans Bengali", "Noto Sans Tamil", "Noto Sans Telugu",
         "Noto Sans Kannada", "Noto Sans Malayalam", "Noto Sans Oriya",
         "Noto Sans Sinhala", "Noto Sans Arabic")
ANIMATIONS = ("none", "pop", "fade", "slide", "karaoke", "reveal")

STYLE_PRESETS = {
    # 12 presets matched to Raj Sir's 12 reference videos (16 Dec 2026),
    # analysed frame by frame: colour, position, size, case, animation.
    "ref1_orange_hook": {
        "name": "Ref 1: Orange Hook (bold white, orange accent)", "font": "DejaVu Sans",
        "size_pct": 5.6, "color": "#FFFFFF", "highlight": "#FF6A00",
        "outline_color": "#000000", "outline_scale": 1.1, "box": False,
        "y_pct": 52, "bold": True, "uppercase": False,
        "animation": "karaoke", "words_per_caption": 3},
    "ref2_neon_business": {
        "name": "Ref 2: Neon Business (white/red glow, CAPS)", "font": "DejaVu Sans",
        "size_pct": 5.0, "color": "#FFFFFF", "highlight": "#FF2A2A",
        "outline_color": "#000000", "outline_scale": 1.5, "box": False,
        "y_pct": 62, "bold": True, "uppercase": True,
        "animation": "pop", "words_per_caption": 3},
    "ref3_hook_red": {
        "name": "Ref 3: Hook Quote (white sentence, red accent)", "font": "Noto Sans",
        "size_pct": 4.2, "color": "#FFFFFF", "highlight": "#FF3B30",
        "outline_color": "#000000", "outline_scale": 1.0, "box": False,
        "y_pct": 58, "bold": True, "uppercase": False,
        "animation": "reveal", "words_per_caption": 6},
    "ref4_luxury_teal": {
        "name": "Ref 4: Luxury Property (big keyword, teal)", "font": "Noto Sans",
        "size_pct": 6.0, "color": "#FFFFFF", "highlight": "#14B8A6",
        "outline_color": "#063B3B", "outline_scale": 0.9, "box": False,
        "y_pct": 38, "bold": True, "uppercase": False,
        "animation": "fade", "words_per_caption": 3},
    "ref5_elegant_barrios": {
        "name": "Ref 5: Elegant Spanish (bold white, yellow accent)", "font": "DejaVu Sans",
        "size_pct": 5.0, "color": "#FFFFFF", "highlight": "#FFD400",
        "outline_color": "#000000", "outline_scale": 1.0, "box": False,
        "y_pct": 30, "bold": True, "uppercase": False,
        "animation": "pop", "words_per_caption": 4},
    "ref6_cyan_glow": {
        "name": "Ref 6: Cyan Glow (huge cyan keyword, CAPS)", "font": "DejaVu Sans",
        "size_pct": 6.2, "color": "#00E5FF", "highlight": "#FFFFFF",
        "outline_color": "#004D57", "outline_scale": 1.4, "box": False,
        "y_pct": 32, "bold": True, "uppercase": True,
        "animation": "pop", "words_per_caption": 3},
    "ref7_soft_white": {
        "name": "Ref 7: Soft White (small lowercase, pale yellow)", "font": "Noto Sans",
        "size_pct": 3.4, "color": "#FFFFFF", "highlight": "#FFF3B0",
        "outline_color": "#000000", "outline_scale": 0.7, "box": False,
        "y_pct": 55, "bold": False, "uppercase": False,
        "animation": "fade", "words_per_caption": 2},
    "ref8_colour_pop": {
        "name": "Ref 8: Colour Pop (green/purple/yellow, CAPS)", "font": "DejaVu Sans",
        "size_pct": 6.0, "color": "#FFFFFF", "highlight": "#2EE66B",
        "outline_color": "#000000", "outline_scale": 1.3, "box": False,
        "y_pct": 68, "bold": True, "uppercase": True,
        "animation": "pop", "words_per_caption": 3},
    "ref9_comment_reply": {
        "name": "Ref 9: Comment Reply (clean white lowercase)", "font": "Noto Sans",
        "size_pct": 4.0, "color": "#FFFFFF", "highlight": "#FFFFFF",
        "outline_color": "#000000", "outline_scale": 0.8, "box": False,
        "y_pct": 52, "bold": False, "uppercase": False,
        "animation": "fade", "words_per_caption": 4},
    "ref10_elegant_gold": {
        "name": "Ref 10: Elegant Gold (thin white, gold accent)", "font": "Noto Sans",
        "size_pct": 3.8, "color": "#FFFFFF", "highlight": "#D4AF37",
        "outline_color": "#000000", "outline_scale": 0.6, "box": False,
        "y_pct": 48, "bold": False, "uppercase": False,
        "animation": "fade", "words_per_caption": 3},
    "ref11_behind_presenter": {
        "name": "Ref 11: Behind Presenter (huge white, orange)", "font": "DejaVu Sans",
        "size_pct": 5.4, "color": "#FFFFFF", "highlight": "#FF8A00",
        "outline_color": "#000000", "outline_scale": 1.0, "box": False,
        "y_pct": 58, "bold": True, "uppercase": False,
        "animation": "reveal", "words_per_caption": 3},
    "ref12_luxury_serif": {
        "name": "Ref 12: Luxury Serif (thin white, yellow hook)", "font": "Liberation Sans",
        "size_pct": 3.6, "color": "#FFFFFF", "highlight": "#FFD400",
        "outline_color": "#000000", "outline_scale": 0.6, "box": False,
        "y_pct": 62, "bold": False, "uppercase": False,
        "animation": "fade", "words_per_caption": 6},
    # Ref 13 added 16 Dec 2026 from Raj Sir's Pinterest reference video:
    # bold white text, big orange-gold highlighted keyword, centre-lower,
    # karaoke word-by-word highlight.
    "ref13_pinterest_gold": {
        "name": "Ref 13: Pinterest Gold (bold white, orange-gold keyword)", "font": "DejaVu Sans",
        "size_pct": 6.0, "color": "#FFFFFF", "highlight": "#FF9E00",
        "outline_color": "#000000", "outline_scale": 1.2, "box": False,
        "y_pct": 65, "bold": True, "uppercase": False,
        "animation": "karaoke", "words_per_caption": 3},
}

app = Flask(__name__)
app.json.sort_keys = False  # keep Ref 1..13 gallery order
app.config["MAX_CONTENT_LENGTH"] = None

jobs, jobs_lock, queue = {}, threading.Lock(), []
queue_event = threading.Event()
_model_cache, _model_lock = {}, threading.Lock()


# ---------------------------------------------------------------- utilities
FFMPEG_MISSING = (
    "ffmpeg/ffprobe nahi mila, isliye video read nahi ho raha. "
    "Windows par Command Prompt me ye chalao: "
    "winget install Gyan.FFmpeg  phir run.bat band karke dobara chalao. "
    "Mac: brew install ffmpeg. Linux: sudo apt install ffmpeg.")


def find_tool(name):
    """Locate ffmpeg/ffprobe even when PATH is stale (common on Windows
    right after installing ffmpeg, and the usual cause of MOV files
    showing 'Could not read this video file' on localhost)."""
    env = os.environ.get(f"{name.upper()}_BINARY") or \
        os.environ.get(f"{name.upper()}_PATH")
    if env and Path(env).exists():
        return env
    found = shutil.which(name) or shutil.which(name + ".exe")
    if found:
        return found
    exe = name + (".exe" if os.name == "nt" else "")
    candidates = [BASE / exe, BASE / "bin" / exe, BASE / "ffmpeg" / "bin" / exe]
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        home = os.environ.get("USERPROFILE", "")
        candidates += [
            Path(r"C:\ffmpeg\bin") / exe,
            Path(r"C:\Program Files\ffmpeg\bin") / exe,
            Path(r"C:\ProgramData\chocolatey\bin") / exe,
            Path(local) / "Microsoft" / "WinGet" / "Links" / exe,
            Path(home) / "scoop" / "shims" / exe,
        ]
        # winget installs the real binary under Packages\Gyan.FFmpeg_*\...\bin
        pkgs = Path(local) / "Microsoft" / "WinGet" / "Packages"
        if pkgs.exists():
            candidates += sorted(pkgs.glob(f"Gyan.FFmpeg*/**/bin/{exe}"))
    for c in candidates:
        try:
            if c and Path(c).exists():
                return str(c)
        except Exception:
            continue
    return None


def _tool_cmd(cmd):
    cmd = [str(c) for c in cmd]
    if cmd and Path(cmd[0]).name.lower() in ("ffmpeg", "ffmpeg.exe",
                                             "ffprobe", "ffprobe.exe"):
        name = Path(cmd[0]).name.lower().replace(".exe", "")
        resolved = find_tool(name)
        if not resolved:
            raise RuntimeError(FFMPEG_MISSING)
        cmd[0] = resolved
    return cmd


def run(cmd, timeout=None, cwd=None):
    cmd = _tool_cmd(cmd)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout, cwd=cwd)
    except FileNotFoundError:
        raise RuntimeError(FFMPEG_MISSING)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "ffmpeg failed")[-600:])
    return r


_probe_cache = {}


def _probe_key(path):
    try:
        st = Path(path).stat()
        return (str(path), st.st_size, int(st.st_mtime))
    except Exception:
        return (str(path), 0, 0)


def _rotation_of(stream):
    rot = 0
    for side in stream.get("side_data_list") or []:
        if isinstance(side, dict) and side.get("rotation") is not None:
            try:
                rot = int(float(side["rotation"]))
            except Exception:
                pass
    tags = stream.get("tags") or {}
    if not rot and tags.get("rotate"):
        try:
            rot = int(float(tags["rotate"]))
        except Exception:
            pass
    return rot % 360


def _duration_of(stream, fmt):
    for src in (fmt, stream, (stream or {}).get("tags") or {},
                (fmt or {}).get("tags") or {}):
        try:
            dur = float((src or {}).get("duration") or 0)
            if dur > 0:
                return dur
        except Exception:
            continue
    # MOV/HEVC sometimes only carries frame count + rate
    try:
        nb = float(stream.get("nb_frames") or 0)
        rate = str(stream.get("avg_frame_rate") or
                   stream.get("r_frame_rate") or "")
        num, _, den = rate.partition("/")
        fps = float(num) / float(den or 1)
        if nb > 0 and fps > 0:
            return nb / fps
    except Exception:
        pass
    return 0.0


def _best_video_stream(streams):
    videos = [s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")]
    if not videos:  # attached-pic only fallback, better than nothing
        videos = [s for s in streams if s.get("codec_type") == "video"]
    if not videos:
        return None
    return max(videos, key=lambda s: (int(s.get("width") or
                                           s.get("coded_width") or 0) *
                                      int(s.get("height") or
                                          s.get("coded_height") or 0)))


def _probe_from_json(path, tool):
    out = subprocess.run(
        [tool, "-v", "error", "-analyzeduration", "100M",
         "-probesize", "100M", "-show_streams", "-show_format",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=180)
    if out.returncode != 0 or not out.stdout.strip():
        raise RuntimeError((out.stderr or "ffprobe failed").strip()[-300:])
    d = json.loads(out.stdout)
    streams = d.get("streams") or []
    fmt = d.get("format") or {}
    video = _best_video_stream(streams)
    audio = next((s for s in streams if s.get("codec_type") == "audio"),
                 None)
    if not video:
        return {"width": 0, "height": 0, "duration": _duration_of({}, fmt),
                "codec": None, "rotation": 0, "video_index": None,
                "audio_index": audio.get("index") if audio else None,
                "has_audio": bool(audio), "source": "ffprobe",
                "error": "Is file me video track nahi mila "
                         "(sirf audio hai ya file kharab hai). "
                         "MP4/MOV video upload karo."}
    width = int(video.get("width") or video.get("coded_width") or 0)
    height = int(video.get("height") or video.get("coded_height") or 0)
    rotation = _rotation_of(video)
    if rotation in (90, 270):  # iPhone MOV: stored landscape, shown portrait
        width, height = height, width
    return {"width": width, "height": height,
            "duration": _duration_of(video, fmt),
            "codec": video.get("codec_name"), "rotation": rotation,
            "video_index": video.get("index"),
            "audio_index": audio.get("index") if audio else None,
            "has_audio": bool(audio), "source": "ffprobe",
            "error": None if width and height else
                     "Video track mila par uski size read nahi hui."}


def _probe_from_ffmpeg_info(path, tool):
    """Fallback: parse `ffmpeg -i` banner (works when ffprobe JSON fails
    on some HEVC/Dolby-Vision MOV files)."""
    out = subprocess.run([tool, "-hide_banner", "-analyzeduration", "100M",
                          "-probesize", "100M", "-i", str(path)],
                         capture_output=True, text=True, timeout=180)
    text = (out.stderr or "") + (out.stdout or "")
    dur = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", text)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    width = height = 0
    codec = None
    video_index = audio_index = None
    rotation = 0
    for line in text.splitlines():
        sm = re.search(r"Stream #0:(\d+).*?:\s*(Video|Audio):\s*([\w]+)",
                       line)
        if not sm:
            rm = re.search(r"rotate\s*:\s*(-?\d+)", line)
            if rm:
                rotation = int(rm.group(1)) % 360
            continue
        idx, kind, name = int(sm.group(1)), sm.group(2), sm.group(3)
        if kind == "Audio" and audio_index is None:
            audio_index = idx
        if kind == "Video" and not width:
            dm = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
            if dm:
                width, height = int(dm.group(1)), int(dm.group(2))
                codec, video_index = name, idx
    if rotation in (90, 270):
        width, height = height, width
    if not width:
        raise RuntimeError(text.strip()[-300:] or "ffmpeg could not read it")
    return {"width": width, "height": height, "duration": dur,
            "codec": codec, "rotation": rotation,
            "video_index": video_index, "audio_index": audio_index,
            "has_audio": audio_index is not None, "source": "ffmpeg-info",
            "error": None}


def _probe_from_frame(path):
    """Last resort: decode one frame with ffmpeg and measure it.
    Aspect ratio is correct, which is all caption layout needs."""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "probe.jpg"
        for t in (0.5, 0.0, 1.5, 3.0):
            if _ffmpeg_frame(path, t, out, 360):
                from PIL import Image
                with Image.open(out) as img:
                    width, height = img.size
                return {"width": width, "height": height, "duration": 0.0,
                        "codec": None, "rotation": 0, "video_index": None,
                        "audio_index": None, "has_audio": None,
                        "source": "frame", "error": None}
    raise RuntimeError("ek bhi frame decode nahi hua")


def probe_video(path):
    """Robust probe for MOV/HEVC/large files. Returns a dict; on failure
    width/height are 0 and 'error' explains exactly what to do."""
    path = Path(path)
    key = _probe_key(path)
    if key in _probe_cache:
        return dict(_probe_cache[key])
    result = {"width": 0, "height": 0, "duration": 0.0, "codec": None,
              "rotation": 0, "video_index": None, "audio_index": None,
              "has_audio": None, "source": None, "error": None}
    if not path.exists() or path.stat().st_size == 0:
        result["error"] = ("Video file khali hai ya upload pura nahi hua. "
                           "Dobara upload karo.")
        _probe_cache[key] = result
        return dict(result)
    ffprobe_tool, ffmpeg_tool = find_tool("ffprobe"), find_tool("ffmpeg")
    if not ffmpeg_tool and not ffprobe_tool:
        result["error"] = FFMPEG_MISSING
        return result  # do not cache: user may install ffmpeg and retry
    errors = []
    attempts = []
    if ffprobe_tool:
        attempts.append(lambda: _probe_from_json(path, ffprobe_tool))
    if ffmpeg_tool:
        attempts.append(lambda: _probe_from_ffmpeg_info(path, ffmpeg_tool))
        attempts.append(lambda: _probe_from_frame(path))
    for attempt in attempts:
        try:
            got = attempt()
        except Exception as e:
            errors.append(str(e)[-220:])
            continue
        if got.get("width") and got.get("height"):
            _probe_cache[key] = got
            return dict(got)
        if got.get("error") and "video track nahi" in got["error"]:
            _probe_cache[key] = got  # genuinely no video, no point retrying
            return dict(got)
        errors.append(got.get("error") or "size read nahi hui")
    size_mb = path.stat().st_size / 1e6
    result["error"] = (
        f"Ye video read nahi ho raha ({path.name}, {size_mb:.1f} MB). "
        "File kharab/adhoori ho sakti hai, ya codec support nahi hai. "
        "Phone se dobara export karke MP4 (H.264) me upload karke dekho, "
        "ya chhoti clip try karo. Detail: " +
        (" | ".join(e for e in errors if e)[:300] or "unknown"))
    return result


def ffprobe(path):
    info = probe_video(path)
    return info["width"], info["height"], info["duration"]


def _ffmpeg_frame(path, t, out, width=360):
    """Extract one frame as JPEG via ffmpeg. Fast seek first, then
    accurate seek, then thumbnail filter: HEVC MOV files with sparse
    keyframes often fail the first and pass a later one."""
    tool = find_tool("ffmpeg")
    if not tool:
        return False
    info = _probe_cache.get(_probe_key(path)) or {}
    vmap = (f"0:{info['video_index']}" if info.get("video_index") is not None
            else "0:v:0")
    vf = f"scale={width}:-2,format=yuvj420p"
    attempts = [
        [tool, "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(path),
         "-map", vmap, "-an", "-sn", "-dn", "-frames:v", "1",
         "-vf", vf, "-q:v", "4", str(out)],
        [tool, "-y", "-v", "error", "-i", str(path), "-ss", f"{t:.2f}",
         "-map", vmap, "-an", "-sn", "-dn", "-frames:v", "1",
         "-vf", vf, "-q:v", "4", str(out)],
        [tool, "-y", "-v", "error", "-ss", f"{max(0.0, t - 2):.2f}",
         "-i", str(path), "-t", "5", "-map", vmap, "-an", "-sn", "-dn",
         "-vf", f"thumbnail=30,{vf}", "-frames:v", "1",
         "-q:v", "4", str(out)],
    ]
    for cmd in attempts:
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=180)
        except Exception:
            continue
        if r.returncode == 0 and Path(out).exists() \
                and Path(out).stat().st_size > 0:
            try:
                from PIL import Image
                with Image.open(out) as img:
                    img.verify()
                return True
            except Exception:
                continue
    return False


def get_model(name):
    with _model_lock:
        if name not in _model_cache:
            from faster_whisper import WhisperModel
            _model_cache[name] = WhisperModel(name, device="cpu",
                                              compute_type="int8")
        return _model_cache[name]


def load_wav_array(path):
    import wave
    import numpy as np
    with wave.open(str(path), "rb") as w:
        frames, channels = w.readframes(w.getnframes()), w.getnchannels()
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    return audio


def srt_time(sec):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def ass_time(sec):
    cs = int(round(sec * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def hex_to_ass(hexcolor, alpha=0):
    h = (hexcolor or "#FFFFFF").lstrip("#")
    if len(h) != 6:
        h = "FFFFFF"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def clean_style(raw):
    """Merge user/learned style over the hormozi preset, clamped + safe."""
    style = dict(STYLE_PRESETS["ref1_orange_hook"])
    if isinstance(raw, dict):
        for k in style:
            if k in raw and raw[k] is not None:
                style[k] = raw[k]
    if style["font"] not in FONTS:
        style["font"] = "DejaVu Sans"
    if style["animation"] not in ANIMATIONS:
        style["animation"] = "pop"
    style["size_pct"] = min(10.0, max(2.0, float(style["size_pct"])))
    style["y_pct"] = min(96.0, max(6.0, float(style["y_pct"])))
    style["outline_scale"] = min(3.0, max(0.0, float(style["outline_scale"])))
    style["words_per_caption"] = int(min(12, max(1, style["words_per_caption"])))
    for k in ("color", "highlight", "outline_color"):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(style[k])):
            style[k] = "#FFFFFF" if k != "outline_color" else "#000000"
    for k in ("box", "bold", "uppercase"):
        style[k] = bool(style[k])
    return style


# ------------------------------------------------------- style learning
def extract_frames(path, count, tmpdir, width=360):
    """Evenly spaced frames across the video (skips first/last 5%).
    Frames are converted with ffmpeg, so MOV/HEVC samples work even
    though browsers/PIL cannot decode them directly."""
    info = probe_video(path)
    if info["error"] and not info["width"]:
        raise RuntimeError(info["error"])
    dur = info["duration"]
    if dur > 0:
        times = [dur * (0.05 + 0.9 * (i + 0.5) / count)
                 for i in range(count)]
    else:  # duration unknown (frame-probe fallback): probe early seconds
        times = [0.5 + 1.5 * i for i in range(count)]
    frames = []
    for i, t in enumerate(times):
        out = Path(tmpdir) / f"f{i:03d}.jpg"
        if _ffmpeg_frame(path, t, out, width):
            frames.append(out)
    return frames


def analyze_frame(path):
    """Estimate caption band position/size/colours in one frame."""
    import numpy as np
    from PIL import Image
    img = np.asarray(Image.open(path).convert("RGB")).astype(np.int16)
    h, w, _ = img.shape
    gray = img.mean(axis=2)
    edge = np.abs(np.diff(gray, axis=1))
    row_score = (edge > 45).mean(axis=1)          # strong vertical edges/row
    k = max(3, h // 60)
    smooth = np.convolve(row_score, np.ones(k) / k, mode="same")
    lo, hi = int(h * 0.06), int(h * 0.97)
    peak_row = lo + int(np.argmax(smooth[lo:hi]))
    peak = smooth[peak_row]
    if peak < 0.035:                              # no clear text band
        return None
    thresh = peak * 0.38
    top = peak_row
    while top > lo and smooth[top] > thresh:
        top -= 1
    bottom = peak_row
    while bottom < hi and smooth[bottom] > thresh:
        bottom += 1
    band_h = max(bottom - top, 4)
    band = img[top:bottom]
    flat = band.reshape(-1, 3)
    mx, mn = flat.max(axis=1), flat.min(axis=1)
    bright = mn > 165                             # white-ish text
    saturated = (mx - mn > 95) & (mx > 140)       # coloured text/highlight
    cand = flat[bright | saturated]
    colors = []
    if len(cand) >= 30:
        rounded = (cand // 32 * 32 + 16)
        counts = Counter(map(tuple, rounded.tolist()))
        for rgb, _ in counts.most_common(4):
            hexcol = "#%02X%02X%02X" % tuple(int(c) for c in rgb)
            if all(sum(abs(int(hexcol[i:i+2], 16) - int(c[i:i+2], 16))
                       for i in (1, 3, 5)) > 110 for c in colors):
                colors.append(hexcol)
    dark_frac = float((flat.max(axis=1) < 65).mean())
    return {
        "y_pct": round(100.0 * (top + bottom) / 2 / h, 1),
        "band_h_pct": round(100.0 * band_h / h, 1),
        "colors": colors,
        "box": dark_frac > 0.62,
        "score": round(float(peak), 3),
    }


def detect_animation(path, y_pct):
    """Rough animation guess from a 2-second frame burst at the band."""
    import numpy as np
    from PIL import Image
    info = probe_video(path)
    dur = info["duration"]
    if dur < 2.5:
        return "pop"
    vmap = (f"0:{info['video_index']}"
            if info.get("video_index") is not None else "0:v:0")
    with tempfile.TemporaryDirectory() as td:
        start = max(0.0, dur / 2 - 1)
        try:
            run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}",
                 "-i", str(path), "-t", "2", "-map", vmap,
                 "-an", "-sn", "-dn",
                 "-vf", "fps=6,scale=270:-2,format=yuvj420p",
                 "-q:v", "5", str(Path(td) / "a%03d.jpg")], timeout=180)
        except Exception:
            return "pop"  # animation is a guess; never fail the sample
        files = sorted(Path(td).glob("a*.jpg"))
        if len(files) < 6:
            return "pop"
        bands = []
        for f in files:
            img = np.asarray(Image.open(f).convert("L")).astype(np.int16)
            h = img.shape[0]
            c = int(h * y_pct / 100)
            bands.append(img[max(0, c - h // 14):c + h // 14])
        diffs, centroids = [], []
        for a, b in zip(bands, bands[1:]):
            d = np.abs(b - a)
            diffs.append(float(d.mean()))
            cols = d.mean(axis=0)
            centroids.append(float((cols * np.arange(len(cols))).sum()
                                   / max(cols.sum(), 1)) / len(cols))
    if not diffs or max(diffs) < 1.2:
        return "none"
    active = [i for i, d in enumerate(diffs) if d > max(diffs) * 0.25]
    if len(active) >= 4:
        xs = [centroids[i] for i in active]
        if xs[-1] - xs[0] > 0.08:                # change moves left->right
            return "karaoke"
        return "fade"
    return "pop"


def analyze_sample(path, frames_per):
    with tempfile.TemporaryDirectory() as td:
        frames = extract_frames(path, frames_per, td)
        results = [r for r in (analyze_frame(f) for f in frames) if r]
    if not results:
        return None
    # keep frames agreeing with the median band position (drop scene noise)
    med_y = statistics.median(r["y_pct"] for r in results)
    keep = [r for r in results if abs(r["y_pct"] - med_y) < 14] or results
    color_counter = Counter(c for r in keep for c in r["colors"])
    colors = [c for c, _ in color_counter.most_common(3)]
    white = next((c for c in colors
                  if all(int(c[i:i+2], 16) > 200 for i in (1, 3, 5))), None)
    colored = [c for c in colors if c != white]
    if white and colored:
        color, highlight = white, colored[0]
    elif colored:
        color = colored[0]
        highlight = colored[1] if len(colored) > 1 else "#FFFFFF"
    else:
        color, highlight = "#FFFFFF", "#FFD400"
    band_h = statistics.median(r["band_h_pct"] for r in keep)
    animation = detect_animation(
        path, statistics.median(r["y_pct"] for r in keep))
    # gradual change + a distinct highlight colour usually means the
    # highlighted word is moving through the caption (karaoke style)
    hl = [int(highlight[i:i+2], 16) for i in (1, 3, 5)]
    if animation == "fade" and max(hl) - min(hl) > 70:
        animation = "karaoke"
    return {
        "y_pct": round(statistics.median(r["y_pct"] for r in keep), 1),
        "size_pct": round(min(8.0, max(3.0, band_h * 1.3)), 1),
        "color": color, "highlight": highlight,
        "box": sum(r["box"] for r in keep) > len(keep) / 2,
        "animation": animation,
        "frames_used": len(keep),
    }


def nearest_preset(style):
    def rgb(c):
        return [int(c[i:i+2], 16) for i in (1, 3, 5)]
    best, best_score = "ref1_orange_hook", 1e18
    for key, p in STYLE_PRESETS.items():
        score = abs(p["y_pct"] - style["y_pct"]) * 2
        score += abs(p["size_pct"] - style["size_pct"]) * 6
        score += 0 if p["animation"] == style["animation"] else 18
        score += 0 if p["box"] == style["box"] else 10
        score += sum(abs(a - b) for a, b in
                     zip(rgb(p["highlight"]), rgb(style["highlight"]))) / 12
        if score < best_score:
            best, best_score = key, score
    return best


def make_thumbnail(path):
    """Small middle-frame JPEG as data URL, for the reference gallery."""
    info = probe_video(path)
    dur = info["duration"]
    times = [dur / 2] if dur > 0 else [1.0, 0.5, 2.5]
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "thumb.jpg"
        for t in times:
            if _ffmpeg_frame(path, t, out, 270) \
                    and out.stat().st_size < 160000:
                return ("data:image/jpeg;base64," +
                        base64.b64encode(out.read_bytes()).decode())
    return None


def full_style_from_learned(learned):
    """Preset + learned values = a complete style the user can apply."""
    preset_key = nearest_preset(learned)
    style = dict(STYLE_PRESETS[preset_key])
    style.update({k: learned[k] for k in
                  ("y_pct", "size_pct", "color", "highlight", "box",
                   "animation") if k in learned})
    return clean_style(style), preset_key


def learn_style(per_video):
    ok = [v for v in per_video if v.get("style")]
    if not ok:
        return None
    styles = [v["style"] for v in ok]
    learned = {
        "y_pct": round(statistics.median(s["y_pct"] for s in styles), 1),
        "size_pct": round(statistics.median(s["size_pct"] for s in styles), 1),
        "color": Counter(s["color"] for s in styles).most_common(1)[0][0],
        "highlight": Counter(s["highlight"] for s in styles).most_common(1)[0][0],
        "box": sum(s["box"] for s in styles) > len(styles) / 2,
        "animation": Counter(s["animation"] for s in styles).most_common(1)[0][0],
    }
    style, preset_key = full_style_from_learned(learned)
    style["name"] = f"Learned from {len(ok)} sample(s) (closest: " \
                    f"{STYLE_PRESETS[preset_key]['name']})"
    return {"style": style, "closest_preset": preset_key,
            "samples_used": len(ok)}


# ------------------------------------------------------------- captions
def chunk_words(words, style):
    """Group timestamped words into caption chunks."""
    chunks, cur = [], []
    max_words = style["words_per_caption"]
    for w in words:
        if cur and (len(cur) >= max_words
                    or sum(len(x["text"]) + 1 for x in cur) + len(w["text"])
                    > min(48, max(18, int(210 / style["size_pct"])))
                    or w["start"] - cur[-1]["end"] > 0.7
                    or w["end"] - cur[0]["start"] > 3.6
                    or cur[-1]["text"].rstrip().endswith((".", "?", "!"))):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    out = []
    for c in chunks:
        start, end = c[0]["start"], max(c[-1]["end"], c[0]["start"] + 0.35)
        out.append({"start": start, "end": end, "words": c,
                    "text": " ".join(w["text"].strip() for w in c)})
    # avoid overlaps
    for a, b in zip(out, out[1:]):
        if a["end"] > b["start"]:
            a["end"] = max(a["start"] + 0.2, b["start"] - 0.02)
    return out


def ass_escape(text):
    return text.replace("\\", "").replace("{", "(").replace("}", ")") \
               .replace("\n", " ").strip()


_FONT_FILES = {
    "DejaVu Sans": ("dejavu/DejaVuSans-Bold.ttf", "dejavu/DejaVuSans.ttf"),
    "Liberation Sans": ("liberation/LiberationSans-Bold.ttf",
                        "liberation/LiberationSans-Regular.ttf"),
}
_measure_cache = {}


def measure_text_width(text, fontsize, style):
    """Rendered pixel width of text at fontsize in the style font.

    Uses PIL font metrics when the font file is present; falls back to a
    conservative per-character estimate (bold caps are wide)."""
    if not text:
        return 0.0
    key = (style["font"], style["bold"], fontsize)
    font = _measure_cache.get(key, False)
    if font is False:
        font = None
        try:
            from PIL import ImageFont
            name = style["font"].replace(" ", "")
            cands = list(_FONT_FILES.get(style["font"], ()))
            if style["font"].startswith("Noto Sans"):
                suffix = "Bold" if style["bold"] else "Regular"
                cands += [f"noto/{name}-{suffix}.ttf",
                          f"noto/{name}-Regular.ttf"]
            for rel in cands:
                for root in ("/usr/share/fonts/truetype",
                             "/usr/local/share/fonts"):
                    path = Path(root) / rel
                    if path.exists():
                        font = ImageFont.truetype(str(path), fontsize)
                        break
                if font:
                    break
        except Exception:
            font = None
        _measure_cache[key] = font
    if font is not None:
        try:
            return float(font.getlength(text))
        except Exception:
            pass
    factor = 0.74 if style["uppercase"] else 0.62
    return factor * fontsize * len(text)


def build_ass(chunks, style, width, height):
    fontsize = max(14, int(height * style["size_pct"] / 100))
    outline = max(0, round(height * 0.0045 * style["outline_scale"]))
    shadow = max(1, round(height * 0.0016))
    border_style = 3 if style["box"] else 1
    margin_v = max(8, int(height * (100 - style["y_pct"]) / 100
                          - fontsize * 0.55))
    alignment = 2 if style["y_pct"] >= 55 else (8 if style["y_pct"] <= 30 else 5)
    if alignment == 8:
        margin_v = max(8, int(height * style["y_pct"] / 100 - fontsize * 0.55))
    if alignment == 5:
        margin_v = 0
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{style['font']},{fontsize},{hex_to_ass(style['color'])},{hex_to_ass(style['highlight'])},{hex_to_ass(style['outline_color'])},{hex_to_ass('#000000', 60 if style['box'] else 128)},{-1 if style['bold'] else 0},0,0,0,100,100,0,0,{border_style},{outline},{shadow},{alignment},{int(width*0.06)},{int(width*0.06)},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    cx, cy = width // 2, int(height * style["y_pct"] / 100)

    def fit_pct(text, highlight_word=""):
        # Measure the real rendered width (bold font metrics) so long
        # captions shrink to fit inside 88% of the frame instead of
        # clipping at the edges. Karaoke highlight scales a word to
        # 112%, so that extra width is counted too.
        est = measure_text_width(text, fontsize, style)
        if highlight_word:
            est += 0.12 * measure_text_width(highlight_word, fontsize, style)
        est = est * 0.92 + outline * 2 + width * 0.01  # libass renders ~8% narrower than PIL metrics
        target = width * 0.88
        return 100 if est <= target else max(20, int(100 * target / est))

    lines = []
    for ch in chunks:
        words = ch["words"]
        texts = [(w["text"].strip().upper() if style["uppercase"]
                  else w["text"].strip()) for w in words]
        anim = style["animation"]
        if anim in ("karaoke", "reveal") and len(words) > 1:
            for i, w in enumerate(words):
                start = w["start"]
                end = words[i + 1]["start"] if i + 1 < len(words) else ch["end"]
                end = max(end, start + 0.08)
                fit = fit_pct(" ".join(texts),
                              texts[i] if anim == "karaoke" else "")
                if anim == "karaoke":
                    # ASS \fscx is absolute, not relative: highlight and
                    # reset must be expressed against the fitted scale,
                    # otherwise they override the fit and text clips.
                    hi = int(fit * 1.12)
                    parts = []
                    for j, t in enumerate(texts):
                        if j == i:
                            parts.append(
                                r"{\c" + hex_to_ass(style["highlight"]) +
                                r"\fscx%d\fscy%d}" % (hi, hi) +
                                ass_escape(t) +
                                r"{\c" + hex_to_ass(style["color"]) +
                                r"\fscx%d\fscy%d}" % (fit, fit))
                        else:
                            parts.append(ass_escape(t))
                    body = " ".join(parts)
                else:  # reveal: words appear one by one
                    body = " ".join(ass_escape(t) for t in texts[:i + 1])
                lines.append((start, end,
                              r"{\an5\pos(%d,%d)\fscx%d\fscy%d}"
                              % (cx, cy, fit, fit) + body))
        else:
            text = " ".join(texts)
            fit = fit_pct(text)
            if anim == "pop":
                tag = (r"{\an5\pos(%d,%d)\fscx%d\fscy%d"
                       r"\t(0,130,\fscx%d\fscy%d)}"
                       % (cx, cy, int(fit * 0.68), int(fit * 0.68), fit, fit))
            elif anim == "fade":
                tag = r"{\an5\pos(%d,%d)\fscx%d\fscy%d\fad(140,90)}" % (
                    cx, cy, fit, fit)
            elif anim == "slide":
                tag = r"{\an5\move(%d,%d,%d,%d,0,160)\fscx%d\fscy%d}" % (
                    cx, cy + int(height * 0.035), cx, cy, fit, fit)
            else:
                tag = r"{\an5\pos(%d,%d)\fscx%d\fscy%d}" % (cx, cy, fit, fit)
            lines.append((ch["start"], ch["end"], tag + ass_escape(text)))
    events = "\n".join(
        f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Caption,,0,0,0,,{body}"
        for a, b, body in lines if b > a)
    return header + events + "\n"


def build_srt(chunks, style):
    out = []
    for n, ch in enumerate(chunks, 1):
        text = ch["text"].upper() if style["uppercase"] else ch["text"]
        out.append(f"{n}\n{srt_time(ch['start'])} --> {srt_time(ch['end'])}"
                   f"\n{text}\n")
    return "\n".join(out)


# ------------------------------------------------------------------- jobs
def set_job(job_id, **kw):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(kw)


def process_job(job_id):
    with jobs_lock:
        job = dict(jobs[job_id])
    src, style = Path(job["src"]), job["style"]
    outdir = OUTPUTS / job_id
    outdir.mkdir(parents=True, exist_ok=True)
    stem = Path(job["filename"]).stem or "video"
    try:
        vinfo = probe_video(src)
        width, height, duration = (vinfo["width"], vinfo["height"],
                                   vinfo["duration"])
        if not width or not height:
            raise RuntimeError(vinfo["error"] or
                               "Ye video read nahi ho raha. MP4 (H.264) "
                               "me export karke dobara upload karo.")
        if vinfo.get("has_audio") is False:
            raise RuntimeError(
                "Is video me audio/speech track nahi hai, isliye caption "
                "nahi ban sakta. Awaaz wala video upload karo.")
        set_job(job_id, status="extracting audio", progress=3,
                duration=duration, width=width, height=height)
        mono = outdir / "_mono16k.wav"
        amap = (["-map", f"0:{vinfo['audio_index']}"]
                if vinfo.get("audio_index") is not None else ["-vn"])
        try:
            run(["ffmpeg", "-y", "-v", "error", "-i", str(src)] + amap +
                ["-ac", "1", "-ar", "16000", str(mono)])
        except RuntimeError as e:
            if "ffmpeg/ffprobe nahi mila" in str(e):
                raise
            raise RuntimeError(
                "Video ka audio read nahi hua. File kharab ho sakti hai "
                "ya audio track nahi hai. MP4 (H.264 + AAC) me export "
                f"karke try karo. Detail: {str(e)[-220:]}")
        chunk_dir = outdir / "_chunks"
        chunk_dir.mkdir(exist_ok=True)
        run(["ffmpeg", "-y", "-v", "error", "-i", str(mono), "-f", "segment",
             "-segment_time", str(CHUNK_SECONDS), "-c", "copy",
             str(chunk_dir / "chunk-%05d.wav")])
        chunks_files = sorted(chunk_dir.glob("chunk-*.wav")) or [mono]

        model = get_model(job["model"])
        language = LANGUAGES.get(job["language"])
        words, detected = [], None
        for i, cf in enumerate(chunks_files):
            offset = i * CHUNK_SECONDS
            segs, info = model.transcribe(
                load_wav_array(cf), language=language, vad_filter=True,
                beam_size=1, condition_on_previous_text=False,
                word_timestamps=True)
            if detected is None:
                detected = getattr(info, "language", None)
            for s in segs:
                if s.words:
                    for w in s.words:
                        if w.word.strip():
                            words.append({"start": offset + w.start,
                                          "end": offset + w.end,
                                          "text": w.word.strip()})
                elif s.text.strip():
                    words.append({"start": offset + s.start,
                                  "end": offset + s.end,
                                  "text": s.text.strip()})
            set_job(job_id, progress=5 + int(55 * (i + 1) / len(chunks_files)),
                    status=f"transcribing {i + 1}/{len(chunks_files)}")
        if not words:
            raise RuntimeError("No speech found in this video, so no "
                               "captions could be generated.")
        # Script font: explicit/detected language first, then the actual
        # script in the transcript (auto-detect case), so Gujarati /
        # Hindi / Tamil etc. captions render instead of tofu boxes.
        want_font = LANGUAGE_FONTS.get(job["language"]) or \
            LANGUAGE_FONTS.get(detected or "")
        if not want_font:
            joined = "".join(w["text"] for w in words[:80])
            for lo, hi, fname in SCRIPT_FONTS:
                if any(lo <= ch <= hi for ch in joined):
                    want_font = fname
                    break
        if want_font and style["font"] != want_font:
            style = dict(style, font=want_font)
            set_job(job_id, style=style)

        chunks = chunk_words(words, style)
        ass_path = outdir / f"{stem}-captions.ass"
        ass_path.write_text(build_ass(chunks, style, width, height),
                            encoding="utf-8")
        srt_path = outdir / f"{stem}-captions.srt"
        srt_path.write_text(build_srt(chunks, style), encoding="utf-8")
        txt_path = outdir / f"{stem}-transcript.txt"
        txt_path.write_text(" ".join(w["text"] for w in words) + "\n",
                            encoding="utf-8")
        outputs = {"ass": ass_path.name, "srt": srt_path.name,
                   "txt": txt_path.name}
        set_job(job_id, outputs=dict(outputs), progress=65,
                status="burning captions into video",
                detected_language=detected, caption_count=len(chunks),
                preview=" ".join(c["text"] for c in chunks)[:1500])

        out_mp4 = outdir / f"{stem}-captioned.mp4"
        # Map the real video/audio streams explicitly: iPhone MOV files
        # carry extra data/metadata streams that confuse default mapping.
        # ffmpeg auto-rotates, and width/height above are display size,
        # so ASS captions land correctly on portrait HEVC clips.
        vmap = (f"0:{vinfo['video_index']}"
                if vinfo.get("video_index") is not None else "0:v:0")
        amap = (f"0:{vinfo['audio_index']}"
                if vinfo.get("audio_index") is not None else "0:a:0?")
        # relative ass filename + cwd avoids filter-path escaping problems
        run(["ffmpeg", "-y", "-v", "error", "-i", str(src),
             "-map", vmap, "-map", amap,
             "-vf", f"ass={ass_path.name},"
                    "scale=trunc(iw/2)*2:trunc(ih/2)*2",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
             "-movflags", "+faststart", str(out_mp4)],
            cwd=str(outdir))
        outputs["mp4"] = out_mp4.name
        mono.unlink(missing_ok=True)
        shutil.rmtree(chunk_dir, ignore_errors=True)
        set_job(job_id, status="done", progress=100, outputs=outputs,
                finished_at=time.time())
    except Exception as e:
        set_job(job_id, status="error", error=str(e)[:600])


def worker():
    while True:
        queue_event.wait()
        while True:
            with jobs_lock:
                if not queue:
                    queue_event.clear()
                    break
                job_id = queue.pop(0)
                if job_id in jobs:
                    jobs[job_id]["status"] = "processing"
            process_job(job_id)


threading.Thread(target=worker, daemon=True).start()


# ------------------------------------------------------------------- API
@app.route("/")
def index():
    return render_template_string(PAGE)


@app.route("/api/health")
def health():
    ffmpeg_tool, ffprobe_tool = find_tool("ffmpeg"), find_tool("ffprobe")
    return jsonify(ok=bool(ffmpeg_tool), ffmpeg=bool(ffmpeg_tool),
                   ffprobe=bool(ffprobe_tool),
                   error=None if ffmpeg_tool else FFMPEG_MISSING,
                   jobs=len(jobs), queued=len(queue), max_samples=MAX_SAMPLES)


@app.route("/api/presets")
def presets():
    return jsonify(presets=STYLE_PRESETS, fonts=FONTS,
                   animations=ANIMATIONS,
                   languages=[{"code": k, "label": v}
                              for k, v in LANGUAGE_LABELS.items()])


@app.route("/api/samples", methods=["POST"])
def samples():
    files = [f for f in request.files.getlist("files") if f and f.filename]
    if not files:
        return jsonify(error="No sample video selected."), 400
    if len(files) > MAX_SAMPLES:
        return jsonify(error=f"Maximum {MAX_SAMPLES} sample videos allowed. "
                             f"You selected {len(files)}."), 400
    frames_per = 10 if len(files) <= 10 else (5 if len(files) <= 25 else 3)
    per_video = []
    with tempfile.TemporaryDirectory() as td:
        for i, f in enumerate(files):
            dest = Path(td) / f"{i}-{secure_filename(f.filename) or 'sample'}"
            f.save(dest)
            note = None
            try:
                style = analyze_sample(dest, frames_per)
            except Exception as e:
                style, note = None, str(e)[:400]
            full = full_style_from_learned(style)[0] if style else None
            if full:
                full["name"] = f"Reference: {f.filename}"
            per_video.append({"filename": f.filename, "style": style,
                              "full_style": full,
                              "thumbnail": make_thumbnail(dest),
                              "note": note or (None if style else
                              "Frames me saaf caption band nahi mila. "
                              "Bade, saaf captions wala sample try karo.")})
    learned = learn_style(per_video)
    if not learned:
        first_note = next((v["note"] for v in per_video if v.get("note")),
                          None)
        return jsonify(error=first_note or
                       "Caption style could not be detected from these "
                       "samples. Try samples where captions are big "
                       "and clearly visible, or pick a preset below.",
                       per_video=per_video), 422
    return jsonify(**learned, per_video=per_video,
                   note="Estimated from frames (position, colour, size, "
                        "animation). Exact font and words-per-caption come "
                        "from the closest preset. Edit anything below.")


@app.route("/api/preview", methods=["POST"])
def preview():
    data = request.get_json(silent=True) or {}
    style = clean_style(data.get("style"))
    aspect = data.get("aspect", "portrait")
    width, height = (720, 1280) if aspect == "portrait" else (1280, 720)
    text = (data.get("text") or "Your captions will look like this")[:90]
    words = [{"start": 0.0, "end": 2.0, "text": t} for t in text.split()]
    chunks = chunk_words(words, style)[:1] or [
        {"start": 0, "end": 2, "words": words, "text": text}]
    chunks[0]["start"], chunks[0]["end"] = 0.0, 2.0
    # karaoke/reveal preview: show all words, middle word highlighted
    if style["animation"] in ("karaoke", "reveal"):
        mid = len(chunks[0]["words"]) // 2
        for i, w in enumerate(chunks[0]["words"]):
            w["start"], w["end"] = (0.0, 2.0) if i == mid else (2.0, 2.1)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        from PIL import Image
        img = Image.new("RGB", (width, height))
        px = img.load()
        for y in range(height):
            c = (18 + int(40 * y / height), 24 + int(30 * y / height),
                 48 + int(70 * y / height))
            for x in range(0, width, 4):
                for dx in range(4):
                    if x + dx < width:
                        px[x + dx, y] = c
        img.save(td / "bg.jpg", quality=88)
        (td / "p.ass").write_text(build_ass(chunks, style, width, height),
                                  encoding="utf-8")
        # render at 0.6s so fade/pop/slide animations are fully visible
        run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-t", "1",
             "-i", "bg.jpg", "-vf",
             "ass=p.ass,trim=start=0.6,setpts=PTS-STARTPTS",
             "-frames:v", "1", "out.jpg"], cwd=str(td))
        return send_file(td / "out.jpg", mimetype="image/jpeg")


@app.route("/api/jobs", methods=["POST"])
def create_job():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="No video selected."), 400
    try:
        style = clean_style(json.loads(request.form.get("style") or "{}"))
    except Exception:
        style = clean_style(None)
    model = request.form.get("model", "tiny")
    if model not in MODELS:
        model = "tiny"
    language = request.form.get("language", "auto")
    if language not in LANGUAGES:
        language = "auto"
    job_id = uuid.uuid4().hex[:12]
    dest_dir = UPLOADS / job_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (secure_filename(f.filename) or "video")
    f.save(dest)
    job = {"id": job_id, "filename": f.filename, "src": str(dest),
           "size": dest.stat().st_size, "model": model, "language": language,
           "style": style, "status": "queued", "progress": 0, "outputs": {},
           "created_at": time.time()}
    with jobs_lock:
        jobs[job_id] = job
        queue.append(job_id)
    queue_event.set()
    return jsonify(job=public_job(job))


def public_job(job):
    return {k: job.get(k) for k in
            ("id", "filename", "size", "model", "language", "style", "status",
             "progress", "outputs", "duration", "width", "height",
             "detected_language", "caption_count", "preview", "error")}


@app.route("/api/jobs")
def list_jobs():
    with jobs_lock:
        items = sorted(jobs.values(), key=lambda j: j["created_at"],
                       reverse=True)
        return jsonify(jobs=[public_job(j) for j in items],
                       queued=len(queue))


@app.route("/api/jobs/<job_id>/download/<kind>")
def download(job_id, kind):
    with jobs_lock:
        job = jobs.get(job_id)
    if not job or kind not in job.get("outputs", {}):
        abort(404)
    path = OUTPUTS / job_id / job["outputs"][kind]
    if not path.exists():
        abort(404)
    return send_file(path, as_attachment=True, download_name=path.name)


@app.route("/api/jobs/<job_id>", methods=["DELETE"])
def delete_job(job_id):
    with jobs_lock:
        job = jobs.pop(job_id, None)
        if job_id in queue:
            queue.remove(job_id)
    if not job:
        abort(404)
    shutil.rmtree(UPLOADS / job_id, ignore_errors=True)
    shutil.rmtree(OUTPUTS / job_id, ignore_errors=True)
    return jsonify(ok=True)


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Caption Generator - Sample Style + Auto Captions</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#0f1420;color:#eef2f8}
header{padding:16px 20px;font-weight:800;font-size:21px;border-bottom:1px solid #232c40}
header span{color:#ffd400}
main{max-width:920px;margin:0 auto;padding:22px 16px 70px}
h1{font-size:29px;margin:8px 0 6px}.sub{color:#9fb0c9;margin:0 0 20px;line-height:1.5}
.card{background:#161e2f;border:1px solid #26324c;border-radius:16px;padding:20px;margin-bottom:18px}
.card h2{margin:0 0 4px;font-size:19px}.card .hint{color:#9fb0c9;font-size:14px;margin:0 0 14px;line-height:1.5}
.drop{border:2px dashed #3a4a6b;border-radius:14px;padding:28px 14px;text-align:center;cursor:pointer;background:#121a2a}
.drop.over{border-color:#ffd400}.drop b{font-size:17px}
button{background:#ffd400;color:#141414;border:0;border-radius:12px;padding:14px 20px;font-size:16px;font-weight:800;cursor:pointer;width:100%;margin-top:14px}
button:disabled{background:#4a5468;color:#aab}
button.ghost{background:#232e47;color:#eef2f8}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:620px){.grid{grid-template-columns:1fr}h1{font-size:24px}}
label{font-size:13px;font-weight:700;color:#b9c7dd;display:flex;flex-direction:column;gap:6px}
select,input[type=number],input[type=text]{padding:11px;border:1px solid #33415e;border-radius:10px;font-size:15px;background:#101827;color:#eef2f8;width:100%}
input[type=color]{width:100%;height:44px;border:1px solid #33415e;border-radius:10px;background:#101827;padding:4px}
input[type=range]{width:100%}
.check{flex-direction:row;align-items:center;gap:9px;font-size:15px;padding-top:22px}
.check input{width:20px;height:20px}
.presets{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.presets button{width:auto;margin:0;padding:9px 13px;font-size:13px;background:#232e47;color:#eef2f8}
.presets button.on{background:#ffd400;color:#141414}
#learned{background:#12261a;border:1px solid #1f4d33;border-radius:12px;padding:13px;font-size:14px;line-height:1.55;display:none;margin-top:14px}
#previewImg{width:100%;max-width:330px;border-radius:14px;display:none;margin:14px auto 0}
.job{background:#161e2f;border:1px solid #26324c;border-radius:14px;padding:16px;margin-top:14px}
.job h3{margin:0 0 4px;font-size:16px;word-break:break-all}
.meta{color:#9fb0c9;font-size:13px}
.bar{height:10px;background:#232e47;border-radius:99px;overflow:hidden;margin:10px 0 6px}
.bar i{display:block;height:100%;background:#ffd400;width:0;transition:width .5s}
.dls{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
.dls a{background:#ffd400;color:#141414;text-decoration:none;padding:11px 15px;border-radius:10px;font-size:14px;font-weight:800}
.dls a.alt{background:#232e47;color:#eef2f8}
pre{background:#101827;border-radius:10px;padding:12px;white-space:pre-wrap;font-size:14px;max-height:150px;overflow:auto}
.del{background:none;color:#ff8a8a;width:auto;padding:4px 0;font-size:13px;margin:0}
.err{color:#ff8a8a;font-weight:700}
.note{color:#9fb0c9;font-size:13px;line-height:1.6}
.picked{color:#ffd400;font-size:14px;margin-top:9px;word-break:break-all}
.gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px;margin-bottom:14px}
.gcard{background:#101827;border:2px solid #26324c;border-radius:14px;overflow:hidden;cursor:pointer;text-align:left;padding:0;width:auto;margin:0;color:#eef2f8;font-weight:400}
.gcard:hover{border-color:#3a4a6b}
.gcard.on{border-color:#ffd400;box-shadow:0 0 0 2px #ffd40055}
.gthumb{position:relative;aspect-ratio:4/5;background:linear-gradient(160deg,#24365e,#101827 70%)}
.gthumb img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.gcap{position:absolute;left:6%;right:6%;transform:translateY(-50%);text-align:center;font-weight:900;line-height:1.15;text-shadow:2px 2px 0 #000,-1px -1px 0 #000,1px -1px 0 #000,-1px 1px 0 #000}
.gcap .hl{border-radius:4px;padding:0 3px}
.gbody{padding:10px 11px 12px}
.gname{font-weight:800;font-size:14px;line-height:1.3}
.gmeta{color:#9fb0c9;font-size:12px;margin-top:3px;line-height:1.45}
.sw{display:inline-block;width:13px;height:13px;border-radius:4px;border:1px solid #ffffff55;vertical-align:-2px;margin-right:4px}
.gapply{display:block;margin-top:9px;background:#ffd400;color:#141414;text-align:center;font-weight:800;font-size:13px;border-radius:9px;padding:8px}
.gcard.on .gapply{background:#2ee66b}
#applied{background:#12261a;border:1px solid #1f4d33;border-radius:12px;padding:12px;font-size:14px;display:none;margin-bottom:14px;line-height:1.5}
h3.galhead{margin:4px 0 10px;font-size:16px}
</style></head><body>
<header>Caption<span>Generator</span></header>
<main>
<h1>Sample style se auto captions</h1>
<p class="sub">Pehle apne pasandeeda caption style wale sample videos do (maximum 50). App unse style seekhega: position, colour, highlight, size aur animation. Phir koi bhi video upload karo, speech se captions automatic banenge aur usi style me video par lag jayenge.</p>

<div class="card">
<h2>Step 1: Sample videos (maximum 50)</h2>
<p class="hint">Jin videos jaisa caption style chahiye, wo samples yahan do. Jitne zyada samples, utna better style estimate. Ye step optional hai, seedha preset bhi chun sakte ho.</p>
<div class="drop" id="sampleDrop"><b>Tap to choose sample videos</b><div class="hint">ya drag and drop karo, maximum 50 videos</div></div>
<input type="file" id="sampleFiles" multiple accept="video/*,.mkv,.mov,.webm" hidden>
<div class="picked" id="samplePicked"></div>
<button id="learnBtn" disabled>Style Seekho (Learn Style)</button>
<div id="learned"></div>
</div>

<div class="card">
<h2>Step 2: Reference style gallery</h2>
<p class="hint">Koi bhi reference style card pick karo, wo seedha tumhare video ke liye apply ho jayega. Sample videos diye hain to unke reference cards bhi yahan dikhenge. Neeche colour, size, animation badal bhi sakte ho.</p>
<div id="applied"></div>
<div id="sampleGalleryWrap" style="display:none"><h3 class="galhead">Tumhare reference videos</h3><div class="gallery" id="sampleGallery"></div></div>
<h3 class="galhead">Raj Sir ke 13 reference styles</h3>
<div class="gallery" id="gallery"></div>
<div class="grid">
<label>Font<select id="f_font"></select></label>
<label>Animation<select id="f_animation">
<option value="karaoke">Word highlight (karaoke)</option>
<option value="reveal">Word by word reveal</option>
<option value="pop">Pop</option><option value="fade">Fade</option>
<option value="slide">Slide up</option><option value="none">None</option></select></label>
<label>Text colour<input type="color" id="f_color"></label>
<label>Highlight colour<input type="color" id="f_highlight"></label>
<label>Font size <span id="sizeVal"></span><input type="range" id="f_size" min="2.5" max="9" step="0.1"></label>
<label>Position (upar se %) <span id="yVal"></span><input type="range" id="f_y" min="10" max="95" step="1"></label>
<label>Words per caption<input type="number" id="f_words" min="1" max="12"></label>
<label>Outline thickness<input type="range" id="f_outline" min="0" max="2.5" step="0.1"></label>
<label class="check"><input type="checkbox" id="f_upper"> CAPITAL letters</label>
<label class="check"><input type="checkbox" id="f_box"> Background box</label>
<label>Preview text<input type="text" id="previewText" value="Your captions will look like this"></label>
<label>Preview size<select id="previewAspect"><option value="portrait">Reel / Shorts (9:16)</option><option value="landscape">YouTube (16:9)</option></select></label>
</div>
<button class="ghost" id="previewBtn">Preview Dekho</button>
<img id="previewImg" alt="Caption style preview">
</div>

<div class="card">
<h2>Step 3: Apna video upload karo</h2>
<p class="hint">Video ki speech se captions automatic banenge aur upar wale style me burn ho jayenge. Language auto-detect hai, ya Hindi, English, Gujarati aur dusri languages khud chun sakte ho. Download: captioned MP4 + SRT + ASS.</p>
<div class="drop" id="videoDrop"><b>Tap to choose your video</b><div class="hint">ya drag and drop karo</div></div>
<input type="file" id="videoFile" accept="video/*,.mkv,.mov,.webm" hidden>
<div class="picked" id="videoPicked"></div>
<div class="grid" style="margin-top:14px">
<label>Caption language<select id="language"></select></label>
<label>Accuracy<select id="model"><option value="tiny">Fast (tiny)</option><option value="base">Better (base)</option><option value="small">Best (small, slow)</option></select></label>
</div>
<button id="goBtn" disabled>Captions Banao</button>
</div>

<div id="jobs"></div>
<p class="note">Sach ye hai: sample se style ek estimate hai. App frames dekh kar position, colour, size aur animation ka andaza lagata hai, exact font pehchanna possible nahi hai, isliye sabse milta-julta preset lagta hai aur tum sab kuch badal sakte ho. Caption ki accuracy audio ki safai par hai. Sirf apna ya permission wala content upload karo.</p>
</main>
<script>
let PRESETS={}, style=null, sampleChosen=[], videoChosen=null, selectedKey='ref1_orange_hook';
const SAMPLE_TEXT={auto:'Your captions will look like this',en:'Your captions will look like this',
hi:'आपके कैप्शन ऐसे दिखेंगे',gu:'તમારા કૅપ્શન આવા દેખાશે',mr:'तुमचे कॅप्शन असे दिसतील',
pa:'ਤੁਹਾਡੇ ਕੈਪਸ਼ਨ ਇੰਝ ਦਿਖਣਗੇ',bn:'আপনার ক্যাপশন এমন দেখাবে',ta:'உங்கள் தலைப்புகள் இப்படி இருக்கும்',
te:'మీ శీర్షికలు ఇలా ఉంటాయి',kn:'ನಿಮ್ಮ ಶೀರ್ಷಿಕೆಗಳು ಹೀಗಿರುತ್ತವೆ',ml:'നിങ്ങളുടെ അടിക്കുറിപ്പുകൾ ഇങ്ങനെ',
ur:'آپ کے کیپشن ایسے دکھیں گے',ar:'ستبدو ترجماتك هكذا'};
const $=id=>document.getElementById(id);
function esc(s){return (s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
async function init(){const d=await (await fetch('/api/presets')).json();PRESETS=d.presets;
 $('f_font').innerHTML=d.fonts.map(f=>`<option>${f}</option>`).join('');
 $('language').innerHTML=d.languages.map(l=>`<option value="${l.code}">${esc(l.label)}</option>`).join('');
 renderGallery();setStyle(PRESETS.ref1_orange_hook,'ref1_orange_hook');refresh();setInterval(refresh,2500)}
function capMock(st){const words=(st.uppercase?'YOUR CAPTIONS HERE':'Your captions here').split(' ');
 const mid=Math.floor(words.length/2);
 const html=words.map((w,i)=>i===mid?`<span class="hl" style="color:${st.highlight}">${w}</span>`:`<span style="color:${st.color}">${w}</span>`).join(' ');
 const box=st.box?'background:#000c;border-radius:6px;padding:3px 5px;':'';
 return `<div class="gcap" style="top:${st.y_pct}%;font-size:${Math.round(st.size_pct*3.4)}px;${box}">${html}</div>`}
function cardHTML(key,st,thumb,meta){return `<button class="gcard" data-k="${esc(key)}">
 <div class="gthumb">${thumb?`<img src="${thumb}" alt="">`:capMock(st)}</div>
 <div class="gbody"><div class="gname">${esc(st.name||key)}</div>
 <div class="gmeta"><span class="sw" style="background:${st.color}"></span><span class="sw" style="background:${st.highlight}"></span>${esc(st.animation)} · ${st.words_per_caption} words</div>
 ${meta?`<div class="gmeta">${esc(meta)}</div>`:''}
 <span class="gapply">Ye style apply karo</span></div></button>`}
function renderGallery(){$('gallery').innerHTML=Object.entries(PRESETS).map(([k,p])=>cardHTML(k,p,null,'')).join('');
 document.querySelectorAll('#gallery .gcard').forEach(c=>c.onclick=()=>applyStyle(PRESETS[c.dataset.k],c.dataset.k))}
function markSelected(){document.querySelectorAll('.gcard').forEach(c=>{
 const on=c.dataset.k===selectedKey;c.classList.toggle('on',on);
 const a=c.querySelector('.gapply');if(a)a.textContent=on?'✓ Applied hai':'Ye style apply karo'})}
function applyStyle(st,key){setStyle(st,key);
 const el=$('applied');el.style.display='block';
 el.innerHTML='<b>✓ Style apply ho gaya:</b> '+esc(st.name||key)+'<br>Ab Step 3 me apna raw video upload karo, captions isi style me lagenge.';
 preview()}
function renderSampleGallery(per,learned){const wrap=$('sampleGalleryWrap');
 let cards='';
 if(learned&&learned.style)cards+=cardHTML('learned-all',learned.style,null,learned.samples_used+' samples se seekha hua style');
 (per||[]).forEach((v,i)=>{if(v.full_style)cards+=cardHTML('sample-'+i,v.full_style,v.thumbnail,
   v.style?('position '+v.style.y_pct+'% · '+v.style.animation):(v.note||''))});
 if(!cards){wrap.style.display='none';return}
 wrap.style.display='block';$('sampleGallery').innerHTML=cards;
 document.querySelectorAll('#sampleGallery .gcard').forEach(c=>c.onclick=()=>{
  if(c.dataset.k==='learned-all')applyStyle(learned.style,'learned-all');
  else{const v=per[parseInt(c.dataset.k.slice(7))];applyStyle(v.full_style,c.dataset.k)}});
 markSelected()}
function setStyle(s,key){style=JSON.parse(JSON.stringify(s));selectedKey=key;markSelected();
 $('f_font').value=style.font;$('f_animation').value=style.animation;
 $('f_color').value=style.color;$('f_highlight').value=style.highlight;
 $('f_size').value=style.size_pct;$('f_y').value=style.y_pct;
 $('f_words').value=style.words_per_caption;$('f_outline').value=style.outline_scale;
 $('f_upper').checked=style.uppercase;$('f_box').checked=style.box;syncLabels()}
function syncLabels(){$('sizeVal').textContent='('+$('f_size').value+'%)';$('yVal').textContent='('+$('f_y').value+'%)'}
['f_size','f_y'].forEach(id=>$(id).oninput=syncLabels);
function readStyle(){return {...style,font:$('f_font').value,animation:$('f_animation').value,
 color:$('f_color').value.toUpperCase(),highlight:$('f_highlight').value.toUpperCase(),
 size_pct:parseFloat($('f_size').value),y_pct:parseFloat($('f_y').value),
 words_per_caption:parseInt($('f_words').value),outline_scale:parseFloat($('f_outline').value),
 uppercase:$('f_upper').checked,box:$('f_box').checked,bold:true}}
function bindDrop(dropId,inputId,cb){const d=$(dropId),i=$(inputId);d.onclick=()=>i.click();
 i.onchange=()=>cb([...i.files]);
 ['dragover','dragleave','drop'].forEach(e=>d.addEventListener(e,ev=>{ev.preventDefault();
  d.classList.toggle('over',e==='dragover');if(e==='drop')cb([...ev.dataTransfer.files])}))}
bindDrop('sampleDrop','sampleFiles',f=>{sampleChosen=f.slice(0,50);
 $('samplePicked').textContent=f.length?f.length+' sample video(s) chune'+(f.length>50?' (pehle 50 hi liye jayenge)':''):'';
 $('learnBtn').disabled=!f.length});
bindDrop('videoDrop','videoFile',f=>{videoChosen=f[0]||null;
 $('videoPicked').textContent=videoChosen?videoChosen.name+' ('+(videoChosen.size/1048576).toFixed(1)+' MB)':'';
 $('goBtn').disabled=!videoChosen});
$('learnBtn').onclick=async()=>{const b=$('learnBtn');b.disabled=true;b.textContent='Style seekh raha hai...';
 const fd=new FormData();sampleChosen.forEach(f=>fd.append('files',f));
 try{const r=await fetch('/api/samples',{method:'POST',body:fd});const d=await r.json();
  if(!r.ok){renderSampleGallery(d.per_video,null);alert(d.error||'Style detect nahi hua')}
  else{renderSampleGallery(d.per_video,d);applyStyle(d.style,'learned-all');
   const el=$('learned');el.style.display='block';
   el.innerHTML='<b>Style seekh liya</b> ('+d.samples_used+' sample se)<br>Position: '+d.style.y_pct+'% upar se · Size: '+d.style.size_pct+'% · Animation: '+d.style.animation+'<br>Text: '+d.style.color+' · Highlight: '+d.style.highlight+' · Box: '+(d.style.box?'haan':'nahi')+'<br>Reference cards Step 2 ki gallery me dikh rahe hain, koi bhi pick karke apply kar sakte ho.<br>'+esc(d.note);
   }}catch(e){alert('Error: '+e)}
 b.textContent='Style Seekho (Learn Style)';b.disabled=false};
async function preview(){const r=await fetch('/api/preview',{method:'POST',
 headers:{'Content-Type':'application/json'},body:JSON.stringify({style:readStyle(),
 text:$('previewText').value,aspect:$('previewAspect').value})});
 if(r.ok){const blob=await r.blob();const img=$('previewImg');
  img.src=URL.createObjectURL(blob);img.style.display='block';
  img.style.maxWidth=$('previewAspect').value==='portrait'?'330px':'640px'}}
$('previewBtn').onclick=preview;
document.addEventListener('change',e=>{if(e.target.id==='language'){
 const t=SAMPLE_TEXT[e.target.value];if(t){$('previewText').value=t;preview()}}});
$('goBtn').onclick=async()=>{const b=$('goBtn');b.disabled=true;b.textContent='Upload ho raha hai...';
 const fd=new FormData();fd.append('file',videoChosen);
 fd.append('style',JSON.stringify(readStyle()));
 fd.append('language',$('language').value);fd.append('model',$('model').value);
 try{const r=await fetch('/api/jobs',{method:'POST',body:fd});const d=await r.json();
  if(!r.ok)alert(d.error||'Upload fail')}catch(e){alert('Upload fail: '+e)}
 b.textContent='Captions Banao';b.disabled=!videoChosen;refresh()};
const labels={mp4:'Captioned Video MP4',srt:'SRT',ass:'ASS Style File',txt:'Transcript TXT'};
async function refresh(){try{const d=await (await fetch('/api/jobs')).json();
 $('jobs').innerHTML=d.jobs.map(j=>`<div class="job"><h3>${esc(j.filename)}</h3>
 <div class="meta">${(j.size/1048576).toFixed(1)} MB${j.duration?' · '+Math.round(j.duration)+' sec':''}${j.caption_count?' · '+j.caption_count+' captions':''}${j.detected_language?' · language: '+j.detected_language:''}</div>
 <div class="bar"><i style="width:${j.progress||0}%"></i></div>
 <div><b>${esc(j.status)}</b>${j.status!=='done'&&j.status!=='error'?' · '+(j.progress||0)+'%':''}</div>
 ${j.error?`<div class="err">${esc(j.error)}</div>`:''}
 <div class="dls">${Object.keys(labels).filter(k=>j.outputs&&j.outputs[k]).map(k=>`<a class="${k==='mp4'?'':'alt'}" href="/api/jobs/${j.id}/download/${k}">${labels[k]}</a>`).join('')}</div>
 ${j.preview?`<pre>${esc(j.preview)}</pre>`:''}
 <button class="del" onclick="delJob('${j.id}')">Delete</button></div>`).join('')}catch(e){}}
async function delJob(id){await fetch('/api/jobs/'+id,{method:'DELETE'});refresh()}
init();
</script></body></html>"""

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5002"))
    app.run(host="0.0.0.0", port=port)
