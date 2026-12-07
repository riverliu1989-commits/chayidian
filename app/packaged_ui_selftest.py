"""Exercise the packaged desktop page and Python bridge without network or data."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from app.runtime_paths import RESOURCE_ROOT, USER_DATA_ROOT
from app.version import APP_NAME, APP_VERSION_LABEL


def run_ui_selftest() -> int:
    directory = Path(os.environ.get('TRAVEL_ASSISTANT_SELFTEST_DIR', USER_DATA_ROOT / '界面自检'))
    directory.mkdir(parents=True, exist_ok=True)
    result_file = directory / '界面自检结果.json'
    result = {'status': 'started', 'checks': [], 'detail': ''}

    def save() -> None:
        result_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')

    save()
    try:
        from app.desktop_ui import DesktopApi, _protect_native_window, desktop_html
        import webview

        class OfflineApi(DesktopApi):
            def dispatch(self, action, payload=None):
                # Synthetic form interactions only; no files or network actions.
                if action not in {'state', 'patch'}:
                    return {'ok': False, 'message': '界面自检不执行此操作。'}
                return super().dispatch(action, payload)

        api = OfflineApi()
        html = desktop_html()
        marker = "'use strict';"
        if marker not in html:
            raise RuntimeError('页面自检标记无法注入。')
        html = html.replace(marker, marker + 'window.__verification=true;', 1)
        webview.settings['ALLOW_DOWNLOADS'] = False
        webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = False
        window = webview.create_window(f'{APP_NAME} · 安装界面自检', html=html, js_api=api,
            width=1536, height=1024, min_size=(960, 720), frameless=True, easy_drag=False,
            shadow=True, text_select=True, zoomable=False, background_color='#FFFFFF')
        api._window = window

        def wait_for(expression: str) -> None:
            for _ in range(100):
                if window.evaluate_js(expression):
                    return
                time.sleep(.1)
            raise RuntimeError('界面检查超时：' + expression)

        def capture(name: str) -> None:
            from System import Action
            from System.IO import File
            from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
            stream = File.Create(str(directory / name))
            tasks = []
            try:
                def start_capture():
                    tasks.append(window.native.browser.webview.CoreWebView2.CapturePreviewAsync(
                        CoreWebView2CapturePreviewImageFormat.Png, stream))
                window.native.Invoke(Action(start_capture))
                tasks[0].GetAwaiter().GetResult()
            finally:
                stream.Dispose()

        def exercise() -> None:
            try:
                window.events.loaded.wait(30)
                _protect_native_window(window)
                for _ in range(100):
                    if window.evaluate_js('Boolean(window.pywebview?.api?.dispatch && state && state.stage === 1)'):
                        break
                    time.sleep(.2)
                else:
                    raise RuntimeError('本地页面或 Python 桥初始化超时。')
                result['checks'].append('local_page_and_bridge')
                wait_for("document.querySelector('.slogan')?.textContent === '出差回来，只需一点' "
                         f"&& document.querySelector('#version')?.textContent === {json.dumps(APP_VERSION_LABEL)}")
                wait_for(f"document.querySelector('.title-drag strong')?.textContent === {json.dumps(APP_NAME)}"
                         " && document.querySelector('.studio-wordmark span')?.textContent === 'RiverLiu'"
                         " && document.querySelector('[data-action=contact] svg') !== null")
                result['checks'].append('app_brand_and_contact_entry')
                wait_for("""(() => {
                    const steps = document.querySelector('#steps').getBoundingClientRect();
                    const drafts = document.querySelector('.sidebar-actions').getBoundingClientRect();
                    const support = document.querySelector('.sidebar-support').getBoundingClientRect();
                    return drafts.top >= steps.bottom && Math.abs(support.top - drafts.bottom - 16) < 1;
                })()""")
                result['checks'].append('draft_actions_above_sidebar_support')
                wait_for("""['transport_ticket','lodging_invoice'].every(category => {
                    const card = document.querySelector('[data-category="' + category + '"]').closest('.upload-card');
                    return card.querySelector('.icon-tile svg')?.getAttribute('viewBox') === '0 0 48 48';
                })""")
                capture('01-upload.png')
                window.evaluate_js("document.querySelector('[data-action=contact]').click(); true")
                wait_for("""(() => {
                    const card = document.querySelector('.contact-card');
                    if (!card || ![...card.querySelectorAll('img')].every(img => img.complete && img.naturalWidth)) return false;
                    const {width, height} = card.getBoundingClientRect();
                    const brand = card.querySelector('.contact-brand').getBoundingClientRect();
                    const qr = card.querySelector('.contact-qr').getBoundingClientRect();
                    return Math.abs(width - height) < 1 && Math.abs(brand.height - height / 4) < 1
                        && qr.width > 208 && qr.width === qr.height
                        && card.querySelector('.contact-email').textContent.trim() === 'fcstudio2019@163.com'
                        && document.activeElement === card.querySelector('.contact-close');
                })()""")
                capture('07-contact.png')
                window.evaluate_js("document.querySelector('.contact-close').click(); true")
                wait_for("!document.querySelector('.contact-card') && document.activeElement.dataset.action === 'contact'")
                result['checks'].append('square_contact_dialog_and_close_button')
                found = window.evaluate_js("""(() => {
                    const control = document.querySelector('[data-field="special_trip"]');
                    if (!control || control.checked || state.case.special_trip) return false;
                    control.click();
                    return true;
                })()""")
                if not found:
                    raise RuntimeError('未找到可操作的特殊行程控件。')
                for _ in range(100):
                    if window.evaluate_js("Boolean(state.case.special_trip && document.querySelector('[data-field=\"special_trip\"]')?.checked)"):
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError('控件操作未通过 Python 桥更新页面状态。')
                if not api._controller.case.get('special_trip'):
                    raise RuntimeError('控件操作未更新 Python 中的状态。')
                result['checks'].append('checkbox_to_python_and_back')

                controller = api._controller
                controller.self_drive('示例甲 示例乙')
                controller.recognize()
                controller.patch_form({'special_trip': False, 'departure_city': '杭州',
                    'destination': '宁波', 'start_date': '2026-09-05', 'end_date': '2026-09-06',
                    'reason': '业务交流'})
                window.evaluate_js("call('state'); true")
                wait_for("state.stage === 2 && state.case.allowance.final_amount === '720.00' && !document.querySelector('[data-field=allowance_standard]') && !document.querySelector('[data-field=allowance_total]')")
                capture('02-default-allowance.png')
                result['checks'].append('default_180_per_person_per_day')

                window.evaluate_js("document.querySelector('[data-field=allowance_adjusted]').click(); true")
                wait_for("state.case.allowance_adjusted && document.querySelector('[data-field=allowance_standard]')?.value === '180'")
                window.evaluate_js("document.querySelector('.allowance-section').scrollIntoView({block:'center'}); true")
                capture('03-daily-adjustment.png')
                window.evaluate_js("const input=document.querySelector('[data-field=allowance_standard]'); input.value='73.50'; input.dispatchEvent(new Event('input',{bubbles:true})); true")
                wait_for("state.case.allowance.final_amount === '294.00'")
                window.evaluate_js("document.querySelector('[data-field=allowance_mode][value=total]').click(); true")
                wait_for("state.case.allowance_mode === 'total' && !document.querySelector('[data-field=allowance_standard]') && Boolean(document.querySelector('[data-field=allowance_total]'))")
                window.evaluate_js("const input=document.querySelector('[data-field=allowance_total]'); input.value='100.25'; input.dispatchEvent(new Event('input',{bubbles:true})); true")
                wait_for("state.case.allowance.final_amount === '100.25' && state.case.allowance_standard === ''")
                wait_for("document.querySelectorAll('[name=allowance_mode]:checked').length === 1 && document.querySelector('#allowance-mode-label').textContent.includes('二选一')")
                capture('04-total-adjustment.png')
                result['checks'].append('exclusive_daily_and_total_modes')

                window.evaluate_js("const input=document.querySelector('[data-field=allowance_total]'); input.value=''; input.dispatchEvent(new Event('change',{bubbles:true})); true")
                wait_for("state.case.allowance.final_amount === '0.00'")
                result['checks'].append('empty_adjustment_is_zero')
                window.evaluate_js("document.querySelector('[data-field=allowance_mode][value=daily]').click(); true")
                wait_for("state.case.allowance_mode === 'daily' && document.querySelector('[data-field=allowance_standard]')?.value === '180' && state.case.allowance_total === ''")
                window.evaluate_js("document.querySelector('[data-field=special_trip]').click(); true")
                wait_for("state.case.special_trip && Boolean(document.querySelector('.special-box [data-field=allowance_adjusted]'))")
                capture('05-special-trip.png')
                result['checks'].append('special_trip_shares_allowance_controls')
                window.evaluate_js("document.querySelector('[data-field=allowance_adjusted]').click(); true")
                wait_for("!state.case.allowance_adjusted && state.case.allowance_standard === '180' && state.case.allowance_total === '' && state.case.allowance.final_amount === '720.00'")
                result['checks'].append('disable_adjustment_restores_default')
                window.resize(960, 720)
                wait_for("window.innerWidth <= 960")
                window.evaluate_js("document.querySelector('[data-field=allowance_adjusted]').click(); true")
                wait_for("state.case.allowance_adjusted && Boolean(document.querySelector('[data-field=allowance_standard]'))")
                window.evaluate_js("document.querySelector('.allowance-section').scrollIntoView({block:'center'}); true")
                capture('06-small-window.png')
                wait_for("document.documentElement.scrollWidth <= window.innerWidth && document.querySelector('#page').scrollWidth <= document.querySelector('#page').clientWidth")
                result['checks'].append('minimum_window_no_horizontal_overflow')
                window.evaluate_js("document.querySelector('[data-action=contact]').click(); true")
                wait_for("state.stage === 2 && Boolean(document.querySelector('.contact-card'))")
                window.evaluate_js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true})); true")
                wait_for("!document.querySelector('.contact-card') && document.activeElement.dataset.action === 'contact'")
                controller.patch_form({'special_trip': False})
                controller.change_stage(3)
                window.evaluate_js("call('state'); true")
                wait_for("state.stage === 3")
                window.evaluate_js("document.querySelector('[data-action=contact]').click(); true")
                wait_for("Boolean(document.querySelector('.contact-card'))")
                result['checks'].append('contact_available_across_stages_and_escape_closes')
                errors = window.evaluate_js('window.__uiErrors || []')
                if errors:
                    raise RuntimeError('页面脚本错误：' + str(errors))
                result['checks'].append('no_page_script_errors')
                result['status'] = 'passed'
            except Exception as error:
                result['status'] = 'failed'
                result['detail'] = f'{type(error).__name__}: {error}'
            finally:
                save()
                api._allow_close = True
                window.destroy()

        webview.start(exercise, gui='edgechromium', private_mode=True,
            icon=str(RESOURCE_ROOT / 'app' / 'assets' / 'travel_assistant_v12.ico'))
        if result['status'] != 'passed':
            if result['status'] == 'started':
                result.update(status='failed', detail='界面自检未执行完毕。')
                save()
            return 1
        return 0
    except Exception as error:
        result.update(status='failed', detail=f'{type(error).__name__}: {error}')
        save()
        return 1
