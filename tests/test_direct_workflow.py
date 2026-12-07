import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook
from pypdf import PdfReader, PdfWriter

from app.desktop_storage import DesktopStorage
from app.desktop_ui import DesktopApi, DesktopController


class DirectWorkflowTests(unittest.TestCase):
    def test_incomplete_case_outputs_editable_claim_and_original_in_chosen_order(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / '示例附件.pdf'
            writer = PdfWriter()
            writer.add_blank_page(width=400, height=500)
            writer.write(source)
            api = DesktopApi(DesktopController())
            api._controller.storage = DesktopStorage(root / 'storage')
            api._controller.add_paths('supporting_document', [source])
            self.assertTrue(api.dispatch('recognize')['ok'])
            self.assertFalse(api.dispatch('stage', {'stage': 3})['ok'])
            preview = api.dispatch('stage', {'stage': 3, 'preview': True})
            self.assertTrue(preview['ok'], preview.get('message'))
            self.assertFalse(preview['state']['preflight']['ready'])
            self.assertFalse(api.dispatch('generate', {'warnings_confirmed': True})['ok'])
            order = [item['id'] for item in preview['state']['preflight']['material_order']
                     if item['id'] != 'paper_lodging_original']
            order.remove('supporting_documents')
            order.insert(0, 'supporting_documents')
            self.assertTrue(api.dispatch('reorder_materials', {'ids': order})['ok'])

            with patch('app.package_service.desktop_output_root', return_value=root / 'output'):
                response = api.dispatch('generate', {'direct_confirmed': True})
            self.assertTrue(response['ok'], response.get('message'))
            result = response['state']['result']
            self.assertTrue(result['direct'])
            book = load_workbook(result['claim_xlsx'])
            try:
                self.assertIn(book.active['E4'].value, ('', None))
                self.assertIn(book.active['AO4'].value, ('', None))
                self.assertFalse(book.active.protection.sheet)
            finally:
                book.close()
            report = json.loads(Path(result['manifest']).read_text(encoding='utf-8'))
            self.assertEqual(report['materials'][0]['id'], 'supporting_documents')
            self.assertIn('travel_claim', [entry['id'] for entry in report['materials']])
            pdf = PdfReader(result['final_pdf'])
            self.assertEqual(len(pdf.pages), result['page_count'])
            printed = '\n'.join(page.extract_text() for page in pdf.pages)
            for tip in ('缺项', '有遗漏', '生成前检查', '特殊情况说明'):
                self.assertNotIn(tip, printed)
            with patch('app.desktop_ui.os.startfile', create=True) as print_call:
                self.assertTrue(api.dispatch('output', {
                    'target': 'final_pdf', 'print': True, 'confirmed': True,
                })['ok'])
            print_call.assert_called_once_with(Path(result['final_pdf']), 'print')
