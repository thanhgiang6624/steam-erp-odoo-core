"""Zero-dependency standalone interactive demo server for Project 1 (steam_erp_core).

Uses ONLY Python 3 standard library modules (no pip install, no Docker, no DB).
Run directly:
    python demo/run_demo.py
Then open:
    http://localhost:8069
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import threading
import urllib.parse
import uuid


PORT = int(os.environ.get('PORT', '8069'))
DEMO_DIR = Path(__file__).resolve().parent
INDEX_HTML_PATH = DEMO_DIR / 'index.html'
DEFAULT_CREDIT_LIMIT = 5_000_000.0
DEFAULT_USEFUL_LIFE_MONTHS = 36

RBAC_MATRIX = [
    {
        'group_id': 'base.group_user',
        'role': 'Internal User (Baseline)',
        'classroom': 'R',
        'session': 'R',
        'attendance': 'R',
        'asset': 'R',
        'rationale': 'Least-privilege read-only visibility across LMS/AMS records.',
    },
    {
        'group_id': 'group_steam_erp_admission',
        'role': 'Admission Staff',
        'classroom': 'R, W',
        'session': 'R (base)',
        'attendance': 'R (base)',
        'asset': 'R (base)',
        'rationale': 'Updates enrollment/seat details without creating or deleting classrooms.',
    },
    {
        'group_id': 'group_steam_erp_instructor',
        'role': 'Instructor',
        'classroom': 'R',
        'session': 'R, W, C',
        'attendance': 'R, W, C',
        'asset': 'R (base)',
        'rationale': 'Marks attendance and closes sessions (BR-03) without deleting history.',
    },
    {
        'group_id': 'group_steam_erp_warehouse',
        'role': 'Warehouse & Asset Staff',
        'classroom': 'R (base)',
        'session': 'R (base)',
        'attendance': 'R (base)',
        'asset': 'R, W, C',
        'rationale': 'Validates GRNs (FR-AMS-01) and manages QR assets without deleting audit logs.',
    },
    {
        'group_id': 'group_steam_erp_accountant',
        'role': 'Chief Accountant',
        'classroom': 'R (base)',
        'session': 'R (base)',
        'attendance': 'R (base)',
        'asset': 'R',
        'rationale': 'Read-only audit access to purchase values and straight-line depreciation.',
    },
    {
        'group_id': 'group_steam_erp_manager',
        'role': 'Branch Manager (Implies all 4)',
        'classroom': 'R, W, C, D',
        'session': 'R, W, C, D',
        'attendance': 'R, W, C, D',
        'asset': 'R, W, C, D',
        'rationale': 'Full CRUD lifecycle control and remote Telegram approval authority.',
    },
]


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ISO-8601 string with Z suffix."""
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def make_sha256_qr(asset_code: str, seed_token: str | None = None) -> str:
    """Generate a deterministic-length 64-character SHA-256 QR hash."""
    raw = f'{asset_code}|{seed_token or uuid.uuid4().hex}'
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def parse_non_negative_float(value, field_name: str, allow_zero: bool = True):
    """Mirror controllers/erp_api.py::_parse_non_negative_float validation."""
    if value is None or isinstance(value, bool):
        return None, {'field': field_name, 'detail': f'{field_name} must be a valid number'}
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None, {'field': field_name, 'detail': f'{field_name} must be numeric'}
    if parsed < 0 or (not allow_zero and parsed <= 0):
        comparator = '>= 0' if allow_zero else '> 0'
        return None, {'field': field_name, 'detail': f'{field_name} must be {comparator}'}
    return parsed, None


def infer_asset_category(product_code: str, product_name: str) -> str:
    """Mirror StockPicking._infer_asset_category."""
    text = f'{product_code} {product_name}'.upper()
    if 'LAP' in text:
        return 'LAPTOP'
    if 'PRJ' in text or 'PROJ' in text:
        return 'PROJECTOR'
    return 'ROBOTICS_KIT'


def success_envelope(code: str, message: str, data: dict | None = None) -> dict:
    return {
        'success': True,
        'code': code,
        'message': message,
        'data': data if data is not None else {},
        'timestamp': utc_now_iso(),
    }


def error_envelope(code: str, message: str, errors: list | None = None) -> dict:
    return {
        'success': False,
        'code': code,
        'message': message,
        'errors': errors or [],
        'timestamp': utc_now_iso(),
    }


class DemoErpState:
    """Thread-safe in-memory state mirroring steam_erp_core seeded records."""

    def __init__(
        self,
        expected_api_key: str | None = None,
        persist: bool = False,
        data_file: str | Path | None = None,
    ):
        self.lock = threading.Lock()
        self.expected_api_key = (
            expected_api_key
            if expected_api_key is not None
            else (os.environ.get('INTERNAL_SERVICE_SECRET') or os.environ.get('ODOO_API_KEY') or '')
        )
        self.persist = bool(persist)
        self.data_file = Path(data_file) if data_file is not None else None
        self.last_saved_at: str | None = None
        self._seed_defaults()
        if self.persist and self.data_file is not None:
            self._load_from_disk()

    def persistence_info(self) -> dict:
        return {
            'enabled': bool(self.persist and self.data_file is not None),
            'file': str(self.data_file) if (self.persist and self.data_file is not None) else None,
            'last_saved_at': self.last_saved_at,
        }

    def _serialize_state(self) -> dict:
        return {
            'version': 1,
            'last_saved_at': self.last_saved_at,
            'order_seq': self.order_seq,
            'student_seq': self.student_seq,
            'einvoice_seq': self.einvoice_seq,
            'students': self.students,
            'orders': self.orders,
            'orders_by_idemp': self.orders_by_idemp,
            'courses': self.courses,
            'classrooms': self.classrooms,
            'employees': self.employees,
            'sessions': self.sessions,
            'hr_attendances': self.hr_attendances,
            'assets': self.assets,
            'purchase_orders': self.purchase_orders,
            'alerts': self.alerts,
            'einvoices': self.einvoices,
            'audit_log': self.audit_log,
        }

    def _load_from_disk(self) -> None:
        if not self.data_file or not self.data_file.exists():
            return
        try:
            raw = json.loads(self.data_file.read_text(encoding='utf-8'))
            if not isinstance(raw, dict):
                return
            dict_fields = (
                'students',
                'orders',
                'orders_by_idemp',
                'courses',
                'classrooms',
                'employees',
                'sessions',
                'assets',
                'purchase_orders',
            )
            list_fields = ('hr_attendances', 'alerts', 'einvoices', 'audit_log')
            int_fields = ('order_seq', 'student_seq', 'einvoice_seq')
            for field in dict_fields:
                if not isinstance(raw.get(field), dict):
                    return
            for field in list_fields:
                if not isinstance(raw.get(field), list):
                    return
            for field in int_fields:
                val = raw.get(field)
                if not isinstance(val, int) or isinstance(val, bool) or val < 0:
                    return
            self.order_seq = raw['order_seq']
            self.student_seq = raw['student_seq']
            self.einvoice_seq = raw['einvoice_seq']
            self.students = raw['students']
            self.orders = raw['orders']
            self.orders_by_idemp = raw['orders_by_idemp']
            self.courses = raw['courses']
            self.classrooms = raw['classrooms']
            self.employees = raw['employees']
            self.sessions = raw['sessions']
            self.hr_attendances = raw['hr_attendances']
            self.assets = raw['assets']
            self.purchase_orders = raw['purchase_orders']
            self.alerts = raw['alerts']
            self.einvoices = raw['einvoices']
            self.audit_log = raw['audit_log']
            saved_at = raw.get('last_saved_at')
            self.last_saved_at = saved_at if isinstance(saved_at, str) else None
        except (OSError, ValueError, TypeError, KeyError):
            self._seed_defaults()
            self.last_saved_at = None

    def save_state(self) -> None:
        if not self.persist or self.data_file is None:
            return
        prev_saved_at = self.last_saved_at
        new_saved_at = utc_now_iso()
        self.last_saved_at = new_saved_at
        tmp_path = self.data_file.with_name(f'{self.data_file.name}.tmp')
        try:
            self.data_file.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self._serialize_state(), ensure_ascii=False, indent=2)
            with open(tmp_path, 'w', encoding='utf-8') as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.data_file)
        except OSError:
            self.last_saved_at = prev_saved_at
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise

    def reset(self) -> None:
        self._seed_defaults()
        self.save_state()

    def _seed_defaults(self) -> None:
        self.order_seq = 0
        self.student_seq = 0
        self.einvoice_seq = 0
        self.students: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.orders_by_idemp: dict[str, str] = {}
        self.courses: dict[str, dict] = {
            'STEAM-ROBOTICS-101': {
                'code': 'STEAM-ROBOTICS-101',
                'name': 'Khóa học Lập trình Robotics Cơ bản (16 buổi)',
                'list_price': 8_500_000.0,
            },
        }
        self.classrooms: dict[str, dict] = {
            'CLS-HN01-T7CN': {
                'code': 'CLS-HN01-T7CN',
                'name': 'Robotics Cơ bản T7-CN Sáng',
                'course_code': 'STEAM-ROBOTICS-101',
                'instructor_code': 'EMP-GV-012',
                'branch_code': 'HN01',
                'max_capacity': 15,
                'available_seats': 15,
                'schedule_slot': 'T7_CN_0800_1000',
                'state': 'OPEN',
                'student_codes': [],
            },
            'CLS-HN02-EMPTY': {
                'code': 'CLS-HN02-EMPTY',
                'name': 'Robotics Thử nghiệm (Không có Kit ở HN02)',
                'course_code': 'STEAM-ROBOTICS-101',
                'instructor_code': 'EMP-GV-012',
                'branch_code': 'HN02',
                'max_capacity': 10,
                'available_seats': 10,
                'schedule_slot': 'T2_T4_1800_2000',
                'state': 'OPEN',
                'student_codes': [],
            },
        }
        self.employees: dict[str, dict] = {
            'EMP-GV-012': {
                'employee_code': 'EMP-GV-012',
                'name': 'Lê Hoàng Nam',
                'telegram_user_id': '554433221',
                'job_role': 'INSTRUCTOR',
                'employment_status': 'ACTIVE',
            },
            'EMP-MGR-001': {
                'employee_code': 'EMP-MGR-001',
                'name': 'Trần Quốc Bảo',
                'telegram_user_id': '882910442',
                'job_role': 'MANAGER',
                'employment_status': 'ACTIVE',
            },
        }
        self.sessions: dict[str, dict] = {
            'SES-20261212-01': {
                'session_code': 'SES-20261212-01',
                'classroom_code': 'CLS-HN01-T7CN',
                'instructor_code': 'EMP-GV-012',
                'session_date': '2026-12-12',
                'start_time': 8.0,
                'end_time': 10.0,
                'instructor_checked_in': False,
                'instructor_checkin_time': None,
                'state': 'SCHEDULED',
                'roster': [
                    {'student_name': 'Nguyễn Minh An', 'status': 'PRESENT', 'content_unlocked': False},
                    {'student_name': 'Trần Gia Huy', 'status': 'PRESENT', 'content_unlocked': False},
                    {'student_name': 'Phạm Bảo Ngọc', 'status': 'PRESENT', 'content_unlocked': False},
                    {'student_name': 'Lê Đức Anh', 'status': 'ABSENT', 'content_unlocked': False},
                    {'student_name': 'Vũ Thảo My', 'status': 'UNMARKED', 'content_unlocked': False},
                ],
                'marked_percent': 80,
                'present_count': 3,
                'total_students': 5,
            },
            'SES-20261219-02': {
                'session_code': 'SES-20261219-02',
                'classroom_code': 'CLS-HN01-T7CN',
                'instructor_code': 'EMP-GV-012',
                'session_date': '2026-12-19',
                'start_time': 8.0,
                'end_time': 10.0,
                'instructor_checked_in': False,
                'instructor_checkin_time': None,
                'state': 'SCHEDULED',
                'roster': [],
                'marked_percent': 0,
                'present_count': 0,
                'total_students': 0,
            },
        }
        self.hr_attendances: list[dict] = []
        self.assets: dict[str, dict] = {
            'KIT-RBT-014': {
                'asset_code': 'KIT-RBT-014',
                'qr_hash': 'a1b2c3d4e5f60718293a4b5c6d7e8f9011223344556677889900aabbccdde014',
                'name': 'Bộ Kit Lego Spike Prime #14',
                'category': 'ROBOTICS_KIT',
                'branch_code': 'HN01',
                'reserved_classroom_code': None,
                'custodian_employee_code': None,
                'purchase_order': 'PO-2026-0031',
                'picking_name': None,
                'purchase_value': 11_500_000.0,
                'accumulated_depreciation': 0.0,
                'useful_life_months': 36,
                'usage_hours': 12,
                'maintenance_threshold_hours': 100,
                'state': 'AVAILABLE',
            },
            'KIT-RBT-015': {
                'asset_code': 'KIT-RBT-015',
                'qr_hash': 'a1b2c3d4e5f60718293a4b5c6d7e8f9011223344556677889900aabbccdde015',
                'name': 'Bộ Kit Lego Spike Prime #15',
                'category': 'ROBOTICS_KIT',
                'branch_code': 'HN01',
                'reserved_classroom_code': None,
                'custodian_employee_code': None,
                'purchase_order': 'PO-2026-0031',
                'picking_name': None,
                'purchase_value': 11_500_000.0,
                'accumulated_depreciation': 3_550_000.0,
                'useful_life_months': 36,
                'usage_hours': 8,
                'maintenance_threshold_hours': 100,
                'state': 'AVAILABLE',
            },
            'LAP-001': {
                'asset_code': 'LAP-001',
                'qr_hash': 'b1c2d3e4f5a60718293a4b5c6d7e8f9011223344556677889900aabbccdde001',
                'name': 'Laptop Dell Latitude Giảng Viên #01',
                'category': 'LAPTOP',
                'branch_code': 'HN01',
                'reserved_classroom_code': 'CLS-HN01-T7CN',
                'custodian_employee_code': 'EMP-GV-012',
                'purchase_order': None,
                'picking_name': None,
                'purchase_value': 18_000_000.0,
                'accumulated_depreciation': 0.0,
                'useful_life_months': 36,
                'usage_hours': 35,
                'maintenance_threshold_hours': 200,
                'state': 'ASSIGNED',
            },
            'PRJ-002': {
                'asset_code': 'PRJ-002',
                'qr_hash': 'c1d2e3f4a5b60718293a4b5c6d7e8f9011223344556677889900aabbccdde002',
                'name': 'Máy chiếu Epson Phòng 201 #02',
                'category': 'PROJECTOR',
                'branch_code': 'HN01',
                'reserved_classroom_code': 'CLS-HN01-T7CN',
                'custodian_employee_code': None,
                'purchase_order': None,
                'picking_name': None,
                'purchase_value': 14_000_000.0,
                'accumulated_depreciation': 0.0,
                'useful_life_months': 36,
                'usage_hours': 40,
                'maintenance_threshold_hours': 250,
                'state': 'RESERVED',
            },
            'KIT-RBT-008': {
                'asset_code': 'KIT-RBT-008',
                'qr_hash': 'a1b2c3d4e5f60718293a4b5c6d7e8f9011223344556677889900aabbccdde008',
                'name': 'Bộ Kit Lego Spike Prime #08 (Over Usage)',
                'category': 'ROBOTICS_KIT',
                'branch_code': 'HN01',
                'reserved_classroom_code': None,
                'custodian_employee_code': None,
                'purchase_order': None,
                'picking_name': None,
                'purchase_value': 11_500_000.0,
                'accumulated_depreciation': 11_250_000.0,
                'useful_life_months': 36,
                'usage_hours': 120,
                'maintenance_threshold_hours': 100,
                'state': 'AVAILABLE',
            },
        }
        self.purchase_orders: dict[str, dict] = {
            'PO-2026-0031': {
                'po_number': 'PO-2026-0031',
                'vendor_tax_code': '0108889999',
                'vendor_name': 'Công ty TNHH Thiết bị Giáo dục Công nghệ Việt',
                'po_status': 'PURCHASE_CONFIRMED',
                'ap_reconciliation_status': 'NOT_MATCHED',
                'reconciliation_id': '',
                'supplier_invoice_number': '',
                'reconciliation_audit_hash': '',
                'reconciliation_discrepancies': [],
                'chatter': [],
                'po_lines': [
                    {
                        'product_code': 'KIT-SPIKE-PRIME',
                        'product_name': 'Bộ Lego Education Spike Prime',
                        'ordered_qty': 10.0,
                        'po_unit_price': 11_500_000.0,
                        'vat_rate': 0,
                    },
                ],
                'grn_documents': [
                    {
                        'grn_number': 'WH/IN/00045',
                        'received_date': '2026-12-11T15:20:00Z',
                        'state': 'DONE',
                        'qr_generated': False,
                        'received_lines': [
                            {'product_code': 'KIT-SPIKE-PRIME', 'received_qty': 10.0},
                        ],
                    },
                ],
            },
            'PO-2026-0032': {
                'po_number': 'PO-2026-0032',
                'vendor_tax_code': '0108889999',
                'vendor_name': 'Công ty TNHH Thiết bị Giáo dục Công nghệ Việt',
                'po_status': 'PURCHASE_CONFIRMED',
                'ap_reconciliation_status': 'NOT_MATCHED',
                'reconciliation_id': '',
                'supplier_invoice_number': '',
                'reconciliation_audit_hash': '',
                'reconciliation_discrepancies': [],
                'chatter': [],
                'po_lines': [
                    {
                        'product_code': 'KIT-SPIKE-PRIME',
                        'product_name': 'Bộ Lego Education Spike Prime',
                        'ordered_qty': 10.0,
                        'po_unit_price': 11_500_000.0,
                        'vat_rate': 0,
                    },
                ],
                'grn_documents': [
                    {
                        'grn_number': 'WH/IN/00046',
                        'received_date': '2026-12-12T10:15:00Z',
                        'state': 'DONE',
                        'qr_generated': False,
                        'received_lines': [
                            {'product_code': 'KIT-SPIKE-PRIME', 'received_qty': 8.0},
                        ],
                    },
                ],
            },
        }
        self.alerts: list[dict] = []
        self.einvoices: list[dict] = []
        self.audit_log: list[dict] = []

    def record_exchange(self, method: str, path: str, request_body, status: int, response_body: dict) -> None:
        self.audit_log.insert(0, {
            'id': len(self.audit_log) + 1,
            'timestamp': utc_now_iso(),
            'method': method,
            'path': path,
            'status': status,
            'request': request_body,
            'response': response_body,
        })
        del self.audit_log[30:]

    def snapshot(self) -> dict:
        return {
            'auth_required': bool(self.expected_api_key),
            'credit_limit_default': DEFAULT_CREDIT_LIMIT,
            'classrooms': list(self.classrooms.values()),
            'students': list(self.students.values()),
            'orders': list(self.orders.values()),
            'employees': list(self.employees.values()),
            'sessions': list(self.sessions.values()),
            'hr_attendances': list(self.hr_attendances),
            'assets': list(self.assets.values()),
            'purchase_orders': list(self.purchase_orders.values()),
            'alerts': list(self.alerts),
            'einvoices': list(self.einvoices),
            'rbac_matrix': RBAC_MATRIX,
            'audit_log': list(self.audit_log[:12]),
            'persistence': self.persistence_info(),
        }

    def _upsert_student(self, student_data: dict) -> dict:
        phone = (student_data.get('phone') or '').strip()
        email = (student_data.get('email') or '').strip()
        existing = None
        for stu in self.students.values():
            if (phone and stu.get('phone') == phone) or (email and stu.get('email') == email):
                existing = stu
                break
        if existing:
            existing.update({
                'name': student_data['full_name'],
                'phone': phone or existing.get('phone', ''),
                'email': email or existing.get('email', ''),
                'parent_name': student_data.get('parent_name', existing.get('parent_name', '')),
                'parent_phone': student_data.get('parent_phone', existing.get('parent_phone', '')),
            })
            return existing

        self.student_seq += 1
        student_code = f'STU-{self.student_seq:04d}'
        record = {
            'student_code': student_code,
            'name': student_data['full_name'],
            'phone': phone,
            'email': email,
            'parent_name': student_data.get('parent_name', ''),
            'parent_phone': student_data.get('parent_phone', ''),
            'current_tuition_debt': 0.0,
            'credit_limit': DEFAULT_CREDIT_LIMIT,
        }
        self.students[student_code] = record
        return record

    def _reserve_asset_br02(self, classroom: dict) -> list[str]:
        candidates = [
            asset for asset in self.assets.values()
            if asset['branch_code'] == classroom['branch_code'] and asset['state'] == 'AVAILABLE'
        ]
        # Prefer ROBOTICS_KIT before LAPTOP / PROJECTOR, then asset_code
        candidates.sort(key=lambda a: (0 if a['category'] == 'ROBOTICS_KIT' else 1, a['asset_code']))
        selected = None
        for asset in candidates:
            reserved_cls_code = asset.get('reserved_classroom_code')
            if reserved_cls_code:
                reserved_cls = self.classrooms.get(reserved_cls_code)
                if reserved_cls and reserved_cls['schedule_slot'] == classroom['schedule_slot']:
                    continue
            selected = asset
            break

        if not selected:
            alert = {
                'alert_id': f"MNT-SHORTAGE-{classroom['code']}-{uuid.uuid4().hex[:6].upper()}",
                'asset_code': f"SHORTAGE-{classroom['branch_code']}",
                'asset_name': f"Thiếu thiết bị cho lớp {classroom['code']}",
                'branch_name': classroom['branch_code'],
                'maintenance_type': 'ASSET_SHORTAGE',
                'due_date': utc_now_iso()[:10],
                'usage_hours': 0,
            }
            self.alerts.insert(0, alert)
            return []

        selected['state'] = 'RESERVED'
        selected['reserved_classroom_code'] = classroom['code']
        return [selected['asset_code']]

    def _issue_einvoice(self, order: dict, student: dict) -> dict:
        self.einvoice_seq += 1
        inv_number = f'0000{self.einvoice_seq:03d}'
        inv = {
            'idempotency_key': f"INV-{order['order_name']}",
            'order_name': order['order_name'],
            'invoice_template': '1C26TYY',
            'invoice_number': inv_number,
            'lookup_code': hashlib.sha256(f"INV-{order['order_name']}".encode('utf-8')).hexdigest()[:12].upper(),
            'buyer_name': student.get('parent_name') or student['name'],
            'student_name': student['name'],
            'total_amount': order['amount_total'],
            'currency': 'VND',
            'issued_at': utc_now_iso(),
        }
        order['einvoice_template'] = inv['invoice_template']
        order['einvoice_number'] = inv['invoice_number']
        order['einvoice_lookup_code'] = inv['lookup_code']
        self.einvoices.insert(0, inv)
        return inv

    def _confirm_order_and_lock_resources(self, order: dict) -> list[str]:
        classroom = self.classrooms[order['classroom_code']]
        if classroom['available_seats'] <= 0:
            raise ValueError(f"Classroom {classroom['code']} has no available seats.")
        classroom['available_seats'] -= 1
        if order['student_code'] not in classroom['student_codes']:
            classroom['student_codes'].append(order['student_code'])
        reserved_codes = self._reserve_asset_br02(classroom)
        order['erp_enrollment_state'] = 'CONFIRMED'
        order['reserved_asset_codes'] = reserved_codes
        return reserved_codes

    def handle_create_enrollment(self, payload: dict, header_idemp: str | None = None) -> tuple[int, dict]:
        idempotency_key = payload.get('idempotency_key') or header_idemp
        student_data = payload.get('student') or {}
        course_code = payload.get('course_code')
        classroom_code = payload.get('classroom_code')
        raw_tuition_fee = payload.get('tuition_fee')
        raw_paid_amount = payload.get('paid_amount', 0.0)

        errors = []
        if not idempotency_key:
            errors.append({'field': 'idempotency_key', 'detail': 'idempotency_key is required'})
        if not isinstance(student_data, dict) or not student_data.get('full_name'):
            errors.append({'field': 'student.full_name', 'detail': 'student.full_name is required'})
        if not course_code:
            errors.append({'field': 'course_code', 'detail': 'course_code is required'})
        if not classroom_code:
            errors.append({'field': 'classroom_code', 'detail': 'classroom_code is required'})

        tuition_fee = None
        if raw_tuition_fee is None:
            errors.append({'field': 'tuition_fee', 'detail': 'tuition_fee is required'})
        else:
            tuition_fee, fee_err = parse_non_negative_float(raw_tuition_fee, 'tuition_fee', allow_zero=True)
            if fee_err:
                errors.append(fee_err)

        paid_amount, paid_err = parse_non_negative_float(
            0.0 if raw_paid_amount is None else raw_paid_amount,
            'paid_amount',
            allow_zero=True,
        )
        if paid_err:
            errors.append(paid_err)

        if errors:
            return 400, error_envelope('ERR_VALIDATION_FAILED', 'Missing or invalid required fields.', errors)

        if idempotency_key in self.orders_by_idemp:
            existing = self.orders[self.orders_by_idemp[idempotency_key]]
            stu = self.students[existing['student_code']]
            if existing['erp_enrollment_state'] == 'PENDING_APPROVAL':
                return 200, success_envelope(
                    'PENDING_CREDIT_APPROVAL',
                    'Đơn đăng ký đã tồn tại và đang chờ Quản lý phê duyệt.',
                    {
                        'order_id': existing['order_id'],
                        'order_name': existing['order_name'],
                        'student_code': stu['student_code'],
                        'requested_debt': stu['current_tuition_debt']
                        + max(existing['amount_total'] - existing['erp_amount_paid'], 0.0),
                        'credit_limit': stu['credit_limit'] or DEFAULT_CREDIT_LIMIT,
                        'status': 'PENDING_APPROVAL',
                        'approval_request_id': existing['approval_request_id'],
                    },
                )
            return 200, success_envelope(
                'ENROLLMENT_CONFIRMED',
                'Đơn đăng ký đã được xử lý trước đó.',
                {
                    'order_id': existing['order_id'],
                    'order_name': existing['order_name'],
                    'student_code': stu['student_code'],
                    'current_debt': stu['current_tuition_debt'],
                    'status': existing['erp_enrollment_state'],
                    'reserved_asset_codes': existing.get('reserved_asset_codes', []),
                },
            )

        classroom = self.classrooms.get(classroom_code)
        if not classroom:
            return 404, error_envelope(
                'ERR_CLASSROOM_NOT_FOUND',
                f'Classroom {classroom_code} not found.',
                [{'field': 'classroom_code', 'detail': 'Unknown classroom_code'}],
            )
        if classroom['available_seats'] <= 0:
            return 409, error_envelope(
                'ERR_NO_AVAILABLE_SEATS',
                f'Classroom {classroom_code} has no available seats.',
                [{'field': 'classroom_code', 'detail': 'available_seats is 0'}],
            )
        if course_code not in self.courses:
            return 404, error_envelope(
                'ERR_COURSE_NOT_FOUND',
                f'Course product {course_code} not found.',
                [{'field': 'course_code', 'detail': 'Unknown course_code'}],
            )

        student = self._upsert_student(student_data)
        self.order_seq += 1
        order_name = f'SO-2026-{self.order_seq:04d}'
        order = {
            'order_id': self.order_seq,
            'order_name': order_name,
            'student_code': student['student_code'],
            'student_name': student['name'],
            'course_code': course_code,
            'classroom_code': classroom_code,
            'idempotency_key': idempotency_key,
            'amount_total': tuition_fee,
            'erp_amount_paid': paid_amount,
            'erp_enrollment_state': 'DRAFT',
            'approval_request_id': None,
            'reserved_asset_codes': [],
            'processed_payment_keys': [],
            'einvoice_template': None,
            'einvoice_number': None,
            'einvoice_lookup_code': None,
        }
        self.orders[order_name] = order
        self.orders_by_idemp[idempotency_key] = order_name

        credit_limit = student['credit_limit'] if student['credit_limit'] > 0 else DEFAULT_CREDIT_LIMIT
        new_debt = max(tuition_fee - paid_amount, 0.0)
        total_debt = student['current_tuition_debt'] + new_debt

        if total_debt > credit_limit:
            approval_id = f'APR-2026-{self.order_seq:04d}'
            order['erp_enrollment_state'] = 'PENDING_APPROVAL'
            order['approval_request_id'] = approval_id
            return 202, success_envelope(
                'PENDING_CREDIT_APPROVAL',
                (
                    f'Công nợ sau đăng ký ({total_debt:,.0f} VND) vượt hạn mức '
                    f'{credit_limit:,.0f} VND. Đang chờ Quản lý phê duyệt.'
                ),
                {
                    'order_id': order['order_id'],
                    'order_name': order_name,
                    'student_code': student['student_code'],
                    'requested_debt': total_debt,
                    'credit_limit': credit_limit,
                    'status': 'PENDING_APPROVAL',
                    'approval_request_id': approval_id,
                },
            )

        student['current_tuition_debt'] = total_debt
        try:
            reserved_codes = self._confirm_order_and_lock_resources(order)
        except ValueError as exc:
            return 422, error_envelope('ERR_ENROLLMENT_FAILED', str(exc))

        if tuition_fee > 0 and paid_amount >= tuition_fee:
            order['erp_enrollment_state'] = 'PAID_FULL'
            self._issue_einvoice(order, student)

        return 201, success_envelope(
            'ENROLLMENT_CONFIRMED',
            'Tạo đơn tuyển sinh, giữ chỗ lớp và khóa thiết bị thành công.',
            {
                'order_id': order['order_id'],
                'order_name': order_name,
                'student_code': student['student_code'],
                'current_debt': student['current_tuition_debt'],
                'status': order['erp_enrollment_state'],
                'reserved_asset_codes': reserved_codes,
                'einvoice_number': order['einvoice_number'],
            },
        )

    def handle_payment_webhook(self, payload: dict, header_idemp: str | None = None) -> tuple[int, dict]:
        idempotency_key = payload.get('idempotency_key') or header_idemp
        order_name = payload.get('order_name')
        raw_amount = payload.get('amount')

        if not idempotency_key or not order_name or raw_amount is None:
            return 400, error_envelope(
                'ERR_VALIDATION_FAILED',
                'idempotency_key, order_name, and amount are required.',
            )

        amount, amount_err = parse_non_negative_float(raw_amount, 'amount', allow_zero=False)
        if amount_err:
            return 400, error_envelope('ERR_VALIDATION_FAILED', 'Invalid payment amount.', [amount_err])

        order = self.orders.get(order_name)
        if not order:
            return 404, error_envelope('ERR_ORDER_NOT_FOUND', f'Sale order {order_name} not found.')

        if idempotency_key in order['processed_payment_keys']:
            remaining = max(order['amount_total'] - order['erp_amount_paid'], 0.0)
            return 200, success_envelope(
                'PAYMENT_RECORDED',
                'Giao dịch thanh toán đã được xử lý trước đó (idempotent replay).',
                {
                    'order_name': order_name,
                    'payment_id': order['order_id'],
                    'remaining_debt': remaining,
                    'order_status': order['erp_enrollment_state'],
                    'einvoice_triggered': order['erp_enrollment_state'] == 'PAID_FULL',
                    'einvoice_number': order['einvoice_number'],
                    'duplicate': True,
                },
            )

        if order['erp_enrollment_state'] == 'CANCELLED':
            return 422, error_envelope('ERR_PAYMENT_FAILED', 'Cannot record payment for a CANCELLED order.')

        order['processed_payment_keys'].append(idempotency_key)
        order['erp_amount_paid'] += amount
        student = self.students[order['student_code']]
        student['current_tuition_debt'] = max(student['current_tuition_debt'] - amount, 0.0)

        einvoice_triggered = False
        if order['erp_amount_paid'] >= order['amount_total'] and order['amount_total'] > 0:
            if order['erp_enrollment_state'] in ('DRAFT', 'PENDING_APPROVAL'):
                self._confirm_order_and_lock_resources(order)
            order['erp_enrollment_state'] = 'PAID_FULL'
            self._issue_einvoice(order, student)
            einvoice_triggered = True

        return 200, success_envelope(
            'PAYMENT_RECORDED',
            'Ghi nhận thanh toán và kích hoạt lệnh xuất hóa đơn điện tử thành công.',
            {
                'order_name': order_name,
                'payment_id': order['order_id'],
                'remaining_debt': max(order['amount_total'] - order['erp_amount_paid'], 0.0),
                'order_status': order['erp_enrollment_state'],
                'einvoice_triggered': einvoice_triggered,
                'einvoice_number': order['einvoice_number'],
                'duplicate': False,
            },
        )

    def handle_approval_decision(self, payload: dict) -> tuple[int, dict]:
        approval_request_id = payload.get('approval_request_id')
        approval_type = payload.get('approval_type')
        reference_code = payload.get('reference_code')
        decision = payload.get('decision')
        approver_name = payload.get('approver_name') or 'Trần Quốc Bảo'
        note = payload.get('note') or ''

        if decision not in ('APPROVED', 'REJECTED') or not reference_code:
            return 400, error_envelope(
                'ERR_VALIDATION_FAILED',
                'reference_code and valid decision (APPROVED/REJECTED) are required.',
            )

        if approval_type == 'TUITION_CREDIT_LIMIT':
            order = self.orders.get(reference_code)
            if not order and approval_request_id:
                order = next(
                    (o for o in self.orders.values() if o.get('approval_request_id') == approval_request_id),
                    None,
                )
            if not order:
                return 404, error_envelope('ERR_ORDER_NOT_FOUND', f'Sale order {reference_code} not found.')

            state = order['erp_enrollment_state']
            if decision == 'APPROVED' and state in ('CONFIRMED', 'PAID_FULL'):
                new_status = state
            elif decision == 'REJECTED' and state == 'CANCELLED':
                new_status = state
            elif state != 'PENDING_APPROVAL':
                return 422, error_envelope(
                    'ERR_APPROVAL_FAILED',
                    f'Order {reference_code} is in state {state} and cannot process {decision} approval.',
                )
            elif decision == 'APPROVED':
                student = self.students[order['student_code']]
                unpaid = max(order['amount_total'] - order['erp_amount_paid'], 0.0)
                student['current_tuition_debt'] += unpaid
                self._confirm_order_and_lock_resources(order)
                if order['amount_total'] > 0 and order['erp_amount_paid'] >= order['amount_total']:
                    order['erp_enrollment_state'] = 'PAID_FULL'
                    self._issue_einvoice(order, student)
                new_status = order['erp_enrollment_state']
            else:
                order['erp_enrollment_state'] = 'CANCELLED'
                new_status = 'CANCELLED'
        elif approval_type == 'PURCHASE_ORDER':
            po = self.purchase_orders.get(reference_code)
            if not po:
                return 404, error_envelope('ERR_PO_NOT_FOUND', f'Purchase order {reference_code} not found.')
            new_status = 'CONFIRMED' if decision == 'APPROVED' else 'CANCELLED'
            po['po_status'] = 'PURCHASE_CONFIRMED' if decision == 'APPROVED' else 'CANCELLED'
            po['chatter'].append(f'Remote PO approval {decision} by {approver_name}: {note}')
        else:
            return 400, error_envelope('ERR_INVALID_APPROVAL_TYPE', f'Unsupported approval_type: {approval_type}.')

        return 200, success_envelope(
            'APPROVAL_PROCESSED',
            f'Đã cập nhật kết quả phê duyệt {decision} cho chứng từ {reference_code}.',
            {
                'approval_request_id': approval_request_id,
                'reference_code': reference_code,
                'new_document_status': new_status,
            },
        )

    def handle_instructor_checkin(self, payload: dict) -> tuple[int, dict]:
        instructor_code = payload.get('instructor_code')
        telegram_user_id = str(payload.get('telegram_user_id') or '')
        session_code = payload.get('session_code')
        classroom_code = payload.get('classroom_code')

        if not session_code or (not instructor_code and not telegram_user_id):
            return 400, error_envelope(
                'ERR_VALIDATION_FAILED',
                'session_code and instructor_code (or telegram_user_id) are required.',
            )

        instructor = self.employees.get(instructor_code) if instructor_code else None
        if not instructor and telegram_user_id:
            instructor = next(
                (emp for emp in self.employees.values() if emp['telegram_user_id'] == telegram_user_id),
                None,
            )
        if not instructor:
            return 404, error_envelope(
                'ERR_INSTRUCTOR_NOT_FOUND',
                f'Instructor {instructor_code or telegram_user_id} not found.',
            )

        session = self.sessions.get(session_code)
        if not session or (classroom_code and session['classroom_code'] != classroom_code):
            return 404, error_envelope('ERR_SESSION_NOT_FOUND', f'Session {session_code} not found.')

        session['instructor_code'] = instructor['employee_code']
        session['instructor_checked_in'] = True
        session['instructor_checkin_time'] = payload.get('checkin_time') or utc_now_iso()
        session['state'] = 'IN_PROGRESS'

        classroom = self.classrooms[session['classroom_code']]
        classroom['state'] = 'IN_PROGRESS'

        assigned_assets = []
        for asset in self.assets.values():
            if asset['reserved_classroom_code'] == classroom['code'] and asset['state'] in ('RESERVED', 'ASSIGNED'):
                asset['state'] = 'ASSIGNED'
                asset['custodian_employee_code'] = instructor['employee_code']
                assigned_assets.append(asset['asset_code'])

        return 200, success_envelope(
            'CHECKIN_RECORDED',
            'Giảng viên đã check-in thành công. Thiết bị phòng học đã sẵn sàng.',
            {
                'session_code': session['session_code'],
                'instructor_name': instructor['name'],
                'assigned_assets': assigned_assets,
                'attendance_status': session['state'],
            },
        )

    def handle_get_po_grn_summary(self, po_number: str) -> tuple[int, dict]:
        po = self.purchase_orders.get(po_number)
        if not po:
            return 404, error_envelope('ERR_PO_NOT_FOUND', f'Purchase order {po_number} not found.')
        return 200, success_envelope(
            'SUCCESS',
            'Lấy dữ liệu PO và GRN thành công.',
            {
                'po_number': po['po_number'],
                'vendor_tax_code': po['vendor_tax_code'],
                'vendor_name': po['vendor_name'],
                'po_status': po['po_status'],
                'po_lines': po['po_lines'],
                'grn_documents': [
                    {
                        'grn_number': g['grn_number'],
                        'received_date': g['received_date'],
                        'state': g['state'],
                        'received_lines': g['received_lines'],
                    }
                    for g in po['grn_documents']
                ],
            },
        )

    def handle_reconciliation_callback(self, payload: dict) -> tuple[int, dict]:
        po_number = payload.get('po_number')
        if not po_number:
            return 400, error_envelope('ERR_VALIDATION_FAILED', 'po_number is required.')
        po = self.purchase_orders.get(po_number)
        if not po:
            return 404, error_envelope('ERR_PO_NOT_FOUND', f'Purchase order {po_number} not found.')

        match_status = payload.get('match_status') or 'NOT_MATCHED'
        payment_auth = payload.get('payment_authorization') or ''
        if payment_auth == 'READY_TO_PAY':
            ap_status = 'READY_TO_PAY'
        elif match_status == 'DISCREPANCY':
            ap_status = 'DISCREPANCY'
        elif match_status == 'MATCHED':
            ap_status = 'MATCHED'
        else:
            ap_status = 'NOT_MATCHED'

        po['ap_reconciliation_status'] = ap_status
        po['reconciliation_id'] = payload.get('reconciliation_id') or ''
        po['supplier_invoice_number'] = payload.get('supplier_invoice_number') or ''
        po['reconciliation_audit_hash'] = payload.get('audit_hash') or ''
        po['reconciliation_discrepancies'] = payload.get('discrepancies') or []
        po['chatter'].append(
            f"3-Way AP [{po['reconciliation_id']}]: status={ap_status}, "
            f"invoice={po['supplier_invoice_number']}, audit_hash={po['reconciliation_audit_hash']}"
        )
        return 200, success_envelope(
            'AP_STATUS_UPDATED',
            'Đã cập nhật trạng thái công nợ nhà cung cấp trên Odoo.',
            {'po_number': po_number, 'vendor_bill_status': ap_status},
        )

    def handle_demo_complete_session(self, payload: dict) -> tuple[int, dict]:
        session_code = payload.get('session_code') or 'SES-20261212-01'
        session = self.sessions.get(session_code)
        if not session:
            return 404, error_envelope('ERR_SESSION_NOT_FOUND', f'Session {session_code} not found.')
        if session['state'] == 'COMPLETED':
            return 422, error_envelope(
                'SESSION_ALREADY_COMPLETED',
                f'Session {session_code} is already completed.',
            )
        if not session['instructor_checked_in']:
            return 422, error_envelope(
                'BR03_CHECKIN_REQUIRED',
                f'BR-03: Instructor must check in before completing session {session_code}.',
            )

        if 'marked_percent' in payload and payload['marked_percent'] is not None:
            pct, err = parse_non_negative_float(payload['marked_percent'], 'marked_percent', allow_zero=True)
            if err or pct > 100:
                return 400, error_envelope('ERR_VALIDATION_FAILED', 'marked_percent must be between 0 and 100.')
            ratio = pct / 100.0
        else:
            marked = payload.get('marked_count')
            total = payload.get('total_students')
            if marked is not None and total:
                ratio = float(marked) / float(total)
            else:
                ratio = session['marked_percent'] / 100.0

        if ratio < 0.80:
            return 422, error_envelope(
                'ERR_ATTENDANCE_BELOW_THRESHOLD',
                (
                    f'BR-03: At least 80% of students must be marked before completing session '
                    f'{session_code} (currently {ratio * 100:.0f}%).'
                ),
            )

        session['marked_percent'] = round(ratio * 100, 1)
        session['state'] = 'COMPLETED'
        unlocked_students = []
        for line in session['roster']:
            if line['status'] == 'PRESENT':
                line['content_unlocked'] = True
                unlocked_students.append(line['student_name'])

        # Auto-sync unique hr.attendance (LMS_AUTO_SYNC)
        synced = any(a['session_code'] == session_code for a in self.hr_attendances)
        if not synced:
            self.hr_attendances.append({
                'employee_code': session['instructor_code'],
                'classroom_code': session['classroom_code'],
                'session_code': session_code,
                'duration_hours': max(session['end_time'] - session['start_time'], 1.0),
                'source': 'LMS_AUTO_SYNC',
                'synced_at': utc_now_iso(),
            })

        # Increment usage_hours on classroom assets
        duration_hours = int(round(max(session['end_time'] - session['start_time'], 1.0)))
        updated_assets = []
        for asset in self.assets.values():
            if asset['reserved_classroom_code'] == session['classroom_code']:
                asset['usage_hours'] += duration_hours
                updated_assets.append(asset['asset_code'])

        return 200, success_envelope(
            'SESSION_COMPLETED',
            f'BR-03 passed ({ratio * 100:.0f}% marked). Unlocked eLearning & synced hr.attendance (LMS_AUTO_SYNC).',
            {
                'session_code': session_code,
                'marked_percent': round(ratio * 100, 1),
                'unlocked_students': unlocked_students,
                'hr_attendance_source': 'LMS_AUTO_SYNC',
                'usage_hours_incremented_assets': updated_assets,
            },
        )

    def handle_demo_offboard(self, payload: dict) -> tuple[int, dict]:
        employee_code = payload.get('employee_code') or 'EMP-GV-012'
        employee = self.employees.get(employee_code)
        if not employee:
            return 404, error_envelope('ERR_INSTRUCTOR_NOT_FOUND', f'Employee {employee_code} not found.')

        unreturned = [
            {
                'asset_code': asset['asset_code'],
                'qr_hash': asset['qr_hash'],
                'state': asset['state'],
            }
            for asset in self.assets.values()
            if asset['custodian_employee_code'] == employee_code
            and asset['state'] not in ('AVAILABLE', 'RETIRED')
        ]
        if unreturned:
            details = ', '.join(f"{a['asset_code']} (QR: {a['qr_hash'][:12]}...)" for a in unreturned)
            return 422, error_envelope(
                'ERR_UNRETURNED_ASSETS',
                (
                    f"ERR_UNRETURNED_ASSETS: Cannot set employee {employee['name']} to OFFBOARDED "
                    f'while unreturned assets remain assigned: {details}'
                ),
                [{'field': 'employment_status', 'detail': details}],
            )

        employee['employment_status'] = 'OFFBOARDED'
        return 200, success_envelope(
            'EMPLOYEE_OFFBOARDED',
            f"Employee {employee['name']} ({employee_code}) offboarded cleanly.",
            {'employee_code': employee_code, 'employment_status': 'OFFBOARDED'},
        )

    def handle_demo_return_asset(self, payload: dict) -> tuple[int, dict]:
        asset_code = payload.get('asset_code')
        employee_code = payload.get('employee_code')
        returned = []

        if asset_code:
            asset = self.assets.get(asset_code)
            if not asset:
                return 404, error_envelope('ERR_ASSET_NOT_FOUND', f'Asset {asset_code} not found.')
            asset['state'] = 'AVAILABLE'
            asset['custodian_employee_code'] = None
            asset['reserved_classroom_code'] = None
            returned.append(asset_code)
        elif employee_code:
            for asset in self.assets.values():
                if asset['custodian_employee_code'] == employee_code and asset['state'] not in ('AVAILABLE', 'RETIRED'):
                    asset['state'] = 'AVAILABLE'
                    asset['custodian_employee_code'] = None
                    asset['reserved_classroom_code'] = None
                    returned.append(asset['asset_code'])
        else:
            return 400, error_envelope('ERR_VALIDATION_FAILED', 'Provide asset_code or employee_code.')

        return 200, success_envelope(
            'ASSET_RETURNED',
            f'Returned {len(returned)} asset(s) to AVAILABLE pool.',
            {'returned_asset_codes': returned},
        )

    def handle_demo_validate_grn(self, payload: dict) -> tuple[int, dict]:
        po_number = payload.get('po_number') or 'PO-2026-0032'
        po = self.purchase_orders.get(po_number)
        if not po:
            return 404, error_envelope('ERR_PO_NOT_FOUND', f'Purchase order {po_number} not found.')
        grn_number = payload.get('grn_number')
        grn = (
            next((g for g in po['grn_documents'] if g['grn_number'] == grn_number), None)
            if grn_number
            else po['grn_documents'][0]
        )
        if not grn:
            return 404, error_envelope('ERR_GRN_NOT_FOUND', f'GRN {grn_number} not found.')

        existing = [a['asset_code'] for a in self.assets.values() if a.get('picking_name') == grn['grn_number']]
        if existing or grn.get('qr_generated'):
            return 200, success_envelope(
                'GRN_ALREADY_TAGGED',
                f"FR-AMS-01 idempotent skip: GRN {grn['grn_number']} already generated {len(existing)} QR asset(s).",
                {
                    'po_number': po_number,
                    'grn_number': grn['grn_number'],
                    'created_count': 0,
                    'idempotent_skip': True,
                    'existing_asset_codes': existing,
                },
            )

        po_line = po['po_lines'][0]
        unit_price = po_line['po_unit_price']
        product_name = po_line['product_name']
        created = []
        seq = 0
        for rec_line in grn['received_lines']:
            qty = int(round(rec_line['received_qty']))
            prod_code = rec_line['product_code']
            category = infer_asset_category(prod_code, product_name)
            for _ in range(qty):
                seq += 1
                asset_code = f'AST-{po_number}-{prod_code}-{seq:03d}'
                while asset_code in self.assets:
                    seq += 1
                    asset_code = f'AST-{po_number}-{prod_code}-{seq:03d}'
                qr_hash = make_sha256_qr(asset_code, f"{grn['grn_number']}-{seq}")
                asset = {
                    'asset_code': asset_code,
                    'qr_hash': qr_hash,
                    'name': f'{product_name} #{seq:03d}',
                    'category': category,
                    'branch_code': 'HN01',
                    'reserved_classroom_code': None,
                    'custodian_employee_code': None,
                    'purchase_order': po_number,
                    'picking_name': grn['grn_number'],
                    'purchase_value': unit_price,
                    'accumulated_depreciation': 0.0,
                    'useful_life_months': DEFAULT_USEFUL_LIFE_MONTHS,
                    'usage_hours': 0,
                    'maintenance_threshold_hours': 100,
                    'state': 'AVAILABLE',
                }
                self.assets[asset_code] = asset
                created.append({'asset_code': asset_code, 'qr_hash': qr_hash, 'category': category})

        grn['qr_generated'] = True
        return 201, success_envelope(
            'GRN_QR_CREATED',
            f"FR-AMS-01: Generated {len(created)} QR-tagged ams.asset records for {grn['grn_number']}.",
            {
                'po_number': po_number,
                'grn_number': grn['grn_number'],
                'created_count': len(created),
                'idempotent_skip': False,
                'created_assets': created,
            },
        )

    def handle_demo_depreciate(self, payload: dict) -> tuple[int, dict]:
        target_code = payload.get('asset_code')
        cycles = payload.get('cycles', 1)
        if not isinstance(cycles, int) or isinstance(cycles, bool) or cycles < 1:
            return 400, error_envelope('ERR_VALIDATION_FAILED', 'cycles must be an integer >= 1.')

        updated = []
        for asset in self.assets.values():
            if target_code and asset['asset_code'] != target_code:
                continue
            if asset['state'] == 'RETIRED' or asset['purchase_value'] <= 0:
                continue
            if asset['accumulated_depreciation'] >= asset['purchase_value']:
                continue
            months = asset['useful_life_months'] if asset['useful_life_months'] > 0 else DEFAULT_USEFUL_LIFE_MONTHS
            monthly = asset['purchase_value'] / months
            before = asset['accumulated_depreciation']
            for _ in range(cycles):
                if asset['accumulated_depreciation'] >= asset['purchase_value']:
                    break
                asset['accumulated_depreciation'] = round(
                    min(asset['accumulated_depreciation'] + monthly, asset['purchase_value']),
                    2,
                )
            updated.append({
                'asset_code': asset['asset_code'],
                'before': before,
                'after': asset['accumulated_depreciation'],
                'purchase_value': asset['purchase_value'],
                'capped': asset['accumulated_depreciation'] >= asset['purchase_value'],
            })

        return 200, success_envelope(
            'DEPRECIATION_COMPUTED',
            f'FR-AMS-03: Straight-line depreciation applied to {len(updated)} asset(s), capped at purchase_value.',
            {'updated_assets': updated, 'cycles': cycles},
        )


def _make_handler(state: DemoErpState):
    class DemoRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def _send_json(self, status: int, body: dict, log_method: str | None = None, log_path: str | None = None, req_body=None) -> None:
            if log_method and log_path:
                state.record_exchange(log_method, log_path, req_body, status, body)
            raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html_bytes: bytes) -> None:
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)

        def _read_json(self):
            length = int(self.headers.get('Content-Length') or '0')
            if length == 0:
                return {}, None
            raw = self.rfile.read(length).decode('utf-8', errors='replace')
            try:
                data = json.loads(raw)
            except ValueError:
                return None, error_envelope('ERR_INVALID_JSON', 'Request body must be valid JSON.')
            if not isinstance(data, dict):
                return None, error_envelope('ERR_INVALID_JSON', 'Request body must be a JSON object.')
            return data, None

        def _check_auth(self):
            if not state.expected_api_key:
                return None
            provided = self.headers.get('X-Internal-Api-Key') or ''
            if not hmac.compare_digest(provided, state.expected_api_key):
                return error_envelope('ERR_UNAUTHORIZED', 'Missing or invalid X-Internal-Api-Key header.')
            return None

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path in ('/', '/index.html'):
                if INDEX_HTML_PATH.exists():
                    self._send_html(INDEX_HTML_PATH.read_bytes())
                else:
                    self._send_json(404, error_envelope('ERR_NOT_FOUND', 'demo/index.html not found.'))
                return

            if path == '/api/v1/erp/health':
                body = success_envelope(
                    'SUCCESS',
                    'Odoo Core ERP standalone demo is healthy.',
                    {
                        'service': 'steam_erp_core',
                        'status': 'UP',
                        'mode': 'STANDALONE_DEMO',
                        'persistence': state.persistence_info(),
                    },
                )
                self._send_json(200, body, 'GET', path)
                return

            if path == '/api/demo/state':
                with state.lock:
                    snap = state.snapshot()
                self._send_json(200, success_envelope('SUCCESS', 'Demo state snapshot loaded.', snap))
                return

            po_match = re.fullmatch(r'/api/v1/erp/procurement/po-grn-summary/([^/]+)', path)
            if po_match:
                auth_err = self._check_auth()
                if auth_err:
                    self._send_json(401, auth_err, 'GET', path)
                    return
                po_number = urllib.parse.unquote(po_match.group(1))
                with state.lock:
                    status, body = state.handle_get_po_grn_summary(po_number)
                self._send_json(status, body, 'GET', path)
                return

            self._send_json(404, error_envelope('ERR_NOT_FOUND', f'Route not found: {path}'))

        def do_POST(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            is_internal_api = path.startswith('/api/v1/erp/')

            if is_internal_api:
                auth_err = self._check_auth()
                if auth_err:
                    self._send_json(401, auth_err, 'POST', path)
                    return

            payload, parse_err = self._read_json()
            if parse_err:
                self._send_json(400, parse_err, 'POST', path)
                return

            idemp_header = self.headers.get('X-Idempotency-Key')
            did_reset = False
            with state.lock:
                if path == '/api/v1/erp/oms/enrollments':
                    status, body = state.handle_create_enrollment(payload, idemp_header)
                elif path == '/api/v1/erp/oms/payments/webhook':
                    status, body = state.handle_payment_webhook(payload, idemp_header)
                elif path == '/api/v1/erp/bpm/approvals/decision':
                    status, body = state.handle_approval_decision(payload)
                elif path == '/api/v1/erp/hrm/instructor-checkin':
                    status, body = state.handle_instructor_checkin(payload)
                elif path == '/api/v1/erp/procurement/reconciliation-callback':
                    status, body = state.handle_reconciliation_callback(payload)
                elif path == '/api/demo/lms/complete-session':
                    status, body = state.handle_demo_complete_session(payload)
                elif path == '/api/demo/hrm/offboard':
                    status, body = state.handle_demo_offboard(payload)
                elif path == '/api/demo/ams/return-asset':
                    status, body = state.handle_demo_return_asset(payload)
                elif path == '/api/demo/grn/validate':
                    status, body = state.handle_demo_validate_grn(payload)
                elif path == '/api/demo/ams/depreciate':
                    status, body = state.handle_demo_depreciate(payload)
                elif path == '/api/demo/reset':
                    state.reset()
                    did_reset = True
                    status, body = 200, success_envelope('DEMO_RESET', 'Demo state reset to initial seed data.')
                else:
                    self._send_json(404, error_envelope('ERR_NOT_FOUND', f'Route not found: {path}'))
                    return

                if not did_reset and status < 400:
                    state.save_state()

            self._send_json(status, body, 'POST', path, payload)

    return DemoRequestHandler


def create_server(
    host: str = '127.0.0.1',
    port: int = 0,
    expected_api_key: str | None = None,
    persist: bool = False,
    data_file: str | Path | None = None,
):
    """Create a ThreadingHTTPServer bound to host:port and return (server, state)."""
    state = DemoErpState(
        expected_api_key=expected_api_key,
        persist=persist,
        data_file=data_file,
    )
    server = ThreadingHTTPServer((host, port), _make_handler(state))
    return server, state


def main() -> None:
    data_file = Path(
        os.environ.get(
            'ERP_DEMO_DATA_FILE',
            str(Path(__file__).resolve().parent / 'data' / 'state.json'),
        )
    )
    server, state = create_server(host='127.0.0.1', port=PORT, persist=True, data_file=data_file)
    mode = 'AUTH ENABLED (X-Internal-Api-Key required)' if state.expected_api_key else 'OPEN LOCAL DEMO (zero config)'
    print('=' * 68)
    print('  STEAM ERP Core (steam_erp_core) — Standalone Interactive Demo')
    print(f'  URL  : http://127.0.0.1:{PORT}')
    print(f'  Mode : {mode}')
    print(f'  Data : {data_file} (atomic JSON persistence enabled)')
    print('  Press Ctrl+C to stop.')
    print('=' * 68)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down demo server...')
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
