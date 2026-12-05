#!/usr/bin/env python3
"""A7CR FL2/FL3 一键安装总控（Windows）。

把整套流程串成一个交互式入口，逐步确认，任何一步失败立即中断：
  0. 环境自检（Python 依赖 + 上游目录 + 离线产物）
  1. 只读验证服务模式链路（verify_service_readonly）
  2. 完整只读备份（backup_readonly）
  3. 只读 worker 预检（preflight_readonly）
  4. 实际写入（install_fl23，不可逆）

用法：
    python oneclick.py

每一步之间会停下来让你确认。前三步只读、零风险；第 4 步不可逆。
"""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOOLS = ROOT / "tools"
CLONE = ROOT.parent / "a7c2-tools"
REF = ROOT.parent / "a7cr-creative-look-tools"

REQUIRED_PACKAGES = ["usb", "usb.core", "libusb_package", "Cryptodome", "elftools", "unicorn", "ziglang"]


def cprint(msg: str, color: str = ""):
    code = {"r": "\033[31m", "g": "\033[32m", "y": "\033[33m", "b": "\033[36m"}.get(color, "")
    reset = "\033[0m" if code else ""
    print(f"{code}{msg}{reset}", flush=True)


def ask(prompt: str) -> bool:
    """逐步确认：返回 True 表示继续。"""
    while True:
        ans = input(f"{prompt} [y/n] ").strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        print("  请输入 y 或 n")


def check_packages() -> list[str]:
    missing = []
    for pkg in REQUIRED_PACKAGES:
        try:
            __import__(pkg)
        except Exception:
            missing.append(pkg)
    return missing


def check_dirs() -> list[str]:
    problems = []
    if not CLONE.is_dir():
        problems.append(f"缺少上游目录 {CLONE}（请 git clone QAQLeonard/a7c2-tools）")
    elif not (CLONE / "src" / "fl23" / "transport.py").is_file():
        problems.append(f"{CLONE} 里找不到 src/fl23/transport.py")
    if not REF.is_dir():
        problems.append(f"缺少上游目录 {REF}（请 git clone injectiver/a7cr-creative-look-tools）")
    return problems


def check_offline_artifacts() -> list[str]:
    """检查写入所需的离线产物是否已生成（worker）。
    candidate CP 单元在第 2.5 步由 build_candidate_cp 从备份生成，不在此检查。"""
    problems = []
    workers_json = REF / "private" / "native-workers" / "workers.private.json"
    if not workers_json.is_file():
        problems.append("未生成 worker（缺 private/native-workers/workers.private.json）")
    return problems


def run_script(script: str, *args) -> int:
    cmd = [sys.executable, str(TOOLS / script), *[str(a) for a in args]]
    cprint(f"\n$ {' '.join(cmd)}", "b")
    return subprocess.call(cmd)


def stage_verify():
    cprint("\n【第 1 步】只读验证服务模式链路", "y")
    cprint("  - 确认相机已开机、USB 模式 = 影像传输/MSC、已连电脑", "")
    cprint("  - 确认 054C:0E86 和 054C:0336 都已装 WinUSB/libusbK 驱动", "")
    if not ask("  是否现在执行只读验证？"):
        return True
    return run_script("verify_service_readonly.py") == 0


def stage_backup(serial: str) -> tuple[bool, Path]:
    cprint("\n【第 2 步】完整只读备份", "y")
    ws = ROOT / "backups" / f"body-{serial}"
    cp = ROOT / "backups" / f"body-{serial}-copy"
    if ws.is_dir() or cp.is_dir():
        cprint(f"  检测到已有备份目录 {ws.name}，跳过备份（如需重做请手动删除后重跑）", "r")
        return True, ws
    if not ask(f"  是否现在做完整备份？（产出 {ws.name}）"):
        return True, ws
    rc = run_script("backup_readonly.py", "--workspace", ws, "--backup-copy", cp)
    return rc == 0, ws


def stage_preflight():
    cprint("\n【第 3 步】只读 worker 预检", "y")
    cprint("  - 确认离线 worker 已生成（private/native-workers/）", "")
    if not ask("  是否现在执行 worker 预检？"):
        return True
    return run_script("preflight_readonly.py") == 0


def stage_build_cp(backup_dir: Path):
    """从真机备份 + A1 II 供体合并出 candidate CP 单元（离线，零相机写入）。"""
    cprint("\n【第 2.5 步】生成 candidate CP 单元", "y")
    need = []
    for name in ("candidate-unit-02a40001.bin", "candidate-unit-02a4000d.bin"):
        if not (ROOT / "build" / name).is_file():
            need.append(name)
    if not need:
        cprint("  ✓ candidate CP 单元已存在，跳过", "g")
        return True
    cprint(f"  缺少 {', '.join(need)}，将从真机备份 + A1 II 供体合并生成。", "")
    if not ask("  是否现在生成？"):
        cprint("  未生成，后续写入将失败。", "r")
        return False
    rc = run_script("build_candidate_cp.py", "--backup", backup_dir)
    return rc == 0


def stage_install(backup_dir: Path):
    cprint("\n【第 4 步】实际写入（不可逆）", "r")
    cprint("  ⚠️ 写入会真实改写相机 /usr/lib/appFw.so 和 /cp/cpapp-b.bin", "r")
    cprint("  ⚠️ 失败可能导致相机变砖，风险自负", "r")
    cprint("  ⚠️ 执行前必须：固件 2.01、电池≥50%（建议接 AC 电源）、已完成备份", "r")
    if not ask("  你确认要执行写入吗？"):
        cprint("  已取消写入。", "y")
        return True
    if not ask("  再次确认：写入过程中绝不碰相机、绝不拔线、绝不关机。确认继续？"):
        cprint("  已取消写入。", "y")
        return True
    battery = input("  请输入当前电池百分比（50-100）：").strip()
    try:
        battery_int = int(battery)
    except ValueError:
        cprint("  无效输入，取消写入。", "r")
        return False
    rc = run_script("install_fl23.py", "--battery-percent", battery_int, "--backup", backup_dir)
    if rc == 0:
        cprint("\n" + "=" * 60, "g")
        cprint("安装完成！接下来：拔USB → 关机 → 取电池≥60秒 → 装回开机。", "g")
        cprint("开机后重设 FL2/FL3，检查 Fade=+1，实拍验收。", "g")
        cprint("=" * 60, "g")
    return rc == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.parse_args()

    cprint("=" * 60, "b")
    cprint("A7CR FL2/FL3 创意风格解锁 — 一键安装总控（Windows）", "b")
    cprint("=" * 60, "b")

    # 0. 环境自检
    cprint("\n【第 0 步】环境自检", "y")
    missing_pkgs = check_packages()
    if missing_pkgs:
        cprint("  缺少 Python 依赖：" + ", ".join(missing_pkgs), "r")
        cprint("  请运行：pip install pyusb libusb-package pycryptodomex pyelftools unicorn ziglang", "r")
        sys.exit(2)
    cprint("  ✓ Python 依赖齐全", "g")

    dir_problems = check_dirs()
    if dir_problems:
        cprint("  目录结构问题：", "r")
        for p in dir_problems:
            cprint(f"    - {p}", "r")
        cprint("  请按 docs/SETUP.md 先获取上游代码并并列放置。", "r")
        sys.exit(2)
    cprint("  ✓ 上游目录就绪", "g")

    artifact_problems = check_offline_artifacts()
    if artifact_problems:
        cprint("  缺少离线产物：", "r")
        for p in artifact_problems:
            cprint(f"    - {p}", "r")
        cprint("  这些产物需从官方固件生成，无法一键下载（版权原因）。", "r")
        cprint("  请按 docs/SETUP.md「四、生成离线产物」完成以下三步：", "y")
        cprint("    1) 解包官方固件（A7CR 2.01 + A1 II 4.00）得到 private/components/", "")
        cprint("    2) 离线推导补丁：cd a7cr-creative-look-tools && python offline/build_fl23_candidate.py && python offline/color_plan.py", "")
        cprint("    3) 构建 worker：python offline/build_native_workers.py && python offline/check_native_workers.py", "")
        cprint("  （步骤 2 的 candidate CP 单元需拷到本仓库 build/ 目录）", "")
        sys.exit(2)
    cprint("  ✓ 离线产物就绪", "g")

    # 机身序列号（用于备份目录命名）
    serial = input("\n请输入你的相机 USB 序列号（可选，用于备份目录命名，留空则自动识别）：").strip()

    # 1-4 步
    if not stage_verify():
        cprint("只读验证失败，请排查后重试。", "r")
        sys.exit(2)

    ok, backup_dir = stage_backup(serial or "auto")
    if not ok:
        cprint("备份失败，请排查后重试。", "r")
        sys.exit(2)

    if not stage_build_cp(backup_dir):
        cprint("candidate CP 单元生成失败，请排查后重试。", "r")
        sys.exit(2)

    if not stage_preflight():
        cprint("预检失败，请排查后重试。", "r")
        sys.exit(2)

    if not stage_install(backup_dir):
        cprint("写入未完成或失败，请保留连接、检查当前状态，不要重复操作。", "r")
        sys.exit(2)

    cprint("\n全部完成！", "g")


if __name__ == "__main__":
    main()
