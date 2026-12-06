#!/usr/bin/env python3
"""通用只读/写入 worker 执行器。

把指定 worker .so 上传到 A7CR（JIRITSU 临时文件）、执行、读回结果、清理。
worker 通过写 /tmp/jiritsu/<result_name> 输出。

    python tools/run_worker.py --worker build/mounts_worker.so \
        --result shutter.mounts.result --size 32792 --out build/mounts.result.bin
"""
from __future__ import annotations
import argparse, hashlib, struct, sys, time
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
    def check_preload(self):
        st, _ = self.tc(15, b"\0/tmp/jiritsu/../../etc/ld.so.preload\0")
        if st: raise RuntimeError(f"preload select 失败 {st:#x}")
        st, raw = self.tc(17, b"\0\xff\0")
        if st == 0x10000006: return
        if st or raw: raise RuntimeError("未知 preload 状态")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", type=Path, required=True)
    ap.add_argument("--result", required=True, help="worker 输出的结果文件名（/tmp/jiritsu/ 下）")
    ap.add_argument("--size", type=int, default=0, help="期望结果字节数（0=不校验）")
    ap.add_argument("--out", type=Path, help="存盘路径")
    ap.add_argument("--request-magic", default="A7WRK001", help="请求 magic（8字节）")
    ap.add_argument("--request-name", default="a7cr.req", help="请求文件名（/tmp/jiritsu/ 下）")
    ap.add_argument("--no-exec", action="store_true", help="只上传并读回校验，不执行")
    a = ap.parse_args()

    blob = a.worker.read_bytes()
    print(f"worker: {len(blob)} B sha {sha(blob)[:16]}…", flush=True)
    print("[1/4] 识别机身 …", flush=True)
    identify()
    print("[2/4] 切服务模式 …", flush=True)
    probe = switch()
    print("[3/4] 打开服务通道 …", flush=True)
    auth, cam = service(probe)
    s = Sess(cam)
    try:
        print("[4/4] 上传并执行 …", flush=True)
        stage, req = "a7cr.stage.so", a.request_name
        for n in (stage, a.result, req, "libJit.so"):
            if s.read(n, True) is not None: raise RuntimeError(f"遗留 {n}")
        s.check_preload()
        s.write(stage, blob)
        got = s.read(stage)
        if got != blob:
            raise RuntimeError(f"staged 读回不符（{len(got)} vs {len(blob)}）")
        print(f"      上传并读回校验通过：{len(blob)} B", flush=True)
        if a.no_exec:
            s.remove(stage)
            print("      --no-exec：跳过执行", flush=True)
            return 0
        s.write(req, struct.pack("<8sII", a.request_magic.encode()[:8].ljust(8, b"\0"), 0, 0))
        s.write("libJit.so", blob)
        raw = s.read(a.result)
        for n in ("libJit.so", a.result, req, stage):
            s.remove(n)
    finally:
        try: auth.stop()
        except Exception: pass
        usbdev.dispose(probe)

    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True); a.out.write_bytes(raw)
    print(f"\n结果 {len(raw)} B", flush=True)
    if a.size and len(raw) != a.size:
        print(f"⚠️ 长度不符（期望 {a.size}）"); return 1
    # 简单头部打印
    print("magic:", raw[:8], "status(offset16):", struct.unpack_from("<q", raw, 16)[0] if len(raw) >= 24 else "?")
    return 0


if __name__ == "__main__":
    try: sys.exit(main())
    except Exception as e:
        print("停止：", e, file=sys.stderr); sys.exit(2)
