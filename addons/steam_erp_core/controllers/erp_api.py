"""REST API controller exposing OMS, LMS, HRM, and Procurement endpoints for STEAM ERP."""

from datetime import datetime, timezone
import hmac
import json
import logging

from odoo import http
from odoo.exceptions import UserError, ValidationError
from odoo.http import Response, request

from ..models import erp_utils

_logger = logging.getLogger(__name__)


class SteamErpApiController(http.Controller):
    """HTTP JSON API controller implementing the inter-service contract in docs/API_SPEC.md."""

    @staticmethod
    def _json_response(payload, status=200):
        return Response(
            json.dumps(payload, default=str, ensure_ascii=False),
            status=status,
            mimetype='application/json',
        )

    @classmethod
    def _success(cls, code, message, data=None, status=200):
        return cls._json_response(
            {
                'success': True,
                'code': code,
                'message': message,
                'data': data if data is not None else {},
                'timestamp': erp_utils.utc_now_iso(),
            },
            status=status,
        )

    @classmethod
    def _error(cls, code, message, errors=None, status=400):
        return cls._json_response(
            {
                'success': False,
                'code': code,
                'message': message,
                'errors': errors or [],
                'timestamp': erp_utils.utc_now_iso(),
            },
            status=status,
        )

    @classmethod
    def _authenticate(cls):
        """Verify X-Internal-Api-Key header against environment secret."""
        expected = erp_utils.get_internal_api_key()
        provided = request.httprequest.headers.get('X-Internal-Api-Key') or ''
        if not expected or not hmac.compare_digest(provided, expected):
            return cls._error(
                'ERR_UNAUTHORIZED',
                'Missing or invalid X-Internal-Api-Key header.',
                status=401,
            )
        return None

    @classmethod
    def _parse_json_body(cls):
        """Decode JSON request body safely."""
        raw = request.httprequest.get_data(as_text=True) or '{}'
        try:
            payload = json.loads(raw)
        except ValueError:
            return None, cls._error(
                'ERR_INVALID_JSON',
                'Request body must be valid JSON.',
                status=400,
            )
        if not isinstance(payload, dict):
            return None, cls._error(
                'ERR_INVALID_JSON',
                'Request body must be a JSON object.',
                status=400,
            )
        return payload, None

    @staticmethod
    def _parse_iso_datetime(value):
        """Parse ISO-8601 string into naive UTC datetime expected by Odoo fields."""
        if not value:
            return datetime.now(timezone.utc).replace(tzinfo=None)
        normalized = str(value).strip()
        if normalized.endswith('Z'):
            normalized = normalized[:-1] + '+00:00'
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt

    @staticmethod
    def _format_iso_utc(dt_value):
        """Format Odoo datetime into ISO-8601 UTC string with Z suffix."""
        if not dt_value:
            return erp_utils.utc_now_iso()
        if isinstance(dt_value, str):
            return dt_value
        return dt_value.replace(tzinfo=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    @staticmethod
    def _parse_non_negative_float(value, field_name, allow_zero=True):
        """Safely parse a numeric field, rejecting non-numeric or invalid values."""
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

    @http.route('/api/v1/erp/health', type='http', auth='public', methods=['GET'], csrf=False)
    def health_check(self, **kwargs):
        """Return service health status envelope."""
        return self._success(
            'SUCCESS',
            'Odoo Core ERP is healthy.',
            data={'service': 'steam_erp_core', 'status': 'UP'},
            status=200,
        )

    @http.route(
        '/api/v1/erp/oms/enrollments',
        type='http',
        auth='public',
        methods=['POST'],
        csrf=False,
    )
    def create_enrollment(self, **kwargs):
        """Create enrollment order, evaluate BR-01 credit limit, and reserve class/asset."""
        auth_err = self._authenticate()
        if auth_err:
            return auth_err

        payload, parse_err = self._parse_json_body()
        if parse_err:
            return parse_err

        env = request.env(su=True)
        idempotency_key = (
            payload.get('idempotency_key')
            or request.httprequest.headers.get('X-Idempotency-Key')
        )
        student_data = payload.get('student') or {}
        course_code = payload.get('course_code')
        classroom_code = payload.get('classroom_code')
        raw_tuition_fee = payload.get('tuition_fee')
        raw_paid_amount = payload.get('paid_amount', 0.0)

        missing = []
        if not idempotency_key:
            missing.append({'field': 'idempotency_key', 'detail': 'idempotency_key is required'})
        if not student_data.get('full_name'):
            missing.append({'field': 'student.full_name', 'detail': 'student.full_name is required'})
        if not course_code:
            missing.append({'field': 'course_code', 'detail': 'course_code is required'})
        if not classroom_code:
            missing.append({'field': 'classroom_code', 'detail': 'classroom_code is required'})
        if raw_tuition_fee is None:
            missing.append({'field': 'tuition_fee', 'detail': 'tuition_fee is required'})
            tuition_fee = None
        else:
            tuition_fee, fee_err = self._parse_non_negative_float(raw_tuition_fee, 'tuition_fee', allow_zero=True)
            if fee_err:
                missing.append(fee_err)

        paid_amount, paid_err = self._parse_non_negative_float(
            0.0 if raw_paid_amount is None else raw_paid_amount,
            'paid_amount',
            allow_zero=True,
        )
        if paid_err:
            missing.append(paid_err)
        if missing:
            return self._error('ERR_VALIDATION_FAILED', 'Missing or invalid required fields.', errors=missing, status=400)

        SaleOrder = env['sale.order']
        existing_order = SaleOrder.search([('idempotency_key', '=', idempotency_key)], limit=1)
        if existing_order:
            if existing_order.erp_enrollment_state == 'PENDING_APPROVAL':
                return self._success(
                    'PENDING_CREDIT_APPROVAL',
                    'Đơn đăng ký đã tồn tại và đang chờ Quản lý phê duyệt.',
                    data={
                        'order_id': existing_order.id,
                        'order_name': existing_order.name,
                        'student_code': existing_order.partner_id.student_code,
                        'requested_debt': existing_order.partner_id.current_tuition_debt
                        + max(existing_order.amount_total - (existing_order.erp_amount_paid or 0.0), 0.0),
                        'credit_limit': existing_order.partner_id.credit_limit or 5000000.0,
                        'status': 'PENDING_APPROVAL',
                        'approval_request_id': existing_order.approval_request_id,
                    },
                    status=200,
                )
            reserved_codes = (
                existing_order.classroom_id.reserved_asset_ids.mapped('asset_code')
                if existing_order.classroom_id
                else []
            )
            return self._success(
                'ENROLLMENT_CONFIRMED',
                'Đơn đăng ký đã được xử lý trước đó.',
                data={
                    'order_id': existing_order.id,
                    'order_name': existing_order.name,
                    'student_code': existing_order.partner_id.student_code,
                    'current_debt': existing_order.partner_id.current_tuition_debt,
                    'status': existing_order.erp_enrollment_state,
                    'reserved_asset_codes': reserved_codes,
                },
                status=200,
            )

        classroom = env['lms.classroom'].search([('code', '=', classroom_code)], limit=1)
        if not classroom:
            return self._error(
                'ERR_CLASSROOM_NOT_FOUND',
                f'Classroom {classroom_code} not found.',
                errors=[{'field': 'classroom_code', 'detail': 'Unknown classroom_code'}],
                status=404,
            )
        if classroom.available_seats <= 0:
            return self._error(
                'ERR_NO_AVAILABLE_SEATS',
                f'Classroom {classroom_code} has no available seats.',
                errors=[{'field': 'classroom_code', 'detail': 'available_seats is 0'}],
                status=409,
            )

        product = env['product.product'].search([('default_code', '=', course_code)], limit=1)
        if not product:
            tmpl = env['product.template'].search([('default_code', '=', course_code)], limit=1)
            product = tmpl.product_variant_id if tmpl else env['product.product']
        if not product:
            return self._error(
                'ERR_COURSE_NOT_FOUND',
                f'Course product {course_code} not found.',
                errors=[{'field': 'course_code', 'detail': 'Unknown course_code'}],
                status=404,
            )

        Partner = env['res.partner']
        partner = env['res.partner']
        if student_data.get('phone'):
            partner = Partner.search([('phone', '=', student_data['phone'])], limit=1)
        if not partner and student_data.get('email'):
            partner = Partner.search([('email', '=', student_data['email'])], limit=1)

        partner_vals = {
            'name': student_data['full_name'],
            'phone': student_data.get('phone'),
            'email': student_data.get('email'),
            'parent_name': student_data.get('parent_name'),
            'parent_phone': student_data.get('parent_phone'),
            'is_student': True,
        }
        if partner:
            if not partner.student_code:
                partner_vals['student_code'] = Partner.generate_next_student_code()
            partner.write(partner_vals)
        else:
            partner_vals['student_code'] = Partner.generate_next_student_code()
            partner = Partner.create(partner_vals)

        try:
            order = SaleOrder.create({
                'partner_id': partner.id,
                'classroom_id': classroom.id,
                'idempotency_key': idempotency_key,
                'client_order_ref': payload.get('source_channel') or 'LANDING_PAGE_STEAM',
                'order_line': [
                    (
                        0,
                        0,
                        {
                            'product_id': product.id,
                            'name': product.name,
                            'product_uom_qty': 1.0,
                            'price_unit': float(tuition_fee),
                        },
                    )
                ],
            })
            result = order.evaluate_credit_and_confirm(paid_amount=paid_amount)
        except (ValidationError, UserError) as exc:
            return self._error('ERR_ENROLLMENT_FAILED', str(exc), status=422)

        if not result['approved']:
            return self._success(
                'PENDING_CREDIT_APPROVAL',
                (
                    f"Công nợ sau đăng ký ({result['total_debt']:,.0f} VND) vượt hạn mức "
                    f"{result['credit_limit']:,.0f} VND. Đang chờ Quản lý phê duyệt."
                ),
                data={
                    'order_id': order.id,
                    'order_name': order.name,
                    'student_code': partner.student_code,
                    'requested_debt': result['total_debt'],
                    'credit_limit': result['credit_limit'],
                    'status': 'PENDING_APPROVAL',
                    'approval_request_id': result['approval_request_id'],
                },
                status=202,
            )

        return self._success(
            'ENROLLMENT_CONFIRMED',
            'Tạo đơn tuyển sinh, giữ chỗ lớp và khóa thiết bị thành công.',
            data={
                'order_id': order.id,
                'order_name': order.name,
                'student_code': partner.student_code,
                'current_debt': partner.current_tuition_debt,
                'status': order.erp_enrollment_state,
                'reserved_asset_codes': result['reserved_asset_codes'],
            },
            status=201,
        )

    @http.route(
        '/api/v1/erp/oms/payments/webhook',
        type='http',
        auth='public',
        methods=['POST'],
        csrf=False,
    )
    def payment_webhook(self, **kwargs):
        """Record VietQR/MoMo payment idempotently and trigger E-Invoice when PAID_FULL."""
        auth_err = self._authenticate()
        if auth_err:
            return auth_err

        payload, parse_err = self._parse_json_body()
        if parse_err:
            return parse_err

        idempotency_key = (
            payload.get('idempotency_key')
            or request.httprequest.headers.get('X-Idempotency-Key')
        )
        order_name = payload.get('order_name')
        raw_amount = payload.get('amount')

        if not idempotency_key or not order_name or raw_amount is None:
            return self._error(
                'ERR_VALIDATION_FAILED',
                'idempotency_key, order_name, and amount are required.',
                status=400,
            )

        amount, amount_err = self._parse_non_negative_float(raw_amount, 'amount', allow_zero=False)
        if amount_err:
            return self._error(
                'ERR_VALIDATION_FAILED',
                'Invalid payment amount.',
                errors=[amount_err],
                status=400,
            )

        order = request.env['sale.order'].sudo().search([('name', '=', order_name)], limit=1)
        if not order:
            return self._error(
                'ERR_ORDER_NOT_FOUND',
                f'Sale order {order_name} not found.',
                status=404,
            )

        try:
            result = order.record_payment_idempotent(
                payment_idempotency_key=idempotency_key,
                amount=float(amount),
                gateway=payload.get('gateway') or '',
                transaction_ref=payload.get('transaction_ref') or '',
            )
        except (ValidationError, UserError) as exc:
            return self._error('ERR_PAYMENT_FAILED', str(exc), status=422)

        return self._success(
            'PAYMENT_RECORDED',
            'Ghi nhận thanh toán và kích hoạt lệnh xuất hóa đơn điện tử thành công.',
            data={
                'order_name': result['order_name'],
                'payment_id': result['payment_id'],
                'remaining_debt': result['remaining_debt'],
                'order_status': result['order_status'],
                'einvoice_triggered': result['einvoice_triggered'],
            },
            status=200,
        )

    @http.route(
        '/api/v1/erp/bpm/approvals/decision',
        type='http',
        auth='public',
        methods=['POST'],
        csrf=False,
    )
    def approval_decision(self, **kwargs):
        """Process remote Telegram manager approval for TUITION_CREDIT_LIMIT or PURCHASE_ORDER."""
        auth_err = self._authenticate()
        if auth_err:
            return auth_err

        payload, parse_err = self._parse_json_body()
        if parse_err:
            return parse_err

        approval_request_id = payload.get('approval_request_id')
        approval_type = payload.get('approval_type')
        reference_code = payload.get('reference_code')
        decision = payload.get('decision')
        approver_name = payload.get('approver_name') or ''
        note = payload.get('note') or ''

        if decision not in ('APPROVED', 'REJECTED') or not reference_code:
            return self._error(
                'ERR_VALIDATION_FAILED',
                'reference_code and valid decision (APPROVED/REJECTED) are required.',
                status=400,
            )

        env = request.env(su=True)
        if approval_type == 'TUITION_CREDIT_LIMIT':
            order = env['sale.order'].search([('name', '=', reference_code)], limit=1)
            if not order and approval_request_id:
                order = env['sale.order'].search(
                    [('approval_request_id', '=', approval_request_id)],
                    limit=1,
                )
            if not order:
                return self._error(
                    'ERR_ORDER_NOT_FOUND',
                    f'Sale order {reference_code} not found.',
                    status=404,
                )
            try:
                new_status = order.process_remote_approval(decision, approver_name, note)
            except (ValidationError, UserError) as exc:
                return self._error('ERR_APPROVAL_FAILED', str(exc), status=422)
        elif approval_type == 'PURCHASE_ORDER':
            po = env['purchase.order'].search([('name', '=', reference_code)], limit=1)
            if not po and approval_request_id:
                po = env['purchase.order'].search(
                    [('approval_request_id', '=', approval_request_id)],
                    limit=1,
                )
            if not po:
                return self._error(
                    'ERR_PO_NOT_FOUND',
                    f'Purchase order {reference_code} not found.',
                    status=404,
                )
            new_status = po.process_remote_approval(decision, approver_name, note)
        else:
            return self._error(
                'ERR_INVALID_APPROVAL_TYPE',
                f'Unsupported approval_type: {approval_type}.',
                status=400,
            )

        return self._success(
            'APPROVAL_PROCESSED',
            f'Đã cập nhật kết quả phê duyệt {decision} cho chứng từ {reference_code}.',
            data={
                'approval_request_id': approval_request_id,
                'reference_code': reference_code,
                'new_document_status': new_status,
            },
            status=200,
        )

    @http.route(
        '/api/v1/erp/hrm/instructor-checkin',
        type='http',
        auth='public',
        methods=['POST'],
        csrf=False,
    )
    def instructor_checkin(self, **kwargs):
        """Record instructor Telegram check-in and assign reserved classroom assets."""
        auth_err = self._authenticate()
        if auth_err:
            return auth_err

        payload, parse_err = self._parse_json_body()
        if parse_err:
            return parse_err

        instructor_code = payload.get('instructor_code')
        telegram_user_id = payload.get('telegram_user_id')
        session_code = payload.get('session_code')
        classroom_code = payload.get('classroom_code')

        if not session_code or (not instructor_code and not telegram_user_id):
            return self._error(
                'ERR_VALIDATION_FAILED',
                'session_code and instructor_code (or telegram_user_id) are required.',
                status=400,
            )

        env = request.env(su=True)
        Employee = env['hr.employee']
        instructor = Employee.search([('employee_code', '=', instructor_code)], limit=1) if instructor_code else Employee
        if not instructor and telegram_user_id:
            instructor = Employee.search([('telegram_user_id', '=', str(telegram_user_id))], limit=1)
        if not instructor:
            return self._error(
                'ERR_INSTRUCTOR_NOT_FOUND',
                f'Instructor {instructor_code or telegram_user_id} not found.',
                status=404,
            )

        session_domain = [('session_code', '=', session_code)]
        if classroom_code:
            session_domain.append(('classroom_id.code', '=', classroom_code))
        session = env['lms.session'].search(session_domain, limit=1)
        if not session:
            return self._error(
                'ERR_SESSION_NOT_FOUND',
                f'Session {session_code} not found.',
                status=404,
            )

        checkin_dt = self._parse_iso_datetime(payload.get('checkin_time'))
        session.write({
            'instructor_id': instructor.id,
            'instructor_checked_in': True,
            'instructor_checkin_time': checkin_dt,
            'state': 'IN_PROGRESS',
        })
        classroom = session.classroom_id
        if classroom:
            classroom.write({'state': 'IN_PROGRESS'})
            for asset in classroom.reserved_asset_ids:
                if asset.state in ('RESERVED', 'ASSIGNED'):
                    asset.write({
                        'state': 'ASSIGNED',
                        'custodian_employee_id': instructor.id,
                    })
            assigned_assets = classroom.reserved_asset_ids.mapped('asset_code')
        else:
            assigned_assets = []

        return self._success(
            'CHECKIN_RECORDED',
            'Giảng viên đã check-in thành công. Thiết bị phòng học đã sẵn sàng.',
            data={
                'session_code': session.session_code,
                'instructor_name': instructor.name,
                'assigned_assets': assigned_assets,
                'attendance_status': session.state,
            },
            status=200,
        )

    @http.route(
        '/api/v1/erp/procurement/po-grn-summary/<string:po_number>',
        type='http',
        auth='public',
        methods=['GET'],
        csrf=False,
    )
    def get_po_grn_summary(self, po_number, **kwargs):
        """Return PO lines and incoming GRN documents for 3-way AP matching."""
        auth_err = self._authenticate()
        if auth_err:
            return auth_err

        po = request.env['purchase.order'].sudo().search([('name', '=', po_number)], limit=1)
        if not po:
            return self._error(
                'ERR_PO_NOT_FOUND',
                f'Purchase order {po_number} not found.',
                status=404,
            )

        po_status = 'PURCHASE_CONFIRMED' if po.state in ('purchase', 'done') else po.state.upper()
        po_lines = []
        for line in po.order_line:
            vat_rate = sum(line.taxes_id.mapped('amount')) if line.taxes_id else 0
            po_lines.append({
                'product_code': line.product_id.default_code or '',
                'product_name': line.product_id.name,
                'ordered_qty': line.product_qty,
                'po_unit_price': line.price_unit,
                'vat_rate': vat_rate,
            })

        grn_documents = []
        incoming_pickings = po.picking_ids.filtered(lambda p: p.picking_type_code == 'incoming')
        for picking in incoming_pickings:
            received_lines = []
            for move in picking.move_ids:
                qty = (
                    move.quantity
                    if hasattr(move, 'quantity')
                    else getattr(move, 'quantity_done', 0)
                )
                received_lines.append({
                    'product_code': move.product_id.default_code or '',
                    'received_qty': qty if picking.state == 'done' else 0,
                })
            grn_documents.append({
                'grn_number': picking.name,
                'received_date': self._format_iso_utc(picking.date_done or picking.scheduled_date),
                'state': picking.state.upper(),
                'received_lines': received_lines,
            })

        return self._success(
            'SUCCESS',
            'Lấy dữ liệu PO và GRN thành công.',
            data={
                'po_number': po.name,
                'vendor_tax_code': po.partner_id.tax_code or po.partner_id.vat or '',
                'vendor_name': po.partner_id.name,
                'po_status': po_status,
                'po_lines': po_lines,
                'grn_documents': grn_documents,
            },
            status=200,
        )

    @http.route(
        '/api/v1/erp/procurement/reconciliation-callback',
        type='http',
        auth='public',
        methods=['POST'],
        csrf=False,
    )
    def reconciliation_callback(self, **kwargs):
        """Update Purchase Order AP reconciliation status from Java AP engine."""
        auth_err = self._authenticate()
        if auth_err:
            return auth_err

        payload, parse_err = self._parse_json_body()
        if parse_err:
            return parse_err

        po_number = payload.get('po_number')
        if not po_number:
            return self._error(
                'ERR_VALIDATION_FAILED',
                'po_number is required.',
                status=400,
            )

        po = request.env['purchase.order'].sudo().search([('name', '=', po_number)], limit=1)
        if not po:
            return self._error(
                'ERR_PO_NOT_FOUND',
                f'Purchase order {po_number} not found.',
                status=404,
            )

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

        discrepancies = payload.get('discrepancies') or []
        po.write({
            'ap_reconciliation_status': ap_status,
            'reconciliation_id': payload.get('reconciliation_id') or '',
            'supplier_invoice_number': payload.get('supplier_invoice_number') or '',
            'reconciliation_audit_hash': payload.get('audit_hash') or '',
            'reconciliation_discrepancies': json.dumps(discrepancies, ensure_ascii=False),
        })
        po.message_post(
            body=(
                f"3-Way AP Reconciliation [{payload.get('reconciliation_id', '')}]: "
                f"status={ap_status}, supplier_invoice={payload.get('supplier_invoice_number', '')}, "
                f"audit_hash={payload.get('audit_hash', '')}"
            ),
        )

        return self._success(
            'AP_STATUS_UPDATED',
            'Đã cập nhật trạng thái công nợ nhà cung cấp trên Odoo.',
            data={
                'po_number': po.name,
                'vendor_bill_status': po.ap_reconciliation_status,
            },
            status=200,
        )
