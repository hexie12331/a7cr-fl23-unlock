#!/usr/bin/env python3
"""构建 A7CR 快门声音程序补丁 worker（24 窗口：AP 19 + CP 5）。

复用 fl23 的 installer.c（BYTE_WINDOWS_ONLY 模式），嵌入重定位后的窗口。
    python tools/build_sound_installer.py --out build/sound_installer.so
"""
from __future__ import annotations
import argparse, hashlib, json, subprocess, sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
FL23 = ROOT.parent / "a7c2-tools" / "src" / "fl23"
NATIVE = FL23 / "native"

AP_SIZE, CP_SIZE = 99960744, 18085024


def cbytes(b: bytes) -> str:
    return "{" + ",".join(str(x) for x in b) + "}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--zig", default=None)
    a = ap.parse_args()

    ap_wins = json.loads((ROOT / "data" / "sound-relocated-windows.json").read_text(encoding="utf-8"))
    cp_wins = json.loads((ROOT / "data" / "sound-relocated-cp-windows.json").read_text(encoding="utf-8"))

    lines = ["#define BYTE_WINDOWS_ONLY 1"]
    rows = []
    i = 0
    for w in ap_wins:
        at = int(w["a7cr_offset"], 16)
        before = bytes.fromhex(w["a7cr_before_hex"])
        after = bytes.fromhex(w["a7cr_after_hex"])
        if before == after:
            continue  # 无变化的窗口无需安装
        lines += [f"static const u8 old_{i}[]={cbytes(before)};",
                  f"static const u8 new_{i}[]={cbytes(after)};"]
        rows.append(f"{{{at}UL,{len(before)},0,old_{i},new_{i}}}")  # chip 0 = AP
        i += 1
    for w in cp_wins:
        at = int(w["a7cr_offset"], 16)
        before = bytes.fromhex(w["a7cr_before_hex"])
        after = bytes.fromhex(w["a7cr_after_hex"])
        if before == after:
            continue
        lines += [f"static const u8 old_{i}[]={cbytes(before)};",
                  f"static const u8 new_{i}[]={cbytes(after)};"]
        rows.append(f"{{{at}UL,{len(before)},1,old_{i},new_{i}}}")  # chip 1 = CP
        i += 1

    lines += [
        "static const struct Window windows[]={" + ",".join(rows) + "};",
        f"static const u32 window_count={len(rows)};",
        f"static const u64 file_sizes[]={{{AP_SIZE}UL,{CP_SIZE}UL}};",
    ]
    hdr = ROOT / "build" / "sound_install.private.h"
    hdr.write_text("\n".join(lines) + "\n", encoding="ascii")

    zig = [a.zig] if a.zig else [sys.executable, "-m", "ziglang"]
    cmd = zig + ["cc", "-target", "aarch64-linux-gnu", "-shared", "-fPIC", "-O2",
                 "-ffreestanding", "-fno-builtin", "-fno-stack-protector",
                 "-fno-unwind-tables", "-fno-asynchronous-unwind-tables", "-nostdlib",
                 "-Wl,--no-undefined", "-Wl,-Bsymbolic", "-Wl,-z,noexecstack",
                 "-I", str(hdr.parent), "-I", str(NATIVE),
                 "-DPATCH_MANIFEST=\"sound_install.private.h\"",
                 "-DINSTALL_REQUEST=\"/tmp/jiritsu/a7cr.sinstall.request\"",
                 "-DINSTALL_RESULT=\"/tmp/jiritsu/a7cr.sinstall.result\"",
                 "-o", str(a.out), str(NATIVE / "installer.c")]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        print(r.stderr.decode("utf-8", "replace")[-3000:], file=sys.stderr)
        return 1

    raw = a.out.read_bytes()
    from elftools.elf.elffile import ELFFile
    with open(a.out, "rb") as f:
        e = ELFFile(f)
    print(f"窗口 {len(rows)} 个（AP+CP），.so {len(raw)} B "
          f"sha {hashlib.sha256(raw).hexdigest()[:16]}… machine {e['e_machine']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
