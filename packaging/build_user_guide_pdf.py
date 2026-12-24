"""Build the bundled 2-page A4 user guide & security commitment PDF via headless Edge."""
from __future__ import annotations

import base64
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "docs" / "差1点_使用说明与安全承诺.pdf"

EDGE_CANDIDATES = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)


def _data_uri(path: Path, mime: str = "image/png") -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _find_edge() -> Path:
    for candidate in EDGE_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("未找到 Microsoft Edge 可执行文件，无法生成无头 PDF。")


def build_guide_html() -> str:
    app_icon = _data_uri(ROOT / "app" / "assets" / "travel_assistant_icon_v12.png")
    contact_qr = _data_uri(ROOT / "app" / "ui" / "contact-qr.png")
    contact_brand = _data_uri(ROOT / "app" / "ui" / "contact-brand.png")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>差1点（Chayidian）使用说明、安全承诺与边界声明</title>
<style>
  @page {{
    size: A4;
    margin: 12mm 14mm;
  }}
  * {{
    box-sizing: border-box;
    -webkit-print-color-adjust: exact;
    print-color-adjust: exact;
  }}
  html, body {{
    margin: 0;
    padding: 0;
    font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", "Segoe UI", sans-serif;
    color: #1a2433;
    font-size: 10pt;
    line-height: 1.52;
    background: #ffffff;
  }}
  .page {{
    width: 100%;
    position: relative;
  }}
  .page-break {{
    page-break-after: always;
    break-after: page;
  }}
  .header {{
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 14px;
    border-radius: 10px;
    background: linear-gradient(135deg, #f3f7fa 0%, #eef6f4 100%);
    border: 1px solid #d5e3e0;
    margin-bottom: 12px;
  }}
  .header img.app-icon {{
    width: 44px;
    height: 44px;
    border-radius: 10px;
    flex-shrink: 0;
  }}
  .header-title {{
    margin: 0;
    font-size: 15.5pt;
    font-weight: 700;
    color: #122033;
    letter-spacing: -0.01em;
  }}
  .header-sub {{
    margin: 2px 0 0;
    font-size: 9pt;
    color: #0f766e;
    font-weight: 600;
  }}
  .tag-strip {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 11px;
  }}
  .tag {{
    display: inline-block;
    font-size: 8.2pt;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    background: #ecfdf5;
    color: #0f766e;
    border: 1px solid #b7e4d8;
  }}
  .tag.neutral {{
    background: #f1f5f9;
    color: #334155;
    border-color: #cbd5e1;
  }}
  h2 {{
    margin: 11px 0 6px;
    font-size: 11.2pt;
    font-weight: 700;
    color: #122033;
    border-left: 3.5px solid #0f766e;
    padding-left: 8px;
  }}
  .card {{
    background: #fafbfc;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 9px 12px;
    margin-bottom: 8px;
  }}
  .warn-card {{
    background: #fffbeb;
    border: 1px solid #fde68a;
    border-left: 4px solid #b45309;
    border-radius: 8px;
    padding: 9px 12px;
    margin-bottom: 8px;
  }}
  .warn-title {{
    color: #92400e;
    font-weight: 700;
    margin-bottom: 3px;
  }}
  ul, ol {{
    margin: 4px 0 0;
    padding-left: 18px;
  }}
  li {{
    margin-bottom: 3px;
  }}
  .steps-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    margin-bottom: 8px;
  }}
  .step-box {{
    background: #ffffff;
    border: 1px solid #dbe3ec;
    border-radius: 8px;
    padding: 8px 10px;
  }}
  .step-num {{
    display: inline-block;
    font-size: 8.5pt;
    font-weight: 700;
    color: #ffffff;
    background: #0f766e;
    border-radius: 4px;
    padding: 1px 6px;
    margin-bottom: 4px;
  }}
  .step-box h3 {{
    margin: 0 0 3px;
    font-size: 10pt;
    color: #1a2433;
  }}
  .step-box p {{
    margin: 0;
    font-size: 8.9pt;
    color: #475569;
    line-height: 1.45;
  }}
  .trust-list {{
    display: grid;
    grid-template-columns: 1fr;
    gap: 6px;
    margin-bottom: 9px;
  }}
  .trust-row {{
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-left: 3.5px solid #0f766e;
    border-radius: 7px;
    padding: 7px 11px;
    font-size: 9.2pt;
    line-height: 1.46;
  }}
  .trust-row strong {{
    color: #0f766e;
  }}
  code {{
    font-family: Consolas, "Courier New", monospace;
    font-size: 8.6pt;
    background: #eef2f6;
    color: #0f172a;
    padding: 1px 4px;
    border-radius: 3px;
  }}
  .author-box {{
    background: #f4f8f7;
    border: 1px solid #cce3de;
    border-radius: 8px;
    padding: 10px 12px;
    margin-bottom: 10px;
    font-size: 9.2pt;
    line-height: 1.5;
  }}
  .contact-panel {{
    display: flex;
    align-items: center;
    gap: 14px;
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 10px;
    padding: 10px 13px;
    margin-bottom: 10px;
  }}
  .contact-panel img.qr {{
    width: 84px;
    height: 84px;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    flex-shrink: 0;
  }}
  .contact-info {{
    flex: 1;
    font-size: 9pt;
    line-height: 1.5;
    color: #334155;
  }}
  .contact-info strong {{
    color: #122033;
    font-size: 9.8pt;
  }}
  .brand-footer {{
    text-align: center;
    padding-top: 6px;
    border-top: 1px dashed #cbd5e1;
  }}
  .brand-footer img {{
    height: 44px;
    width: auto;
    display: inline-block;
  }}
  .page-foot {{
    margin-top: 4px;
    font-size: 8pt;
    color: #64748b;
    display: flex;
    justify-content: space-between;
  }}
</style>
</head>
<body>

<div class="page page-break">
  <div class="header">
    <img class="app-icon" src="{app_icon}" alt="差1点图标">
    <div>
      <h1 class="header-title">差1点（Chayidian）使用说明、安全承诺与边界声明</h1>
      <p class="header-sub">出差回来，只需一点 · 面向国内纸质报销流程的 Windows 本地差旅票据整理工具</p>
    </div>
  </div>

  <div class="tag-strip">
    <span class="tag">100% 本地解析票据 · 断网可用</span>
    <span class="tag">Apache-2.0 永久免费 · 开源可审计</span>
    <span class="tag neutral">免管理员权限安装 · 零广告无弹窗</span>
  </div>

  <h2>一、运行环境要求（使用前请确认）</h2>
  <div class="warn-card">
    <div class="warn-title">必需桌面组件与兼容性真实说明</div>
    <ul>
      <li><b>操作系统</b>：Windows 10 / Windows 11（64 位），默认安装到当前用户目录，<b>无需管理员权限</b>。</li>
      <li><b>必需环境</b>：Microsoft Edge WebView2 Runtime（Win11 通常自带）与 <b>桌面版 Microsoft Excel</b>。</li>
      <li><b>兼容边界</b>：Word 辅助附件优先通过桌面版 Word 转换，部分导出可尝试本机 LibreOffice；<b>WPS、网页版 Office 及免 Office 环境暂未完成全流程验证</b>，请优先在装有桌面版 Microsoft Excel 的办公电脑使用。</li>
    </ul>
  </div>

  <h2>二、四步完成一次差旅报销材料整理</h2>
  <div class="steps-grid">
    <div class="step-box">
      <span class="step-num">步骤 1</span>
      <h3>点击「添加」选取材料</h3>
      <p>支持 12306 铁路电子客票（PDF）、航空行程单与全电发票（PDF/OFD）、住宿发票（PDF 或纸质拍照）、公务卡/支付截图（选填），以及单位自有审批单等辅助材料（选填）；驾车出行可点专用入口。</p>
    </div>
    <div class="step-box">
      <span class="step-num">步骤 2</span>
      <h3>本地结构化提取与缺项标出</h3>
      <p>PDF/OFD 走确定性文本与 XML 解析，纸质票与支付截图调用随包内置的本地 RapidOCR 模型识别（这正是安装包约 140 MB 的原因），<b>不调云端大模型、不猜数字</b>，缺项自动高亮提示。</p>
    </div>
    <div class="step-box">
      <span class="step-num">步骤 3</span>
      <h3>人工核对与按标准调整</h3>
      <p>经本人核对人员、行程、票价与补充信息；软件内置默认补助标准（180 元/人/自然日）仅作演示与预设，可勾选「补助调整」按每日标准或总额覆盖；拟报住宿费可在 0 至票面总额间据实填报，支持本机保存草稿。</p>
    </div>
    <div class="step-box">
      <span class="step-num">步骤 4</span>
      <h3>一次生成可交付报销材料</h3>
      <p>确认后自动输出至桌面 <code>差一点报销材料\\</code> 目录：包含<b>内置通用格式的可编辑 Excel 报销单</b>（自动汇总费用与补助），以及<b>带目录书签、按顺序排齐的可直接打印合并 PDF 材料包</b>。</p>
    </div>
  </div>

  <h2>三、明确的能力边界（避免无效期待）</h2>
  <div class="card">
    <ul>
      <li><b>不承诺自动套用任意单位专属表样</b>：各单位财务表格字段、列序、盖章位差异极大，本工具输出内置通用标准的可编辑 Excel，方便复制粘贴或微调；单位自有审批单等表格可作为「辅助材料」附入合并 PDF 末尾。</li>
      <li><b>不跳过人工核对，不取代财务审核</b>：本工具仅做本地票据解析、查重防错、汇总计算与打印排版，不对接任何单位内部财务审批、入账或税务验真系统，最终签字与提交请按本单位现行规矩办理。</li>
    </ul>
  </div>

  <div class="page-foot">
    <span>差1点（Chayidian）· 随包说明书</span>
    <span>第 1 页 / 共 2 页</span>
  </div>
</div>

<div class="page">
  <h2>四、五重数据安全与隐私承诺（公开源码可审计）</h2>
  <div class="trust-list">
    <div class="trust-row">
      <strong>1. 报销业务 100% 本地离线，拔掉网线也能用：</strong>
      全部票据解析、离线 OCR 推理、金额汇总与 Excel/PDF 导出均在您的 Windows 本机完成。程序不含任何云端大模型接口、无票据上传接口、无用户行为埋点或遥测统计。
    </div>
    <div class="trust-row">
      <strong>2. 桌面界面强网络隔离：</strong>
      软件界面（WebView2）内置严格内容安全策略（<code>default-src 'none'; connect-src 'none'</code>），从界面层阻断任何未授权外部网络请求。
    </div>
    <div class="trust-row">
      <strong>3. 唯一只读联网行为（仅用于检查新版）：</strong>
      仅在软件启动后或您主动点击「检查更新」时，通过 HTTPS（TLS 1.2+、禁止重定向）向发布服务器只读查询经 Ed25519 数字签名校验的静态版本清单（<code>latest.json</code>）。请求<b>绝不包含任何票据、草稿、个人信息或设备统计</b>；确认下载新版时，将由系统默认浏览器打开公开下载页。
    </div>
    <div class="trust-row">
      <strong>4. 本机存储位置透明可控：</strong>
      您导入的原始票据保留在原路径，仅被本机读取；生成的报销材料默认保存于桌面 <code>差一点报销材料\\</code>；主动保存的草稿及部门/电话/事由复用记录保存在 <code>%LOCALAPPDATA%\\差一点\\填写记录</code>（电话历史可在界面随时清除）；异常诊断仅保存在本机 <code>%LOCALAPPDATA%\\差一点\\diagnostics</code>，永不自动外发。
    </div>
    <div class="trust-row">
      <strong>5. 开源可审计与分发验证：</strong>
      源代码以 Apache-2.0 协议完整公开于 GitHub（<code>https://github.com/riverliu1989-commits/chayidian</code>），独立安装包由 GitHub Actions 云端透明构建并公示 SHA-256 校验值；微软应用商店版由微软官方审核并自动签名。
    </div>
  </div>

  <h2>五、为什么永久免费 &amp; 关于作者</h2>
  <div class="author-box">
    <p style="margin:0 0 6px;">
      <b>作者与工作室：</b>刘京（RiverLiu） · Firenze Crane Studio（哈工大工科背景，持网络安全等级测评师、数据安全评估师资质，长期专注面向传统办公场景的安全离线提效工具与渐进式 AI 落地实践）。
    </p>
    <p style="margin:0 0 6px;">
      <b>为什么永久免费：</b>软件最初是为了帮自己和身边常出差的同事减少电子票据整理、算账、贴票的重复手工活；因为 100% 在用户本地运行，不存在持续的云端服务器与大模型推理成本，干脆以开源形式永久免费分享、交个朋友。软件绝不弹广告、不套路收费、不逼迫转发。
    </p>
    <p style="margin:0;color:#0f766e;font-weight:600;">
      <b>免费边界与交流合作：</b>开源免费版仅维持通用标准，不做一对一表样定制；如果这次报销真帮您省了心，欢迎直接发给同办公室常出差的同事。如属单位集体流程适配、离线轻量化工具微改造或企事业单位安全合规 AI 专题内训交流，欢迎扫码或邮件联系评估。
    </p>
  </div>

  <div class="contact-panel">
    <img class="qr" src="{contact_qr}" alt="联系二维码">
    <div class="contact-info">
      <strong>扫码关注后续更新与安全提效工具分享</strong><br>
      • 开源仓库与 Releases：<code>https://github.com/riverliu1989-commits/chayidian</code><br>
      • 问题反馈与合作联系邮箱：<code>fcstudio2019@163.com</code>（反馈报错日志前，请先确认已脱敏个人敏感路径）<br>
      • 提示：如需给同事转发安装包，建议连同官方下载校验页的 SHA-256 校验码或本说明书一并转发，放心核验使用。
    </div>
  </div>

  <div class="brand-footer">
    <img src="{contact_brand}" alt="Firenze Crane Studio · 幕后力量">
  </div>
  <div class="page-foot">
    <span>Firenze Crane Studio · 完整隐私条款与签名政策详见仓库 PRIVACY.md / CODE_SIGNING_POLICY.md</span>
    <span>第 2 页 / 共 2 页</span>
  </div>
</div>

</body>
</html>
"""


def build_pdf(output_path: Path = DEFAULT_OUTPUT) -> Path:
    edge = _find_edge()
    output_path = output_path.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    html = build_guide_html()

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        html_path = tmp / "user_guide.html"
        pdf_tmp = tmp / "user_guide.pdf"
        user_data_dir = tmp / "edge_profile"
        html_path.write_text(html, encoding="utf-8")

        cmd = [
            str(edge),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={user_data_dir}",
            "--no-pdf-header-footer",
            f"--print-to-pdf={pdf_tmp}",
            html_path.as_uri(),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        if result.returncode != 0 or not pdf_tmp.is_file():
            raise RuntimeError(
                f"无头 Edge 生成 PDF 失败 (code={result.returncode}): {result.stderr or result.stdout}"
            )
        shutil.copyfile(pdf_tmp, output_path)
    return output_path


def main() -> int:
    pdf_path = build_pdf()
    print(f"[OK] Generated user guide PDF: {pdf_path} ({pdf_path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
