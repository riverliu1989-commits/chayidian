# 差1点（Chayidian）

**Windows 本地离线差旅报销材料整理工具** —— 面向国内出差、仍需按纸质流程提交报销单与票据的办公场景。

用户导入电子票据（PDF / OFD）或凭证图片后，经本人核对人员、行程与费用，并按本单位标准填写补助与拟报住宿费，即可生成**可编辑的 Excel 报销单**和**带目录书签、可直接打印的合并 PDF 材料包**。

- **报销业务本地运行**：断网可用，无云端大模型调用、无票据上传接口、无遥测统计。启动后或点击「检查更新」时查询发布信息（详见 [隐私与数据安全说明](PRIVACY.md)）。
- **永久免费开源**：采用 [Apache-2.0](LICENSE) 开源协议，源代码公开可审计。
- **免管理员权限安装**：默认安装至当前用户目录，适配常规办公电脑环境。

---

## 运行环境要求

- **操作系统**：Windows 10 / 11（64 位）
- **必需组件**：Microsoft Edge WebView2 Runtime、**桌面版 Microsoft Excel**
- **兼容说明**：Word 辅助附件优先通过桌面版 Word 转换，部分导出可尝试本机 LibreOffice；**WPS、网页版 Office 及免 Office 环境暂未完成全流程验证**。

---

## 安装与使用

1. 前往本仓库的 [Releases](../../releases) 页面免费下载最新版本的 `差1点_V*_Setup.exe`（安装包约 135 MB，内置全部本地离线 OCR 模型）及对应 `SHA256.txt` 校验文件。
2. 安装并打开「差1点」，通过「添加」选取交通票据（12306 铁路电子客票 PDF、航空行程单/电子发票 PDF/OFD）、住宿发票（电子 PDF 或纸质拍照）、支付记录（选填）及单位自有审批表等辅助材料（选填）；驾车出行可使用专用入口。
3. 核对人员、行程、金额及缺失补填项。补助默认按 180 元/人/自然日计算（为软件默认值，可勾选「补助调整」按每日标准或总额覆盖）；拟报住宿费可在 0 元至票面总额间据实填写。
4. 生成材料后，在完成页直接打开 Excel 或预览合并 PDF（默认输出在桌面 `差一点报销材料\` 目录）。签字、审批和提交按本单位现有流程办理。
5. 启动后自动检查新版，也可点击「检查更新」。发现新版时，可在浏览器下载安装包。

### 明确能力边界

- 本工具提供内置通用格式的可编辑 Excel 报销单，**不承诺自动套用各单位专属表样**，单位自有表单可作为辅助材料附入整包末尾。
- 本工具负责辅助解析、规则校验与打印排版，**不跳过人工核对，不对接财务审批/入账/税务验真系统**。

---

## 本地构建与自动化发布

### 本地完整构建（含 Excel 导出验收与 UI 自检）

在已安装 Python 3.13、`requirements.txt` 依赖、Inno Setup 6 及桌面版 Microsoft Excel 的 Windows 环境中运行：

```powershell
pip install -r requirements.txt
python packaging/prepare_ci_models.py
.\packaging\build_local.ps1
```

### 开源安全门禁与一站式迭代发布

1. **开源前隐私与安全门禁**（每次提交或推送前可单独运行）：

   ```powershell
   python -B -X utf8 packaging/security_gate.py
   ```

2. **一站式发版总控脚本**（自动完成升版、隐私门禁、全量测试、打包自检、推标送签，以及签后上云与生成杀软加白申诉单）：

   ```powershell
   # 阶段 1：升级版本号、跑通门禁与全量自检打包，并推送 Tag 触发 GitHub Actions + SignPath 签名
   .\packaging\release_oneclick.ps1 -Mode Prepare -Version 1.3.6 -PushTag

   # 阶段 2：在 SignPath 审批并下载已签名安装包放入 release\ 后，一键验签、签发 latest.json、更新落地页并同步 COS
   .\packaging\release_oneclick.ps1 -Mode Publish
   ```

   如需本地离线预演阶段 2（不联网上传），可传入 `-DryRun -AllowUnsigned`。

### 腾讯云版本清单（单独使用）

本地构建完成后，也可在发布电脑单独运行以下命令，用新版安装包生成签名清单（安装包及发布私钥从本地读取）：

```powershell
python -B -X utf8 packaging/sign_update_manifest.py
```

如需指定私钥位置或填写更新说明，可传入 `--private-key` 或 `--notes-file`。为兼容旧版客户端，签名保留原更新产品名和下载文件名。将新版安装包以清单 `payload.filename` 指定的文件名发布至 `releases/chayidian/<三段版本号>/`。确认下载文件的 SHA-256 与清单一致后，将 `release/cloud/latest.json` 发布到同一存储桶的 `releases/chayidian/latest.json`。该清单应使用 `Cache-Control: no-cache, no-store, max-age=0`。签名有效期为 90 天。

### GitHub Actions 云端发布流水线

推送形如 `v1.2.2` 的 Git Tag 后，`.github/workflows/release.yml` 会在 `windows-latest` 托管环境自动校验模板、拉取并按 SHA-256 校验离线 OCR 模型、通过 PyInstaller 与 Inno Setup 构建安装包、提交代码签名并发布至 GitHub Releases。

---

## Overview (English)

**Chayidian (差1点)** is a free, open-source Windows desktop utility for organizing domestic business travel reimbursement materials in China. Reimbursement work runs offline.

- **What it does:** Reads local electronic travel invoices/tickets (PDF/OFD) and optional receipt images using deterministic text/XML extraction and bundled offline RapidOCR (ONNX Runtime) models, guides the user through manual verification, and produces an editable Excel claim sheet alongside a bookmarked, print-ready merged PDF packet.
- **Privacy:** Documents and reimbursement data stay on the device. The app contacts the release server at startup and when you request an update check. See [PRIVACY.md](PRIVACY.md).
- **License:** [Apache License 2.0](LICENSE). All releases are free to download from GitHub Releases.

## Distribution & Verification

- **Microsoft Store (MSIX):** Official Store packages are automatically signed by Microsoft upon certification.
- **Standalone Installer (`.exe`):** Built transparently via GitHub Actions from tagged commits with published SHA-256 digests. See [CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md) for our build provenance and signing roadmap.
