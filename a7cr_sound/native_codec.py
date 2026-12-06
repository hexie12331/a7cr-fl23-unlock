"""相机原生快门声音编解码（A7CR 版，离线）。

相机原生声音文件格式（filter0 观测模型）：
  每 32 字节 = 1 控制字节 + 31 个有符号字节残差。
  控制字节低 4 位 = 2 的幂指数（scale = 1 << exponent）。
  本模块只用 filter0（不使用尚未确认的 filter1 预测器）。

软件往返正确性 != 硬件编解码正确性；播发速率与硬件解码仍是实验性的。
"""
from __future__ import annotations

import array
import json
import math
import sys
import wave
from pathlib import Path

MAX_BYTES = 51200          # 相机原生缓冲上限
CAMERA_RATE = 24000        # 假定相机播放速率
BLOCK = 32                 # 编码块
RESIDUALS = 31             # 每块残差数
PCM_HEADROOM = 32512       # 允许的 PCM 峰值上限


def decode(raw: bytes, *, predictor: float = 60 / 64) -> list[int]:
    if not raw or len(raw) % BLOCK:
        raise ValueError("原生数据必须是完整的 32 字节块")
    result, last = [], 0.0
    for off in range(0, len(raw), BLOCK):
        control = raw[off]
        if control & ~0x1F or (control & 15) > 8:
            raise ValueError("控制字节超出观测范围")
        scale = 1 << (control & 15)
        for byte in raw[off + 1:off + BLOCK]:
            residual = byte if byte < 128 else byte - 256
            last = residual * scale + (predictor * last if control & 16 else 0)
            result.append(max(-32768, min(32767, round(last))))
    return result


def encode_filter0(samples: list[int]) -> bytes:
    samples = list(samples)
    if not samples or any(not -PCM_HEADROOM <= x <= PCM_HEADROOM for x in samples):
        raise ValueError(f"PCM 峰值需在 ±{PCM_HEADROOM} 内")
    out = bytearray()
    for at in range(0, len(samples), RESIDUALS):
        block = samples[at:at + RESIDUALS]
        block += [0] * (RESIDUALS - len(block))
        exponent = next(n for n in range(9)
                        if min(block) >= -128 * (1 << n) and max(block) <= 127 * (1 << n))
        step = 1 << exponent
        out.append(exponent)
        out.extend((max(-128, min(127, round(x / step))) & 255) for x in block)
    # 相机按 64 字节单位分配，补一个零块当静音（filter0 下零 = 静音）
    if len(out) % 64:
        out.extend(bytes(BLOCK))
    return bytes(out)


def read_wav(path: Path) -> tuple[list[int], int]:
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getcomptype()) != (1, 2, "NONE"):
            raise ValueError("需要未压缩单声道 PCM16 WAV")
        rate = w.getframerate()
        pcm = array.array("h", w.readframes(w.getnframes()))
        if sys.byteorder != "little":
            pcm.byteswap()
    return list(pcm), rate


def write_wav(path: Path, samples: list[int], rate: int) -> None:
    data = array.array("h", samples)
    if sys.byteorder != "little":
        data.byteswap()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data.tobytes())


def encode_from_wav(wav_path: Path, *, target_rate: int = CAMERA_RATE,
                    peak: float = 0.4, clip: bool = False):
    """把 mono PCM16 WAV 重采样到 target_rate 并编码为 native filter0。

    返回 (payload_bytes, preview_samples, report_dict)。
    """
    import numpy as np
    from scipy.signal import resample_poly

    source, source_rate = read_wav(wav_path)
    if target_rate <= 0 or not math.isfinite(peak) or peak <= 0:
        raise ValueError("速率或峰值无效")
    if not clip and peak > PCM_HEADROOM / 32767:
        raise ValueError("峰值超过 PCM 余量")
    if not source or not any(source):
        raise ValueError("音频为空或全静音")

    divisor = math.gcd(source_rate, target_rate)
    converted = resample_poly(np.array(source, dtype=float),
                              target_rate // divisor, source_rate // divisor)
    gain = 32767 * peak / float(np.max(np.abs(converted)))
    samples = [round(x * gain) for x in converted]
    clipped = sum(abs(x) > PCM_HEADROOM for x in samples)
    if clip:
        samples = [max(-PCM_HEADROOM, min(PCM_HEADROOM, x)) for x in samples]

    raw = encode_filter0(samples)
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError(f"编码后 {len(raw)} 字节，超出相机缓冲上限 {MAX_BYTES}")

    # 软件往返（仅证明编码器内部自洽，不是硬件证据）
    restored = decode(raw)[:len(samples)]
    err = np.array(restored, dtype=float) - samples
    noise = float(np.sum(err * err))
    signal = float(np.sum(np.array(samples, dtype=float) ** 2))
    report = {
        "schema": "a7cr-filter0-native/1",
        "source_rate_hz": source_rate,
        "camera_rate_hz": target_rate,
        "camera_rate_verified": False,
        "hardware_decoder_verified": False,
        "predictor_filter": 0,
        "source_samples_after_resampling": len(samples),
        "duration_seconds": round(len(samples) / target_rate, 4),
        "encoded_bytes": len(raw),
        "block_bytes": BLOCK,
        "peak_fraction": round(max(map(abs, samples)) / 32767, 4),
        "software_roundtrip_max_error": float(np.max(np.abs(err))),
        "software_roundtrip_snr_db": round(10 * math.log10(signal / noise), 2) if noise else None,
        "clipped_samples": clipped,
        "software_roundtrip_not_hardware_proof": True,
    }
    if any(raw[at] & 16 for at in range(0, len(raw), BLOCK)):
        raise ValueError("filter0 编码出现意外的预测器位")
    return raw, samples, report
