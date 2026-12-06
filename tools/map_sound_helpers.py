#!/usr/bin/env python3
"""建立 helper 函数地址映射：对比 A7C2 before 指令的 bl 目标
与 A7CR 相同代码位置（at+delta）的 bl 目标。before 在两台机器同构，
所以调用点是对应的，只是目标地址不同。

例如 A7C2 @0x2759b58 bl 0x36e9310，对应 A7CR @0x2759b58+0x300 bl 0x36e97f8
=> 映射 0x36e9310 -> 0x36e97f8
"""
from pathlib import Path
import sys

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
CLONE = ROOT.parent / "a7c2-tools"
sys.path.insert(0, str(CLONE / "src" / "shutter_sound"))

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64 import ARM64_OP_IMM

import boot_sound, targeted_sound

md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
md.detail = True

import os
BACKUP = Path(os.environ.get("A7CR_BACKUP", ""))
if not (BACKUP / "appFw.so").is_file():
    raise SystemExit("请设置环境变量 A7CR_BACKUP 指向你的只读备份目录（含 appFw.so）")
ap = (BACKUP / "appFw.so").read_bytes()

# 声音簇 delta
CLUSTER_DELTA = 0x300

WINS = []
for i, w in enumerate(boot_sound.expected_windows()):
    WINS.append(("boot", i, *w))
for i, w in enumerate(targeted_sound.EXTRA):
    WINS.append(("extra", i, *w))


def bl_targets(code, at):
    out = []
    try:
        insns = list(md.disasm(code, at))
    except Exception:
        return out
    for ins in insns:
        if ins.mnemonic == "bl":
            tgts = [op.imm for op in ins.operands if op.type == ARM64_OP_IMM]
            if tgts:
                out.append((ins.address, tgts[0]))
    return out


def main():
    mapping = {}  # a7c2 target -> set of a7cr targets
    print("=== 通过 before 调用点建立 helper 映射 ===\n")
    for grp, idx, at, old, new in WINS:
        # 只处理声音簇内的窗口（delta=0x300）
        if not (0x2759000 <= at < 0x275b000):
            continue
        a2_targets = bl_targets(old, at)  # A7C2 before 的 bl 目标（用 A7C2 地址反汇编）
        a7cr_at = at + CLUSTER_DELTA
        # A7CR 对应位置的原始字节
        a7cr_bytes = ap[a7cr_at:a7cr_at+len(old)]
        cr_targets = bl_targets(a7cr_bytes, a7cr_at)
        if len(a2_targets) != len(cr_targets):
            print(f"[{grp}#{idx}] @{hex(at)} bl 数量不同: a7c2={len(a2_targets)} a7cr={len(cr_targets)}")
            continue
        for (a2_ins_at, a2_t), (cr_ins_at, cr_t) in zip(a2_targets, cr_targets):
            print(f"  A7C2 @{hex(a2_ins_at)} bl -> {hex(a2_t)}   =>   A7CR @{hex(cr_ins_at)} bl -> {hex(cr_t)}")
            mapping.setdefault(a2_t, set()).add(cr_t)

    print("\n=== 汇总 helper 映射 ===\n")
    for a2_t, cr_set in sorted(mapping.items()):
        print(f"  {hex(a2_t)} -> {[hex(x) for x in sorted(cr_set)]}"
              f"  {'一致' if len(cr_set)==1 else '冲突!'}")


if __name__ == "__main__":
    main()
