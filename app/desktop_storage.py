"""Save a local draft and recent entries for the supported form fields."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.case_draft import apply_extraction_to_case
from app.extraction import extraction_summary
from app.local_ui import UPLOAD_CATEGORIES, transport_kind_from_report
from app.source_files import sha256_file
from app.version import LEGACY_APP_NAME


HISTORY_FIELDS = ('department', 'contact', 'reason')
HISTORY_LIMIT = 12


def _readable_path(value: object) -> Path:
    if not isinstance(value, str) or '\x00' in value:
        raise ValueError('草稿材料路径无效。')
    path = Path(value)
    if not path.is_absolute():
        raise ValueError('草稿材料路径无效。')
    return path


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _write_json(path: Path, payload: dict, *, overwrite: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix='.tmp', delete=False,
                                mode='w', encoding='utf-8') as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
        if overwrite:
            temporary.replace(path)
        elif os.name == 'nt':
            # Windows rename fails if a competing instance already saved the slot.
            temporary.rename(path)
        else:
            os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _valid_phone(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 32
        and re.fullmatch(r'[\d+()（）\-－ #*]+', value) is not None
        and sum(char.isdecimal() for char in value) >= 3
    )


def _history_value(field: str, value: object) -> str:
    if not isinstance(value, str):
        return ''
    value = value.strip()
    if field == 'contact':
        return value if _valid_phone(value) else ''
    return value if len(value) <= 2000 and value.isprintable() else ''


class DesktopStorage:
    def __init__(self, directory: Path | None = None):
        if directory is None:
            local = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
            directory = local / LEGACY_APP_NAME / '填写记录'
        self.draft_path = directory / 'draft.json'
        self.phone_path = directory / 'phone.json'
        self.history_path = directory / 'field-history.json'

    def draft_available(self) -> bool:
        return _is_file(self.draft_path)

    def field_history(self) -> dict[str, list[str]]:
        try:
            stored = json.loads(self.history_path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            try:
                stored = {'contact': [json.loads(self.phone_path.read_text(encoding='utf-8')).get('phone')]}
            except (OSError, ValueError, AttributeError):
                stored = {}
        except (OSError, ValueError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
        history = {}
        for field in HISTORY_FIELDS:
            entries = stored.get(field, [])
            if not isinstance(entries, list):
                entries = []
            clean = (_history_value(field, value) for value in entries)
            history[field] = list(dict.fromkeys(value for value in clean if value))[:HISTORY_LIMIT]
        return history

    def remember_field(self, field: object, value: object) -> None:
        if field not in HISTORY_FIELDS:
            raise ValueError('此字段不支持历史记录。')
        value = _history_value(field, value)
        if not value:
            return
        history = self.field_history()
        previous = history[field]
        if previous and value == previous[0] and not self.phone_path.exists():
            return
        history[field] = [value] + [entry for entry in previous if entry != value][:HISTORY_LIMIT - 1]
        self._write_history(history)

    def forget_field(self, field: object) -> None:
        if field not in HISTORY_FIELDS:
            raise ValueError('此字段不支持历史记录。')
        history = self.field_history()
        history[field] = []
        self._write_history(history)

    def _write_history(self, history: dict[str, list[str]]) -> None:
        try:
            _write_json(self.history_path, history, overwrite=True)
            self.phone_path.unlink(missing_ok=True)
        except OSError as error:
            raise ValueError('无法更新本机填写历史，请检查当前用户的数据目录。') from error

    def save_draft(self, case: dict, pending: dict, stage: int, *, overwrite: bool) -> None:
        try:
            _write_json(self.draft_path, {
                'version': 1, 'case': case, 'stage': stage,
                'pending': {key: [str(path) for path in paths] for key, paths in pending.items()},
            }, overwrite=overwrite)
        except FileExistsError as error:
            raise ValueError('本机已有草稿，请确认是否覆盖。') from error
        except (OSError, ValueError, TypeError) as error:
            raise ValueError('无法保存草稿，请检查当前用户的数据目录后重试。') from error

    def load_draft(self, defaults: dict) -> tuple[dict, dict, int, str]:
        try:
            data = json.loads(self.draft_path.read_text(encoding='utf-8'))
        except FileNotFoundError as error:
            raise ValueError('本机没有可恢复的草稿。') from error
        except (OSError, ValueError) as error:
            raise ValueError('无法读取本机草稿，请检查当前用户的数据目录。') from error
        try:
            return self._restore(data, defaults)
        except (KeyError, ValueError, TypeError, AttributeError) as error:
            raise ValueError('草稿内容无效或版本不兼容，当前填写内容已保留。') from error

    def _restore(self, data: dict, defaults: dict) -> tuple[dict, dict, int, str]:
        case, staged, stage = data['case'], data['pending'], data['stage']
        if (data['version'] != 1 or stage not in {1, 2, 3}
                or not isinstance(case, dict) or not isinstance(staged, dict)
                or not re.fullmatch(r'trip_\d{8}_\d{6}_[0-9a-f]{4}', case['case_id'])):
            raise ValueError('Invalid draft schema')
        if 'lodging_adjusted' not in case:
            amount = case.get('lodging_reimbursement')
            case['lodging_adjusted'] = amount is not None and bool(str(amount).strip())
        case = {**defaults, **case}
        if not case['lodging_adjusted']:
            case['lodging_reimbursement'] = ''
        pending = {category: [] for category in UPLOAD_CATEGORIES}
        missing = changed = 0
        for category, values in staged.items():
            if category not in pending or not isinstance(values, list):
                raise ValueError('Invalid draft material category')
            for value in values:
                path = _readable_path(value)
                if _is_file(path):
                    pending[category].append(path)
                else:
                    missing += 1

        records = case.get('source_files', [])
        retained = []
        aliases = {'air_ticket': 'transport_ticket', 'train_ticket': 'transport_ticket',
                   'card_receipt': 'payment_record', 'payment_screenshot': 'payment_record'}
        for record in records:
            path = _readable_path(record['archived_path'])
            try:
                digest = sha256_file(path)
            except OSError:
                missing += 1
                continue
            if digest == record['sha256']:
                retained.append(record)
            else:
                changed += 1
                category = aliases.get(record['category'], record['category'])
                if category in pending:
                    pending[category].append(path)

        if len(retained) != len(records):
            retained_ids = {record['id'] for record in retained}
            report = case.get('extraction_report') or {}
            report['case_id'] = case['case_id']
            report['source_files'] = retained
            report['documents'] = [doc for doc in report.get('documents', [])
                                   if doc['source_id'] in retained_ids]
            report['summary'] = extraction_summary(report)
            case['source_files'] = retained
            case['special_dates_confirmed'] = False
            if case.get('transport_kind') != 'self_drive':
                case['transport_kind'] = transport_kind_from_report(report)
            case = apply_extraction_to_case(case, report)
        if missing or changed or any(pending.values()) or not case.get('extraction_report'):
            stage = 1
        notices = []
        if missing:
            notices.append(f'{missing} 份原始材料无法读取，请重新添加。')
        if changed:
            notices.append(f'{changed} 份原始材料已变化，请重新识别。')
        return case, pending, stage, '\n'.join(notices)
