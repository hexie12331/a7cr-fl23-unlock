#!/usr/bin/env python3
"""Read-only service-mode verification for ILCE-7CR (Windows).

Body identification uses PURE USB DESCRIPTORS (iProduct / iSerialNumber), the
same path the A7CR reference repo (a7cr-creative-look-tools) uses on real
hardware. The A7C2 desktop tool instead calls getCameraInfo() over the SCSI
extended command 0x7a, which the A7CR does NOT answer in MSC mode (it times
out), so we must not reuse transport.identity().

Everything else (SonySenserAuthDevice auth -> switch to 0336 -> JIRITSU file
read) is reused from the A7C2 vendor/pmca stack, which is cross-platform.

This proves, WITHOUT WRITING ANYTHING:
  1. service-mode authentication works on this body (054C:0E86 -> 054C:0336),
  2. the JIRITSU read path is correct,
  3. a full read-back of both programs is byte-identical to the official image.

Nothing is written, deleted, or modified. Power-cycling the camera exits
service mode.

    python tools/verify_service_readonly.py [--against cache-a7cr/<generation>]
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLONE = ROOT.parent / "a7c2-tools"
FL23 = CLONE / "src" / "fl23"

sys.path.insert(0, str(FL23))

import usb.core  # noqa: E402
import usb.util  # noqa: E402
import usb.backend.libusb1  # noqa: E402
import libusb_package  # noqa: E402

import core  # noqa: E402
import usbdev  # noqa: E402

# --- A7CR overrides ----------------------------------------------------------
core.MODEL = "ILCE-7CR"
usbdev.PID_MSC = 0x0E86  # A7CR mass-storage PID (A7C2 is 0x0E8A)

from transport import Bounded  # noqa: E402
from pmca.usb.driver.generic import GenericUsbDriver  # noqa: E402
from pmca.usb.sony import SonySenserAuthDevice, SonySenserDevice, SonySenserCamera  # noqa: E402

VID = 0x054C
PID_SERVICE = 0x0336

# Official ILCE-7CR 2.01 program hashes (from BODYDATA.DAT).
PROGRAMS = {
    "/usr/lib/appFw.so": "6848096ac8c0c736dd084ee813215c2937c055908c36660cf274ba7249db608e",
    "/cp/cpapp-b.bin": "2160603247968bb1e620c06f1448bf56fea6e37cb077c780a99b83082c416d67",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def backend():
    be = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
    if be is None:
        raise RuntimeError("找不到 libusb 运行库")
    return be


def identify_by_descriptor():
    """Pure-descriptor body identity (no SCSI 0x7a command)."""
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
                          "serial_sha256": core.sha(serial.encode())})
        finally:
            usb.util.dispose_resources(dev)
    if len(found) != 1:
        raise RuntimeError(f"需要且只能识别到一台 {core.MODEL} MSC 相机，当前 {len(found)} 台")
    return found[0]


def auth_and_switch():
    """Authenticate on 0E86 so the camera switches to 0336; wait for 0336."""
    dev = usbdev.require(usbdev.PID_MSC, hint="没有找到 054C:0E86，请确认相机已开机并以 USB 海量存储模式连接")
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
            raise RuntimeError("服务身份 0336 未出现，请确认 0336 驱动已安装（Zadig 里给 054C:0336 装 WinUSB/libusbK）")
        time.sleep(0.5)


def open_service(probe):
    """Authenticate on 0336, open the senser channel, verify readHasp."""
    bd = Bounded(probe)
    auth = SonySenserAuthDevice(GenericUsbDriver(bd))
    auth.start()
    auth.authenticate()
    channel = SonySenserDevice(auth.driver)
    camera = SonySenserCamera(channel)
    if len(camera.readHasp()) != 88:
        raise RuntimeError("ProductInfo 响应不符")
    return auth, camera


def jiritsu_read(camera, path):
    """Read a camera file via the JIRITSU protocol (commands 15 + 17)."""
    def send(cmd, payload):
        response, out = camera.dev.sendSenserPacket(
            0x40, struct.pack("<HH", 0x1001, cmd) + payload)
        if response or len(out) < 4:
            raise RuntimeError(f"JIRITSU {cmd} 响应格式错误")
        status = struct.unpack_from("<I", out)[0]
        if status:
            raise RuntimeError(f"JIRITSU {cmd} 失败，status={status:#x}")
        return out[4:]
    select = "/tmp/jiritsu/../.." + path
    send(15, b"\0" + select.encode("ascii") + b"\0")
    return send(17, b"\0\xff\0")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--against", type=Path,
                        help="optional folder with reference appFw.so / cpapp-b.bin")
    parser.add_argument("--service-timeout", type=int, default=30)
    args = parser.parse_args(argv)

    expected = {}
    ref_map = {"appFw.so": "/usr/lib/appFw.so", "cpapp-b.bin": "/cp/cpapp-b.bin"}
    for name, path in ref_map.items():
        if args.against and (args.against / name).is_file():
            expected[path] = sha256((args.against / name).read_bytes())
        else:
            expected[path] = PROGRAMS[path]

    print("[1/4] 用 USB 描述符识别机身（不发送 SCSI 0x7a）…", flush=True)
    ident = identify_by_descriptor()
    print(f"      model={ident['product']}  serial_sha256={ident['serial_sha256']}", flush=True)

    print("[2/4] 在 0E86 上认证，切换服务身份 0336 …", flush=True)
    print("      提示：切换期间请勿在相机上操作 USB/MSC 选择", flush=True)
    probe = auth_and_switch()

    print("[3/4] 在 0336 上认证并打开服务通道 …", flush=True)
    auth, camera = open_service(probe)
    try:
        print("[4/4] 只读回读两个程序并比对 SHA-256 …", flush=True)
        ok = True
        for path, want in expected.items():
            name = path.rsplit("/", 1)[-1]
            print(f"      正在回读 {path} …", flush=True)
            data = jiritsu_read(camera, path)
            got = sha256(data)
            match = "MATCH" if got == want else "MISMATCH"
            if got != want:
                ok = False
            print(f"      {name:<14} {len(data):>12} B  sha256 {got[:16]}…  [{match}]", flush=True)
    finally:
        try:
            auth.stop()
        except Exception:
            pass
        usbdev.dispose(probe)

    print()
    if ok:
        print("结论：服务模式通、JIRITSU 读路径正确、回读字节与官方镜像逐字节一致。")
        print("      全程未写入任何内容。下一步才评估是否刷入。")
        return 0
    print("结论：回读与官方镜像不一致。停止，不做任何写入。")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("停止，不自动重试：", exc, file=sys.stderr)
        sys.exit(2)
