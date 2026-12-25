# Code Signing & Distribution Policy / 代码签名与分发政策

- **Microsoft Store (MSIX):** Official Microsoft Store packages (`Windows.FullTrustApplication`) are automatically signed by Microsoft upon Store certification.
- **Standalone Installer (`.exe`):** Built transparently via GitHub Actions from tagged commits in this public repository with published SHA-256 digests. When community adoption thresholds or an appropriate code signing certificate are in place, official standalone builds will also carry Authenticode code signing.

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
| Reviewer / Release Approver | Liu Jing (@riverliu1989-commits, `Firenze Crane Studio`) | Reviews release commits, verifies GitHub Actions build logs, and approves Store submissions or signing requests |

Multi-Factor Authentication (MFA) is enforced on GitHub and release publishing accounts.

## Build Provenance

- Official signed releases are built exclusively via transparent GitHub Actions workflows (`.github/workflows/release.yml`) running on GitHub-hosted `windows-latest` runners from tagged commits in this public repository.
- Local developer builds are never submitted for production signing.
- Bundled offline OCR models are verified against pinned SHA-256 checksums before packaging (`packaging/prepare_ci_models.py` and `app/offline_ocr.py`).
- Authoritative workbook templates are verified against pinned integrity records before packaging (`scripts/check_claim_template_authority.py`).

## Privacy & Network Transparency

All reimbursement document parsing, OCR inference, and Excel/PDF generation run 100% locally on the user's device without collecting, tracking, or uploading user documents or reimbursement data. The desktop UI enforces a strict CSP (`default-src 'none'; connect-src 'none'`). The application only queries a read-only Ed25519-signed release manifest over HTTPS at startup or when the user explicitly clicks "Check for Updates". When the user confirms a download, the standalone edition downloads the installer directly over HTTPS (TLS 1.2+, redirects disabled) into `%LOCALAPPDATA%\差一点\updates`, verifies its Ed25519 signature, size, SHA-256 digest, and embedded version metadata, and launches the installer only after a second explicit user confirmation. Microsoft Store (MSIX) builds disable external update checks and rely on Store-managed updates. See [PRIVACY.md](PRIVACY.md) for full details.
