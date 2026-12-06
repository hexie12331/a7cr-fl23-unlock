#!/usr/bin/env python3
"""阶段1：CP 侧 5 个窗口重定位（ARM/Thumb）。

CP delta 主 = 0x21c；helper 簇 delta = 0x218。
Thumb 指令重编码：
  - 32位 BL: 0xF000|imm10a ... 0xD000|imm11
  - 16位 CBZ/CBNZ/B: 条件分支立即数
  - 常量窗口（VARIANT_WINDOW）: A7C2 3->14, A7CR 4->14
"""
from pathlib import Path
import struct
import sys

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
CLONE = ROOT.parent / "a7c2-tools"
sys.path.insert(0, str(CLONE / "src" / "shutter_sound"))

from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
from capstone.arm64 import ARM64_OP_IMM

import candidate

md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
md.detail = True

import os
BACKUP = Path(os.environ.get("A7CR_BACKUP", ""))
if not (BACKUP / "cpapp-b.bin").is_file():
    raise SystemExit("请设置环境变量 A7CR_BACKUP 指向你的只读备份目录（含 cpapp-b.bin）")
cp = (BACKUP / "cpapp-b.bin").read_bytes()

MAIN_DELTA = 0x21c
HELPER_DELTA = 0x218


def map_cp(a):
    if a in (0x76fb02, 0x76ee34):
        return a + HELPER_DELTA
    if 0x393000 <= a < 0x396000:
        return a + MAIN_DELTA
    return None


def enc_thumb_bl(at, target):
    """编码 32 位 Thumb BL。PC = at+4（Thumb BL 的基线）。"""
    off = target - (at + 4)  # 关键：PC 基线是 at+4
    if off % 2 or not -(1 << 24) <= off < (1 << 24):
        raise ValueError(f"thumb BL out of range: {hex(at)}->{hex(target)}")
    imm = off & 0x1ffffff
    s = (imm >> 24) & 1
    i1 = (imm >> 23) & 1
    i2 = (imm >> 22) & 1
    imm10 = (imm >> 12) & 0x3ff  # 关键：imm10 在 bit[21:12]
    imm11 = (imm >> 1) & 0x7ff
    j1 = 1 - (i1 ^ s)  # NOT
    j2 = 1 - (i2 ^ s)
    hi = 0xF000 | (s << 10) | imm10
    lo = 0xD000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack('<HH', hi, lo)


def enc_thumb_cbz(at, target, reg, nonzero):
    off = target - (at + 4)  # PC = at+4
    if off % 2 or not 0 <= off < (1 << 8):
        raise ValueError(f"thumb CBZ out of range/negative: {hex(at)}->{hex(target)}")
    op = 0xB100 if not nonzero else 0xB900
    imm5 = (off >> 1) & 0x1f
    i = (off >> 6) & 1
    return struct.pack('<H', op | (i << 9) | (imm5 << 3) | (reg & 7))


def enc_thumb_b16(at, target):
    off = target - (at + 4)  # PC = at+4
    if off % 2 or not -(1 << 12) <= off < (1 << 12):
        raise ValueError(f"thumb B out of range: {hex(at)}->{hex(target)}")
    imm = (off >> 1) & 0x7ff  # 11-bit imm
    return struct.pack('<H', 0xE000 | imm)


def reloc_thumb(code, a2_at, cr_at, what):
    insns = list(md.disasm(code, a2_at))
    out = bytearray()
    off = 0
    notes = []
    for ins in insns:
        raw = ins.bytes
        if off != ins.address - a2_at:
            raise ValueError(f"{what}: 不连续")
        new = raw
        m = ins.mnemonic
        imms = [op.imm for op in ins.operands]
        if m == 'bl' and imms:
            tgt = map_cp(imms[0])
            if tgt is not None:
                new = enc_thumb_bl(cr_at + off, tgt)
                notes.append((hex(ins.address), 'bl', hex(imms[0]), hex(tgt)))
        elif m in ('cbz', 'cbnz') and len(imms) >= 2:
            tgt = map_cp(imms[1])
            if tgt is not None:
                # reg 是第一个操作数
                regname = ins.op_str.split(',')[0].strip()
                reg = int(regname[1:]) if regname.startswith('r') else 0
                new = enc_thumb_cbz(cr_at + off, tgt, reg, m == 'cbnz')
                notes.append((hex(ins.address), m, hex(imms[1]), hex(tgt)))
        elif m == 'b' and imms:
            tgt = map_cp(imms[0])
            if tgt is not None:
                new = enc_thumb_b16(cr_at + off, tgt)
                notes.append((hex(ins.address), 'b', hex(imms[0]), hex(tgt)))
        out += new
        off += len(raw)
    if off != len(code):
        raise ValueError(f"{what}: 长度不符 {off} vs {len(code)}")
    return bytes(out), notes


def main():
    results = []
    print("=== CP 侧 5 窗口重定位 ===\n")
    for i, (at, before, after) in enumerate(candidate.WINDOWS):
        cr_at = at + MAIN_DELTA
        cr_before = cp[cr_at:cr_at+len(before)]
        if i == 4:
            # VARIANT_WINDOW: 常量 3->14; A7CR before=4, after=14
            cr_after = struct.pack('<I', 14)
            notes = [('const', hex(cr_before[0]), '4', '14')]
            print(f"#{i} @{hex(at)}->{hex(cr_at)} len=4 常量 4->14")
        elif i == 1:
            # CONTEXT/GATE: 20B 指令流，含 BL/CBZ/B，需重编
            cr_after, notes = reloc_thumb(after, at, cr_at, f"CP#{i}")
            print(f"#{i} @{hex(at)}->{hex(cr_at)} len={len(before)} 重编={len(notes)}")
            for n in notes:
                print(f"    {n}")
        else:
            # 窗口 0(选择器表 5B)/2/3(2B): 数据/短常量，A7CR before 与 A7C2 一致，直接套用
            assert cr_before == before, f"CP#{i} before 不符: {cr_before.hex()} vs {before.hex()}"
            cr_after = after
            notes = []
            print(f"#{i} @{hex(at)}->{hex(cr_at)} len={len(before)} 直接套用")
        results.append({
            'index': i, 'a7c2_offset': hex(at), 'a7cr_offset': hex(cr_at),
            'bytes': len(before),
            'a7cr_before_hex': cr_before.hex(),
            'a7cr_after_hex': cr_after.hex(),
            'relocations': notes,
        })

    out = ROOT / "build" / "sound-relocated-cp-windows.json"
    out.write_text(__import__('json').dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"\n已保存 {len(results)} 个 CP 窗口到 {out}")


if __name__ == "__main__":
    main()
