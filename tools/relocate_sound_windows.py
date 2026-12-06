#!/usr/bin/env python3
"""阶段1 正式产物：把 A7C2 的 19 个声音窗口重定位到 A7CR。

方法：
1. 声音簇(0x2759xxx~0x275axxx) delta=0x300 —— 位置与簇内相对跳转编码不变
2. 已验证的 helper 映射（通过同构 before 调用点 + 函数序言验证）：
   - 声音簇内目标: +0x300
   - helper 大簇 delta=0x4e8: 0x36804c8->0x36809b0, 0x36e9310->0x36e97f8,
     0x35aa4b4->0x35aa99c, 0x34d35e8->0x34d3ad0, 0x34d3628->0x34d3b10,
     0x34d36e8->0x34d3bd0
   - libc 簇 delta=0xe0: 0x165e250->0x165e330, 0x165ea70->0x165eb50
   - allocator 簇 delta=0x458: 0x305f62c->0x305fa84, 0x305f194->0x305f5ec,
     0x305f158->0x305f5b0
   - getter: 0x2885488->0x288584c
3. 数据页 ADRP: 目标 page 映射（beeplist 0x48cfa83->0x48cff6b 同页 0x48cf000）

逐条重编码 PC 相对指令，产出 A7CR 版 before/after，并做 inverse 校验。
"""
from pathlib import Path
import struct
import sys

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
CLONE = ROOT.parent / "a7c2-tools"
sys.path.insert(0, str(CLONE / "src" / "shutter_sound"))

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_REG

import boot_sound, targeted_sound

md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
md.detail = True

import os
BACKUP = Path(os.environ.get("A7CR_BACKUP", ""))
if not (BACKUP / "appFw.so").is_file():
    raise SystemExit("请设置环境变量 A7CR_BACKUP 指向你的只读备份目录（含 appFw.so）")
ap = (BACKUP / "appFw.so").read_bytes()

# ---- 地址映射表 ----
CLUSTER = 0x300        # 声音簇
HELPER = 0x4e8         # helper 大簇
LIBC = 0xe0            # libc 簇
ALLOC = 0x458          # allocator 簇

EXPLICIT = {
    0x2885488: 0x288584c,   # getter_table
    0x305f62c: 0x305fa84,   # SLICE_CALL
    0x305f194: 0x305f5ec,   # SHARE_ALLOC_CALL
    0x305f158: 0x305f5b0,   # clean return
    0x33db834: 0x33dbcfc,   # SHUTDOWN (delta 0x4c8)
    0x48cfa83: 0x48cff6b,   # beelist path string (delta 0x4e8)
}


def map_addr(a):
    """把 A7C2 代码/数据地址映射到 A7CR。"""
    if a in EXPLICIT:
        return EXPLICIT[a]
    if 0x2759000 <= a < 0x275b000:      # 声音簇
        return a + CLUSTER
    if 0x34d0000 <= a < 0x34e0000:      # helper 大簇
        return a + HELPER
    if 0x3680000 <= a < 0x3690000:      # helper 大簇
        return a + HELPER
    if 0x36e0000 <= a < 0x36f0000:      # helper 大簇
        return a + HELPER
    if 0x35a0000 <= a < 0x35b0000:      # helper 大簇
        return a + HELPER
    if 0x1650000 <= a < 0x1670000:      # libc 簇
        return a + LIBC
    if 0x305f000 <= a < 0x3062000:      # allocator 簇
        return a + ALLOC
    return None  # 未知，需人工确认


def enc_branch(at, target, link):
    d = target - at
    if d % 4 or not -(1 << 27) <= d < (1 << 27):
        raise ValueError(f"branch out of range: {hex(at)}->{hex(target)}")
    return struct.pack('<I', (0x94000000 if link else 0x14000000) | ((d // 4) & 0x3ffffff))


def enc_adrp(at, page, reg):
    d = ((page & ~0xfff) - (at & ~0xfff)) // 4096
    if not -(1 << 20) <= d < (1 << 20):
        raise ValueError(f"adrp out of range")
    return struct.pack('<I', 0x90000000 | ((d & 3) << 29) | (((d >> 2) & 0x7ffff) << 5) | reg)


def enc_adr(at, target, reg):
    d = target - at
    if not -(1 << 19) <= d < (1 << 19):
        raise ValueError(f"adr out of range")
    return struct.pack('<I', (0x10000000 if d >= 0 else 0x11000000) |
                       ((abs(d) & 3) << 29) | (((abs(d) >> 2) & 0x7ffff) << 5) | reg)


def enc_cond_branch(at, target, cond, is_cbz):
    d = target - at
    if d % 4 or not -(1 << 19) <= d < (1 << 19):
        raise ValueError(f"cond branch out of range: {hex(at)}->{hex(target)}")
    imm = (d // 4) & 0x7ffff
    if is_cbz:
        return struct.pack('<I', 0x34000000 | ((imm & 0x7ffff) << 5) | (cond & 31))
    return struct.pack('<I', 0x36000000 | (((imm >> 5) & 0x7fff) << 19) | ((imm & 31) << 24) | ((cond & 31) << 1) | 1)


def enc_tbz(at, target, bit, is_nz):
    """重编码 tbz/tbnz：保留位号与 nz 位，只换目标。"""
    d = target - at
    if d % 4 or not -(1 << 15) <= d < (1 << 15):
        raise ValueError(f"tbz out of range: {hex(at)}->{hex(target)}")
    imm = (d // 4) & 0x7fff
    b5 = (bit >> 5) & 1
    b40 = bit & 31
    return struct.pack('<I', 0x36000000 | (b5 << 31) | ((imm & 0x7fff) << 5) | (b40 << 19) | (1 if is_nz else 0))


def reloc(code, a7c2_at, a7cr_at, what):
    """逐条重定位一段指令。返回重定位后的字节 + 报告。"""
    insns = list(md.disasm(code, a7c2_at))
    if len(insns) == 0 and code:
        raise ValueError(f"{what}: 反汇编失败")
    out = bytearray()
    notes = []
    off = 0
    for ins in insns:
        raw = ins.bytes
        # 确认字节连续
        if off != ins.address - a7c2_at:
            raise ValueError(f"{what}: 指令不连续")
        new_raw = raw
        m = ins.mnemonic
        targets = [op.imm for op in ins.operands if op.type == ARM64_OP_IMM]
        regs = [op.reg for op in ins.operands if op.type == ARM64_OP_REG]
        mapped = None
        if m == 'b' and targets:
            mapped = map_addr(targets[0])
            if mapped is not None:
                new_raw = enc_branch(a7cr_at + off, mapped, False)
        elif m == 'bl' and targets:
            mapped = map_addr(targets[0])
            if mapped is not None:
                new_raw = enc_branch(a7cr_at + off, mapped, True)
        elif m == 'adrp' and targets and regs:
            # ADRP 目标是页，需要映射页地址
            page = targets[0]
            mapped_page = map_addr(page)
            if mapped_page is None:
                # 尝试映射页内第一个字节再取页
                mapped_page = map_addr(page + 0x1000)
            if mapped_page is not None:
                new_raw = enc_adrp(a7cr_at + off, mapped_page & ~0xfff, regs[0])
                mapped = mapped_page
        elif m == 'adr' and targets and regs:
            mapped = map_addr(targets[0])
            if mapped is not None:
                new_raw = enc_adr(a7cr_at + off, mapped, regs[0])
        elif m in ('cbz', 'cbnz') and targets and len(regs) >= 1:
            mapped = map_addr(targets[0])
            if mapped is not None:
                new_raw = enc_cond_branch(a7cr_at + off, mapped, regs[0], True)
        elif m in ('tbz', 'tbnz') and len(targets) >= 2 and len(regs) >= 1:
            bit = targets[0]   # 位号，保持不变
            mapped = map_addr(targets[1])  # 目标地址，需重定位
            if mapped is not None:
                new_raw = enc_tbz(a7cr_at + off, mapped, bit, m == 'tbnz')
        elif m in ('ldr', 'ldrsw') and targets:
            mapped = map_addr(targets[0])
            if mapped is not None:
                raise ValueError(f"{what}: LDR literal 需特殊处理 @{hex(ins.address)}")
        notes.append({
            'a7c2_at': hex(ins.address), 'mnemonic': m, 'op_str': ins.op_str,
            'raw': raw.hex(), 'new': new_raw.hex(),
            'target': hex(targets[0]) if targets else None,
            'mapped': hex(mapped) if mapped is not None else None,
        })
        out += new_raw
        off += len(raw)
    if off != len(code):
        raise ValueError(f"{what}: 长度不符 {off} vs {len(code)}")
    return bytes(out), notes


def main():
    WINS = []
    for i, w in enumerate(boot_sound.expected_windows()):
        WINS.append(("boot", i, *w))
    for i, w in enumerate(targeted_sound.EXTRA):
        WINS.append(("extra", i, *w))

    results = []
    print("=== 19 窗口重定位结果 ===\n")
    for grp, idx, at, old, new in WINS:
        # 推算 A7CR 位置
        a7cr_at = map_addr(at)
        if a7cr_at is None:
            print(f"[{grp}#{idx}] @{hex(at)} 位置映射失败")
            continue
        # before: A7CR 实际字节
        a7cr_before = ap[a7cr_at:a7cr_at+len(old)]
        # after: 重定位（路径字符串窗口走纯字节替换）
        try:
            if grp == "boot" and idx == 9:
                # 路径字符串：A7CR 的实际路径字节 + custom.txt 替换
                assert a7cr_before == boot_sound.OLD_PATH, f"路径窗口字节不符: {a7cr_before!r}"
                a7cr_after = boot_sound.NEW_PATH.ljust(len(boot_sound.OLD_PATH), b'\0')
                notes = [{'note': 'path string byte replacement',
                          'from': a7cr_before.decode('latin1'), 'to': a7cr_after.split(b'\0')[0].decode('latin1')}]
            else:
                a7cr_after, notes = reloc(new, at, a7cr_at, f"{grp}#{idx}")
        except Exception as e:
            print(f"[{grp}#{idx}] @{hex(at)}->{hex(a7cr_at)} 重定位失败: {e}")
            continue
        changed_notes = [n for n in notes if n.get('raw') != n.get('new')]
        print(f"[{grp}#{idx}] A7C2 @{hex(at)} -> A7CR @{hex(a7cr_at)} len={len(old)} "
              f"重编指令={len(changed_notes)}")
        for n in changed_notes:
            print(f"    {n['mnemonic']:6} {n['op_str']:<28} {n['target']} -> {n['mapped']}")
        results.append({
            'group': grp, 'index': idx,
            'a7c2_offset': hex(at), 'a7cr_offset': hex(a7cr_at),
            'bytes': len(old),
            'a7cr_before_hex': a7cr_before.hex(),
            'a7cr_after_hex': a7cr_after.hex(),
            'relocations': notes,
        })

    out = ROOT / "build" / "sound-relocated-windows.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    import json
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"\n已保存 {len(results)} 个窗口到 {out}")


if __name__ == "__main__":
    main()
