from __future__ import annotations

import json
import sys
from io import BytesIO
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VENDORED_EASYOFD = ROOT / ".deps" / "easyofd"
sys.path.insert(0, str(ROOT))

from app.air_tickets import (
    insurance_total,
    load_air_tickets,
    ticket_total,
    validate_safe_ofd_archive,
    validate_ticket_total,
)


def _convert_ofd_to_pdf(source: Path) -> bytes:
    validate_safe_ofd_archive(source)
    try:
        from easyofd import OFD
    except ImportError:
        # Only expose the vendored package when OFD conversion is actually
        # requested.  Putting it at sys.path[0] during application import used
        # to shadow unrelated installed packages (notably charset_normalizer),
        # which could make pdfplumber fail while reading railway PDFs.
        vendor = str(VENDORED_EASYOFD)
        if vendor not in sys.path:
            sys.path.append(vendor)
        try:
            from easyofd import OFD
        except ImportError as exc:
            raise RuntimeError(
                "easyofd is not installed; run: python -m pip install --target .deps/easyofd easyofd==20260427"
            ) from exc

    converter = OFD()
    converter.read(str(source), fmt="path")
    return converter.to_pdf()


def _merge_pdfs(pdf_documents: list[bytes], output_path: Path) -> None:
    from pypdf import PageObject, PdfReader, PdfWriter, Transformation

    writer = PdfWriter()
    # The OFD declares a 230 x 133.5 mm physical page. easyofd renders the
    # content correctly but emits an oversized PDF MediaBox, so normalize the
    # physical page here to keep print output at the source document's size.
    target_width = 230 * 72 / 25.4
    target_height = 133.5 * 72 / 25.4
    for document in pdf_documents:
        reader = PdfReader(BytesIO(document))
        for page in reader.pages:
            source_width = float(page.mediabox.width)
            source_height = float(page.mediabox.height)
            target = PageObject.create_blank_page(width=target_width, height=target_height)
            target.merge_transformed_page(
                page,
                Transformation().scale(
                    sx=target_width / source_width,
                    sy=target_height / source_height,
                ),
            )
            writer.add_page(target)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as handle:
        writer.write(handle)


def main() -> None:
    if len(sys.argv) not in {3, 4}:
        raise SystemExit(
            "usage: build_air_ticket_pdf.py SOURCE_DIRECTORY OUTPUT_PDF [EXPECTED_TICKET_TOTAL]"
        )
    source_directory = Path(sys.argv[1])
    output_path = Path(sys.argv[2])
    expected_total = sys.argv[3] if len(sys.argv) == 4 else None

    tickets = load_air_tickets(source_directory)
    if expected_total is not None:
        validate_ticket_total(tickets, expected_total)

    pdf_documents = [_convert_ofd_to_pdf(ticket.source_path) for ticket in tickets]
    _merge_pdfs(pdf_documents, output_path)

    manifest = {
        "source_directory": str(source_directory),
        "output_pdf": str(output_path),
        "ticket_count": len(tickets),
        "ticket_total": f"{ticket_total(tickets):.2f}",
        "insurance_total": f"{insurance_total(tickets):.2f}",
        "sort": "travel_datetime_ascending_then_passenger_then_ticket_number",
        "tickets": [
            {
                "sequence": index,
                "source_name": ticket.source_path.name,
                "passenger_name": ticket.passenger_name,
                "ticket_number": ticket.ticket_number,
                "origin": ticket.origin,
                "destination": ticket.destination,
                "flight_number": ticket.flight_number,
                "travel_datetime": ticket.travel_datetime.isoformat(timespec="minutes"),
                "ticket_total": f"{ticket.ticket_total:.2f}",
                "insurance_fee": f"{ticket.insurance_fee:.2f}",
            }
            for index, ticket in enumerate(tickets, start=1)
        ],
    }
    manifest_path = output_path.with_suffix(".json")
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"generated={output_path}")
    print(f"manifest={manifest_path}")
    print(
        f"page_count={len(tickets)} ticket_count={len(tickets)} "
        f"ticket_total={ticket_total(tickets):.2f} insurance_total={insurance_total(tickets):.2f}"
    )
    print(
        "order="
        + " > ".join(
            f"{ticket.travel_datetime:%Y-%m-%d %H:%M}/{ticket.passenger_name}/{ticket.flight_number}"
            for ticket in tickets
        )
    )


if __name__ == "__main__":
    main()
