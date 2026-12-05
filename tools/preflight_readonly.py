#!/usr/bin/env python3
"""Windows read-only native preflight for ILCE-7CR: run the check-only workers.

Uploads and executes ONLY the two read-only workers (program_check mode=0 and
wbi_check mode=0) on the camera. These workers verify current state WITHOUT
writing firmware, settings, or WBI. This proves the upload->execute->readback
transport chain works on Windows before any mutating stage is attempted.

    python tools/preflight_readonly.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLONE = ROOT.parent / "a7c2-tools"
FL23 = CLONE / "src" / "fl23"
REF = ROOT.parent / "a7cr-creative-look-tools"

sys.path.insert(0, str(FL23))

import usb.core  # noqa: E402
import usb.util  # noqa: E402
import usb.backend.libusb1  # noqa: E402
import libusb_package  # noqa: E402

import core  # noqa: E402
import usbdev  # noqa: E402

core.MODEL = "ILCE-7CR"
usbdev.PID_MSC = 0x0E86

from transport import Bounded  # noqa: E402
from pmca.usb.driver.generic import GenericUsbDriver  # noqa: E402
from pmca.usb.sony import SonySenserAuthDevice, SonySenserDevice, SonySenserCamera  # noqa: E402

VID = 0x054C
PID_SERVICE = 0x0336


def decode_program(raw):
    if len(raw) != 240:
        raise RuntimeError(f"program report 长度 {len(raw)} != 240")
    v = struct.unpack("<8s4I7q4Q64s64s", raw)
    return {"magic": v[0].decode("latin1"), "version": v[1], "mode": v[2],
            "phase": v[3], "writes": v[4], "status": v[5], "rollback": v[6],
            "remount": v[7], "readonly": v[8], "cleanup": v[9], "euid": v[10]}


def decode_wbi(raw):
    if len(raw) != 192:
        raise RuntimeError(f"wbi report 长度 {len(raw)} != 192")
    v = struct.unpack("<8sII9q16s16s32s32sII", raw)
    return {"magic": v[0].decode("latin1"), "version": v[1], "mode": v[2],
            "status": v[3], "cleanup": v[4], "euid": v[5],
            "image_mode": v[12].rstrip(b"\0").decode("ascii", "replace"),
            "image_dev": v[14].rstrip(b"\0").decode("ascii", "replace")}


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def backend():
    be = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
    if be is None:
        raise RuntimeError("找不到 libusb 运行库")
    return be


def identify_by_descriptor():
    be = backend()
    found = []
    for dev in usb.core.find(find_all=True, idVendor=VID, backend=be):
        try:
            if dev.idProduct != usbdev.PID_MSC:
                continue
            product = usb.util.get_string(dev, dev.iProduct).strip() if dev.iProduct else ""
            if product.upper() != core.MODEL:
                continue
            serial = usb.util.get_string(dev, dev.iSerialNumber).strip() if dev.iSerialNumber else ""
            if not serial or len(serial) < 8:
                continue
            found.append({"product": product, "serial": serial,
                          "serial_sha256": sha(serial.encode())})
        finally:
            usb.util.dispose_resources(dev)
    if len(found) != 1:
        raise RuntimeError(f"需要且只能识别到一台 {core.MODEL} MSC 相机，当前 {len(found)} 台")
    return found[0]


def auth_and_switch():
    dev = usbdev.require(usbdev.PID_MSC, hint="没有找到 054C:0E86")
    auth = None
    try:
        auth = SonySenserAuthDevice(GenericUsbDriver(Bounded(dev, 20)))
        auth.start()
        auth.authenticate()
    finally:
        if auth is not None:
            try:
                auth.stop()
            except Exception:
                pass
        usbdev.dispose(dev)
    deadline = time.monotonic() + 30
    while True:
        probe = None
        try:
            probe = usbdev.find(PID_SERVICE)
        except RuntimeError:
            pass
        if probe is not None:
            time.sleep(2)
            return probe
        if time.monotonic() >= deadline:
            raise RuntimeError("服务身份 0336 未出现")
        time.sleep(0.5)


def open_service(probe):
    bd = Bounded(probe)
    auth = SonySenserAuthDevice(GenericUsbDriver(bd))
    auth.start()
    auth.authenticate()
    channel = SonySenserDevice(auth.driver)
    camera = SonySenserCamera(channel)
    if len(camera.readHasp()) != 88:
        raise RuntimeError("ProductInfo 响应不符")
    return auth, camera


class WorkerSession:
    def __init__(self, camera):
        self.camera = camera
        self.healthy = True

    def temp_command(self, command, payload):
        result, raw = self.camera.dev.sendSenserPacket(
            0x40, struct.pack("<HH", 0x1001, command) + payload)
        if result or len(raw) < 4:
            self.healthy = False
            raise RuntimeError(f"temp_command {command} 响应格式错误")
        status = struct.unpack_from("<I", raw)[0]
        return status, raw[4:]

    def select_temp(self, name):
        status, _ = self.temp_command(15, b"\0/tmp/jiritsu/" + name.encode() + b"\0")
        if status:
            self.healthy = False
            raise RuntimeError(f"select_temp {name} 失败 status={status:#x}")

    def read_temp(self, name, optional=False):
        self.select_temp(name)
        status, raw = self.temp_command(17, b"\0\xff\0")
        if optional and status == 0x10000006:
            return None
        if status:
            self.healthy = False
            raise RuntimeError(f"read_temp {name} 失败 status={status:#x}")
        return raw

    def write_temp(self, name, raw):
        self.select_temp(name)
        status, _ = self.temp_command(16, b"\0\xff\0" + raw)
        if status:
            self.healthy = False
            raise RuntimeError(f"write_temp {name} 失败 status={status:#x}")

    def remove_temp(self, name):
        if self.read_temp(name, True) is None:
            return
        self.select_temp(name)
        status, _ = self.temp_command(18, b"\0\xff")
        if status:
            self.healthy = False
            raise RuntimeError(f"remove_temp {name} 失败 status={status:#x}")

    def check_preload(self):
        status, _ = self.temp_command(15, b"\0/tmp/jiritsu/../../etc/ld.so.preload\0")
        if status:
            self.healthy = False
            raise RuntimeError(f"preload 检查选择失败 status={status:#x}")
        status, raw = self.temp_command(17, b"\0\xff\0")
        if status == 0x10000006:
            return
        if status or raw:
            self.healthy = False
            raise RuntimeError("存在未知的 ld.so.preload 状态，需人工检查")


def invoke_check(session, kind, blob):
    """Upload a check-only worker, execute it, read back its report, clean up."""
    is_wbi = kind == "wbi_check"
    request = "a7cr.wbi.request" if is_wbi else "a7cr.install.request"
    result = "a7cr.wbi.result" if is_wbi else "a7cr.install.result"
    magic = b"A7WBI001" if is_wbi else b"A7INS001"
    stage = "a7cr.stage.so"
    req_bytes = struct.pack("<8sII", magic, 0, 0)  # mode=0 (check only)

    # Precondition: no leftover native state
    for name in (stage, request, result, "libJit.so"):
        if session.read_temp(name, True) is not None:
            raise RuntimeError(f"相机上存在遗留临时文件 {name}，需先检查")
    session.check_preload()

    # Stage worker + request
    session.write_temp(stage, blob)
    if session.read_temp(stage) != blob:
        raise RuntimeError("staged worker 读回不一致")
    session.write_temp(request, req_bytes)

    # Invoke by writing libJit.so (triggers loader to execute the worker)
    session.write_temp("libJit.so", blob)

    # Read back the result
    raw = session.read_temp(result)

    # Clean up in reverse order
    for name in ("libJit.so", result, request, stage):
        session.remove_temp(name)

    return raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.parse_args()

    workers = json.loads((REF / "private/native-workers/workers.private.json").read_text(encoding="utf-8"))
    assert workers["native_simulation_passed"], "worker 模拟未通过，拒绝真机执行"

    print("[1/4] 识别机身 …", flush=True)
    ident = identify_by_descriptor()
    print(f"      model={ident['product']} serial_sha256={ident['serial_sha256'][:16]}…", flush=True)

    print("[2/4] 认证并切换到服务模式 …", flush=True)
    probe = auth_and_switch()

    print("[3/4] 打开服务通道 …", flush=True)
    auth, camera = open_service(probe)
    session = WorkerSession(camera)
    try:
        print("[4/4] 上传并执行只读 worker（零固件写入）…", flush=True)
        results = {}
        for kind in ("program_check", "wbi_check"):
            spec = workers["workers"][kind]
            blob = (REF / spec["file"]).read_bytes()
            if len(blob) != spec["bytes"] or sha(blob) != spec["sha256"]:
                raise RuntimeError(f"worker {kind} 文件不符")
            print(f"      执行 {kind} (mode=0) …", flush=True)
            raw = invoke_check(session, kind, blob)
            out = ROOT / "build" / f"{kind}.result.bin"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(raw)
            if kind == "program_check":
                dec = decode_program(raw)
            else:
                dec = decode_wbi(raw)
            results[kind] = {"bytes": len(raw), "sha256": sha(raw),
                             "decoded": dec, "saved": str(out)}
            print(f"      {kind} 返回 {len(raw)} B  status={dec['status']}  {dec}", flush=True)
    finally:
        try:
            auth.stop()
        except Exception:
            pass
        usbdev.dispose(probe)

    print()
    print("只读 worker 已在相机上执行并读回结果（未写入任何固件/设置/WBI）。")
    print(json.dumps(results, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("停止，不自动重试：", exc, file=sys.stderr)
        sys.exit(2)
