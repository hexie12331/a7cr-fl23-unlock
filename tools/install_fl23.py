#!/usr/bin/env python3
"""Windows A7CR FL23 install — self-contained, mirrors fl23_install.py.

Reimplements the reference repo's install order on Windows (no fcntl / no
mac_usb; the libusbK driver already owns the MSC interface so no disk unmount
is needed):

  wbi_check(0) -> cp_stage(1) -> WRITE41 unit01/unit0d + SAVE3(02a4)
  -> ap_stage(1) -> WRITE2 AP bindings + SAVE3(02cf) -> wbi_stage(1)

Every write is read back and hash-verified; the native workers themselves
verify whole-file hashes before mutating and auto-rollback on partial failure.

WARNING: this writes the camera's program files. A mid-write power loss is the
main brick risk. Battery >= 50% and no touching the camera during the run.

    python tools/install_fl23.py --battery-percent 74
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

CP_KEYS = (0x02A40001, 0x02A4000D)
AP_KEYS = (0x02CF1287, 0x02CF1289)
AP_BIND_CANDIDATE = {0x02CF1287: b"\x0a", 0x02CF1289: b"\x0b"}
CP_SIZES = {0x02A40001: 8192, 0x02A4000D: 28672}
ORIGINAL_SHA = {
    "AP": "6848096ac8c0c736dd084ee813215c2937c055908c36660cf274ba7249db608e",
    "CP": "2160603247968bb1e620c06f1448bf56fea6e37cb077c780a99b83082c416d67",
}
CANDIDATE_SHA = {
    "AP": "4ff7051bfca944b02ce150f911357d5d0173bbf2bfad01a08c9dea13a0dac019",
    "CP": "7c6a4baca721232aefe945ebd080cda5665c6c9488d61fa81849156b9302c446",
}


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


class Cam:
    """Wraps the service camera with the exact write/read/save operations."""

    def __init__(self, camera):
        self.camera = camera
        self.healthy = True

    def _check(self, ok, msg):
        if not ok:
            self.healthy = False
            raise RuntimeError(msg)

    # --- JIRITSU temp-file ops (worker upload/execute) ---
    def temp_command(self, command, payload):
        result, raw = self.camera.dev.sendSenserPacket(
            0x40, struct.pack("<HH", 0x1001, command) + payload)
        self._check(not result and len(raw) >= 4, f"temp {command} 响应格式错误")
        status = struct.unpack_from("<I", raw)[0]
        return status, raw[4:]

    def select_temp(self, name):
        status, _ = self.temp_command(15, b"\0/tmp/jiritsu/" + name.encode() + b"\0")
        self._check(status == 0, f"select_temp {name} 失败 {status:#x}")

    def read_temp(self, name, optional=False):
        self.select_temp(name)
        status, raw = self.temp_command(17, b"\0\xff\0")
        if optional and status == 0x10000006:
            return None
        self._check(status == 0, f"read_temp {name} 失败 {status:#x}")
        return raw

    def write_temp(self, name, raw):
        self.select_temp(name)
        status, _ = self.temp_command(16, b"\0\xff\0" + raw)
        self._check(status == 0, f"write_temp {name} 失败 {status:#x}")

    def remove_temp(self, name):
        if self.read_temp(name, True) is None:
            return
        self.select_temp(name)
        status, _ = self.temp_command(18, b"\0\xff")
        self._check(status == 0, f"remove_temp {name} 失败 {status:#x}")

    def check_preload(self):
        status, _ = self.temp_command(15, b"\0/tmp/jiritsu/../../etc/ld.so.preload\0")
        self._check(status == 0, f"preload 检查选择失败 {status:#x}")
        status, raw = self.temp_command(17, b"\0\xff\0")
        if status == 0x10000006:
            return
        self._check(not status and not raw, "存在未知 ld.so.preload 状态")

    # --- JIRITSU file read (programs) ---
    def read_program(self, path):
        def send(cmd, payload):
            response, out = self.camera.dev.sendSenserPacket(
                0x40, struct.pack("<HH", 0x1001, cmd) + payload)
            self._check(not response and len(out) >= 4, f"JIRITSU {cmd} 响应错误")
            status = struct.unpack_from("<I", out)[0]
            self._check(status == 0, f"JIRITSU {cmd} 失败 {status:#x}")
            return out[4:]
        send(15, b"\0" + ("/tmp/jiritsu/../.." + path).encode("ascii") + b"\0")
        return send(17, b"\0\xff\0")

    # --- Backup protocol (CP units / AP bindings / snapshots) ---
    def cp_read(self, key):
        raw = self.camera._sendAdjustControlPacket(0x603, 0x40, struct.pack("<II", key, 1))
        return raw

    def cp_write(self, key, data):
        self._check(key in CP_KEYS and len(data) == CP_SIZES[key], "CP 写目标或长度不符")
        self.camera._sendAdjustControlPacket(0x603, 0x41, struct.pack("<II", key, 1) + data)

    def ap_read(self, key):
        return self.camera.readBackup(key)

    def ap_write(self, key, data):
        self.camera.writeBackup(key, data)

    def save_group(self, group):
        self.camera.saveBackup(group)

    def snapshot(self, memory):
        return self.camera.getBackupPresetData(memory)

    # --- native worker execution ---
    def run_worker(self, kind, mode, blob):
        is_wbi = kind.startswith("wbi")
        request = "a7cr.wbi.request" if is_wbi else "a7cr.install.request"
        result = "a7cr.wbi.result" if is_wbi else "a7cr.install.result"
        magic = b"A7WBI001" if is_wbi else b"A7INS001"
        stage = "a7cr.stage.so"
        req_bytes = struct.pack("<8sII", magic, mode, 0)
        for name in (stage, request, result, "libJit.so"):
            self._check(self.read_temp(name, True) is None, f"遗留临时文件 {name}")
        self.check_preload()
        self.write_temp(stage, blob)
        self._check(self.read_temp(stage) == blob, "staged worker 读回不一致")
        self.write_temp(request, req_bytes)
        self.write_temp("libJit.so", blob)  # triggers execution
        raw = self.read_temp(result)
        for name in ("libJit.so", result, request, stage):
            self.remove_temp(name)
        return raw


def load_payloads():
    workers = json.loads((REF / "private/native-workers/workers.private.json").read_text(encoding="utf-8"))
    assert workers["native_simulation_passed"]
    out = {"workers": {}}
    for kind in ("program_check", "cp_stage", "ap_stage", "wbi_check", "wbi_stage"):
        spec = workers["workers"][kind]
        blob = (REF / spec["file"]).read_bytes()
        assert len(blob) == spec["bytes"] and sha(blob) == spec["sha256"], f"{kind} 不符"
        out["workers"][kind] = blob
    out["candidate_cp"] = {
        0x02A40001: (ROOT / "build/candidate-unit-02a40001.bin").read_bytes(),
        0x02A4000D: (ROOT / "build/candidate-unit-02a4000d.bin").read_bytes(),
    }
    assert len(out["candidate_cp"][0x02A40001]) == 8192
    assert len(out["candidate_cp"][0x02A4000D]) == 28672
    return out


def decode_program(raw, mode):
    assert len(raw) == 240, "program report 长度不符"
    v = struct.unpack("<8s4I7q4Q64s64s", raw)
    assert v[0] == b"A7IRP001" and v[1] == 1 and v[2] == mode, "program ABI/mode 不符"
    return {"phase": v[3], "writes": v[4], "status": v[5]}


def decode_wbi(raw, mode):
    assert len(raw) == 192, "wbi report 长度不符"
    v = struct.unpack("<8sII9q16s16s32s32sII", raw)
    assert v[0] == b"A7WBR001" and v[1] == 1 and v[2] == mode, "wbi ABI/mode 不符"
    return {"status": v[3]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--battery-percent", type=int, required=True)
    parser.add_argument("--backup", type=Path, required=True,
                        help="backup_readonly.py 生成的备份目录（含 backup.private.json，用于机身绑定）")
    args = parser.parse_args()
    if not 50 <= args.battery_percent <= 100:
        raise ValueError("电池百分比需在 50~100 之间")

    # 从备份清单读取机身绑定（避免硬编码某一台相机）
    backup_manifest = json.loads((args.backup / "backup.private.json").read_text(encoding="utf-8"))
    body_usb = backup_manifest["identity"]["serial_sha256"]
    body_ap = backup_manifest["identity"]["ap_serial_sha256"]

    payloads = load_payloads()

    print("[1/5] 识别机身 …", flush=True)
    ident = identify_by_descriptor()
    assert ident["serial_sha256"] == body_usb, "机身与备份不匹配"
    print(f"      model={ident['product']} 机身绑定已核对", flush=True)

    print("[2/5] 认证并切换到服务模式 …", flush=True)
    print("      ⚠️ 全程请勿操作相机、勿拔线、保持供电", flush=True)
    probe = auth_and_switch()

    print("[3/5] 打开服务通道 …", flush=True)
    auth, camera = open_service(probe)
    cam = Cam(camera)
    try:
        # --- 写入前：核对当前是 original 状态 ---
        print("[4/5] 写入前核对程序状态（应为 original）…", flush=True)
        for chip, path in (("AP", "/usr/lib/appFw.so"), ("CP", "/cp/cpapp-b.bin")):
            raw = cam.read_program(path)
            assert sha(raw) == ORIGINAL_SHA[chip], f"{chip} 程序不是原版，拒绝写入"
            print(f"      {chip} 程序 = original ✓", flush=True)

        # --- 安装顺序 ---
        print("[5/5] 开始安装 …", flush=True)

        print("      ① wbi_check(0) 只读校验 …", flush=True)
        raw = cam.run_worker("wbi_check", 0, payloads["workers"]["wbi_check"])
        assert decode_wbi(raw, 0)["status"] == 0, "wbi_check 未通过"

        print("      ② cp_stage(1) 写入 CP 程序 …", flush=True)
        raw = cam.run_worker("cp_stage", 1, payloads["workers"]["cp_stage"])
        d = decode_program(raw, 1)
        assert d["status"] == 0 and d["phase"] == 9, f"cp_stage 未完成 {d}"
        print(f"          cp_stage 完成 phase={d['phase']} writes={d['writes']}", flush=True)

        # 核对 CP 程序已变成 candidate
        raw = cam.read_program("/cp/cpapp-b.bin")
        assert sha(raw) == CANDIDATE_SHA["CP"], "CP 程序写入后读回不符"
        print("          CP 程序 = candidate ✓", flush=True)

        print("      ③ 写 CP 单元 + SAVE3(02a4) …", flush=True)
        for key in CP_KEYS:
            cam.cp_write(key, payloads["candidate_cp"][key])
            got = cam.cp_read(key)
            assert got == payloads["candidate_cp"][key], f"CP 单元 {key:08x} 写后读回不符"
            print(f"          单元 {key:08x} 写入+读回 ✓", flush=True)
        cam.save_group(0x02A4)
        print("          SAVE3(02a4) 已保存", flush=True)

        print("      ④ ap_stage(1) 写入 AP 程序 …", flush=True)
        raw = cam.run_worker("ap_stage", 1, payloads["workers"]["ap_stage"])
        d = decode_program(raw, 1)
        assert d["status"] == 0 and d["phase"] == 9, f"ap_stage 未完成 {d}"
        print(f"          ap_stage 完成 phase={d['phase']} writes={d['writes']}", flush=True)

        raw = cam.read_program("/usr/lib/appFw.so")
        assert sha(raw) == CANDIDATE_SHA["AP"], "AP 程序写入后读回不符"
        print("          AP 程序 = candidate ✓", flush=True)

        print("      ⑤ 写 AP 绑定 + SAVE3(02cf) …", flush=True)
        for key, val in AP_BIND_CANDIDATE.items():
            cam.ap_write(key, val)
            got = cam.ap_read(key)
            assert got == val, f"AP 绑定 {key:08x} 写后读回不符"
            print(f"          绑定 {key:08x} = {val.hex()} ✓", flush=True)
        cam.save_group(0x02CF)
        print("          SAVE3(02cf) 已保存", flush=True)

        print("      ⑥ wbi_stage(1) 使保留镜像失效 …", flush=True)
        raw = cam.run_worker("wbi_stage", 1, payloads["workers"]["wbi_stage"])
        assert decode_wbi(raw, 1)["status"] == 0, "wbi_stage 未通过"
        print("          WBI 已失效", flush=True)

    finally:
        try:
            auth.stop()
        except Exception:
            pass
        usbdev.dispose(probe)

    print()
    print("=" * 60)
    print("安装完成。所有写入已读回校验，WBI 已失效。")
    print("现在：拔 USB → 正常关机 → 等存取灯熄灭 → 取电池 ≥60秒 → 装回开机。")
    print("开机后重设 FL2/FL3，检查 Fade=+1，拍摄 FL2/FL3/ST 照片回放核验。")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("已停止，未自动重试：", exc, file=sys.stderr)
        print("请保留连接，不要重复安装、关机或取电池；先检查当前状态。", file=sys.stderr)
        sys.exit(2)
