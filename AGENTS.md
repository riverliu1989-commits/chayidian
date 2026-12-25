# Chayidian (差1点) Development & Release Rules

This repository contains the open-source (Apache-2.0) general edition of **Chayidian (差1点)**. All maintainers and coding assistants working in this repository must follow these security, packaging, and release rules.

---

## 1. Security & Quality Guardrails

Do not change the travel claim template, its fixed bilingual text, layout, or styles without explicit user permission. Only populate the mapped input fields during export.

1. **Sanitized Excel Templates Only**:
   - `app/templates/travel_claim_final_render_master.xlsx` and `app/templates/travel_claim_final_source.xlsx` must remain free of developer machine paths (`x15ac:absPath`) and printer hardware blobs (`xl/printerSettings/*`).
   - Run `python -B -X utf8 scripts/check_claim_template_authority.py` before any build or release.
2. **Excel Cell Formula & XML Control-Character Protection**:
   - Any text written to worksheet cells via `app/travel_claim.py` must pass through `_sanitize_cell_text()` to strip illegal XML 1.0 control characters and prefix strings starting with `=`, `+`, `-`, or `@` with `'`.
3. **OFD & Input File Bounds**:
   - All `.ofd` parsing and PDF conversion entry points must validate the archive via `validate_safe_ofd_archive()` in `app/air_tickets.py` (blocking path traversal, zip bombs, and `<!DOCTYPE` / `<!ENTITY` declarations).
   - Source files enforce the size cap defined in `app/source_files.py` (`MAX_SOURCE_FILE_BYTES`).
4. **Diagnostic Path Redaction**:
   - `app/diagnostics.py` must redact the user's home directory (`%USERPROFILE%`) before writing local diagnostic JSON files.
5. **Network & Update Verification Transparency**:
   - Document parsing, RapidOCR inference, and Excel/PDF generation run 100% locally offline. The WebView2 UI enforces `default-src 'none'; connect-src 'none'`.
   - `app/cloud_update.py` and `app/software_update.py` enforce `https://`, `TLSv1_2+`, disabled HTTP redirects, exact release host/path validation, anti-rollback state checks, Ed25519 signature verification (`app/update_signing.py`), and PE metadata / SHA-256 verification before user-confirmed installation. Never describe the application as making "zero network connections" in signing policies or store descriptions; always state accurately that update checks perform a read-only HTTPS GET for the signed `latest.json` manifest (and in-app download upon user confirmation) without sending user data.
   - Keep `LEGACY_APP_NAME` (`差一点`) in the COS update channel filename and `payload.product_name` so existing clients upgrade cleanly.
6. **Antivirus-Friendly Packaging**:
   - Keep PyInstaller `upx=False`, Inno Setup `SolidCompression=no`, and `PrivilegesRequired=lowest`. Do not add obfuscators, packers, auto-start hooks, or unnecessary elevation.
7. **PowerShell 5.1 Compatibility**:
   - Save `.ps1` scripts with a single UTF-8 BOM. Wrap native `python` / `PyInstaller` calls with `$ErrorActionPreference = 'Continue'` and explicitly verify `$LASTEXITCODE`.
8. **Strict Open-Source Boundary & Immutable Versions**:
   - Never commit private signing keys (`.pem`, `.dpapi`), internal unit files, or personal phone numbers. Always run `python -B -X utf8 packaging/security_gate.py` before committing or pushing.
   - Increment `app/version.py` (`APP_VERSION`) for every release; never overwrite an already published version.

---

## 2. Standard Verification & Release Commands

- **Pre-push security & privacy gate**:
  ```powershell
  python -B -X utf8 packaging/security_gate.py
  ```
- **Unit tests & local full build (requires desktop Microsoft Excel & Inno Setup 6)**:
  ```powershell
  .\packaging\build_local.ps1
  ```
- **One-click prepare & push tag for CI + SignPath dual-binary signing** (or pass `-SignThumbprint` for local signing):
  ```powershell
  .\packaging\release_oneclick.ps1 -Mode Prepare -Version 1.3.6 -PushTag
  ```
- **Recommended Zero-Alarm Two-Phase Release (`Stage` -> 360/WDSI pre-clearance -> `Promote`)**:
  ```powershell
  .\packaging\release_oneclick.ps1 -Mode Stage
  # Paste clipboard MD5/SHA-256 packet into 360/WDSI & confirm green scan, then flip latest.json live:
  .\packaging\release_oneclick.ps1 -Mode Promote
  ```
- **Single-step publish** (replaces `Stage` + `Promote` when pre-clearance is already done):
  ```powershell
  .\packaging\release_oneclick.ps1 -Mode Publish
  ```
  *(Use `-DryRun -AllowUnsigned` only for local offline rehearsal.)*
- **Mandatory Codex Auto-Trigger Rule on Version Bumps**:
  - Whenever an AI assistant increases `APP_VERSION` in `app/version.py`, it must immediately sync `packaging/travel_assistant.iss` (or prompt `release_oneclick.ps1 -Mode Prepare -Version <ver>`) and explicitly ask the maintainer whether to run the release pipeline (`Prepare` -> `Stage` -> `Promote`) right away.
