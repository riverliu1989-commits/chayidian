from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter

from app.desktop_storage import DesktopStorage, HISTORY_LIMIT
from app.desktop_ui import DesktopApi, DesktopController


class DesktopStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.storage = DesktopStorage(self.root / 'profile')

    def new_session(self):
        return DesktopApi(DesktopController(self.storage))

    def request(self, api, action, payload=None):
        reply = api.dispatch(action, payload)
        self.assertTrue(reply['ok'], reply['message'])
        return reply

    def test_history_is_trimmed_deduplicated_and_recent_first(self):
        api = self.new_session()
        for field, value in (
            ('department', ' 部门甲 '), ('department', '部门乙'), ('department', '部门甲'),
            ('department', ' 　'), ('contact', '010-12345678'),
            ('contact', '格式不正确'), ('contact', ' 010-87654321 '),
        ):
            self.request(api, 'remember_field', {'field': field, 'value': value})
        for index in range(HISTORY_LIMIT + 2):
            self.request(api, 'remember_field', {'field': 'reason', 'value': f'历史事由 {index}'})
        self.assertFalse(api.dispatch('remember_field', {'field': 'unsupported', 'value': '数据'})['ok'])

        new_case = self.request(self.new_session(), 'state')['state']
        history = new_case['field_history']
        self.assertEqual(['部门甲', '部门乙'], history['department'])
        self.assertEqual(['010-87654321', '010-12345678'], history['contact'])
        self.assertEqual([f'历史事由 {index}' for index in range(HISTORY_LIMIT + 1, 1, -1)], history['reason'])
        self.assertEqual('', new_case['case']['department'])
        self.assertEqual('', new_case['case']['contact'])
        self.assertEqual('', new_case['case']['reason'])

    def test_rebrand_keeps_existing_drafts_and_history(self):
        legacy_directory = self.root / '差一点' / '填写记录'
        old_storage = DesktopStorage(legacy_directory)
        old_app = DesktopApi(DesktopController(old_storage))
        self.request(old_app, 'self_drive', {'names': '示例出差人'})
        self.request(old_app, 'save_draft')
        self.request(old_app, 'remember_field', {'field': 'department', 'value': '示例部门'})

        with patch.dict('os.environ', {'LOCALAPPDATA': str(self.root)}):
            new_app = DesktopApi()
            self.assertEqual(['示例部门'], self.request(new_app, 'state')['state']['field_history']['department'])
            restored = self.request(new_app, 'resume_draft')['state']
        self.assertEqual(['示例出差人'], restored['case']['travellers'])

    def test_legacy_phone_migrates_and_clears_without_affecting_other_fields(self):
        value = '010-12345678'
        self.storage.phone_path.parent.mkdir()
        self.storage.phone_path.write_text(json.dumps({'phone': value}), encoding='utf-8')
        api = self.new_session()
        state = self.request(api, 'state')['state']
        self.assertEqual([value], state['field_history']['contact'])
        self.assertFalse(self.storage.history_path.exists())

        self.request(api, 'remember_field', {'field': 'department', 'value': '部门甲'})
        self.assertFalse(self.storage.phone_path.exists())
        self.request(api, 'patch', {'contact': value})
        current = self.request(api, 'forget_field', {'field': 'contact'})['state']
        self.assertEqual(value, current['case']['contact'])
        self.assertEqual([], current['field_history']['contact'])
        other_session = self.request(self.new_session(), 'state')['state']
        self.assertEqual([], other_session['field_history']['contact'])
        self.assertEqual(['部门甲'], other_session['field_history']['department'])

    def test_restore_is_explicit_and_does_not_replace_active_work_without_confirmation(self):
        original = self.new_session()
        self.assertFalse(original.dispatch('save_draft')['ok'])
        self.request(original, 'self_drive', {'names': '示例出差人员'})
        saved = self.request(original, 'save_draft')['state']
        self.assertTrue(saved['draft_available'])
        self.assertFalse(original.dispatch('save_draft')['ok'])
        new_case = self.new_session()
        self.request(new_case, 'patch', {'reason': '正在填写'})
        self.assertFalse(new_case.dispatch('resume_draft')['ok'])
        self.assertEqual('正在填写', self.request(new_case, 'state')['state']['case']['reason'])
        restored = self.request(new_case, 'resume_draft', {'replace': True})['state']
        self.assertEqual(['示例出差人员'], restored['case']['travellers'])
        self.assertIsNone(restored['result'])

    def test_changed_or_missing_files_require_review_after_resume(self):
        source = self.root / '示例附件.pdf'
        with PdfWriter() as writer:
            writer.add_blank_page(width=100, height=100)
            writer.write(source)
        api = self.new_session()
        self.request(api, 'self_drive', {'names': '示例出差人员'})
        api._controller.add_paths('supporting_document', [source])
        self.request(api, 'recognize')
        self.request(api, 'patch', {'reason': '保留已填信息'})
        self.request(api, 'save_draft')

        unchanged = self.request(self.new_session(), 'resume_draft')['state']
        self.assertEqual(2, unchanged['stage'])
        self.assertEqual('confirmed', unchanged['documents'][0]['state'])

        source.write_bytes(b'changed synthetic original')
        changed = self.request(self.new_session(), 'resume_draft')
        self.assertIn('变化', changed['message'])
        self.assertEqual(1, changed['state']['stage'])
        self.assertTrue(changed['state']['sources'][0]['pending'])
        self.assertFalse(changed['state']['documents'])

        source.unlink()
        missing = self.request(self.new_session(), 'resume_draft')
        self.assertIn('重新添加', missing['message'])
        self.assertFalse(missing['state']['sources'])
        self.assertEqual('保留已填信息', missing['state']['case']['reason'])

    def test_lodging_adjustment_restores_new_and_legacy_drafts(self):
        api = self.new_session()
        self.request(api, 'self_drive', {'names': '示例出差人员'})
        self.request(api, 'patch', {'lodging_adjusted': True})
        self.request(api, 'save_draft')
        restored = self.request(self.new_session(), 'resume_draft')['state']['case']
        self.assertTrue(restored['lodging_adjusted'])
        self.assertEqual('', restored['lodging_reimbursement'])

        draft = json.loads(self.storage.draft_path.read_text(encoding='utf-8'))
        draft['case'].pop('lodging_adjusted')
        draft['case']['lodging_reimbursement'] = '0'
        self.storage.draft_path.write_text(json.dumps(draft), encoding='utf-8')
        restored = self.request(self.new_session(), 'resume_draft')['state']['case']
        self.assertTrue(restored['lodging_adjusted'])
        self.assertEqual('0', restored['lodging_reimbursement'])
