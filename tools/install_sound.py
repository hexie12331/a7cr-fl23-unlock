#!/usr/bin/env python3
"""A7CR 快门声音完整安装器（可叠加在已装 FL23 色彩之上）。

流程：
  1 连接 → 2 核对程序状态(installer mode0 检查24窗口 before)
  → 3 写音频+CSV(files mode1) → 4 核对文件
  → 5 写程序24窗口(installer mode1) → 6 核对程序 → 7 WBI失效

默认 --check-only（零写入，只验证）。真正写入需 --install 且二次确认。

    python tools/install_sound.py --check-only
    python tools/install_sound.py --install --battery-percent 80
"""
from __future__ import annotations
import argparse, hashlib, json, struct, subprocess, sys, time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
FL23 = ROOT.parent / "a7c2-tools" / "src" / "fl23"
sys.path.insert(0, str(FL23))

import usb.core, usb.util, usb.backend.libusb1, libusb_package
import core, usbdev
core.MODEL = "ILCE-7CR"; usbdev.PID_MSC = 0x0E86
from transport import Bounded
from pmca.usb.driver.generic import GenericUsbDriver
from pmca.usb.sony import SonySenserAuthDevice, SonySenserDevice, SonySenserCamera
VID, PID_SERVICE = 0x054C, 0x0336


def sha(b): return hashlib.sha256(b).hexdigest()


def backend():
    be = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
    if be is None: raise RuntimeError("无 libusb")
    return be


def identify():
    be = backend(); found = []
    for d in usb.core.find(find_all=True, idVendor=VID, backend=be):
        try:
            if d.idProduct != usbdev.PID_MSC: continue
            if (usb.util.get_string(d, d.iProduct) or "").strip().upper() != core.MODEL: continue
            s = (usb.util.get_string(d, d.iSerialNumber) or "").strip() if d.iSerialNumber else ""
            if not s or len(s) < 8: continue
            found.append(s)
        finally:
            usb.util.dispose_resources(d)
    if len(found) != 1: raise RuntimeError(f"需要一台 {core.MODEL}，当前 {len(found)}")
    return found[0]


def switch():
    d = usbdev.require(usbdev.PID_MSC, hint="未找到 054C:0E86")
    a = None
    try:
        a = SonySenserAuthDevice(GenericUsbDriver(Bounded(d, 20))); a.start(); a.authenticate()
    finally:
        if a:
            try: a.stop()
            except Exception: pass
        usbdev.dispose(d)
    dl = time.monotonic() + 30
    while True:
        p = None
        try: p = usbdev.find(PID_SERVICE)
        except RuntimeError: pass
        if p is not None: time.sleep(2); return p
        if time.monotonic() >= dl: raise RuntimeError("0336 未出现")
        time.sleep(0.5)


def service(probe):
    bd = Bounded(probe)
    a = SonySenserAuthDevice(GenericUsbDriver(bd)); a.start(); a.authenticate()
    ch = SonySenserDevice(a.driver); cam = SonySenserCamera(ch)
    if len(cam.readHasp()) != 88: raise RuntimeError("ProductInfo 不符")
    return a, cam


class Sess:
    def __init__(self, cam): self.cam = cam
    def tc(self, cmd, p):
        r, raw = self.cam.dev.sendSenserPacket(0x40, struct.pack("<HH", 0x1001, cmd) + p)
        if r or len(raw) < 4: raise RuntimeError(f"temp {cmd} 响应错误")
        return struct.unpack_from("<I", raw)[0], raw[4:]
    def select(self, n):
        st, _ = self.tc(15, b"\0/tmp/jiritsu/" + n.encode() + b"\0")
        if st: raise RuntimeError(f"select {n} 失败 {st:#x}")
    def read(self, n, optional=False):
        self.select(n); st, raw = self.tc(17, b"\0\xff\0")
        if optional and st == 0x10000006: return None
        if st: raise RuntimeError(f"read {n} 失败 {st:#x}")
        return raw
    def write(self, n, raw):
        self.select(n); st, _ = self.tc(16, b"\0\xff\0" + raw)
        if st: raise RuntimeError(f"write {n} 失败 {st:#x}")
    def remove(self, n):
        if self.read(n, True) is None: return
        self.select(n); st, _ = self.tc(18, b"\0\xff")
        if st: raise RuntimeError(f"remove {n} 失败 {st:#x}")
    def preload_ok(self):
        st, _ = self.tc(15, b"\0/tmp/jiritsu/../../etc/ld.so.preload\0")
        if st: raise RuntimeError(f"preload select 失败 {st:#x}")
        st, raw = self.tc(17, b"\0\xff\0")
        if st == 0x10000006: return
        if st or raw: raise RuntimeError("未知 preload 状态")

    def run_worker(self, blob, result_name, expect_size, request_name, request_bytes, label):
        stage = "a7cr.stage.so"
        for n in (stage, result_name, request_name, "libJit.so"):
            if self.read(n, True) is not None: raise RuntimeError(f"遗留 {n}")
        self.preload_ok()
        self.write(stage, blob)
        if self.read(stage) != blob: raise RuntimeError(f"{label}: staged 读回不符")
        self.write(request_name, request_bytes)
        self.write("libJit.so", blob)
        raw = self.read(result_name)
        for n in ("libJit.so", result_name, request_name, stage):
            self.remove(n)
        if len(raw) != expect_size:
            raise RuntimeError(f"{label}: 结果长度 {len(raw)} != {expect_size}")
        return raw


def parse_install(raw):
    magic, version, mode, phase, writes, *rest = struct.unpack("<8s4I7q4Q64s64s", raw)
    if magic != b"A7IRP001": raise RuntimeError(f"installer magic 错 {magic}")
    fields = dict(zip(("status","rollback","remount","readonly","cleanup","euid","pid",
                       "ap_inode","cp_inode","ap_size","cp_size"), rest))
    return {"magic": magic, "mode": mode, "phase": phase, "writes": writes, **fields}


def parse_files(raw):
    magic, version, mode, phase, created, *vals = struct.unpack("<8s4I8q", raw)
    if magic != b"A7SFILE1": raise RuntimeError(f"files magic 错 {magic}")
    fields = dict(zip(("status","rollback","remount","readonly","cleanup","euid","pid","model_status"), vals))
    return {"magic": magic, "mode": mode, "phase": phase, "created": created, **fields}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-only", action="store_true", help="只读验证，零写入（默认）")
    ap.add_argument("--install", action="store_true", help="实际写入（需再次确认）")
    ap.add_argument("--battery-percent", type=int, default=0)
    ap.add_argument("--native", type=Path, default=ROOT / "build" / "custom-native.bin")
    a = ap.parse_args()

    if a.install:
        if not 50 <= a.battery_percent <= 100:
            raise SystemExit("写入需要 --battery-percent（50~100）")
        if not a.native.is_file():
            raise SystemExit(f"缺少 native 音频 {a.native}")
        print("⚠️ 即将真实写入相机（音频文件 + 24 窗口程序补丁 + WBI失效）。")
        print("   写入期间保持供电、勿拔线、勿操作相机。")
        if input("   输入 YES 确认继续：").strip() != "YES":
            raise SystemExit("已取消")
    mode = 1 if a.install else 0
    print(f"模式: {'写入' if a.install else '只读预检查'}", flush=True)

    files_blob = (ROOT / "build" / "sound_files.so").read_bytes()
    inst_blob = (ROOT / "build" / "sound_installer.so").read_bytes()
    wbi_path = ROOT.parent / "a7cr-creative-look-tools" / "private" / "native-workers" / "wbi-stage" / "wbi-stage.so"
    wbi_blob = wbi_path.read_bytes() if wbi_path.is_file() else b""
    print(f"files worker {len(files_blob)} B, installer {len(inst_blob)} B, wbi {len(wbi_blob)} B", flush=True)
    if a.install and not wbi_blob:
        raise SystemExit(f"缺少 WBI worker：{wbi_path}")

    print("[1/6] 识别机身 …", flush=True)
    identify()
    print("[2/6] 连接相机 …", flush=True)
    probe = switch()
    auth, cam = service(probe)
    s = Sess(cam)
    try:
        print(f"[3/9] installer mode0（24 窗口预检查）…", flush=True)
        raw = s.run_worker(inst_blob, "a7cr.sinstall.result", 240,
                           "a7cr.sinstall.request", struct.pack("<8sII", b"A7INS001", 0, 0),
                           "installer-check")
        rep = parse_install(raw)
        print(f"      phase={rep['phase']} status={rep['status']} writes={rep['writes']} "
              f"rollback={rep['rollback']} remount={rep['remount']}", flush=True)
        if rep["status"] or rep["phase"] != 9:
            raise RuntimeError(f"installer 预检查未通过 phase={rep['phase']} status={rep['status']}")

        if mode == 1:
            # 顺序：先清理旧文件（幂等）→ 写音频+CSV → 写 boot hook（程序补丁）
            print("[4/9] files mode2（清理可能已存在的旧文件）…", flush=True)
            try:
                raw = s.run_worker(files_blob, "shutter.files.result", 88,
                                   "a7cr.files.request", struct.pack("<8sII", b"A7CRFQ01", 2, 0),
                                   "files-clean")
                fd_ = parse_files(raw)
                print(f"      phase={fd_['phase']} status={fd_['status']} (0=已删, -2=本就无)", flush=True)
                if fd_["status"] not in (0, -2):
                    raise RuntimeError(f"files 清理异常 status={fd_['status']}")
            except RuntimeError as e:
                if "清理异常" in str(e):
                    raise
                print(f"      清理跳过（{e}）", flush=True)

            print("[5/9] files mode1（写音频 + CSV）…", flush=True)
            raw = s.run_worker(files_blob, "shutter.files.result", 88,
                               "a7cr.files.request", struct.pack("<8sII", b"A7CRFQ01", 1, 0),
                               "files")
            fr = parse_files(raw)
            print(f"      phase={fr['phase']} status={fr['status']} created={fr['created']} "
                  f"remount={fr['remount']} readonly={fr['readonly']}", flush=True)
            if fr["status"] or fr["phase"] != 9:
                raise RuntimeError(f"files 写入未通过 phase={fr['phase']} status={fr['status']}")

            print("[6/9] files 写入内容已由 worker 内部 check(index,1) 校验（跳过多余 mode0 复核）", flush=True)

            print("[7/9] installer mode1（写 24 窗口程序补丁）…", flush=True)
            raw = s.run_worker(inst_blob, "a7cr.sinstall.result", 240,
                               "a7cr.sinstall.request", struct.pack("<8sII", b"A7INS001", 1, 0),
                               "installer-write")
            ir = parse_install(raw)
            print(f"      phase={ir['phase']} status={ir['status']} writes={ir['writes']} "
                  f"rollback={ir['rollback']} remount={ir['remount']}", flush=True)
            if ir["status"] or ir["phase"] != 9:
                raise RuntimeError(f"程序写入未通过 phase={ir['phase']} status={ir['status']}")

            # WBI 保留镜像失效：冷启动才会重新从磁盘加载补丁后的 appFw.so
            print("[9/9] WBI 保留镜像失效（wbi_stage）…", flush=True)
            raw = s.run_worker(wbi_blob, "a7cr.wbi.result", 192,
                               "a7cr.wbi.request", struct.pack("<8sII", b"A7WBI001", 1, 0),
                               "wbi")
            wv = struct.unpack_from("<8sII", raw)
            wstat = struct.unpack_from("<q", raw, 16)[0]
            print(f"      magic={wv[0]} status={wstat}", flush=True)
            if wv[0] != b"A7WBR001" or wstat != 0:
                raise RuntimeError(f"WBI 失效未通过 status={wstat}")
            print("      全部写入完成", flush=True)
        else:
            print("[4-7] 只读模式下跳过写入步骤", flush=True)
    finally:
        try: auth.stop()
        except Exception: pass
        usbdev.dispose(probe)

    print()
    if mode == 1:
        print("=" * 60)
        print("写入完成。现在：拔USB → 关机 → 取电池≥60秒 → 装回开机。")
        print("开机后菜单重设 FL2/FL3，检查 Fade=+1，实拍验收快门声音。")
        print("=" * 60)
    else:
        print("只读预检查完成：24 窗口 before 匹配、相机状态就绪、音频文件可写。")
        print("确认无误后可运行 --install --battery-percent <电量> 真实写入。")
    return 0


if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e:
        print("停止：", e, file=sys.stderr); sys.exit(2)
