#!/usr/bin/env python3
"""Generate candidate CP units (0x02a40001/0d) by merging the body backup with
the A1 II donor, using the reference repo's color_plan.merge().

Inputs:
  - <backup-dir>/unit-02a40001.private.bin  (from backup_readonly.py)
  - <backup-dir>/unit-02a4000d.private.bin
  - A1 II donor units (from a7cr-creative-look-tools private/components/ILCE-1M2_4.00)

Outputs:
  - build/candidate-unit-02a40001.bin
  - build/candidate-unit-02a4000d.bin

    python tools/build_candidate_cp.py --backup backups/body-<serial>
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF = ROOT.parent / "a7cr-creative-look-tools"

sys.path.insert(0, str(REF / "offline"))
from color_plan import merge, donor_records, factory_units  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backup", type=Path, required=True,
                        help="backup_readonly.py 生成的备份目录（含 unit-*.private.bin）")
    args = parser.parse_args()

    bdir = args.backup.resolve()
    orig_01 = (bdir / "unit-02a40001.private.bin").read_bytes()
    orig_0d = (bdir / "unit-02a4000d.private.bin").read_bytes()
    if len(orig_01) != 8192 or len(orig_0d) != 28672:
        raise ValueError("备份中的 CP 单元长度不符，确认是 A7CR 2.01")

    donor = factory_units("ILCE-1M2_4.00")
    records = donor_records(donor)
    new_01, new_0d = merge(orig_01, orig_0d, records)

    out = ROOT / "build"
    out.mkdir(parents=True, exist_ok=True)
    (out / "candidate-unit-02a40001.bin").write_bytes(new_01)
    (out / "candidate-unit-02a4000d.bin").write_bytes(new_0d)

    import hashlib
    print("已生成 candidate CP 单元：")
    print(f"  build/candidate-unit-02a40001.bin  {len(new_01)} B  sha256 {hashlib.sha256(new_01).hexdigest()[:16]}…")
    print(f"  build/candidate-unit-02a4000d.bin  {len(new_0d)} B  sha256 {hashlib.sha256(new_0d).hexdigest()[:16]}…")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print("停止：", exc, file=sys.stderr)
        sys.exit(2)
