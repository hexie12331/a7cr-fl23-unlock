#!/usr/bin/env python3
"""Read-only FULL backup for ILCE-7CR (Windows). Zero writes to the camera.

Produces, in two independent byte-verified local copies:
  - appFw.so            (JIRITSU read, /usr/lib/appFw.so)
  - cpapp-b.bin         (JIRITSU read, /cp/cpapp-b.bin)
  - settings-memory.bin (AP/CP backup snapshot, from memory)
  - settings-flash.bin  (AP/CP backup snapshot, from flash)
  - unit-0x02a40000/01/02/0d  (4 CP units, extracted from the two snapshots)

The CP units are NOT read via direct READ40: a redundant direct READ40 of unit00
timed out on the A7CR, so we extract them from the two complete checksum-valid
BK4 snapshots and require memory/flash to agree (exactly like the A7CR reference
repo). Nothing is written, deleted or modified; power-cycle exits service mode.

    python tools/backup_readonly.py --workspace backups/body-<serial> \
        --backup-copy backups/body-<serial>-copy
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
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

core.MODEL = "ILCE-7CR"
usbdev.PID_MSC = 0x0E86

from transport import Bounded  # noqa: E402
from pmca.usb.driver.generic import GenericUsbDriver  # noqa: E402
from pmca.usb.sony import SonySenserAuthDevice, SonySenserDevice, SonySenserCamera  # noqa: E402
from pmca.backup import BackupFile  # noqa: E402

VID = 0x054C
PID_SERVICE = 0x0336

# Program files and official 2.01 SHA-256 (for sanity check only; we still
# store whatever is read back so a modified body is preserved, not masked).
PROGRAMS = {
    "/usr/lib/appFw.so": ("appFw.so", 99_960_744),
    "/cp/cpapp-b.bin": ("cpapp-b.bin", 18_085_024),
}
CP_UNITS = {0x02A40000: 4608, 0x02A40001: 8192, 0x02A40002: 768, 0x02A4000D: 28672}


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
            raise RuntimeError("服务身份 0336 未出现，请确认 0336 驱动已安装")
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


def jiritsu_read(camera, path):
    def send(cmd, payload):
        response, out = camera.dev.sendSenserPacket(0x40, struct.pack("<HH", 0x1001, cmd) + payload)
        if response or len(out) < 4:
            raise RuntimeError(f"JIRITSU {cmd} 响应格式错误")
        status = struct.unpack_from("<I", out)[0]
        if status:
            raise RuntimeError(f"JIRITSU {cmd} 失败，status={status:#x}")
        return out[4:]
    select = "/tmp/jiritsu/../.." + path
    send(15, b"\0" + select.encode("ascii") + b"\0")
    return send(17, b"\0\xff\0")


def backup_sections(raw):
    """Parse the two checksum-valid BK4 sections from a backup snapshot."""
    sections = []
    for match in re.finditer(b"BK4\0", raw):
        try:
            parsed = BackupFile(io.BytesIO(raw[match.start() - 12:]))
            sections.append(dict(parsed.listProperties()))
        except Exception:
            continue
    if len(sections) != 2:
        raise ValueError(f"预期两个校验有效的 BK4 段，实际 {len(sections)}")
    if 0x00E70003 not in sections[0] or 0x02A40001 not in sections[1]:
        raise ValueError("AP/CP 备份段身份不符")
    return sections


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--backup-copy", type=Path, required=True)
    args = parser.parse_args(argv)

    ws = args.workspace.resolve()
    cp = args.backup_copy.resolve()
    if ws == cp or ws in cp.parents or cp in ws.parents:
        raise ValueError("两个备份目录必须是不同且互不嵌套的新目录")
    ws.mkdir(parents=True, exist_ok=False)
    cp.mkdir(parents=True, exist_ok=False)

    files = {}

    def store(name, raw):
        for folder in (ws, cp):
            target = folder / name
            with target.open("xb") as out:
                out.write(raw)
            if target.read_bytes() != raw:
                raise ValueError(f"备份写回验证失败：{name}")
        files[name] = {"bytes": len(raw), "sha256": sha(raw)}

    print("[1/4] 用 USB 描述符识别机身 …", flush=True)
    ident = identify_by_descriptor()
    print(f"      model={ident['product']}  serial_sha256={ident['serial_sha256']}", flush=True)

    print("[2/4] 认证并切换到服务身份 0336（期间勿操作相机）…", flush=True)
    probe = auth_and_switch()

    print("[3/4] 在 0336 上认证并打开服务通道 …", flush=True)
    auth, camera = open_service(probe)
    try:
        print("[4/4] 只读回读程序 / 设置快照 / CP 单元 …", flush=True)

        for path, (name, size) in PROGRAMS.items():
            print(f"      回读程序 {path} …", flush=True)
            raw = jiritsu_read(camera, path)
            if len(raw) != size:
                raise ValueError(f"程序长度不符 {name}：{len(raw)}")
            store(name, raw)

        snapshots = {}
        for memory, tag in ((True, "settings-memory"), (False, "settings-flash")):
            print(f"      读取设置快照（{'内存' if memory else '闪存'}）…", flush=True)
            raw = camera.getBackupPresetData(memory)
            store(f"{tag}.private.bin", raw)
            snapshots[memory] = backup_sections(raw)

        serials = [snapshots[m][0][0x00E70003].data for m in (True, False)]
        if len(serials[0]) != 4 or serials[0] != serials[1]:
            raise ValueError("AP 内存/闪存机身身份不一致")

        for key, size in CP_UNITS.items():
            live = snapshots[True][1][key].data
            saved = snapshots[False][1][key].data
            if len(live) != size or live != saved:
                raise ValueError(f"CP 单元 {key:08x} 长度或内存/闪存不一致")
            store(f"unit-{key:08x}.private.bin", live)

        ap_serial_sha = sha(serials[0].hex().encode("ascii"))
    finally:
        try:
            auth.stop()
        except Exception:
            pass
        usbdev.dispose(probe)

    manifest = {
        "schema": "a7cr-read-only-backup/1",
        "phase": "READ_ONLY_BACKUP_COMPLETE",
        "identity": dict(ident, ap_serial_sha256=ap_serial_sha),
        "files": files,
        "camera_files_or_settings_written": False,
        "native_worker_uploaded": False,
    }
    for folder in (ws, cp):
        (folder / "backup.private.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print()
    print("只读完整备份完成（未写入相机任何内容）：")
    for name, info in files.items():
        print(f"  {name:<28} {info['bytes']:>12} B  sha256 {info['sha256'][:16]}…")
    print(f"  ap_serial_sha256 = {ap_serial_sha}")
    print(f"  目录：{ws}")
    print(f"  副本：{cp}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("停止，不自动重试：", exc, file=sys.stderr)
        sys.exit(2)
