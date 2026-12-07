from __future__ import annotations

"""Preserve the approved claim workbook while enforcing one A4 print page.

Only the worksheet print metadata is changed.  Cell values, formulas, styles,
merged cells, row heights and column widths remain byte-for-byte untouched.
"""

import argparse
import re
import tempfile
import zipfile
from pathlib import Path


SHEET_MEMBER = "xl/worksheets/sheet1.xml"
SHEET_RELS_MEMBER = "xl/worksheets/_rels/sheet1.xml.rels"
WORKBOOK_MEMBER = "xl/workbook.xml"
CONTENT_TYPES_MEMBER = "[Content_Types].xml"
PRINTER_SETTINGS_PREFIX = "xl/printerSettings/"
PRINT_AREA = "Sheet1!$A$1:$BC$20"


def sanitize_workbook_members(
    members: dict[str, bytes], names: list[str]
) -> tuple[dict[str, bytes], list[str]]:
    """Strip developer machine paths and office printer hardware blobs without touching layout."""

    cleaned = dict(members)
    kept_names = [
        name
        for name in names
        if not name.startswith(PRINTER_SETTINGS_PREFIX) and name != SHEET_RELS_MEMBER
    ]
    for removed in set(names) - set(kept_names):
        cleaned.pop(removed, None)

    if WORKBOOK_MEMBER in cleaned:
        cleaned[WORKBOOK_MEMBER] = re.sub(
            rb"<mc:AlternateContent\b[^>]*>\s*<mc:Choice\b[^>]*>\s*<x15ac:absPath\b[^>]*/>\s*</mc:Choice>\s*</mc:AlternateContent>",
            b"",
            cleaned[WORKBOOK_MEMBER],
            flags=re.DOTALL,
        )
    if SHEET_MEMBER in cleaned:
        cleaned[SHEET_MEMBER] = re.sub(
            rb'(<pageSetup\b[^>]*?)\s+r:id="[^"]*"',
            rb"\1",
            cleaned[SHEET_MEMBER],
        )
    if CONTENT_TYPES_MEMBER in cleaned:
        cleaned[CONTENT_TYPES_MEMBER] = re.sub(
            rb'<Default\s+Extension="bin"\s+ContentType="application/vnd\.openxmlformats-officedocument\.spreadsheetml\.printerSettings"\s*/>',
            b"",
            cleaned[CONTENT_TYPES_MEMBER],
        )
    return cleaned, kept_names


def _set_attribute(tag: bytes, name: bytes, value: bytes) -> bytes:
    pattern = rb"\s" + re.escape(name) + rb'="[^"]*"'
    replacement = b" " + name + b'="' + value + b'"'
    if re.search(pattern, tag):
        return re.sub(pattern, replacement, tag, count=1)
    closing = b"/>" if tag.endswith(b"/>") else b">"
    return tag[: -len(closing)] + replacement + closing


def _patch_sheet_xml(sheet_xml: bytes) -> bytes:
    sheet_pr = re.search(rb"<sheetPr\b[^>]*/>|<sheetPr\b[^>]*>.*?</sheetPr>", sheet_xml)
    if sheet_pr is None:
        raise ValueError("报销单工作表缺少 sheetPr，无法安全写入单页设置")
    original_sheet_pr = sheet_pr.group(0)
    if original_sheet_pr.endswith(b"/>"):
        patched_sheet_pr = original_sheet_pr[:-2] + b'><pageSetUpPr fitToPage="1"/></sheetPr>'
    elif re.search(rb"<pageSetUpPr\b[^>]*/>", original_sheet_pr):
        page_setup_pr = re.search(rb"<pageSetUpPr\b[^>]*/>", original_sheet_pr)
        assert page_setup_pr is not None
        patched_page_setup_pr = _set_attribute(page_setup_pr.group(0), b"fitToPage", b"1")
        patched_sheet_pr = original_sheet_pr.replace(
            page_setup_pr.group(0), patched_page_setup_pr, 1
        )
    else:
        patched_sheet_pr = original_sheet_pr.replace(
            b"</sheetPr>", b'<pageSetUpPr fitToPage="1"/></sheetPr>', 1
        )

    page_setup = re.search(rb"<pageSetup\b[^>]*/>", sheet_xml)
    if page_setup is None:
        raise ValueError("报销单工作表缺少 pageSetup，无法安全写入A4设置")
    patched_page_setup = page_setup.group(0)
    for name, value in (
        (b"paperSize", b"9"),
        (b"orientation", b"landscape"),
        (b"fitToWidth", b"1"),
        (b"fitToHeight", b"1"),
    ):
        patched_page_setup = _set_attribute(patched_page_setup, name, value)

    patched = sheet_xml.replace(original_sheet_pr, patched_sheet_pr, 1)
    patched = patched.replace(page_setup.group(0), patched_page_setup, 1)
    return patched


def print_setup_issues(workbook: Path) -> list[str]:
    with zipfile.ZipFile(workbook) as archive:
        sheet_xml = archive.read(SHEET_MEMBER)
        workbook_xml = archive.read(WORKBOOK_MEMBER)
    issues: list[str] = []
    sheet_pr = re.search(rb"<sheetPr\b[^>]*/>|<sheetPr\b[^>]*>.*?</sheetPr>", sheet_xml)
    if sheet_pr is None or not re.search(
        rb'<pageSetUpPr\b[^>]*\bfitToPage="1"', sheet_pr.group(0)
    ):
        issues.append("缺少强制单页缩放设置 fitToPage=1")
    page_setup = re.search(rb"<pageSetup\b[^>]*/>", sheet_xml)
    if page_setup is None:
        issues.append("缺少页面设置 pageSetup")
    else:
        tag = page_setup.group(0)
        required = {
            b"paperSize": b"9",
            b"orientation": b"landscape",
            b"fitToWidth": b"1",
            b"fitToHeight": b"1",
        }
        for name, value in required.items():
            if not re.search(rb"\b" + name + rb'="' + value + rb'"', tag):
                issues.append(f"页面设置 {name.decode()} 必须为 {value.decode()}")
    if PRINT_AREA.encode("utf-8") not in workbook_xml:
        issues.append(f"打印区域必须为 {PRINT_AREA}")
    return issues


def patch_workbook_print_setup(source: Path, target: Path) -> dict[str, object]:
    source = source.absolute()
    target = target.absolute()
    with zipfile.ZipFile(source, "r") as archive:
        names = archive.namelist()
        original = {name: archive.read(name) for name in names}
        infos = {name: archive.getinfo(name) for name in names}
        comment = archive.comment

    patched, kept_names = sanitize_workbook_members(original, names)
    patched[SHEET_MEMBER] = _patch_sheet_xml(patched[SHEET_MEMBER])
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix="claim_print_", suffix=".xlsx", dir=target.parent, delete=False
    ) as handle:
        temporary = Path(handle.name)
    try:
        with zipfile.ZipFile(temporary, "w") as archive:
            archive.comment = comment
            for name in kept_names:
                archive.writestr(infos[name], patched[name])
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)

    issues = print_setup_issues(target)
    if issues:
        raise RuntimeError("；".join(issues))
    return {
        "changed_members": sorted(
            {SHEET_MEMBER, *(name for name in kept_names if original.get(name) != patched[name])}
        ),
        "removed_members": sorted(set(names) - set(kept_names)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="固定差旅费报销单为一页A4横向")
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    result = patch_workbook_print_setup(args.source, args.target)
    for key, value in result.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
