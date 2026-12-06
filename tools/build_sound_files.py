#!/usr/bin/env python3
"""构建 A7CR 声音文件写入 worker：把 native 音频 + custom.txt CSV 嵌入并编译。

    python tools/build_sound_files.py --native build/custom-native.bin \
        --out build/sound_files.so [--zig path]
"""
from __future__ import annotations
import argparse, hashlib, subprocess, sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
AUDIO_PATH = "/usr/share/avsystemsound/custom-shutter.bin"
MAX_AUDIO, MAX_CSV = 51200, 4096


def make_csv(size: int, kind: int = 3, name: str = "custom-shutter.bin") -> bytes:
    if not 0 < size <= MAX_AUDIO or size % 64:
        raise ValueError(f"音频大小 {size} 需 >0、≤{MAX_AUDIO}、64 字节对齐")
    row = f"CUSTOM,0x{kind:04X},APP,{name},0x{size:X},0x0,AA_RT,6,{kind:X},0,0,0\n"
    csv = ("\n/* START */\n/usr/share/avsystemsound/\n" + row + "/* END */\n").encode("ascii")
    if not 0 < len(csv) < MAX_CSV:
        raise ValueError("CSV 大小超限")
    return csv


def c_array(name: str, data: bytes) -> str:
    body = ",".join(str(b) for b in data)
    return f"static const u8 {name}[]={{{body}}};"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--native", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--zig", default=None)
    ap.add_argument("--kind", type=int, default=3)
    a = ap.parse_args()

    audio = a.native.read_bytes()
    csv = make_csv(len(audio), kind=a.kind)

    hdr = TOOLS / "build" / "sound_files.private.h"
    hdr.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f'#define SOUND_AUDIO_PATH "{AUDIO_PATH}"',
        c_array("sound_0", audio),
        c_array("sound_1", csv),
        "static const u8 *sound_data[]={sound_0,sound_1};",
        f"static const u32 sound_sizes[]={{{len(audio)},{len(csv)}}};",
    ]
    hdr.write_text("\n".join(lines) + "\n", encoding="ascii")

    zig = [a.zig] if a.zig else [sys.executable, "-m", "ziglang"]
    cmd = zig + ["cc", "-target", "aarch64-linux-gnu", "-shared", "-fPIC", "-O2",
                 "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
                 "-fno-unwind-tables", "-fno-asynchronous-unwind-tables", "-nostdlib",
                 "-Wl,--no-undefined", "-Wl,-Bsymbolic", "-Wl,-z,noexecstack",
                 "-I", str(hdr.parent), "-o", str(a.out), str(ROOT / "native" / "sound_files_worker.c")]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        print(r.stderr.decode("utf-8", "replace")[-3000:], file=sys.stderr)
        return 1

    raw = a.out.read_bytes()
    from elftools.elf.elffile import ELFFile
    with open(a.out, "rb") as f:
        e = ELFFile(f)
    print(f"audio {len(audio)} B, csv {len(csv)} B, .so {len(raw)} B "
          f"sha {hashlib.sha256(raw).hexdigest()[:16]}… machine {e['e_machine']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
