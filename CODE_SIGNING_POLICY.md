# Code Signing Policy / 代码签名政策

Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

---

## Scope of Signed Artifacts

Only first-party executables and installers built directly from this repository's source code are submitted for signing:

- `差一点.exe` (PyInstaller-built application launcher)
- `差1点_V*_Setup.exe` / `差一点_V*_Setup.exe` (Inno Setup Windows installer)

Upstream third-party libraries, Python runtime DLLs, and bundled ONNX Runtime / OCR dependencies are **not** re-signed.

## Team Roles & Governance

| Role | Member | Responsibility |
| :--- | :--- | :--- |
| Author / Committer / Maintainer | Liu Jing (@riverliu1989-commits, `Firenze Crane Studio`) | Develops features, maintains build workflows, verifies template and model integrity |
| Reviewer / Signing Approver | Liu Jing (@riverliu1989-commits, `Firenze Crane Studio`) | Reviews release commits, verifies GitHub Actions build logs, and manually approves production signing requests in SignPath |

Multi-Factor Authentication (MFA) is enforced on both GitHub and SignPath accounts.

## Build Provenance

- Official signed releases are built exclusively via transparent GitHub Actions workflows (`.github/workflows/release.yml`) running on GitHub-hosted `windows-latest` runners from tagged commits in this public repository.
- Local developer builds are never submitted for production signing.
- Bundled offline OCR models are verified against pinned SHA-256 checksums before packaging (`packaging/prepare_ci_models.py` and `app/offline_ocr.py`).
- Authoritative workbook templates are verified against pinned integrity records before packaging (`scripts/check_claim_template_authority.py`).

## Privacy & Network Transparency

All reimbursement document parsing, OCR inference, and Excel/PDF generation run 100% locally on the user's device without collecting, tracking, or uploading user documents or reimbursement data. The desktop UI enforces a strict CSP (`default-src 'none'; connect-src 'none'`). The application only queries a read-only Ed25519-signed release manifest over HTTPS at startup or when the user explicitly clicks "Check for Updates". See [PRIVACY.md](PRIVACY.md) for full details.
