"""音频导入与转换：任意音频（MP3/AAC/M4A/WAV/FLAC…）→ 相机原生 filter0。

链路：
  源文件 --ffmpeg--> 44.1kHz 单声道 PCM16 WAV --scipy 重采样--> 24kHz
        --normalize--> --filter0 编码--> native .bin（≤51200B, 64B 对齐）

本模块绝不访问相机；纯离线。
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import native_codec

MAX_SECONDS = 2.0
SILENT = 8  # PCM16 峰值约 -72 dBFS 以下视为静音

SUPPORTED_SUFFIXES = {
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif", ".mp4", ".mov", ".m4v",
}


def ffmpeg_path(explicit: str | None = None) -> str:
    if explicit:
        return str(Path(explicit).resolve(strict=True))
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError) as exc:
        raise ValueError("需要 ffmpeg：请安装 imageio-ffmpeg 或把 ffmpeg 加入 PATH") from exc


def probe_duration(source: Path, ffmpeg: str | None = None) -> float | None:
    """用 ffmpeg 探测音频时长（秒）。失败返回 None。"""
    # ffmpeg -i 输出到 stderr，解析 Duration: HH:MM:SS.ss
    cmd = [ffmpeg_path(ffmpeg), "-hide_banner", "-i", str(source)]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30)
    except Exception:
        return None
    import re
    m = re.search(rb"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr)
    if not m:
        return None
    h, mi, se = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return h * 3600 + mi * 60 + se


def extract(source: Path, destination: Path, *, start: float = 0,
            duration: float | None = None, ffmpeg: str | None = None) -> tuple[int, int]:
    """从源文件抽取片段，转成 44.1kHz 单声道 PCM16 WAV。返回 (rate, frames)。"""
    source = Path(source).resolve(strict=True)
    destination = Path(destination)
    if not math.isfinite(start) or start < 0 or (duration is not None and
            (not math.isfinite(duration) or not 0 < duration <= MAX_SECONDS)):
        raise ValueError("起点需 >=0，时长需在 0~2 秒之间")
    if destination.exists():
        raise ValueError("目标 WAV 已存在，请用新路径")

    # 已经是单声道 PCM16 WAV 时直接读，跳过 ffmpeg
    if source.suffix.lower() == ".wav":
        try:
            samples, rate = native_codec.read_wav(source)
        except Exception:
            samples = None
        if samples is not None:
            first = round(start * rate)
            last = len(samples) if duration is None else first + round(duration * rate)
            selected = samples[first:last]
            if not selected or len(selected) > round(MAX_SECONDS * rate):
                raise ValueError("请选择非空、不超过 2 秒的片段")
            native_codec.write_wav(destination, selected, rate)
            return rate, len(selected)

    if duration is None:
        raise ValueError("压缩/立体声/视频文件必须指定片段时长（≤2 秒）")
    cmd = [ffmpeg_path(ffmpeg), "-nostdin", "-v", "error", "-n", "-i", str(source),
           "-ss", str(start), "-t", str(duration), "-map", "0:a:0", "-vn",
           "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", str(destination)]
    r = subprocess.run(cmd, capture_output=True, timeout=120)
    if r.returncode:
        raise ValueError("音频抽取失败：" + r.stderr.decode("utf-8", "replace")[-1500:])
    samples, rate = native_codec.read_wav(destination)
    if not samples or len(samples) > round(MAX_SECONDS * rate):
        raise ValueError("抽取结果为空或超过 2 秒")
    return rate, len(samples)


def convert(source: Path, workdir: Path, *, start: float = 0,
            duration: float | None = None, peak: float = 0.4,
            ffmpeg: str | None = None) -> dict:
    """完整转换。返回 report（含 native_bin 路径、预览 WAV、统计）。"""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    wav = workdir / "selected.wav"
    if wav.exists():
        wav.unlink()

    rate, frames = extract(source, wav, start=start, duration=duration, ffmpeg=ffmpeg)

    samples, _ = native_codec.read_wav(wav)
    if max(map(abs, samples)) <= SILENT:
        raise ValueError("所选片段几乎没有声音。很多音频开头是静音，请把起点移到有声音的位置。")

    # 首尾 2ms 淡入淡出，避免硬切爆音
    fade = min(round(rate * 0.002), len(samples) // 2)
    for i in range(fade):
        scale = i / fade if fade else 1
        samples[i] = round(samples[i] * scale)
        samples[-1 - i] = round(samples[-1 - i] * scale)
    native_codec.write_wav(wav, samples, rate)

    payload, preview, report = native_codec.encode_from_wav(wav, target_rate=native_codec.CAMERA_RATE,
                                                           peak=peak)
    bin_path = workdir / "custom-native.bin"
    preview_path = workdir / "preview.wav"
    bin_path.write_bytes(payload)
    native_codec.write_wav(preview_path, preview, native_codec.CAMERA_RATE)

    report.update(
        source=str(Path(source).resolve()),
        start_seconds=start,
        duration_seconds=round(frames / rate, 4),
        fade_seconds=round(fade / rate, 5),
        native_bin=str(bin_path),
        preview_wav=str(preview_path),
        requested_peak=peak,
        camera_io=False,
    )
    (workdir / "conversion.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def decode_preview(native_bin: Path, out_wav: Path, rate: int = native_codec.CAMERA_RATE) -> None:
    """把 native .bin 解码回 WAV（用于试听，非硬件证据）。"""
    raw = Path(native_bin).read_bytes()
    native_codec.write_wav(Path(out_wav), native_codec.decode(raw), rate)
