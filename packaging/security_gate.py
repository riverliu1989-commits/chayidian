"""Pre-open-source security and privacy gate for Chayidian (差1点)."""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IGNORED_DIRS = {"build", "dist", "release", "diagnostics", "__pycache__", ".git", ".venv", "venv"}
SECRET_SUFFIXES = {".pem", ".key", ".pfx", ".p12", ".dpapi", ".secret"}
TEXT_SUFFIXES = {".py", ".js", ".html", ".css", ".md", ".json", ".yml", ".yaml", ".iss", ".ps1", ".spec", ".txt"}
LOCAL_RULES_FILE = ".security_gate_local.txt"

_LOCAL_PATH_PATTERN = re.compile(
    r"(?:C:\\+|/)+Users(?:\\+|/)(?!(?:Public|Default|All Users|runneradmin)\b)[A-Za-z0-9._-]+",
    re.IGNORECASE,
)
_PHONE_PATTERN = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ALLOWED_SAMPLE_PHONES = {"13800138000", "13900000000", "13000000000"}
_SENSITIVE_TEXT_RULES = (
    ("腾讯云 AKID 密钥", re.compile(r"AKID[0-9A-Za-z]{16,}")),
    ("PEM 私钥内容", re.compile(r"BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY")),
    ("开发者本机路径", _LOCAL_PATH_PATTERN),
)


def _load_local_extra_patterns(root: Path) -> list[re.Pattern[str]]:
    rules_path = root / LOCAL_RULES_FILE
    if not rules_path.is_file():
        return []
    patterns: list[re.Pattern[str]] = []
    for raw_line in rules_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        patterns.append(re.compile(line, re.IGNORECASE))
    return patterns


def _is_ignored(path: Path) -> bool:
    return any(part in IGNORED_DIRS for part in path.relative_to(ROOT).parts)


def run_gate(root: Path = ROOT) -> list[str]:
    issues: list[str] = []
    extra_patterns = _load_local_extra_patterns(root)

    gitignore = root / ".gitignore"
    if not gitignore.is_file():
        issues.append("[高危] 缺少 .gitignore 文件")
    else:
        gitignore_text = gitignore.read_text(encoding="utf-8", errors="replace")
        for entry in ("build/", "dist/", "release/", "diagnostics/", LOCAL_RULES_FILE):
            if entry not in gitignore_text:
                issues.append(f"[高危] .gitignore 未排除目录或文件: {entry}")

    index_html = root / "app" / "ui" / "index.html"
    if not index_html.is_file():
        issues.append("[高危] 缺少 app/ui/index.html")
    else:
        html_text = index_html.read_text(encoding="utf-8", errors="replace")
        if "connect-src 'none'" not in html_text:
            issues.append("[高危] app/ui/index.html 缺少 connect-src 'none' CSP 策略")

    for path in sorted(root.rglob("*")):
        if not path.is_file() or _is_ignored(path):
            continue
        if path.name == LOCAL_RULES_FILE:
            continue
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()

        if path.name == ".env" or path.name.startswith(".env.") or suffix in SECRET_SUFFIXES:
            issues.append(f"[高危] 发现疑似密钥或凭据文件: {rel}")
            continue

        if suffix == ".xlsx":
            try:
                with zipfile.ZipFile(path) as archive:
                    for member in archive.namelist():
                        if "printerSettings" in member:
                            issues.append(f"[高危] XLSX 包含打印机缓存 {member}: {rel}")
                        if member in {"xl/workbook.xml", "docProps/core.xml", "docProps/app.xml"}:
                            xml_text = archive.read(member).decode("utf-8", errors="replace")
                            if (
                                "absPath" in xml_text
                                or _LOCAL_PATH_PATTERN.search(xml_text)
                                or any(p.search(xml_text) for p in extra_patterns)
                            ):
                                issues.append(f"[高危] XLSX 元数据 {member} 含本机路径或敏感信息: {rel}")
            except zipfile.BadZipFile:
                issues.append(f"[高危] XLSX 文件无法解析: {rel}")
            continue

        if suffix in TEXT_SUFFIXES and rel != "packaging/security_gate.py":
            text = path.read_text(encoding="utf-8", errors="replace")
            for label, pattern in _SENSITIVE_TEXT_RULES:
                if pattern.search(text):
                    issues.append(f"[高危] 命中{label}: {rel}")
            for match in _PHONE_PATTERN.finditer(text):
                if match.group(0) not in _ALLOWED_SAMPLE_PHONES:
                    issues.append(f"[高危] 命中疑似手机号: {rel}")
                    break
            if any(p.search(text) for p in extra_patterns):
                issues.append(f"[高危] 命中本地私有隐私规则: {rel}")

    return issues


def main() -> int:
    issues = run_gate(ROOT)
    if issues:
        print("[FAIL] Security & privacy gate failed:", file=sys.stderr)
        for item in issues:
            print(f"  - {item}", file=sys.stderr)
        return 2
    print("[PASS] Security & privacy gate passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
