"""Local WebView desktop shell. Financial rules remain in the existing services."""
from __future__ import annotations

import base64
import io
import json
import os
import secrets
import sys
import threading
import time
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.case_draft import apply_extraction_to_case
from app.case_file import compile_case
from app.desktop_storage import DesktopStorage
from app.diagnostics import write_failure_diagnostic
from app.extraction import (
    accept_recognized_document, add_manual_field, blocking_extraction_issues, field_map,
)
from app.local_ui import (
    ALLOWED_SUFFIXES, EDITOR_FIELDS, FIELD_LABELS, LEGACY_CATEGORY_LABELS,
    UPLOAD_CATEGORIES, case_input_fingerprint, crop_brand_logo, document_label, document_review_state,
    has_case_progress, make_case_id, process_uploaded_materials, review_state_counts,
    stage2_missing_business, transport_kind_from_report,
)
from app.lodging import derive_lodging_details
from app.locations import normalize_report_locations
from app.rules import local_allowance_rate, traveller_days, money, nonnegative_money
from app.runtime_paths import RESOURCE_ROOT, USER_DATA_ROOT
from app.source_files import detect_file_type, sha256_file
from app.version import APP_DISPLAY_NAME, APP_NAME, APP_VERSION_LABEL


def empty_case() -> dict:
    return {
        'schema_version': 1, 'case_id': make_case_id(), 'travellers': [],
        'department': '', 'contact': '', 'reason': '', 'destination': '',
        'start_date': '', 'end_date': '', 'reimbursement_date': date.today().isoformat(),
        'departure_city': '', 'local_trip': False, 'local_vehicle': 'none', 'transport_kind': '', 'allowance_standard': '180',
        'allowance_adjusted': False, 'allowance_mode': 'daily',
        'allowance_total': '', 'lodging_adjusted': False, 'lodging_reimbursement': '',
        'cash_advance': 0, 'attachments': {'lodging_invoices': 0, 'other_reimbursable_invoices': 0},
        'lodging': {}, 'journeys': [], 'transport_records': [], 'payment_records': [],
        'special_trip': False, 'special_trip_source': '', 'special_trip_manual_override': False,
        'special_events': [], 'detected_special_events': [], 'special_events_manual_override': False,
        'special_reason': '', 'special_dates_confirmed': False, 'manual_trip_fields': [],
    }


def allowance_display(case: dict, compiled: dict | None = None, *, pending: bool = False) -> dict:
    try:
        start = date.fromisoformat(case["start_date"])
        end = date.fromisoformat(case["end_date"])
        people = max((int(row["person_count"]) for row in case.get("journeys", [])),
                     default=len(case["travellers"]))
        days = (end - start).days + 1
        by_person = traveller_days(case, start, end)
        daily_rate = nonnegative_money(case["allowance_standard"] or 0, "每日补助")
        if case.get("local_trip") and not case.get("allowance_adjusted"):
            daily_rate = local_allowance_rate(case.get("local_vehicle", "none"))
        if case["allowance_total"]:
            amount = nonnegative_money(case["allowance_total"], "补助总额")
            description = f"按填报总额 {amount:.2f} 元"
        else:
            if days < 1 or people < 1:
                raise ValueError("请确认出差人和日期。")
            units = sum(by_person.values()) if by_person else people * days
            amount = money(units * daily_rate)
            basis = "、".join(f"{name} {count}天" for name, count in by_person.items()) if by_person else f"{people}人 × {days}天"
            if case.get('local_trip'):
                basis = ('请公车，' if case.get('local_vehicle') == 'official' else '未请公车，') + f'{len(by_person)}人 × 1天'
            elif by_person:
                basis += f"（共{units}人天）"
            description = f"{basis} × {daily_rate:.2f}元 = {amount:.2f} 元"
        return {"final_amount": f"{amount:.2f}", "explanation": description,
                "status": "confirmed" if compiled and not pending else "provisional"}
    except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError):
        return {"final_amount": None, "explanation": "请先确认出差人数和日期。", "status": "pending"}


class DesktopController:
    """One serialized in-memory case; no JS-supplied paths or arbitrary case writes."""

    def __init__(self, storage: DesktopStorage | None = None):
        self.case = empty_case()
        self.pending = {category: [] for category in UPLOAD_CATEGORIES}
        self.storage = storage if storage is not None else DesktopStorage()
        self.stage = 1
        self.result = None
        self.result_fingerprint = None
        self.stale = False
        self.revision = 0
        self.last_error = 'NONE'
        self.busy = False
        self.lock = threading.RLock()

    def invalidate(self):
        if self.result and (any(self.pending.values()) or case_input_fingerprint(self.case) != self.result_fingerprint):
            self.result = self.result_fingerprint = None
            self.stale = True

    def review_gate(self):
        report = self.case.get('extraction_report')
        issues = blocking_extraction_issues(report) if isinstance(report, dict) else ['材料尚未识别']
        if any(self.pending.values()):
            issues.insert(0, '新增材料尚未识别，请返回上传并识别。')
        missing = stage2_missing_business(self.case)
        return issues, missing

    def state(self):
        self.invalidate()
        report = self.case.get('extraction_report', {})
        documents = []
        for doc in report.get('documents', []):
            documents.append({
                'id': doc['source_id'], 'name': doc.get('original_name', ''),
                'kind': doc.get('document_type', 'unknown'), 'label': document_label(doc),
                'state': document_review_state(doc), 'fields': field_map(doc),
                'issues': doc.get('issues', []), 'category': doc.get('category', ''),
            })
        sources = []
        for category, paths in self.pending.items():
            for index, path in enumerate(paths):
                sources.append({'id': f'{category}:{index}', 'name': path.name,
                    'label': UPLOAD_CATEGORIES[category][0], 'type': detect_file_type(path).upper(),
                    'pending': True, 'paper': category == 'paper_lodging_invoice'})
        for record in self.case.get('source_files', []):
            sources.append({'id': record['id'], 'name': record['original_name'],
                'label': LEGACY_CATEGORY_LABELS.get(record['category'], record['category']),
                'type': str(record.get('file_type', '')).upper(), 'pending': False,
                'paper': record['category'] == 'paper_lodging_invoice'})
        issues, missing = self.review_gate()
        traffic = sum((money(r.get('amount', r.get('ticket_total', 0))) + money(r.get('insurance_fee', 0))
                       for r in self.case.get('transport_records', [])), Decimal(0))
        lodging = derive_lodging_details(self.case)
        basic_keys = (
            'travellers', 'department', 'contact', 'reason', 'destination', 'departure_city', 'start_date', 'end_date',
            'reimbursement_date', 'local_trip', 'local_vehicle', 'transport_kind', 'allowance_standard', 'allowance_total',
            'allowance_adjusted', 'allowance_mode',
            'lodging_adjusted', 'lodging_reimbursement', 'special_trip', 'special_events', 'detected_special_events',
            'special_reason', 'special_dates_confirmed',
        )
        defaults = empty_case()
        case = {key: deepcopy(self.case.get(key, defaults[key])) for key in basic_keys}
        if case['local_trip'] and not case.get('allowance_adjusted'):
            case['allowance_standard'] = str(int(local_allowance_rate(case['local_vehicle'])))
        case.update(lodging=lodging, traffic=f'{traffic:.2f}', expense=f'{traffic + money(lodging.get("actual_amount", 0)):.2f}')
        try:
            days = (date.fromisoformat(str(case['end_date'])) - date.fromisoformat(str(case['start_date']))).days + 1
        except ValueError:
            days = 0
        case['days'] = days
        preflight = None
        if self.stage == 3:
            from app.package_service import preflight_case
            preflight = preflight_case(self.case)
        compiled = preflight.get('compiled') if preflight else None
        if not preflight:
            try:
                compiled = compile_case(self.case)
            except (ValueError, TypeError, KeyError, InvalidOperation, OverflowError):
                compiled = None
        case['allowance'] = allowance_display(self.case, compiled, pending=any(self.pending.values()))
        if preflight:
            preflight = {key: preflight[key] for key in ('ready', 'summary', 'blockers', 'warnings', 'notes', 'material_order')}
            if issues or missing:
                preflight['ready'] = False
                missing_messages = ['请补充：' + '、'.join(missing)] if missing else []
                preflight['blockers'] = list(dict.fromkeys([*issues, *missing_messages, *preflight['blockers']]))
        return {'revision': self.revision, 'version': APP_VERSION_LABEL, 'stage': self.stage,
            'case': case, 'sources': sources, 'documents': documents,
            'counts': review_state_counts(report), 'issues': issues, 'missing': missing,
            'can_review_next': not issues and not missing, 'preflight': preflight,
            'result': deepcopy(self.result), 'stale': self.stale, 'busy': self.busy,
            'has_progress': has_case_progress(self.case, self.pending, self.result),
            'draft_available': self.storage.draft_available(),
            'field_history': self.storage.field_history(),
            'error_code': self.last_error}

    def save_draft(self, *, overwrite: bool):
        if self.result or not has_case_progress(self.case, self.pending):
            raise ValueError('没有需要保存的未完成填报。')
        self.storage.save_draft(self.case, self.pending, self.stage, overwrite=overwrite)

    def resume_draft(self, *, replace: bool) -> str:
        if has_case_progress(self.case, self.pending, self.result) and not replace:
            raise ValueError('请确认是否用草稿替换当前填写内容。')
        case, pending, stage, notice = self.storage.load_draft(empty_case())
        previous = self.case, self.pending, self.stage, self.result, self.result_fingerprint, self.stale
        self.case, self.pending, self.stage = case, pending, stage
        self.result = self.result_fingerprint = None
        self.stale = False
        try:
            self.state()
        except (ValueError, TypeError, KeyError, AttributeError, InvalidOperation, OSError) as error:
            self.case, self.pending, self.stage, self.result, self.result_fingerprint, self.stale = previous
            raise ValueError('草稿无法恢复，当前填写内容已保留。') from error
        self.last_error = 'NONE'
        return notice

    def patch_form(self, values):
        strings = {'local_vehicle', 'department', 'contact', 'reason', 'reimbursement_date', 'destination', 'departure_city',
                   'special_reason', 'start_date', 'end_date', 'allowance_standard',
                   'allowance_total', 'allowance_mode', 'lodging_reimbursement'}
        flags = {'special_trip', 'special_dates_confirmed', 'allowance_adjusted', 'lodging_adjusted'}
        allowed = strings | flags | {'special_events'}
        if not isinstance(values, dict) or values.keys() - allowed:
            raise ValueError('不支持的表单字段。')
        updated = deepcopy(self.case)
        dates_changed = any(key in values and values[key] != self.case.get(key) for key in ('start_date', 'end_date'))
        for key, value in values.items():
            if key in strings:
                if not isinstance(value, str) or len(value) > (500 if key == 'special_reason' else 2000):
                    raise ValueError('填写内容过长或格式不正确。')
                updated[key] = value.strip()
            elif key in flags:
                if not isinstance(value, bool):
                    raise ValueError('选项格式不正确。')
                updated[key] = value
            elif key == 'special_events':
                if not isinstance(value, list) or any(v not in {'refund', 'reschedule', 'itinerary_adjustment'} for v in value):
                    raise ValueError('请选择有效特殊事项。')
                updated[key] = list(dict.fromkeys(value))
                if updated[key] != self.case.get(key):
                    updated['special_events_manual_override'] = True
        if updated['allowance_mode'] not in {'daily', 'total'}:
            raise ValueError('请选择补助计算方式：每日每人补助或补助总额（二选一）。')
        if all(str(values.get(key, '')).strip() for key in ('allowance_standard', 'allowance_total')):
            raise ValueError('每日每人补助与补助总额仅可填写一项。')
        if updated.get('local_trip') and updated['local_vehicle'] != self.case.get('local_vehicle', 'none'):
            updated['allowance_adjusted'] = False
        default_rate = str(int(local_allowance_rate(updated.get('local_vehicle', 'none')))) if updated.get('local_trip') else '180'
        if not updated['allowance_adjusted']:
            updated.update(allowance_mode='daily', allowance_standard=default_rate, allowance_total='')
        elif updated['allowance_mode'] == 'total':
            updated['allowance_standard'] = ''
        else:
            updated['allowance_total'] = ''
            if self.case['allowance_mode'] != 'daily' and 'allowance_standard' not in values:
                updated['allowance_standard'] = default_rate
        if 'lodging_adjusted' not in values and 'lodging_reimbursement' in values and updated['lodging_reimbursement']:
            updated['lodging_adjusted'] = True
        if not updated['lodging_adjusted']:
            updated['lodging_reimbursement'] = ''
        if updated['special_trip'] != self.case.get('special_trip'):
            updated.update(special_trip_manual_override=True, special_trip_source='manual')
        if 'destination' in values and updated['destination'] != self.case.get('destination', ''):
            updated['manual_trip_fields'] = sorted(set(updated['manual_trip_fields']) | {'destination'})
            updated['self_drive_destination_source'] = 'user'
        if updated.get('local_trip') and 'start_date' in values and 'end_date' not in values:
            updated['end_date'] = updated['start_date']
        if dates_changed:
            updated['special_dates_confirmed'] = False
            updated['manual_trip_fields'] = sorted(set(updated.get('manual_trip_fields', [])) | {'start_date', 'end_date'})
            updated['lodging']['nights_source'] = 'itinerary'
            if updated.get('transport_kind') == 'self_drive':
                updated['self_drive_dates_source'] = 'user'
            updated['lodging'] = derive_lodging_details(updated)
        self.case = updated
        self.invalidate()

    def add_paths(self, category, paths):
        if category not in ALLOWED_SUFFIXES:
            raise ValueError('未知材料类别。')
        existing = {p.resolve() for paths in self.pending.values() for p in paths}
        existing.update(Path(r['original_path']).resolve() for r in self.case.get('source_files', []) if r.get('original_path'))
        rejected = []
        for value in paths:
            path = Path(value).resolve()
            if path.suffix.lower() not in ALLOWED_SUFFIXES[category] or not path.is_file():
                rejected.append(path.name)
            elif path not in existing:
                self.pending[category].append(path)
                existing.add(path)
        self.invalidate()
        return '以下文件格式不支持或无法读取：' + '、'.join(rejected) if rejected else ''

    def remove(self, ids):
        # IDs identify current entries, never file-system paths.
        selected = set(ids)
        for category, paths in self.pending.items():
            self.pending[category] = [p for index, p in enumerate(paths) if f'{category}:{index}' not in selected]
        self.invalidate()

    def local_trip(self, names, vehicle='none'):
        travellers = list(dict.fromkeys(names.replace('、', ' ').replace('，', ' ').replace(',', ' ').split()))
        if not travellers:
            raise ValueError('请填写全部出差人姓名。')
        rate = local_allowance_rate(vehicle)
        if not self.case.get('local_trip'):
            day = self.case.get('start_date') or date.today().isoformat()
            self.case.update(local_trip=True, start_date=day, end_date=day,
                destination='本市', departure_city='本市',
                transport_kind='local', journeys=[], special_dates_confirmed=False, manual_trip_fields=[],
                allowance_adjusted=False)
        if vehicle != self.case.get('local_vehicle') or not self.case.get('allowance_adjusted'):
            self.case.update(allowance_standard=str(int(rate)), allowance_adjusted=False,
                             allowance_mode='daily', allowance_total='')
        self.case['local_vehicle'] = vehicle
        self.case['travellers'] = travellers
        self.invalidate()

    def clear_local(self):
        if self.case.get('local_trip'):
            defaults = empty_case()
            for key in ('local_trip', 'local_vehicle', 'transport_kind', 'travellers', 'journeys', 'manual_trip_fields',
                        'start_date', 'end_date', 'destination', 'allowance_standard', 'departure_city',
                        'allowance_mode', 'allowance_adjusted', 'allowance_total'):
                self.case[key] = defaults[key]
            self.invalidate()

    def self_drive(self, names):
        if self.pending['transport_ticket'] or any(r['category'] in {'transport_ticket', 'air_ticket', 'train_ticket'} for r in self.case.get('source_files', [])):
            raise ValueError('已有交通票据；如需改为驾车，请重新填报。')
        travellers = list(dict.fromkeys(names.replace('，', ' ').replace(',', ' ').split()))
        if not travellers:
            raise ValueError('请填写全部同行人姓名。')
        self.clear_local()
        self.case.update(travellers=travellers, transport_kind='self_drive',
            transport_records=[], journeys=[])
        self.invalidate()

    def recognize(self):
        if not any(self.pending.values()) and not self.case.get('source_files') and self.case['transport_kind'] not in {'self_drive', 'local'}:
            raise ValueError('请先添加本次差旅材料。')
        updated = process_uploaded_materials(deepcopy(self.case), {k: list(v) for k, v in self.pending.items()})
        self.case = updated
        self.pending = {category: [] for category in UPLOAD_CATEGORIES}
        self.stage = 2
        self.invalidate()

    def change_stage(self, stage, *, allow_incomplete=False):
        if stage not in {1, 2, 3}:
            raise ValueError('未知步骤。')
        if stage >= 2 and not self.case.get('extraction_report'):
            raise ValueError('请先识别材料。')
        if stage == 3 and not allow_incomplete:
            issues, missing = self.review_gate()
            if issues or missing:
                raise ValueError('\n'.join(issues[:5] + (['请补充：' + '、'.join(missing)] if missing else [])))
        self.stage = stage

    def _commit_report(self, report):
        updated = deepcopy(self.case)
        kind = transport_kind_from_report(report)
        if kind:
            updated['transport_kind'] = kind
        updated = apply_extraction_to_case(updated, report)
        self.case = updated
        self.invalidate()

    def confirm(self, source_id=None):
        report = deepcopy(self.case.get('extraction_report', {}))
        if not report:
            raise ValueError('请先识别材料。')
        if source_id and not any(d['source_id'] == source_id for d in report['documents']):
            raise ValueError('请选择当前票据。')
        failures = []
        for doc in report.get('documents', []):
            if source_id and doc['source_id'] != source_id:
                continue
            try:
                accept_recognized_document(report, doc['source_id'])
            except ValueError as error:
                failures.append(f'{doc.get("original_name", "材料")}：{error}')
        self._commit_report(report)
        return '\n'.join(failures)

    def edit_document(self, source_id, kind, values):
        report = deepcopy(self.case.get('extraction_report', {}))
        doc = next((d for d in report.get('documents', []) if d['source_id'] == source_id), None)
        if not doc:
            raise ValueError('请选择当前票据。')
        old_kind = doc.get('document_type')
        if kind != old_kind and not (old_kind == 'unknown_transport' and kind in {'air_ticket', 'train_ticket'}):
            raise ValueError('不支持更改当前材料的类型。')
        allowed = set(EDITOR_FIELDS.get(kind, ()))
        if not allowed or not isinstance(values, dict) or values.keys() - allowed:
            raise ValueError('不支持的票据字段。')
        doc.update(document_type=kind, status='needs_confirmation', issues=[])
        for key, value in values.items():
            value = str(value).strip()
            if key in {'ticket_total', 'insurance_fee', 'amount', 'total_amount'} and value:
                number = money(value)
                if not number.is_finite() or number < 0:
                    raise ValueError('金额必须为非负数。')
            if key in {'travel_date', 'invoice_date'} and value:
                date.fromisoformat(value)
            if key in {'travel_datetime', 'transaction_time'} and value:
                datetime.fromisoformat(value)
            if key == 'travel_time' and value:
                datetime.strptime(value, '%H:%M')
            if key == 'category' and value not in {'ticket', 'lodging', 'insurance', 'other'}:
                raise ValueError('请选择对应费用。')
            if key == 'expense_type' and value not in {'ticket', 'reschedule_fee', 'refund_fee'}:
                raise ValueError('请选择票据性质。')
            add_manual_field(report, source_id, key, value)
        normalize_report_locations(report)
        accept_recognized_document(report, source_id)
        self._commit_report(report)

    def edit_trip(self, values):
        if not isinstance(values, dict) or set(values) != {'travellers', 'destination', 'start_date', 'end_date'}:
            raise ValueError('请填写完整行程。')
        start, end = (date.fromisoformat(str(values[k])) for k in ('start_date', 'end_date'))
        if self.case.get('local_trip') and start != end:
            raise ValueError('市内出差仅限当天。')
        if end < start:
            raise ValueError('返回日期不能早于出发日期。')
        names = list(dict.fromkeys(str(values['travellers']).replace('，', ' ').replace(',', ' ').split()))
        if not names or not str(values['destination']).strip():
            raise ValueError('请填写出差人和目的地。')
        updated = deepcopy(self.case)
        values = dict(values, travellers=names)
        changed = {k for k, v in values.items() if v != self.case.get(k)}
        updated.update(values)
        updated['manual_trip_fields'] = sorted(set(updated.get('manual_trip_fields', [])) | changed)
        if changed & {'start_date', 'end_date'}:
            updated['special_dates_confirmed'] = False
            updated['lodging']['nights_source'] = 'itinerary'
        if updated.get('transport_kind') == 'self_drive':
            updated.update(self_drive_dates_source='user', self_drive_destination_source='user')
        updated['lodging'] = derive_lodging_details(updated)
        self.case = updated
        self.invalidate()

    def generate(self, warnings_confirmed):
        from app.package_service import generate_reimbursement_package, preflight_case
        self.change_stage(3)
        self.check_sources()
        check = preflight_case(self.case)
        if not check['ready']:
            raise ValueError('\n'.join(check['blockers']))
        if check['warnings'] and not warnings_confirmed:
            raise ValueError('请先确认生成前提示。')
        snapshot = deepcopy(self.case)
        result = generate_reimbursement_package(snapshot)
        self.check_sources()
        self.result = result
        self.result_fingerprint = case_input_fingerprint(snapshot)
        self.stale = False
        self.invalidate()

    def reorder_materials(self, ids):
        from app.package_service import preflight_case
        if self.stage != 3 or self.result:
            raise ValueError('请在生成前调整材料顺序。')
        current = [
            item['id'] for item in preflight_case(self.case)['material_order']
            if item['id'] != 'paper_lodging_original'
        ]
        if (not isinstance(ids, list) or len(ids) != len(current)
                or not all(isinstance(item, str) for item in ids) or set(ids) != set(current)):
            raise ValueError('材料清单已变化，请按当前清单重新排序。')
        if ids != current:
            self.case['material_order_ids'] = list(ids)
            self.invalidate()

    def generate_direct(self):
        from app.direct_package import generate_direct_package
        from app.package_service import desktop_output_root
        if self.stage != 3 or any(self.pending.values()):
            raise ValueError('请先完成材料读取，再进入生成前检查。')
        self.check_sources()
        snapshot = deepcopy(self.case)
        allowance = allowance_display(snapshot)['final_amount']
        result = generate_direct_package(snapshot, allowance, desktop_output_root() / '差一点报销材料')
        self.check_sources()
        self.result = result
        self.result_fingerprint = case_input_fingerprint(snapshot)
        self.stale = False

    def check_sources(self):
        for record in self.case.get('source_files', []):
            try:
                unchanged = sha256_file(Path(record['archived_path'])) == record['sha256']
            except OSError:
                unchanged = False
            if not unchanged:
                self.result = self.result_fingerprint = None
                self.stale = True
                raise ValueError('材料原件已变化或无法读取，请返回重新识别并生成。')

    def output_path(self, target):
        self.invalidate()
        if not self.result:
            raise ValueError('信息已修改，请重新生成后查看或打印。')
        self.check_sources()
        if target not in {'final_pdf', 'claim_xlsx', 'output_directory'}:
            raise ValueError('未知输出。')
        path = Path(self.result[target])
        if not path.exists():
            raise ValueError('生成文件已移动，请重新生成。')
        return path


class DesktopApi:
    """pywebview exposes only dispatch; internal attributes are intentionally private."""

    def __init__(self, controller=None):
        self._controller = controller or DesktopController()
        self._window = None
        self._allow_close = False
        self._maximized = False
        self._update = None
        self._update_lock = threading.Lock()

    def _check_update(self):
        from app.cloud_update import UpdateCheckError, check_for_update
        from app.software_update import find_staged_update

        # Network checks do not use the reimbursement controller or its busy flag.
        update_root = USER_DATA_ROOT / 'updates'
        with self._update_lock:
            self._update = None
        try:
            envelope = check_for_update(update_root=update_root)
        except UpdateCheckError as error:
            return {'ok': False, 'message': str(error)}
        if envelope is None:
            return {'ok': True, 'message': '当前没有可用的新版本。'}
        release = envelope['payload']
        staged = find_staged_update(update_root, envelope)
        if staged is not None:
            with self._update_lock:
                self._update = staged
            return {
                'ok': True,
                'update': {
                    'remote': False,
                    'version': staged.version,
                    'notes': release.get('notes', ''),
                },
            }
        with self._update_lock:
            self._update = envelope
        return {
            'ok': True,
            'update': {
                'remote': True,
                'version': release['version'],
                'notes': release.get('notes', ''),
                'size': release.get('size', 0),
            },
        }

    def _download_update(self):
        from app.cloud_update import UpdateCheckError, download_update_package, is_msix_packaged

        if is_msix_packaged():
            return {'ok': False, 'message': '微软商店版由 Microsoft Store 自动管理更新。'}
        with self._update_lock:
            envelope = self._update
        if not isinstance(envelope, dict):
            return {'ok': False, 'message': '请先检查更新。'}
        try:
            package = download_update_package(envelope, USER_DATA_ROOT / 'updates')
        except UpdateCheckError as error:
            return {'ok': False, 'message': str(error)}
        with self._update_lock:
            self._update = package
        return {
            'ok': True,
            'update': {
                'remote': False,
                'version': package.version,
                'notes': envelope.get('payload', {}).get('notes', ''),
            },
        }

    def dispatch(self, action, payload=None):
        c = self._controller
        allowed = {'state', 'patch', 'choose', 'remove', 'self_drive', 'clear_drive', 'recognize',
            'stage', 'confirm', 'edit_document', 'edit_trip', 'generate',
            'open_source', 'output', 'restart', 'window', 'check_update', 'download_update',
            'install_update'}
        allowed.update({'reorder_materials', 'local_trip', 'clear_local'})
        allowed.update({'save_draft', 'resume_draft', 'remember_field', 'forget_field'})
        if action not in allowed or not isinstance(payload or {}, dict):
            return {'ok': False, 'message': '不支持的操作。'}
        if action == 'check_update':
            return self._check_update()
        if action == 'download_update':
            return self._download_update()
        payload = payload or {}
        with c.lock:
            if c.busy:
                return {'ok': False, 'message': '当前任务正在运行，请稍候。'}
            c.busy = True
        try:
            message = ''
            if action == 'patch':
                c.patch_form(payload)
            elif action == 'save_draft':
                c.save_draft(overwrite=payload.get('overwrite') is True)
            elif action == 'resume_draft':
                message = c.resume_draft(replace=payload.get('replace') is True)
            elif action == 'remember_field':
                c.storage.remember_field(payload.get('field'), payload.get('value'))
            elif action == 'forget_field':
                c.storage.forget_field(payload.get('field'))
            elif action == 'reorder_materials':
                c.reorder_materials(payload.get('ids'))
            elif action == 'choose':
                import webview
                category = payload.get('category')
                if category not in ALLOWED_SUFFIXES:
                    raise ValueError('未知材料类别。')
                switching = category == 'transport_ticket' and c.case['transport_kind'] == 'self_drive'
                if switching and payload.get('switch_confirmed') is not True:
                    raise ValueError('请确认切换为票据识别模式。')
                filters = ';'.join('*' + suffix for suffix in sorted(ALLOWED_SUFFIXES[category]))
                selected = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                    file_types=(f'支持的文件 ({filters})',))
                if selected:
                    message = c.add_paths(category, selected)
                    if switching and c.pending['transport_ticket']:
                        c.case.update(transport_kind='')
                        c.invalidate()
            elif action == 'remove':
                c.remove(payload.get('ids', []))
            elif action == 'local_trip':
                c.local_trip(str(payload.get('names', '')), payload.get('local_vehicle', 'none'))
            elif action == 'clear_local':
                c.clear_local()
            elif action == 'self_drive':
                c.self_drive(str(payload.get('names', '')))
            elif action == 'clear_drive':
                c.case.update(transport_kind='', journeys=[])
                c.invalidate()
            elif action == 'recognize':
                c.recognize()
            elif action == 'stage':
                c.change_stage(payload.get('stage'), allow_incomplete=payload.get('preview') is True)
            elif action == 'confirm':
                message = c.confirm(payload.get('id'))
            elif action == 'edit_document':
                c.edit_document(payload.get('id'), payload.get('kind'), payload.get('values'))
            elif action == 'edit_trip':
                c.edit_trip(payload)
            elif action == 'generate':
                if payload.get('direct_confirmed') is True:
                    c.generate_direct()
                else:
                    c.generate(payload.get('warnings_confirmed') is True)
            elif action == 'open_source':
                doc = next((d for d in c.case.get('extraction_report', {}).get('documents', []) if d['source_id'] == payload.get('id')), None)
                if not doc:
                    raise ValueError('请选择当前票据。')
                source = Path(doc['source_path'])
                if not source.is_file():
                    raise ValueError('原件不存在，请重新取得原件。')
                os.startfile(source)
            elif action == 'output':
                printing = payload.get('print') is True
                if printing and payload.get('confirmed') is not True:
                    raise ValueError('请先确认打印。')
                target = payload.get('target', 'final_pdf')
                if printing and target != 'final_pdf':
                    raise ValueError('仅支持打印完整 PDF。')
                path = c.output_path(target)
                try:
                    os.startfile(path, 'print' if printing else 'open')
                except OSError as error:
                    raise ValueError('系统默认程序未能打开或打印，请检查 PDF 阅读器，或打开输出文件夹。') from error
            elif action == 'install_update':
                from app.cloud_update import is_msix_packaged
                from app.software_update import UpdatePackage, launch_update_installer

                if is_msix_packaged():
                    raise ValueError('微软商店版由 Microsoft Store 自动管理更新。')
                with self._update_lock:
                    update = self._update
                if payload.get('confirmed') is not True or not isinstance(update, UpdatePackage):
                    raise ValueError('请先下载并确认安装包。')
                launch_update_installer(update)
                self._allow_close = True
                self._window.destroy()
            elif action == 'restart':
                if has_case_progress(c.case, c.pending, c.result) and payload.get('confirmed') is not True:
                    raise ValueError('请确认清空当前填报。已生成文件会保留。')
                c.case = empty_case()
                c.pending = {category: [] for category in UPLOAD_CATEGORIES}
                c.stage = 1
                c.result = c.result_fingerprint = None
                c.stale = False
            elif action == 'window':
                command = payload.get('command')
                if command == 'minimize':
                    self._window.minimize()
                elif command == 'maximize':
                    self._window.restore() if self._maximized else self._window.maximize()
                    self._maximized = not self._maximized
                elif command == 'close':
                    if has_case_progress(c.case, c.pending, c.result) and payload.get('confirmed') is not True:
                        raise ValueError('请确认退出；本轮不保存未完成的填报。')
                    self._allow_close = True
                    self._window.destroy()
                elif command == 'resize':
                    edges = {'left': 10, 'right': 11, 'top': 12, 'top-left': 13,
                        'top-right': 14, 'bottom': 15, 'bottom-left': 16, 'bottom-right': 17}
                    edge = payload.get('edge')
                    if edge not in edges:
                        raise ValueError('未知窗口边缘。')
                    import ctypes
                    from ctypes import wintypes
                    user32 = ctypes.WinDLL('user32', use_last_error=True)
                    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                    user32.SendMessageW.restype = wintypes.LPARAM
                    user32.ReleaseCapture()
                    user32.SendMessageW(int(self._window.native.Handle.ToInt64()), 0xA1, edges[edge], 0)
                else:
                    raise ValueError('未知窗口操作。')
            with c.lock:
                c.revision += 1
                state = c.state()
                state['busy'] = False
            return {'ok': True, 'state': state, 'message': message}
        except Exception as error:
            from app.package_service import user_facing_error
            if action in {'recognize', 'generate'}:
                c.last_error = 'MATERIAL_RECOGNITION_FAILED' if action == 'recognize' else 'PACKAGE_GENERATION_FAILED'
                diagnostic = write_failure_diagnostic(error, operation='材料识别' if action == 'recognize' else '材料生成', case=c.case)
                detail = user_facing_error(error) + f'\n\n诊断记录：{diagnostic}'
            else:
                detail = str(error) if isinstance(error, (ValueError, InvalidOperation)) else user_facing_error(error)
            reply = {'ok': False, 'message': detail}
            try:
                with c.lock:
                    c.revision += 1
                    state = c.state()
                    state['busy'] = False
                reply['state'] = state
            except Exception:
                pass  # Preserve the actionable original error if a damaged case cannot render.
            return reply
        finally:
            with c.lock:
                c.busy = False


def desktop_html() -> str:
    folder = RESOURCE_ROOT / 'app' / 'ui'
    nonce = secrets.token_urlsafe(18)
    logo = io.BytesIO()
    crop_brand_logo(RESOURCE_ROOT / 'app' / 'assets' / 'Studio_Circle_source.png', 108).save(logo, format='PNG')
    logo_uri = 'data:image/png;base64,' + base64.b64encode(logo.getvalue()).decode('ascii')
    icon_bytes = (RESOURCE_ROOT / 'app' / 'assets' / 'travel_assistant_icon_v12.png').read_bytes()
    icon_uri = 'data:image/png;base64,' + base64.b64encode(icon_bytes).decode('ascii')
    html = (folder / 'index.html').read_text(encoding='utf-8')
    for name in ('qr', 'brand'):
        data = base64.b64encode((folder / f'contact-{name}.png').read_bytes()).decode('ascii')
        html = html.replace(f'__CONTACT_{name.upper()}__', 'data:image/png;base64,' + data)
    for name in ('transport', 'lodging', 'payment'):
        data = base64.b64encode((folder / f'example-{name}.png').read_bytes()).decode('ascii')
        html = html.replace(f'__EXAMPLE_{name.upper()}__', 'data:image/png;base64,' + data)
    return html.replace('__NONCE__', nonce).replace('__APP_NAME__', APP_NAME).replace(
        '__APP_VERSION__', APP_VERSION_LABEL).replace(
        '__STUDIO_LOGO__', logo_uri).replace('__APP_ICON__', icon_uri).replace(
        '/*__STYLE__*/', (folder / 'desktop.css').read_text(encoding='utf-8')).replace(
        '/*__SCRIPT__*/', (folder / 'desktop.js').read_text(encoding='utf-8'))


def webview_runtime_version() -> str:
    """Load the same .NET/WebView2 assemblies used by the actual desktop shell."""
    from webview.platforms.edgechromium import CoreWebView2CreationProperties  # noqa: F401
    from Microsoft.Web.WebView2.Core import CoreWebView2Environment
    return str(CoreWebView2Environment.GetAvailableBrowserVersionString())


def _protect_native_window(window):
    # This applies only to our own window, not other desktop applications.
    from System import Action
    def configure():
        browser = window.native.browser.webview.CoreWebView2
        def reject_navigation(_sender, event):
            if str(event.Uri) != 'about:blank':
                event.Cancel = True
        def reject_popup(_sender, event):
            event.Handled = True
        browser.NavigationStarting += reject_navigation
        browser.NewWindowRequested += reject_popup
        browser.Settings.AreDevToolsEnabled = False
        browser.Settings.AreDefaultContextMenusEnabled = False
        browser.Settings.IsStatusBarEnabled = False
        window._navigation_handlers = (reject_navigation, reject_popup)
    window.native.Invoke(Action(configure))


def main(startup_deadline, stop_animation):
    import webview
    api = DesktopApi()
    webview.settings['ALLOW_DOWNLOADS'] = False
    webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = False
    window = webview.create_window(APP_DISPLAY_NAME, html=desktop_html(), js_api=api,
        width=1536, height=1024, min_size=(960, 720), frameless=True, easy_drag=False,
        shadow=True, text_select=True, zoomable=False, background_color='#FFFFFF',
        hidden=True)
    api._window = window
    def closing():
        if api._allow_close:
            return True
        # Do not block the native message loop waiting for the HTML confirmation.
        threading.Thread(target=lambda: window.evaluate_js('requestClose()'), daemon=True).start()
        return False
    window.events.closing += closing
    def reveal_main_window():
        _protect_native_window(window)
        time.sleep(max(0, startup_deadline - time.monotonic()))
        window.show()
        stop_animation.set()

    window.events.loaded += reveal_main_window
    webview.start(gui='edgechromium', private_mode=True,
        icon=str(RESOURCE_ROOT / 'app' / 'assets' / 'travel_assistant_v12.ico'))


if __name__ == '__main__':
    from app.startup_window import launch
    launch()
