"""Automated tests for the zero-dependency standalone demo server (demo/run_demo.py)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request


REPO_ROOT = Path(__file__).resolve().parents[1]
DEMO_SCRIPT = REPO_ROOT / 'demo' / 'run_demo.py'


def _load_demo_module():
    spec = importlib.util.spec_from_file_location('project1_demo_server', DEMO_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestDemoServer(unittest.TestCase):
    """Spins up create_server(port=0) in a background thread and verifies all core rules."""

    def setUp(self):
        self.demo = _load_demo_module()
        self.server, self.state = self.demo.create_server(host='127.0.0.1', port=0, expected_api_key='')
        self.port = self.server.server_address[1]
        self.base_url = f'http://127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _req(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode('utf-8') if body is not None else None
        headers = {'Content-Type': 'application/json'} if body is not None else {}
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode('utf-8'))
            finally:
                exc.close()

    def test_health_and_html_ui(self):
        with urllib.request.urlopen(self.base_url + '/', timeout=5) as resp:
            html = resp.read().decode('utf-8')
            self.assertEqual(resp.status, 200)
            self.assertIn('STEAM ERP Core', html)

        status, body = self._req('GET', '/api/v1/erp/health')
        self.assertEqual(status, 200)
        self.assertTrue(body['success'])
        self.assertEqual(body['code'], 'SUCCESS')
        self.assertEqual(body['data']['status'], 'UP')
        self.assertTrue(body['timestamp'].endswith('Z'))

    def test_br01_exact_5m_vs_over_limit_and_idempotency(self):
        # Exact 5,000,000 VND -> HTTP 201 CONFIRMED, seat 15 -> 14, BR-02 locks KIT-RBT-*
        payload_exact = {
            'idempotency_key': 'T-EXACT-01',
            'student': {'full_name': 'Student Exact', 'phone': '0911000001'},
            'course_code': 'STEAM-ROBOTICS-101',
            'classroom_code': 'CLS-HN01-T7CN',
            'tuition_fee': 8500000,
            'paid_amount': 3500000,
        }
        status, body = self._req('POST', '/api/v1/erp/oms/enrollments', payload_exact)
        self.assertEqual(status, 201)
        self.assertEqual(body['code'], 'ENROLLMENT_CONFIRMED')
        self.assertEqual(body['data']['current_debt'], 5000000.0)
        self.assertEqual(self.state.classrooms['CLS-HN01-T7CN']['available_seats'], 14)
        self.assertTrue(body['data']['reserved_asset_codes'])
        self.assertTrue(body['data']['reserved_asset_codes'][0].startswith('KIT-RBT-'))

        # Idempotent replay -> HTTP 200, seat stays 14
        status_r, body_r = self._req('POST', '/api/v1/erp/oms/enrollments', payload_exact)
        self.assertEqual(status_r, 200)
        self.assertEqual(body_r['data']['order_name'], body['data']['order_name'])
        self.assertEqual(self.state.classrooms['CLS-HN01-T7CN']['available_seats'], 14)

        # 5,000,001 VND -> HTTP 202 PENDING_APPROVAL, seat stays 14
        payload_over = {
            'idempotency_key': 'T-OVER-01',
            'student': {'full_name': 'Student Over', 'phone': '0911000002'},
            'course_code': 'STEAM-ROBOTICS-101',
            'classroom_code': 'CLS-HN01-T7CN',
            'tuition_fee': 8500000,
            'paid_amount': 3499999,
        }
        status_o, body_o = self._req('POST', '/api/v1/erp/oms/enrollments', payload_over)
        self.assertEqual(status_o, 202)
        self.assertEqual(body_o['code'], 'PENDING_CREDIT_APPROVAL')
        self.assertEqual(body_o['data']['requested_debt'], 5000001.0)
        self.assertEqual(self.state.classrooms['CLS-HN01-T7CN']['available_seats'], 14)

        # Idempotent APPROVED twice -> decrements seat once (14 -> 13)
        apr_payload = {
            'approval_request_id': body_o['data']['approval_request_id'],
            'approval_type': 'TUITION_CREDIT_LIMIT',
            'reference_code': body_o['data']['order_name'],
            'decision': 'APPROVED',
            'approver_name': 'Manager',
        }
        st1, res1 = self._req('POST', '/api/v1/erp/bpm/approvals/decision', apr_payload)
        st2, res2 = self._req('POST', '/api/v1/erp/bpm/approvals/decision', apr_payload)
        self.assertEqual(st1, 200)
        self.assertEqual(st2, 200)
        self.assertEqual(res1['data']['new_document_status'], 'CONFIRMED')
        self.assertEqual(res2['data']['new_document_status'], 'CONFIRMED')
        self.assertEqual(self.state.classrooms['CLS-HN01-T7CN']['available_seats'], 13)

        # Payment webhook settles remaining balance and triggers E-Invoice
        st_pay, res_pay = self._req('POST', '/api/v1/erp/oms/payments/webhook', {
            'idempotency_key': 'PAY-T-01',
            'order_name': body['data']['order_name'],
            'amount': 5000000,
            'gateway': 'VIETQR',
        })
        self.assertEqual(st_pay, 200)
        self.assertEqual(res_pay['data']['order_status'], 'PAID_FULL')
        self.assertTrue(res_pay['data']['einvoice_triggered'])

    def test_br02_asset_shortage_alert(self):
        status, body = self._req('POST', '/api/v1/erp/oms/enrollments', {
            'idempotency_key': 'T-SHORTAGE-01',
            'student': {'full_name': 'Student HN02', 'phone': '0911000099'},
            'course_code': 'STEAM-ROBOTICS-101',
            'classroom_code': 'CLS-HN02-EMPTY',
            'tuition_fee': 8500000,
            'paid_amount': 8500000,
        })
        self.assertEqual(status, 201)
        self.assertEqual(body['data']['reserved_asset_codes'], [])
        self.assertEqual(len(self.state.alerts), 1)
        self.assertEqual(self.state.alerts[0]['maintenance_type'], 'ASSET_SHORTAGE')

    def test_br03_attendance_gate_and_offboarding_guard(self):
        # Cannot complete before check-in
        st_no_ci, b_no_ci = self._req('POST', '/api/demo/lms/complete-session', {
            'session_code': 'SES-20261212-01',
            'marked_percent': 80,
        })
        self.assertEqual(st_no_ci, 422)
        self.assertEqual(b_no_ci['code'], 'BR03_CHECKIN_REQUIRED')

        # Check in instructor
        st_ci, b_ci = self._req('POST', '/api/v1/erp/hrm/instructor-checkin', {
            'instructor_code': 'EMP-GV-012',
            'session_code': 'SES-20261212-01',
            'classroom_code': 'CLS-HN01-T7CN',
        })
        self.assertEqual(st_ci, 200)
        self.assertEqual(b_ci['code'], 'CHECKIN_RECORDED')

        # 79% blocked
        st_79, b_79 = self._req('POST', '/api/demo/lms/complete-session', {
            'session_code': 'SES-20261212-01',
            'marked_percent': 79,
        })
        self.assertEqual(st_79, 422)
        self.assertEqual(b_79['code'], 'ERR_ATTENDANCE_BELOW_THRESHOLD')

        # 80% succeeds & syncs hr.attendance LMS_AUTO_SYNC
        st_80, b_80 = self._req('POST', '/api/demo/lms/complete-session', {
            'session_code': 'SES-20261212-01',
            'marked_percent': 80,
        })
        self.assertEqual(st_80, 200)
        self.assertEqual(b_80['code'], 'SESSION_COMPLETED')
        self.assertEqual(b_80['data']['hr_attendance_source'], 'LMS_AUTO_SYNC')
        self.assertEqual(len(self.state.hr_attendances), 1)

        # Offboarding blocked while EMP-GV-012 holds assets
        st_off_blk, b_off_blk = self._req('POST', '/api/demo/hrm/offboard', {
            'employee_code': 'EMP-GV-012',
        })
        self.assertEqual(st_off_blk, 422)
        self.assertEqual(b_off_blk['code'], 'ERR_UNRETURNED_ASSETS')

        # Return all assets then offboard succeeds
        st_ret, _ = self._req('POST', '/api/demo/ams/return-asset', {'employee_code': 'EMP-GV-012'})
        self.assertEqual(st_ret, 200)
        st_off_ok, b_off_ok = self._req('POST', '/api/demo/hrm/offboard', {'employee_code': 'EMP-GV-012'})
        self.assertEqual(st_off_ok, 200)
        self.assertEqual(b_off_ok['data']['employment_status'], 'OFFBOARDED')

    def test_fr_ams_01_idempotent_qr_and_depreciation_cap(self):
        st1, b1 = self._req('POST', '/api/demo/grn/validate', {
            'po_number': 'PO-2026-0032',
            'grn_number': 'WH/IN/00046',
        })
        self.assertEqual(st1, 201)
        self.assertEqual(b1['data']['created_count'], 8)
        for item in b1['data']['created_assets']:
            self.assertEqual(len(item['qr_hash']), 64)

        # Second call is idempotent (0 duplicates)
        st2, b2 = self._req('POST', '/api/demo/grn/validate', {
            'po_number': 'PO-2026-0032',
            'grn_number': 'WH/IN/00046',
        })
        self.assertEqual(st2, 200)
        self.assertTrue(b2['data']['idempotent_skip'])
        self.assertEqual(b2['data']['created_count'], 0)

        # Depreciation cap check (never exceeds purchase_value)
        st_dep, _ = self._req('POST', '/api/demo/ams/depreciate', {
            'asset_code': 'KIT-RBT-008',
            'cycles': 60,
        })
        self.assertEqual(st_dep, 200)
        asset = self.state.assets['KIT-RBT-008']
        self.assertEqual(asset['accumulated_depreciation'], asset['purchase_value'])

    def test_po_grn_summary_0032_and_reconciliation_callback(self):
        status, body = self._req('GET', '/api/v1/erp/procurement/po-grn-summary/PO-2026-0032')
        self.assertEqual(status, 200)
        self.assertEqual(body['data']['po_lines'][0]['ordered_qty'], 10.0)
        self.assertEqual(body['data']['grn_documents'][0]['received_lines'][0]['received_qty'], 8.0)

        st_cb, b_cb = self._req('POST', '/api/v1/erp/procurement/reconciliation-callback', {
            'po_number': 'PO-2026-0032',
            'reconciliation_id': 'REC-0032',
            'supplier_invoice_number': 'HD-0032',
            'match_status': 'DISCREPANCY',
            'audit_hash': 'abc123',
            'discrepancies': [{'field': 'received_qty', 'ordered': 10, 'received': 8}],
        })
        self.assertEqual(st_cb, 200)
        self.assertEqual(b_cb['code'], 'AP_STATUS_UPDATED')
        self.assertEqual(b_cb['data']['vendor_bill_status'], 'DISCREPANCY')

    def test_atomic_persistence_across_server_restart(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            data_file = Path(tmpdir) / 'nested' / 'state.json'

            # Server #1: persist=True, create an enrollment and shut down
            srv1, _state1 = self.demo.create_server(
                host='127.0.0.1',
                port=0,
                expected_api_key='',
                persist=True,
                data_file=data_file,
            )
            port1 = srv1.server_address[1]
            t1 = threading.Thread(target=srv1.serve_forever, daemon=True)
            t1.start()
            try:
                url1 = f'http://127.0.0.1:{port1}/api/v1/erp/oms/enrollments'
                payload = {
                    'idempotency_key': 'T-PERSIST-01',
                    'student': {'full_name': 'Persist Student', 'phone': '0912999888'},
                    'course_code': 'STEAM-ROBOTICS-101',
                    'classroom_code': 'CLS-HN01-T7CN',
                    'tuition_fee': 8500000,
                    'paid_amount': 3500000,
                }
                req = urllib.request.Request(
                    url1,
                    data=json.dumps(payload).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 201)
                    created = json.loads(resp.read().decode('utf-8'))
                    order_name = created['data']['order_name']

                with urllib.request.urlopen(f'http://127.0.0.1:{port1}/api/demo/state', timeout=5) as resp:
                    snap1 = json.loads(resp.read().decode('utf-8'))['data']
                    saved_at_1 = snap1['persistence']['last_saved_at']
                    self.assertTrue(snap1['persistence']['enabled'])
                    self.assertIsNotNone(saved_at_1)
            finally:
                srv1.shutdown()
                srv1.server_close()
                t1.join(timeout=5)

            self.assertTrue(data_file.exists())

            # Server #2: point at the same state.json and confirm state persisted
            srv2, state2 = self.demo.create_server(
                host='127.0.0.1',
                port=0,
                expected_api_key='',
                persist=True,
                data_file=data_file,
            )
            port2 = srv2.server_address[1]
            t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
            t2.start()
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port2}/api/v1/erp/health', timeout=5) as resp:
                    health = json.loads(resp.read().decode('utf-8'))
                    self.assertTrue(health['data']['persistence']['enabled'])
                    self.assertEqual(health['data']['persistence']['last_saved_at'], saved_at_1)

                with urllib.request.urlopen(f'http://127.0.0.1:{port2}/api/demo/state', timeout=5) as resp:
                    snap2 = json.loads(resp.read().decode('utf-8'))['data']
                    self.assertEqual(len(snap2['orders']), 1)
                    self.assertEqual(snap2['orders'][0]['order_name'], order_name)
                    self.assertEqual(snap2['orders'][0]['student_name'], 'Persist Student')
                    self.assertEqual(snap2['persistence']['last_saved_at'], saved_at_1)
                    self.assertEqual(state2.classrooms['CLS-HN01-T7CN']['available_seats'], 14)
            finally:
                srv2.shutdown()
                srv2.server_close()
                t2.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
