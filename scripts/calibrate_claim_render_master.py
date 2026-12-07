from __future__ import annotations

"""Create a verified rendering master from the untouched approved workbook.

All typography, including character-level rich-text font sizes, belongs to the
authoritative workbook. This process uses Excel itself, never OpenPyXL, and
writes an unmodified copy for the application. The source workbook is opened
read-only and is never saved or modified.
"""

import argparse
import hashlib
import tempfile
from pathlib import Path

try:
    from scripts.claim_print_setup import patch_workbook_print_setup
except ModuleNotFoundError:  # direct execution from scripts/
    from claim_print_setup import patch_workbook_print_setup


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def create_render_master(source: Path, target: Path) -> None:
    source = source.absolute()
    target = target.absolute()
    if not source.is_file():
        raise FileNotFoundError(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix="render_master_", suffix=".xlsx", dir=target.parent, delete=False
    ) as handle:
        staging = Path(handle.name)
    staging.unlink(missing_ok=True)

    import pythoncom
    import win32com.client

    source_hash = _sha256(source)
    pythoncom.CoInitialize()
    excel = None
    workbook = None
    try:
        excel = win32com.client.DispatchEx("Excel.Application")
        excel.Visible = False
        excel.DisplayAlerts = False
        excel.ScreenUpdating = False
        excel.EnableEvents = False
        excel.AutomationSecurity = 3
        workbook = excel.Workbooks.Open(
            Filename=str(source),
            UpdateLinks=0,
            ReadOnly=True,
            IgnoreReadOnlyRecommended=True,
            AddToMru=False,
            Notify=False,
        )
        # Do not alter values, rich-text runs, fonts, merged cells or layout.
        # The user-maintained authority is the only source of form styling.
        workbook.SaveCopyAs(str(staging))
        if not staging.is_file():
            raise RuntimeError("Excel did not create the calibrated claim master")
    except Exception:
        staging.unlink(missing_ok=True)
        raise
    finally:
        if workbook is not None:
            workbook.Close(SaveChanges=False)
        if excel is not None:
            excel.Quit()
        pythoncom.CoUninitialize()
    if _sha256(source) != source_hash:
        staging.unlink(missing_ok=True)
        raise RuntimeError("the approved claim template was unexpectedly modified")
    # The authority owns every visible workbook detail.  The internal master
    # adds only a deterministic print contract so Excel cannot paginate the
    # A4 claim differently on another Windows/printer configuration.
    try:
        patch_workbook_print_setup(staging, target)
    finally:
        staging.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    create_render_master(args.source, args.target)
    print(f"source_sha256={_sha256(args.source)}")
    print(f"master_sha256={_sha256(args.target)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
