"""Asset Management System (AMS) model with QR generation, BR-02 reservation, and crons."""

import base64
from datetime import timedelta
import hashlib
import io
import logging
import uuid

from odoo import api, fields, models

from . import erp_utils

_logger = logging.getLogger(__name__)

try:
    import qrcode
except ImportError:  # pragma: no cover - installed in container image
    qrcode = None


class AmsAsset(models.Model):
    """Classroom equipment asset tracked by QR hash and LMS schedule reservations."""

    _name = 'ams.asset'
    _description = 'STEAM Classroom Asset'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'asset_code asc'

    asset_code = fields.Char(string='Asset Code', required=True, copy=False, index=True)
    qr_hash = fields.Char(string='QR Hash', size=64, copy=False, index=True, readonly=True)
    qr_code_image = fields.Binary(string='QR Code Image', attachment=True, readonly=True)
    name = fields.Char(string='Asset Name', required=True)
    category = fields.Selection(
        [
            ('LAPTOP', 'Laptop'),
            ('ROBOTICS_KIT', 'Robotics Kit'),
            ('PROJECTOR', 'Projector'),
        ],
        string='Category',
        required=True,
        default='ROBOTICS_KIT',
    )
    branch_code = fields.Char(string='Branch Code', required=True, default='HN01', index=True)
    branch_name = fields.Char(string='Branch Name', default='Cơ sở Thanh Xuân - Hà Nội')
    reserved_classroom_id = fields.Many2one(
        'lms.classroom',
        string='Reserved Classroom',
        ondelete='set null',
        tracking=True,
    )
    custodian_employee_id = fields.Many2one(
        'hr.employee',
        string='Custodian Employee',
        ondelete='set null',
        tracking=True,
    )
    purchase_order_id = fields.Many2one(
        'purchase.order',
        string='Purchase Order',
        ondelete='set null',
    )
    picking_id = fields.Many2one(
        'stock.picking',
        string='GRN / Picking',
        ondelete='set null',
    )
    purchase_value = fields.Float(string='Purchase Value', digits=(15, 2), default=0.0)
    accumulated_depreciation = fields.Float(
        string='Accumulated Depreciation',
        digits=(15, 2),
        default=0.0,
    )
    useful_life_months = fields.Integer(string='Useful Life (Months)', default=36)
    usage_hours = fields.Integer(string='Usage Hours', default=0)
    maintenance_threshold_hours = fields.Integer(
        string='Maintenance Threshold (Hours)',
        default=100,
    )
    next_maintenance_date = fields.Date(string='Next Maintenance Date')
    state = fields.Selection(
        [
            ('AVAILABLE', 'Available'),
            ('RESERVED', 'Reserved'),
            ('ASSIGNED', 'Assigned'),
            ('MAINTENANCE', 'Maintenance'),
            ('RETIRED', 'Retired'),
        ],
        string='State',
        default='AVAILABLE',
        required=True,
        tracking=True,
    )

    _sql_constraints = [
        ('asset_code_unique', 'UNIQUE(asset_code)', 'Asset code must be unique!'),
        ('qr_hash_unique', 'UNIQUE(qr_hash)', 'QR hash must be unique!'),
    ]

    @api.model
    def _build_qr_payload(self, asset_code, existing_hash=None):
        """Generate a unique 64-char SHA-256 QR hash and base64 PNG image."""
        qr_hash = existing_hash or hashlib.sha256(
            f'{asset_code}|{uuid.uuid4().hex}'.encode('utf-8')
        ).hexdigest()
        qr_image = False
        if qrcode is not None:
            qr = qrcode.QRCode(version=1, box_size=8, border=2)
            qr.add_data(qr_hash)
            qr.make(fit=True)
            img = qr.make_image(fill_color='black', back_color='white')
            buffer = io.BytesIO()
            img.save(buffer, format='PNG')
            qr_image = base64.b64encode(buffer.getvalue())
        return qr_hash, qr_image

    def generate_qr_hash_and_image(self):
        """Populate missing QR hash and PNG image on existing asset records."""
        for asset in self:
            qr_hash, qr_image = self._build_qr_payload(
                asset.asset_code,
                existing_hash=asset.qr_hash,
            )
            vals = {}
            if not asset.qr_hash:
                vals['qr_hash'] = qr_hash
            if qr_image and not asset.qr_code_image:
                vals['qr_code_image'] = qr_image
            if vals:
                asset.write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        """Automatically assign SHA-256 QR hash and QR PNG on asset creation."""
        for vals in vals_list:
            if not vals.get('qr_hash') or not vals.get('qr_code_image'):
                qr_hash, qr_image = self._build_qr_payload(
                    vals.get('asset_code', 'ASSET'),
                    existing_hash=vals.get('qr_hash'),
                )
                vals.setdefault('qr_hash', qr_hash)
                if qr_image and not vals.get('qr_code_image'):
                    vals['qr_code_image'] = qr_image
        return super().create(vals_list)

    @api.model
    def _send_asset_alert(self, payload):
        """Post asset shortage or preventive maintenance alert to Omnichannel Hub."""
        url = f'{erp_utils.get_omnichannel_hub_url()}/api/v1/hub/notifications/asset-maintenance'
        return erp_utils.post_internal_json(url, payload)

    @api.model
    def reserve_for_classroom(self, classroom):
        """Enforce BR-02: reserve 1 AVAILABLE branch asset not conflicting with schedule_slot."""
        if not classroom:
            return self.browse()

        candidates = self.sudo().search([
            ('branch_code', '=', classroom.branch_code),
            ('state', '=', 'AVAILABLE'),
        ], order='category desc, asset_code asc')

        # Prefer Robotics Kits for STEAM classrooms and verify no schedule slot conflict.
        ordered = candidates.sorted(key=lambda a: (0 if a.category == 'ROBOTICS_KIT' else 1, a.id))
        selected = self.browse()
        for asset in ordered:
            reserved_cls = asset.reserved_classroom_id
            if reserved_cls and classroom.schedule_slot and reserved_cls.schedule_slot == classroom.schedule_slot:
                continue
            selected = asset
            break

        if not selected:
            alert_payload = {
                'alert_id': f'MNT-SHORTAGE-{classroom.code}-{uuid.uuid4().hex[:6].upper()}',
                'asset_code': f'SHORTAGE-{classroom.branch_code}',
                'asset_name': f'Thiếu thiết bị cho lớp {classroom.code}',
                'branch_name': classroom.branch_code,
                'maintenance_type': 'ASSET_SHORTAGE',
                'due_date': fields.Date.today().strftime('%Y-%m-%d'),
                'usage_hours': 0,
            }
            self._send_asset_alert(alert_payload)
            _logger.warning(
                'BR-02 shortage: no AVAILABLE asset in branch %s for classroom %s',
                classroom.branch_code,
                classroom.code,
            )
            return self.browse()

        selected.write({
            'state': 'RESERVED',
            'reserved_classroom_id': classroom.id,
        })
        return selected

    @api.model
    def cron_compute_monthly_depreciation(self):
        """FR-AMS-03: compute monthly straight-line depreciation for active assets."""
        assets = self.sudo().search([
            ('state', '!=', 'RETIRED'),
            ('purchase_value', '>', 0.0),
        ])
        for asset in assets:
            if asset.accumulated_depreciation >= asset.purchase_value:
                continue
            months = asset.useful_life_months if asset.useful_life_months > 0 else 36
            monthly_amount = asset.purchase_value / months
            new_accumulated = min(
                asset.accumulated_depreciation + monthly_amount,
                asset.purchase_value,
            )
            asset.write({'accumulated_depreciation': round(new_accumulated, 2)})

    @api.model
    def cron_send_maintenance_alerts(self):
        """FR-AMS-03: send preventive maintenance alerts to Omnichannel Hub."""
        today = fields.Date.today()
        upcoming_cutoff = today + timedelta(days=3)
        assets = self.sudo().search([('state', '!=', 'RETIRED')])

        for asset in assets:
            over_usage = (
                asset.maintenance_threshold_hours > 0
                and asset.usage_hours >= asset.maintenance_threshold_hours
            )
            due_soon = bool(asset.next_maintenance_date and asset.next_maintenance_date <= upcoming_cutoff)
            if not (over_usage or due_soon):
                continue

            due_date = (asset.next_maintenance_date or today).strftime('%Y-%m-%d')
            payload = {
                'alert_id': f'MNT-{today.year}-{asset.id:04d}',
                'asset_code': asset.asset_code,
                'asset_name': asset.name,
                'branch_name': asset.branch_name or asset.branch_code,
                'maintenance_type': 'PREVENTIVE_CYCLE',
                'due_date': due_date,
                'usage_hours': asset.usage_hours,
            }
            self._send_asset_alert(payload)
