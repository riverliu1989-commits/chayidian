from __future__ import annotations

"""Release gate for the authoritative travel-claim workbook.

This check intentionally runs only during development and release packaging.
The installed application ships an immutable, verified rendering master and
must not depend on the developer's ``表单`` folder.
"""

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from scripts.claim_print_setup import print_setup_issues
except ModuleNotFoundError:  # direct execution from scripts/
    from claim_print_setup import print_setup_issues


ROOT = Path(__file__).resolve().parents[1]
MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"m": MAIN_NS}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _expand(value: str, row: int | None = None) -> str:
    return value.format(row=row) if row is not None and "{row}" in value else value


def _mapping_targets(mapping: dict[str, object]) -> set[str]:
    """Return every cell or merged range the claim generator may write."""

    targets: set[str] = set()

    def visit(value: object, row: int | None = None) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"write_cell", "cell", "range", "unit_cell"} and isinstance(item, str):
                    targets.add(_expand(item, row))
                elif key in {"uppercase_digit_cells", "uppercase_digit_ranges"} and isinstance(item, list):
                    for address in item:
                        if isinstance(address, str):
                            targets.add(_expand(address, row))
                elif key not in {"line_item_rows", "preserve_template_text"}:
                    visit(item, row)

    visit(mapping.get("header", {}))
    visit(mapping.get("totals", {}))
    visit(mapping.get("amount_section", {}))
    for row in mapping.get("line_item_rows", []):
        visit(mapping.get("line_item", {}), int(row))
    return targets


def _worksheet_layout(template: Path) -> tuple[set[str], set[str]]:
    with zipfile.ZipFile(template) as archive:
        sheet = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    cells = {
        cell.attrib["r"]
        for cell in sheet.findall(".//m:sheetData/m:row/m:c", NS)
        if "r" in cell.attrib
    }
    merged = {
        node.attrib["ref"]
        for node in sheet.findall(".//m:mergeCells/m:mergeCell", NS)
        if "ref" in node.attrib
    }
    return cells, merged


def _range_start(address_or_range: str) -> str:
    return address_or_range.split(":", 1)[0]


def _mapping_layout_issues(
    template_label: str,
    template: Path,
    targets: set[str],
) -> list[str]:
    cells, merged = _worksheet_layout(template)
    issues: list[str] = []
    for target in sorted(targets):
        start = _range_start(target)
        if start not in cells:
            issues.append(f"{template_label}缺少映射单元格：{target}。请重新匹配权威原表。")
            continue
        if ":" in target and target not in merged:
            issues.append(f"{template_label}的映射合并区域已变化：{target}。请重新匹配权威原表。")
    return issues


def audit(
    authority: Path,
    source_copy: Path,
    render_master: Path,
    integrity_path: Path,
    mapping_path: Path,
) -> list[str]:
    """Return Chinese, user-actionable release blockers."""

    files = {
        "权威原表": authority,
        "内部源副本": source_copy,
        "内部渲染母版": render_master,
        "完整性校验文件": integrity_path,
        "映射文件": mapping_path,
    }
    missing = [f"缺少{label}：{path}" for label, path in files.items() if not path.is_file()]
    if missing:
        return missing

    integrity = json.loads(integrity_path.read_text(encoding="utf-8"))
    authority_hash = sha256(authority)
    source_hash = sha256(source_copy)
    master_hash = sha256(render_master)
    issues: list[str] = []
    if authority_hash != source_hash:
        issues.append(
            "权威原表已变动：必须重新检查单元格映射、复制内部源副本并重建渲染母版后才能发布。"
        )
    if integrity.get("source_sha256") != authority_hash:
        issues.append("完整性校验记录中的权威原表指纹不是当前版本，请重新建立映射记录。")
    if integrity.get("template_file") != render_master.name or integrity.get("sha256") != master_hash:
        issues.append("内部渲染母版或其完整性指纹不一致，请重新生成并核验母版。")

    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    targets = _mapping_targets(mapping)
    # Inspect the current authoritative file as well as the shipped master.
    # Formatting-only edits therefore pass the structure check, while any
    # moved cell or changed merge is reported before synchronization.
    issues.extend(_mapping_layout_issues("权威原表", authority, targets))
    issues.extend(_mapping_layout_issues("内部渲染母版", render_master, targets))
    for label, workbook_path in (("权威原表", authority), ("内部源副本", source_copy), ("内部渲染母版", render_master)):
        with zipfile.ZipFile(workbook_path) as archive:
            member_names = archive.namelist()
            if any("printerSettings" in name for name in member_names):
                issues.append(f"{label}仍包含本机打印机硬件缓存 printerSettings，请执行脱敏清理。")
            workbook_xml = archive.read("xl/workbook.xml")
            if b"absPath" in workbook_xml or b"Users\\" in workbook_xml:
                issues.append(f"{label}仍包含开发者本机路径元数据 absPath，请执行脱敏清理。")
    issues.extend(
        f"内部渲染母版打印设置不合格：{issue}。"
        for issue in print_setup_issues(render_master)
    )
    return list(dict.fromkeys(issues))


def main() -> int:
    parser = argparse.ArgumentParser(description="差旅费报销单权威模板升级前校验")
    parser.add_argument("--authority", type=Path, default=ROOT / "表单" / "差旅费报销单final.xlsx")
    parser.add_argument("--source-copy", type=Path, default=ROOT / "app" / "templates" / "travel_claim_final_source.xlsx")
    parser.add_argument("--render-master", type=Path, default=ROOT / "app" / "templates" / "travel_claim_final_render_master.xlsx")
    parser.add_argument("--integrity", type=Path, default=ROOT / "app" / "templates" / "travel_claim_template_integrity.json")
    parser.add_argument("--mapping", type=Path, default=ROOT / "app" / "mappings" / "travel_claim_form.json")
    args = parser.parse_args()
    issues = audit(
        args.authority,
        args.source_copy,
        args.render_master,
        args.integrity,
        args.mapping,
    )
    if issues:
        print("报销单权威模板检查未通过：")
        for issue in issues:
            print(f"- {issue}")
        return 1
    print("报销单权威模板检查通过：原表、内部副本、渲染母版与全部映射一致。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
