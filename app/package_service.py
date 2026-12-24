from __future__ import annotations

import json
import gc
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Iterable

from pypdf import PdfReader, PdfWriter

from app.case_file import compile_case, write_compiled_case
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
from xml.sax.saxutils import escape

from app.package_builder import PackageMaterial, build_package, write_manifest
from app.runtime_paths import RESOURCE_ROOT, USER_DATA_ROOT
from app.rules import money
from app.source_files import SourceFileAccessError
from app.travel_claim import build_travel_claim, validate_travel_claim_data
from scripts.build_air_ticket_pdf import _convert_ofd_to_pdf, _merge_pdfs
from scripts.build_card_receipt_sheet import build_card_receipt_pdf_from_paths
from scripts.build_train_ticket_sheet import build_train_ticket_pdf


ROOT = RESOURCE_ROOT
MAPPING = ROOT / "app" / "mappings" / "travel_claim_form.json"
class _ClaimPdfLayoutError(RuntimeError):
    """Excel produced a claim PDF, but its page layout is unusable."""


def user_facing_error(error: Exception) -> str:
    """Keep Python and library diagnostics out of the non-technical UI."""

    message = str(error).strip()
    lowered = message.lower()
    if isinstance(error, SourceFileAccessError):
        return message
    if "识别失败：" in message:
        safe_lines: list[str] = []
        for line in message.splitlines():
            if "识别失败：" in line:
                prefix = line.split("识别失败：", 1)[0]
                safe_lines.append(
                    prefix
                    + "该票据暂时无法识别。请确认文件可正常打开并优先重新下载原版文件；"
                    "也可查看原件后，在“手动修改”中补充缺少字段。"
                )
            else:
                safe_lines.append(line)
        return "\n".join(safe_lines)
    if "excel.application" in lowered or "word.application" in lowered:
        return (
            "无法启动 Microsoft Office，暂时不能生成可打印材料。"
            "请确认电脑已安装桌面版 Excel，关闭所有 Office 窗口及后台进程后重试；"
            "仍失败时请重启电脑。"
        )
    if "pywin32" in lowered or "win32com" in lowered or "pythoncom" in lowered:
        return (
            "本地 Office 导出组件缺失或损坏。请重新安装“差1点”完整安装包，"
            "不要只复制桌面快捷方式或单个程序文件。"
        )
    if any(token in lowered for token in ("permission denied", "access is denied", "拒绝访问")):
        return (
            "文件无法读取或写入。请关闭正在占用票据、Excel、Word 或 PDF 的程序，"
            "确认当前 Windows 用户有权限访问该文件后重试。"
        )
    if any(token in lowered for token in ("encrypted", "password", "not decrypted", "加密", "密码")):
        return (
            "票据 PDF 已加密或受密码保护，程序无法读取。"
            "请从原网站重新下载未加密的原版 PDF 后重新上传。"
        )
    if any(
        token in lowered
        for token in (
            "invalid xref",
            "xref table",
            "eof marker",
            "stream has ended",
            "broken document",
            "file has not been decrypted",
            "pdf starts with",
            "损坏",
        )
    ):
        return (
            "票据 PDF 可能损坏、下载不完整或并非真正的 PDF 文件。"
            "请先确认文件能正常打开，再从原网站重新下载原版 PDF 后上传。"
        )
    if isinstance(error, FileNotFoundError):
        return (
            "应用找不到所需的票据或模板文件。请不要移动已上传的材料；"
            "若提示模板缺失，请重新安装完整安装包。"
        )
    # Our business messages are written in Chinese.  A remaining Latin word
    # (apart from familiar file/product abbreviations) is treated as a library
    # diagnostic and replaced with a safe instruction.
    latin_check = re.sub(r"\b(?:PDF|OFD|A4|Office)\b", "", message, flags=re.IGNORECASE)
    if (
        message
        and any("\u4e00" <= character <= "\u9fff" for character in message)
        and not re.search(r"[A-Za-z]{2,}", latin_check)
    ):
        return message
    return "报销信息不完整或格式不正确，请返回“核对信息”检查必填内容后再试。"


# Backward-compatible name used by existing tests and callers.
_user_facing_preflight_error = user_facing_error


def expected_material_order(
    transport_kind: str,
    *,
    include_special_circumstance: bool = False,
    include_supporting: bool = False,
    include_lodging_pdf: bool = False,
    include_payment: bool = False,
) -> list[dict[str, str]]:
    transport_name = {
        "plane": "航空运输电子客票行程单",
        "train": "火车票（按出差人、时间排序）",
        "mixed": "飞机票和火车票（按出行时间排序）",
    }.get(transport_kind, "交通票据")
    order = [{"id": "travel_claim", "name": "差旅费报销单"}]
    if include_lodging_pdf:
        order.append({"id": "lodging_invoices", "name": "住宿电子发票"})
    if transport_kind not in {"self_drive", "local"}:
        order.append({"id": "transport_tickets", "name": transport_name})
    if include_payment:
        order.append({"id": "card_receipts", "name": "支付记录"})
    if include_special_circumstance:
        order.append({"id": "special_circumstance", "name": "出差特殊情况说明"})
    if include_supporting:
        order.append({"id": "supporting_documents", "name": "辅助材料"})
    return order


def _record_categories(case: dict[str, object]) -> dict[str, list[dict[str, object]]]:
    grouped: dict[str, list[dict[str, object]]] = {}
    for record in case.get("source_files", []):
        grouped.setdefault(str(record.get("category", "")), []).append(record)
    return grouped


def apply_material_order(order: list[dict[str, str]], requested: object) -> list[dict[str, str]]:
    """Keep the chosen order for present sections and append newly added sections."""
    if not isinstance(requested, list):
        return order
    remaining = {item["id"]: item for item in order}
    arranged = [
        remaining.pop(material_id)
        for material_id in requested
        if isinstance(material_id, str) and material_id in remaining
    ]
    return [*arranged, *remaining.values()]


def preflight_case(case: dict[str, object]) -> dict[str, object]:
    blockers: list[str] = []
    warnings = [str(value) for value in case.get("warnings", [])]
    notes: list[str] = []
    compiled: dict[str, object] | None = None
    lodging_required = bool(case.get("attachments", {}).get("lodging_invoices", 0))
    try:
        compiled = compile_case(case)
        lodging_required = lodging_required or bool(
            money(compiled.get("claim", {}).get("lodging", {}).get("actual_amount", 0))
        )
        validate_travel_claim_data(MAPPING, compiled["claim"])
        warnings.extend(
            str(value)
            for value in compiled.get("package", {}).get("warnings", [])
        )
    except Exception as error:
        blockers.append(user_facing_error(error))

    documents: list[dict[str, object]] = []
    report = case.get("extraction_report")
    if isinstance(report, dict):
        for document in report.get("documents", []):
            fields = list(document.get("fields", []))
            if document.get("category") == "paper_lodging_invoice":
                for issue in document.get("quality_warnings", []):
                    warnings.append(
                        f"纸质住宿发票《{document.get('original_name', '')}》：{issue}"
                    )
            documents.append(
                {
                    "source_id": document.get("source_id", ""),
                    "name": document.get("original_name", ""),
                    "type": document.get("document_type", ""),
                    "status": document.get("status", ""),
                    "confirmed": bool(fields) and all(
                        not field.get("critical") or field.get("confirmed") for field in fields
                    ),
                }
            )

    grouped = _record_categories(case)
    source_records = list(case.get("source_files", []))
    if source_records:
        transport_kind = str(case.get("transport_kind", ""))
        # Count the actual uploaded material independently of the current case
        # default.  Extraction decides plane/train; an obsolete UI selection
        # must never turn an existing ticket into a missing ticket.
        transport_categories = {"air_ticket", "train_ticket", "transport_ticket"}
        transport_count = sum(len(grouped.get(category, [])) for category in transport_categories)
        electronic_lodging_count = len(grouped.get("lodging_invoice", []))
        paper_lodging_count = len(grouped.get("paper_lodging_invoice", []))
        lodging_count = electronic_lodging_count + paper_lodging_count
        if transport_count == 0 and transport_kind not in {"self_drive", "local"}:
            blockers.append("缺少交通票据")
        if lodging_count == 0 and lodging_required:
            blockers.append("缺少住宿发票")
        for record in source_records:
            path = Path(str(record.get("archived_path", "")))
            if not path.is_file():
                blockers.append(f"归档原件不存在：{record.get('original_name', record.get('id', ''))}")
            category = str(record.get("category", ""))
            suffix = path.suffix.lower()
            if category == "lodging_invoice" and suffix != ".pdf":
                blockers.append(f"住宿电子发票必须使用原版 PDF：{record.get('original_name', '')}")
            if (
                category == "paper_lodging_invoice"
                and str(record.get("file_type", "")) != "image"
            ):
                blockers.append(f"纸质住宿发票必须上传清晰照片：{record.get('original_name', '')}")
            if (
                category in {"card_receipt", "payment_screenshot", "payment_record"}
                and str(record.get("file_type", "")) != "image"
                and suffix not in {".jpg", ".jpeg", ".png", ".jfif", ".heic", ".webp"}
            ):
                blockers.append(f"支付记录当前需要图片格式：{record.get('original_name', '')}")
        if grouped.get("supporting_document"):
            notes.append("辅助材料不参与金额计算，同组文件按上传顺序排列。")
        if paper_lodging_count:
            warnings.append(
                f"已识别 {paper_lodging_count} 张纸质住宿发票。发票照片不纳入打印材料；"
                "打印后请将纸质发票原件附于差旅费报销单之后。"
            )
    derived = compiled.get("derived", {}) if compiled else {}
    claim = compiled.get("claim", {}) if compiled else {}
    amounts = compiled.get("package", {}).get("amounts", {}) if compiled else {}
    summary = {
        "travellers": claim.get("traveller", " ".join(case.get("travellers", []))),
        "period": f"{case.get('start_date', '')} 至 {case.get('end_date', '')}",
        "destination": case.get("destination", ""),
        "reason": case.get("reason", ""),
        "traffic": f"{float(amounts.get('traffic', 0)):.2f}" if amounts else "",
        "lodging": f"{float(amounts.get('lodging', 0)):.2f}" if amounts else str(case.get("lodging", {}).get("actual_amount", "")),
        "allowance": f"{float(amounts.get('allowance', 0)):.2f}" if amounts else "",
        "other": f"{float(amounts.get('other', 0)):.2f}" if amounts else "",
        "payment_total": derived.get("payment_proof_total", "") if case.get("payment_records") else "",
        "documented_total": derived.get("documented_expense_total", ""),
        "lodging_actual": claim.get("lodging", {}).get("actual_amount", ""),
        "lodging_people": claim.get("lodging", {}).get("person_count", "—"),
        "lodging_nights": claim.get("lodging", {}).get("nights", "—"),
        "allowance_standard": claim.get("allowance_standard", "—"),
        "reimbursement_total": derived.get("reimbursement_total", ""),
        "claim_receipt_count": derived.get("claim_receipt_count", ""),
        "paste_sheet_attachment_count": derived.get("paste_sheet_attachment_count", ""),
    }
    material_order = expected_material_order(
        str(case.get("transport_kind", "train")),
        include_special_circumstance=bool(case.get("special_trip")),
        include_supporting=bool(grouped.get("supporting_document")),
        include_lodging_pdf=bool(grouped.get("lodging_invoice")),
        include_payment=bool(case.get("payment_records")),
    )
    material_order = apply_material_order(material_order, case.get("material_order_ids"))
    if source_records and grouped.get("paper_lodging_invoice"):
        material_order.insert(
            next(i for i, item in enumerate(material_order) if item["id"] == "travel_claim") + 1,
            {
                "id": "paper_lodging_original",
                "name": "纸质住宿发票原件（打印后手工附入，照片不打印）",
            },
        )
    return {
        "ready": not blockers,
        "blockers": list(dict.fromkeys(str(item) for item in blockers)),
        "warnings": list(dict.fromkeys(warnings)),
        "notes": notes,
        "summary": summary,
        "documents": documents,
        "material_order": material_order,
        "compiled": compiled,
    }


def _dispatch_office_application(client: object, program_id: str, attempts: int = 3) -> object:
    """Start an isolated Office COM server with bounded transient retries."""

    errors: list[Exception] = []
    for attempt in range(attempts):
        try:
            return client.DispatchEx(program_id)
        except Exception as error:  # COM raises pywintypes.com_error
            errors.append(error)
            if attempt + 1 < attempts:
                gc.collect()
                time.sleep(1)
    raise RuntimeError(
        f"无法启动 {program_id} 完成 PDF 导出，已重试 {attempts} 次。"
        "请关闭残留的 Office 后台进程或重启 Office 后重试。"
    ) from errors[-1]


def _disable_office_macros(application: object) -> None:
    """Disable document macros before Office opens any generated file."""

    try:
        # 3 = msoAutomationSecurityForceDisable. DisplayAlerts alone does not
        # suppress Trust Center macro prompts from temporary Word copies.
        setattr(application, "AutomationSecurity", 3)
    except Exception:
        # Keep compatibility with Office-compatible suites that do not expose
        # the Microsoft Office AutomationSecurity property.
        pass


def _libreoffice_executable() -> Path:
    candidates = [
        os.environ.get("SOFFICE_PATH", ""),
        shutil.which("soffice.com") or "",
        shutil.which("soffice") or "",
        r"C:\Program Files\LibreOffice\program\soffice.com",
    ]
    for value in candidates:
        if value and Path(value).is_file():
            return Path(value)
    raise RuntimeError("Microsoft Office 无法启动，且未找到 LibreOffice 后备导出组件。")


def _export_with_libreoffice(source: Path, target: Path) -> None:
    """Convert one Office file in an isolated ASCII-only temporary folder."""

    temporary = Path(tempfile.mkdtemp(prefix="travel_export_"))
    try:
        input_path = temporary / f"input{source.suffix.lower()}"
        profile = temporary / "profile"
        shutil.copy2(source, input_path)
        command = [
            str(_libreoffice_executable()),
            f"-env:UserInstallation={profile.as_uri()}",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(temporary),
            str(input_path),
        ]
        startup = None
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            startupinfo=startup,
            creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
        )
        produced = temporary / "input.pdf"
        if completed.returncode != 0 or not produced.is_file() or produced.stat().st_size <= 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise RuntimeError("LibreOffice 后备导出失败。" + (f" {detail}" if detail else ""))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(produced, target)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def _export_word_documents(items: list[tuple[Path, Path]]) -> None:
    """Export several DOCX files in one isolated Word session."""

    try:
        import pythoncom
        import win32com.client
    except ImportError as error:
        raise RuntimeError("生成 PDF 需要本地组件 pywin32，请先运行 python -m pip install pywin32") from error

    pythoncom.CoInitialize()
    word = None
    try:
        word = _dispatch_office_application(win32com.client, "Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        _disable_office_macros(word)
        word.Options.SaveNormalPrompt = False
        word.Options.ConfirmConversions = False
        for source, target in items:
            source = source.absolute()
            target = target.absolute()
            target.parent.mkdir(parents=True, exist_ok=True)
            document = None
            try:
                document = word.Documents.Open(
                    FileName=str(source),
                    ConfirmConversions=False,
                    ReadOnly=True,
                    AddToRecentFiles=False,
                    Visible=False,
                    OpenAndRepair=False,
                    NoEncodingDialog=True,
                )
                document.ExportAsFixedFormat(str(target), 17, False, 0)
            finally:
                if document is not None:
                    document.Close(0)
            if not target.is_file():
                raise RuntimeError(f"Office PDF 导出失败：{target}")
    finally:
        if word is not None:
            try:
                word.Quit()
            except Exception:
                pass
        word = None
        gc.collect()
        pythoncom.CoUninitialize()


def _export_excel_workbook(source: Path, target: Path) -> None:
    """Use Excel's own fixed-format engine without using a printer.

    The report workbook is an approved financial template.  Its rows, merged
    cells and Chinese uppercase amount grid must be rendered by Excel itself,
    not by an estimated third-party grid.  ``ExportAsFixedFormat`` writes a
    PDF directly and does not query or require a connected printer.
    """

    source = source.absolute()
    target = target.absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        import pythoncom
        import win32com.client
    except ImportError as error:
        raise RuntimeError("生成差旅费报销单 PDF 需要本地组件 pywin32，请重新安装完整应用。") from error

    pythoncom.CoInitialize()
    excel = None
    workbook = None
    try:
        excel = _dispatch_office_application(win32com.client, "Excel.Application")
        excel.Visible = False
        excel.DisplayAlerts = False
        excel.ScreenUpdating = False
        excel.EnableEvents = False
        excel.AskToUpdateLinks = False
        _disable_office_macros(excel)
        workbook = excel.Workbooks.Open(
            Filename=str(source),
            UpdateLinks=0,
            ReadOnly=True,
            IgnoreReadOnlyRecommended=True,
            AddToMru=False,
            Notify=False,
        )
        # 0 = xlTypePDF.  Export is independent of ActivePrinter and keeps
        # the print area embedded in the immutable workbook template.
        workbook.ExportAsFixedFormat(
            Type=0,
            Filename=str(target),
            Quality=0,
            IncludeDocProperties=True,
            IgnorePrintAreas=False,
            OpenAfterPublish=False,
        )
        if not target.is_file():
            raise RuntimeError(f"Excel 未生成差旅费报销单 PDF：{target}")
        _normalize_claim_pdf_to_a4_landscape(target)
        _validate_claim_pdf_page(target)
    finally:
        if workbook is not None:
            try:
                workbook.Close(SaveChanges=False)
            except Exception:
                pass
        if excel is not None:
            try:
                excel.Quit()
            except Exception:
                pass
        workbook = None
        excel = None
        gc.collect()
        pythoncom.CoUninitialize()


def _normalize_claim_pdf_to_a4_landscape(target: Path) -> None:
    """Normalize a single landscape Excel export to A4 without a printer.

    Some Windows installations let the default printer override the workbook's
    embedded A4 setting and export a Letter landscape page.  The financial form
    is already fully rendered at that point, so scaling the complete PDF page
    uniformly is safer than changing Excel's printer-dependent page settings.
    """

    reader = PdfReader(BytesIO(target.read_bytes()))
    if len(reader.pages) != 1:
        return
    page = reader.pages[0]
    width = float(page.mediabox.width)
    height = float(page.mediabox.height)
    expected_width = 841.89
    expected_height = 595.28
    tolerance = 8.0
    if (
        width > height
        and abs(width - expected_width) <= tolerance
        and abs(height - expected_height) <= tolerance
    ):
        return
    if width <= height or width <= 0 or height <= 0:
        return

    scale = min(expected_width / width, expected_height / height)
    offset_x = (expected_width - width * scale) / 2
    offset_y = (expected_height - height * scale) / 2
    left = float(page.mediabox.left)
    bottom = float(page.mediabox.bottom)

    writer = PdfWriter()
    output_page = writer.add_blank_page(width=expected_width, height=expected_height)
    output_page.merge_transformed_page(
        page,
        [scale, 0, 0, scale, offset_x - left * scale, offset_y - bottom * scale],
        expand=False,
    )
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            suffix=".pdf",
            prefix="claim_a4_",
            dir=str(target.parent),
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            writer.write(handle)
        temporary_path.replace(target)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _validate_claim_pdf_page(target: Path) -> None:
    """Block a package if Excel did not produce one landscape A4 claim page."""

    reader = PdfReader(target)
    page_count = len(reader.pages)
    if page_count != 1:
        raise _ClaimPdfLayoutError(
            "差旅费报销单分页异常：应为1页A4横向，"
            f"实际生成了{page_count}页。系统已停止合并，请重新生成或联系维护人员。"
        )
    page = reader.pages[0]
    width = float(page.mediabox.width)
    height = float(page.mediabox.height)
    expected_width = 841.89
    expected_height = 595.28
    tolerance = 8.0
    if (
        width <= height
        or abs(width - expected_width) > tolerance
        or abs(height - expected_height) > tolerance
    ):
        raise _ClaimPdfLayoutError(
            "差旅费报销单纸张异常：必须为A4横向，"
            f"实际页面为{width:.1f}×{height:.1f}点。系统已停止合并。"
        )


def _export_office(source: Path, target: Path, print_area: str = "") -> None:
    source = source.absolute()
    target = target.absolute()
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() in {".xlsx", ".xlsm", ".xls"}:
        try:
            _export_excel_workbook(source, target)
        except _ClaimPdfLayoutError:
            # Excel did run and produced a PDF.  A deterministic layout error
            # must not be mislabeled as an Office startup failure or hidden by
            # an unrelated LibreOffice fallback attempt.
            raise
        except Exception:
            _export_with_libreoffice(source, target)
            _normalize_claim_pdf_to_a4_landscape(target)
            _validate_claim_pdf_page(target)
        return
    if source.suffix.lower() in {".doc", ".docx"}:
        try:
            _export_word_documents([(source, target)])
        except Exception:
            _export_with_libreoffice(source, target)
        return
    raise ValueError(f"不支持的 Office 文件：{source.name}")


def _merge_pdf_paths(paths: Iterable[Path], output: Path) -> None:
    writer = PdfWriter()
    count = 0
    for path in paths:
        reader = PdfReader(path)
        for page in reader.pages:
            writer.add_page(page)
            count += 1
    if count == 0:
        raise ValueError("没有可合并的 PDF 页面")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("wb") as handle:
        writer.write(handle)


def _source_paths(case: dict[str, object], categories: set[str]) -> list[Path]:
    return [
        Path(str(record["archived_path"]))
        for record in case.get("source_files", [])
        if str(record.get("category", "")) in categories
    ]


def _ordered_air_paths(case: dict[str, object]) -> list[Path]:
    records = [
        record
        for record in case.get("source_files", [])
        if str(record.get("category", "")) in {"air_ticket", "transport_ticket"}
    ]
    by_id = {str(record.get("id")): Path(str(record["archived_path"])) for record in records}
    ordered: list[Path] = []
    for transport in sorted(
        (
            record
            for record in case.get("transport_records", [])
            if _transport_record_kind(record) == "plane"
        ),
        key=lambda item: (
            str(item.get("travel_datetime", "9999")),
            str(item.get("passenger_name", "")),
            str(item.get("ticket_number", "")),
        ),
    ):
        path = by_id.get(str(transport.get("source_id", "")))
        if path is not None and path not in ordered:
            ordered.append(path)
    ordered.extend(path for path in by_id.values() if path not in ordered)
    return ordered


def _transport_record_kind(record: dict[str, object]) -> str:
    explicit = str(record.get("transport_type", ""))
    if explicit in {"plane", "train"}:
        return explicit
    return (
        "plane"
        if record.get("travel_datetime")
        or record.get("flight_number")
        or record.get("ticket_total")
        else "train"
    )


def _transport_record_datetime(record: dict[str, object]) -> str:
    return str(record.get("travel_datetime") or record.get("travel_time") or "9999")


def _build_mixed_transport_pages(case: dict[str, object], output: Path) -> None:
    """Render mixed plane/train originals in one chronological sequence."""

    source_by_id = {
        str(record.get("id")): Path(str(record["archived_path"]))
        for record in case.get("source_files", [])
        if str(record.get("category", ""))
        in {"air_ticket", "train_ticket", "transport_ticket"}
    }
    records = sorted(
        case.get("transport_records", []),
        key=lambda record: (
            _transport_record_datetime(record),
            str(record.get("passenger_name", "")),
            str(record.get("source_id", "")),
        ),
    )
    parts: list[Path] = []
    part_dir = output.parent / "混合交通票据分段"
    part_dir.mkdir(parents=True, exist_ok=True)
    train_batch: list[dict[str, object]] = []

    def flush_train_batch() -> None:
        if not train_batch:
            return
        part = part_dir / f"{len(parts) + 1:03d}_火车票.pdf"
        build_train_ticket_pdf({"tickets": list(train_batch)}, part, root=ROOT)
        parts.append(part)
        train_batch.clear()

    for record in records:
        if _transport_record_kind(record) == "train":
            train_batch.append(record)
            continue
        flush_train_batch()
        source = source_by_id.get(str(record.get("source_id", "")))
        if source is None:
            raise FileNotFoundError(
                f"找不到飞机票原件：{record.get('source_name', record.get('source_id', ''))}"
            )
        part = part_dir / f"{len(parts) + 1:03d}_飞机票.pdf"
        _build_air_pages([source], part)
        parts.append(part)
    flush_train_batch()
    if not parts:
        raise ValueError("没有可用于排版的飞机票或火车票。")
    _merge_pdf_paths(parts, output)


def _build_air_pages(paths: list[Path], output: Path) -> None:
    if all(path.suffix.lower() == ".ofd" for path in paths):
        documents = [_convert_ofd_to_pdf(path) for path in paths]
        _merge_pdfs(documents, output)
        return
    converted: list[Path] = []
    temp_dir = output.parent / "air_ticket_parts"
    temp_dir.mkdir(parents=True, exist_ok=True)
    for index, path in enumerate(paths, start=1):
        if path.suffix.lower() == ".pdf":
            converted.append(path)
        elif path.suffix.lower() == ".ofd":
            part = temp_dir / f"ticket_{index:03d}.pdf"
            _merge_pdfs([_convert_ofd_to_pdf(path)], part)
            converted.append(part)
        else:
            raise ValueError(f"飞机行程单暂不支持该格式：{path.name}")
    _merge_pdf_paths(converted, output)


def _image_to_pdf(source: Path, target: Path) -> None:
    from PIL import Image, ImageOps

    with Image.open(source) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        portrait = image.height >= image.width
        page_size = (1240, 1754) if portrait else (1754, 1240)
        margin = 70
        image.thumbnail(
            (page_size[0] - margin * 2, page_size[1] - margin * 2),
            Image.Resampling.LANCZOS,
        )
        page = Image.new("RGB", page_size, "white")
        page.paste(
            image,
            ((page.width - image.width) // 2, (page.height - image.height) // 2),
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        page.save(target, "PDF", resolution=150.0)


def _build_supporting_pdf(paths: list[Path], output: Path) -> None:
    """Convert optional originals without OCR and keep their upload order."""

    parts: list[Path] = []
    part_dir = output.parent / "辅助材料转换"
    part_dir.mkdir(parents=True, exist_ok=True)
    image_suffixes = {".jpg", ".jpeg", ".png", ".jfif", ".heic", ".webp"}
    for index, source in enumerate(paths, start=1):
        suffix = source.suffix.lower()
        part = part_dir / f"{index:03d}_{source.stem}.pdf"
        if suffix == ".pdf":
            parts.append(source)
        elif suffix == ".ofd":
            _merge_pdfs([_convert_ofd_to_pdf(source)], part)
            parts.append(part)
        elif suffix in image_suffixes:
            _image_to_pdf(source, part)
            parts.append(part)
        elif suffix in {".doc", ".docx", ".xls", ".xlsx"}:
            _export_office(source, part)
            parts.append(part)
        else:
            raise ValueError(f"辅助材料暂不支持该文件格式：{source.name}")
    _merge_pdf_paths(parts, output)


def desktop_output_root() -> Path:
    """Resolve the Windows Desktop known folder without creating anything."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            from uuid import UUID

            class GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            value = UUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641")
            guid = GUID(
                value.time_low,
                value.time_mid,
                value.time_hi_version,
                (ctypes.c_ubyte * 8)(*value.bytes[8:]),
            )
            path_ptr = ctypes.c_wchar_p()
            result = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(path_ptr)
            )
            if result == 0 and path_ptr.value:
                path = Path(path_ptr.value)
                ctypes.windll.ole32.CoTaskMemFree(path_ptr)
                return path
        except Exception:
            pass
    return Path.home() / "Desktop"


def _safe_output_component(value: object) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(value)).strip().rstrip(".")
    return text or "未命名"


def case_output_folder_name(case: dict[str, object]) -> str:
    travellers = case.get("travellers", [])
    if isinstance(travellers, list):
        traveller_text = "、".join(str(item).strip() for item in travellers if str(item).strip())
    else:
        traveller_text = str(travellers).strip()
    start_date = str(case.get("start_date", "")).strip()
    return _safe_output_component(f"{traveller_text}{start_date}差旅报销单")


def _unique_output_directory(parent: Path, folder_name: str) -> Path:
    candidate = parent / folder_name
    suffix = 2
    while candidate.exists():
        candidate = parent / f"{folder_name}（{suffix}）"
        suffix += 1
    return candidate


def _write_trip_note(case: dict[str, object], path: Path, days: dict) -> None:
    font = "STSong-Light"
    pdfmetrics.registerFont(UnicodeCIDFont(font))
    title = ParagraphStyle("note title", fontName=font, fontSize=18, leading=26)
    body = ParagraphStyle("note body", fontName=font, fontSize=12, leading=19, wordWrap="CJK")
    reason = escape(str(case["special_reason"])).replace("\n", "<br/>")
    items = [
        Paragraph("出差特殊情况说明", title),
        Spacer(1, 16),
        Paragraph("出差人　" + escape("、".join(case["travellers"])), body),
        Paragraph(f"出差日期　{case['start_date']} 至 {case['end_date']}", body),
        Spacer(1, 8),
        Paragraph(reason, body),
    ]
    if days:
        detail = "、".join(f"{name} {count}天" for name, count in days.items())
        items.append(Paragraph("出差天数　" + escape(detail), body))
    SimpleDocTemplate(str(path), pagesize=A4).build(items)


def generate_reimbursement_package(
    case: dict[str, object], output_root: Path | None = None
) -> dict[str, object]:
    preflight = preflight_case(case)
    if not preflight["ready"]:
        raise ValueError("生成前检查未通过：\n" + "\n".join(preflight["blockers"]))
    compiled = preflight["compiled"]
    case_id = str(compiled["case_id"])
    base = _unique_output_directory(
        output_root or (desktop_output_root() / "差一点报销材料"), case_output_folder_name(case)
    )
    editable = base / "可编辑文件"
    pdf_dir = base / "打印文件"
    inputs = base / "程序数据"
    editable.mkdir(parents=True, exist_ok=True)
    pdf_dir.mkdir(parents=True, exist_ok=True)
    paths = write_compiled_case(compiled, inputs)

    lodging_paths = _source_paths(case, {"lodging_invoice"})
    transport_kind = str(case["transport_kind"])
    receipt_sources = _source_paths(case, {"card_receipt", "payment_screenshot", "payment_record"})
    supporting_paths = _source_paths(case, {"supporting_document"})
    order = expected_material_order(
        transport_kind,
        include_special_circumstance=bool(case.get("special_trip")),
        include_supporting=bool(supporting_paths),
        include_lodging_pdf=bool(lodging_paths),
        include_payment=bool(receipt_sources),
    )
    order = apply_material_order(order, case.get("material_order_ids"))
    claim_index = next(i for i, item in enumerate(order) if item["id"] == "travel_claim")
    claim_xlsx = editable / f"{claim_index + 1:02d}_差旅费报销单.xlsx"
    statuses: list[dict[str, object]] = []
    materials = []
    for index, item in enumerate(order, start=1):
        path = pdf_dir / f"{index:02d}_{item['name']}.pdf"
        match item["id"]:
            case "travel_claim":
                build_travel_claim(MAPPING, paths["claim"], claim_xlsx)
                _export_office(claim_xlsx, path)
            case "lodging_invoices":
                _merge_pdf_paths(lodging_paths, path)
            case "transport_tickets":
                if transport_kind == "plane":
                    _build_air_pages(_ordered_air_paths(case), path)
                elif transport_kind == "train":
                    build_train_ticket_pdf({"tickets": case["transport_records"]}, path, root=ROOT)
                else:
                    _build_mixed_transport_pages(case, path)
            case "card_receipts":
                build_card_receipt_pdf_from_paths(paths["card_receipts"], receipt_sources, path)
            case "special_circumstance":
                _write_trip_note(case, path, compiled["claim"]["allowance_days_by_person"])
            case "supporting_documents":
                _build_supporting_pdf(supporting_paths, path)
        materials.append(PackageMaterial(index, item["id"], item["name"], path))
        statuses.append({"name": item["name"], "status": "已生成", "path": str(path)})
    paper_count = len(_source_paths(case, {"paper_lodging_invoice"}))
    if paper_count:
        statuses.insert(claim_index + 1, {
            "name": "纸质住宿发票原件",
            "status": f"请手工附入 {paper_count} 张原件，照片未打印",
            "path": "",
        })

    final_pdf = base / f"{case_id}_完整报销材料包.pdf"
    manifest = build_package(
        materials,
        final_pdf,
        warnings=list(preflight["warnings"]),
        amount_checks={"status": "passed", **compiled["derived"]},
        title=f"{case_id} 完整报销材料包",
    )
    if not final_pdf.is_file() or final_pdf.stat().st_size <= 0:
        raise ValueError("完整报销材料包未能生成有效 PDF，请重新生成或联系维护人员。")
    actual_page_count = len(PdfReader(final_pdf).pages)
    if actual_page_count <= 0 or actual_page_count != int(manifest["page_count"]):
        raise ValueError("完整报销材料包页数校验失败，请重新生成或联系维护人员。")
    manifest_path = base / "材料包清单.json"
    write_manifest(manifest, manifest_path)
    result = {
        "status": "completed",
        "case_id": case_id,
        "output_directory": str(base),
        "final_pdf": str(final_pdf),
        "editable_directory": str(editable),
        "claim_xlsx": str(claim_xlsx),
        "manifest": str(manifest_path),
        "page_count": manifest["page_count"],
        "reimbursement_total": compiled["derived"]["reimbursement_total"],
        "materials": statuses,
        "warnings": preflight["warnings"],
    }
    (base / "生成结果.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result
