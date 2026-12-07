from __future__ import annotations

"""Synchronize a checked authoritative claim form into the app templates."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from check_claim_template_authority import ROOT, _mapping_layout_issues, _mapping_targets
from calibrate_claim_render_master import create_render_master


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _decrypt_internal_copy(path: Path) -> None:
    """Do not carry a developer's EFS attribute into application resources."""

    if os.name != "nt":
        return
    result = subprocess.run(
        ["cipher", "/d", str(path)],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"无法解密内部源副本：{detail}")


def sync(authority: Path) -> None:
    authority = authority.absolute()
    source_copy = ROOT / "app" / "templates" / "travel_claim_final_source.xlsx"
    render_master = ROOT / "app" / "templates" / "travel_claim_final_render_master.xlsx"
    integrity_path = ROOT / "app" / "templates" / "travel_claim_template_integrity.json"
    manifest_path = ROOT / "app" / "templates" / "template_manifest.json"
    mapping_path = ROOT / "app" / "mappings" / "travel_claim_form.json"

    if not authority.is_file():
        raise FileNotFoundError(f"找不到权威原表：{authority}")
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    layout_issues = _mapping_layout_issues("权威原表", authority, _mapping_targets(mapping))
    if layout_issues:
        raise ValueError("\n".join(layout_issues))

    # The authority is only copied; it is never opened for writing.
    shutil.copy2(authority, source_copy)
    _decrypt_internal_copy(source_copy)
    create_render_master(source_copy, render_master)

    integrity = json.loads(integrity_path.read_text(encoding="utf-8"))
    integrity["template_file"] = render_master.name
    integrity["source_sha256"] = _sha256(authority)
    integrity["sha256"] = _sha256(render_master)
    integrity["calibration"] = {
        "tool": "Microsoft Excel SaveCopyAs + fixed A4 single-page OOXML metadata",
        "cells": [],
        "purpose": "preserve authoritative layout and force A1:BC20 onto one landscape A4 page",
    }
    integrity_path.write_text(
        json.dumps(integrity, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for item in manifest.get("templates", []):
        if item.get("id") == "travel_claim":
            item["file"] = render_master.name
            item["source"] = source_copy.name
            item["status"] = "immutable_calibrated_verified"
            item["sha256"] = _sha256(render_master)
            break
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"source_sha256={_sha256(source_copy)}")
    print(f"master_sha256={_sha256(render_master)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="同步权威差旅费报销单模板")
    parser.add_argument("--authority", type=Path, default=ROOT / "表单" / "差旅费报销单final.xlsx")
    args = parser.parse_args()
    try:
        sync(args.authority)
    except Exception as error:
        print(f"未同步权威原表：{error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
