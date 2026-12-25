# 隐私与数据安全说明 / Privacy Policy

## 中文说明

**「差1点」在本机处理报销材料，不收集或上传票据及填报数据。**

1. **离线处理与版本检查**
   - 票据解析（PDF/OFD 文本结构提取与本地 RapidOCR 离线模型识别）、行程汇总与材料生成全部在您的本机完成，断网环境可正常运行。
   - 程序**不包含**任何云端模型调用、遥测统计（Telemetry）、埋点追踪、自动上传日志或在线票据上传接口。
   - 桌面界面通过内置 Content Security Policy 强制阻断外部网络连接（`default-src 'none'; connect-src 'none'`）。
   - 程序启动后和您点击「检查更新」时，通过 HTTPS 向腾讯云发布服务器查询签名版本清单。请求不含票据、草稿或填报信息。您确认下载新版后，程序会在软件内通过 HTTPS 下载安装包至 `%LOCALAPPDATA%\差一点\updates`，核验 Ed25519 签名、大小、SHA-256 及安装包版本信息；仅在您再次确认「关闭并安装」后才会启动安装程序。
2. **本地文件保存位置**
   - 您选取的原始票据保留在原路径，仅被本机读取。
   - 生成的可编辑 Excel 报销单、合并 PDF 及材料清单默认保存在本机桌面目录 `差一点报销材料\` 下，您可以随时查阅或删除。（若您的桌面开启了云盘自动同步，文件将遵循系统自身的同步设置。）
   - 草稿由您主动保存。填写部门、联系电话和出差事由后，程序在本机保留各字段最近使用的有效内容，供下次选择。历史号码可在联系电话输入框中清除。相关数据保存在 `%LOCALAPPDATA%\差一点\填写记录`。草稿保存填写信息和材料路径，不复制原始票据。
3. **本地诊断日志**
   - 发生程序异常时，诊断信息仅写入本机 `%LOCALAPPDATA%\差一点\diagnostics` 目录，可能包含出错时的文件名、本机路径与故障堆栈。
   - 程序**不会**自动发送诊断日志；如需人工反馈问题，请先自行检查并脱敏后再分享。

---

## English Summary

**Chayidian (差1点) processes reimbursement documents locally without collecting or uploading them.**

- **Local processing and update checks:** Document parsing, calculations, and Excel/PDF generation run on the device. The app has no analytics, telemetry, or automatic crash reporting. At startup and on request, the app queries a signed release manifest from Tencent Cloud over HTTPS without sending reimbursement or draft data. When you confirm a download, the standalone edition downloads the installer inside the app over HTTPS to `%LOCALAPPDATA%\差一点\updates`, verifies its Ed25519 signature, size, SHA-256 checksum, and embedded version metadata, and launches the installer only after a second confirmation. The WebView2 UI enforces `default-src 'none'; connect-src 'none'`.
- **Local Storage Only:** Generated Excel workbooks and merged PDF packets are saved locally to the user's Desktop (`差一点报销材料\`). Saved drafts and recent valid entries for department, phone number, and trip purpose are stored under `%LOCALAPPDATA%\差一点\填写记录` for reuse. Phone history can be cleared from the phone field. Drafts reference original file locations without copying the source documents.
- **Local Diagnostics:** If an error occurs, diagnostic logs are written exclusively to `%LOCALAPPDATA%\差一点\diagnostics` on the local machine and are never uploaded automatically. Users should review diagnostics before sharing them manually for support.
