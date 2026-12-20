"""Sale Order extensions for OMS tuition enrollment, BR-01 credit limit, and E-Invoice."""

import json
import logging

from odoo import _, fields, models
from odoo.exceptions import ValidationError

from . import erp_utils

_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    """Extend sale.order with tuition credit evaluation, idempotent payments, and E-Invoice."""

    _inherit = 'sale.order'

    classroom_id = fields.Many2one('lms.classroom', string='Classroom', ondelete='set null')
    idempotency_key = fields.Char(
        string='Idempotency Key',
        size=100,
        copy=False,
        index=True,
    )
    erp_amount_paid = fields.Float(string='ERP Amount Paid', digits=(15, 2), default=0.0, store=True)
    erp_enrollment_state = fields.Selection(
        [
            ('DRAFT', 'Draft'),
            ('PENDING_APPROVAL', 'Pending Approval'),
            ('CONFIRMED', 'Confirmed'),
            ('PAID_FULL', 'Paid Full'),
            ('CANCELLED', 'Cancelled'),
        ],
        string='ERP Enrollment State',
        default='DRAFT',
        required=True,
        tracking=True,
    )
    approval_request_id = fields.Char(string='Approval Request ID', copy=False, index=True)
    einvoice_number = fields.Char(string='E-Invoice Number', copy=False)
    einvoice_lookup_code = fields.Char(string='E-Invoice Lookup Code', copy=False)
    einvoice_template = fields.Char(string='E-Invoice Template', copy=False)
    einvoice_xml_path = fields.Char(string='E-Invoice XML Path', copy=False)
    processed_payment_keys = fields.Text(
        string='Processed Payment Idempotency Keys',
        default='[]',
    )

    _sql_constraints = [
        ('idempotency_key_unique', 'UNIQUE(idempotency_key)', 'Idempotency key must be unique!'),
    ]

    def _confirm_enrollment_and_reserve_resources(self):
        """Confirm sale order, decrement classroom seat, enroll student, and reserve BR-02 asset."""
        self.ensure_one()
        if self.state in ('draft', 'sent'):
            self.action_confirm()

        reserved_asset_codes = []
        classroom = self.classroom_id
        if classroom:
            if classroom.available_seats <= 0:
                raise ValidationError(
                    _('Classroom %s has no available seats.') % classroom.code
                )
            classroom.sudo().write({
                'available_seats': classroom.available_seats - 1,
                'student_ids': [(4, self.partner_id.id)],
            })
            # Ensure open sessions include the newly enrolled student in attendance lines.
            SessionAttendance = self.env['lms.session.attendance'].sudo()
            for session in classroom.session_ids.filtered(lambda s: s.state != 'COMPLETED'):
                exists = SessionAttendance.search_count([
                    ('session_id', '=', session.id),
                    ('student_id', '=', self.partner_id.id),
                ])
                if not exists:
                    SessionAttendance.create({
                        'session_id': session.id,
                        'student_id': self.partner_id.id,
                        'status': 'UNMARKED',
                    })

            reserved_assets = self.env['ams.asset'].sudo().reserve_for_classroom(classroom)
            reserved_asset_codes = reserved_assets.mapped('asset_code')

        self.write({'erp_enrollment_state': 'CONFIRMED'})
        return reserved_asset_codes

    def evaluate_credit_and_confirm(self, paid_amount=0.0):
        """Enforce BR-01 credit limit check and confirm or queue for manager approval."""
        self.ensure_one()
        partner = self.partner_id.sudo()
        tuition_fee = self.amount_total
        new_debt = max(tuition_fee - paid_amount, 0.0)
        total_debt = (partner.current_tuition_debt or 0.0) + new_debt
        credit_limit = partner.credit_limit if partner.credit_limit > 0 else 5000000.0

        self.write({'erp_amount_paid': paid_amount})

        if total_debt > credit_limit:
            approval_id = self.approval_request_id or f'APR-{fields.Date.today().year}-{self.id:04d}'
            self.write({
                'erp_enrollment_state': 'PENDING_APPROVAL',
                'approval_request_id': approval_id,
            })
            return {
                'approved': False,
                'total_debt': total_debt,
                'credit_limit': credit_limit,
                'approval_request_id': approval_id,
                'reserved_asset_codes': [],
            }

        partner.write({'current_tuition_debt': total_debt})
        reserved_asset_codes = self._confirm_enrollment_and_reserve_resources()
        if tuition_fee > 0 and paid_amount >= tuition_fee:
            self.write({'erp_enrollment_state': 'PAID_FULL'})
            self._trigger_einvoice_gateway()

        return {
            'approved': True,
            'total_debt': total_debt,
            'credit_limit': credit_limit,
            'approval_request_id': False,
            'reserved_asset_codes': reserved_asset_codes,
        }

    def process_remote_approval(self, decision, approver_name='', note=''):
        """Apply manager Telegram decision for TUITION_CREDIT_LIMIT approval."""
        self.ensure_one()
        if decision == 'APPROVED' and self.erp_enrollment_state in ('CONFIRMED', 'PAID_FULL'):
            return self.erp_enrollment_state
        if decision == 'REJECTED' and self.erp_enrollment_state == 'CANCELLED':
            return self.erp_enrollment_state
        if self.erp_enrollment_state != 'PENDING_APPROVAL':
            raise ValidationError(
                _('Order %s is in state %s and cannot process %s approval.')
                % (self.name, self.erp_enrollment_state, decision)
            )

        if decision == 'APPROVED':
            unpaid_portion = max(self.amount_total - self.erp_amount_paid, 0.0)
            partner = self.partner_id.sudo()
            partner.write({
                'current_tuition_debt': (partner.current_tuition_debt or 0.0) + unpaid_portion,
            })
            self._confirm_enrollment_and_reserve_resources()
            if self.amount_total > 0 and self.erp_amount_paid >= self.amount_total:
                self.write({'erp_enrollment_state': 'PAID_FULL'})
                self._trigger_einvoice_gateway()
        else:
            if self.state not in ('cancel',):
                self.action_cancel()
            self.write({'erp_enrollment_state': 'CANCELLED'})

        self.message_post(
            body=_(
                'Remote approval decision: %s by %s. Note: %s'
            ) % (decision, approver_name or 'Manager', note or ''),
        )
        return self.erp_enrollment_state

    def _trigger_einvoice_gateway(self):
        """Send tuition invoice issuance request to C# E-Invoice Gateway (FR-INV-01)."""
        self.ensure_one()
        idempotency_key = f'INV-{self.name}'
        partner = self.partner_id
        items = []
        for idx, line in enumerate(self.order_line, start=1):
            items.append({
                'line_no': idx,
                'item_code': line.product_id.default_code or '',
                'item_name': line.name or line.product_id.name,
                'unit': line.product_uom.name or 'Khóa',
                'quantity': line.product_uom_qty,
                'unit_price': line.price_unit,
                'vat_rate': 0,
                'line_total': line.price_subtotal,
            })

        payload = {
            'idempotency_key': idempotency_key,
            'order_name': self.name,
            'issue_date': erp_utils.utc_now_iso(),
            'buyer': {
                'buyer_name': partner.parent_name or partner.name,
                'student_name': partner.name,
                'tax_code': partner.tax_code or '',
                'address': partner.contact_address or partner.city or '',
                'email': partner.email or '',
            },
            'items': items,
            'total_amount': self.amount_total,
            'currency': self.currency_id.name or 'VND',
        }

        url = f'{erp_utils.get_einvoice_base_url()}/api/v1/einvoice/tuition/issue'
        response = erp_utils.post_internal_json(url, payload, idempotency_key=idempotency_key)
        if response is not None and response.status_code in (200, 201):
            try:
                body = response.json()
                data = body.get('data') or {}
                self.write({
                    'einvoice_template': data.get('invoice_template'),
                    'einvoice_number': data.get('invoice_number'),
                    'einvoice_lookup_code': data.get('lookup_code'),
                    'einvoice_xml_path': data.get('xml_storage_path'),
                })
                return True
            except ValueError:
                _logger.warning('Invalid JSON response from einvoice-gateway for %s', self.name)
                return False
        _logger.warning(
            'E-Invoice gateway returned non-success status for %s: %s',
            self.name,
            response.status_code if response is not None else 'NO_RESPONSE',
        )
        return False

    def record_payment_idempotent(
        self,
        payment_idempotency_key,
        amount,
        gateway='',
        transaction_ref='',
    ):
        """Record payment idempotently and trigger E-Invoice when PAID_FULL."""
        self.ensure_one()
        try:
            processed_keys = json.loads(self.processed_payment_keys or '[]')
        except ValueError:
            processed_keys = []

        if payment_idempotency_key in processed_keys:
            remaining_debt = max(self.amount_total - (self.erp_amount_paid or 0.0), 0.0)
            return {
                'order_name': self.name,
                'payment_id': self.id,
                'remaining_debt': remaining_debt,
                'order_status': self.erp_enrollment_state,
                'einvoice_triggered': bool(self.erp_enrollment_state == 'PAID_FULL'),
                'duplicate': True,
            }

        if float(amount) <= 0:
            raise ValidationError(_('Payment amount must be greater than 0.'))
        if self.erp_enrollment_state == 'CANCELLED':
            raise ValidationError(_('Cannot record payment for a CANCELLED order.'))

        processed_keys.append(payment_idempotency_key)
        new_amount_paid = (self.erp_amount_paid or 0.0) + float(amount)
        partner = self.partner_id.sudo()
        partner.write({
            'current_tuition_debt': max((partner.current_tuition_debt or 0.0) - float(amount), 0.0),
        })

        vals = {
            'erp_amount_paid': new_amount_paid,
            'processed_payment_keys': json.dumps(processed_keys),
        }
        self.write(vals)

        einvoice_triggered = False
        if new_amount_paid >= self.amount_total and self.amount_total > 0:
            if self.state in ('draft', 'sent') or self.erp_enrollment_state in ('DRAFT', 'PENDING_APPROVAL'):
                self._confirm_enrollment_and_reserve_resources()
            self.write({'erp_enrollment_state': 'PAID_FULL'})
            einvoice_triggered = self._trigger_einvoice_gateway()

        self.message_post(
            body=_(
                'Recorded payment %s via %s (ref: %s, idempotency_key: %s).'
            ) % (amount, gateway or 'GATEWAY', transaction_ref or '', payment_idempotency_key),
        )
        return {
            'order_name': self.name,
            'payment_id': self.id,
            'remaining_debt': max(self.amount_total - new_amount_paid, 0.0),
            'order_status': self.erp_enrollment_state,
            'einvoice_triggered': einvoice_triggered,
            'duplicate': False,
        }
