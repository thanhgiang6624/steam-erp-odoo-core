"""Purchase Order and Stock Picking extensions for 3-way AP matching and FR-AMS-01."""

from odoo import _, fields, models


class PurchaseOrder(models.Model):
    """Extend purchase.order with 3-way AP reconciliation fields and remote approval."""

    _inherit = 'purchase.order'

    ap_reconciliation_status = fields.Selection(
        [
            ('NOT_MATCHED', 'Not Matched'),
            ('MATCHED', 'Matched'),
            ('DISCREPANCY', 'Discrepancy'),
            ('READY_TO_PAY', 'Ready to Pay'),
        ],
        string='AP Reconciliation Status',
        default='NOT_MATCHED',
        required=True,
        tracking=True,
    )
    reconciliation_id = fields.Char(string='Reconciliation ID', copy=False)
    supplier_invoice_number = fields.Char(string='Supplier Invoice Number', copy=False)
    reconciliation_audit_hash = fields.Char(string='Reconciliation Audit Hash', copy=False)
    reconciliation_discrepancies = fields.Text(string='Reconciliation Discrepancies')
    approval_request_id = fields.Char(string='Approval Request ID', copy=False, index=True)

    def process_remote_approval(self, decision, approver_name='', note=''):
        """Apply manager Telegram decision for PURCHASE_ORDER approval."""
        self.ensure_one()
        if decision == 'APPROVED':
            if self.state in ('draft', 'sent', 'to approve'):
                self.button_confirm()
            new_status = 'CONFIRMED'
        else:
            if self.state != 'cancel':
                self.button_cancel()
            new_status = 'CANCELLED'

        self.message_post(
            body=_(
                'Remote PO approval decision: %s by %s. Note: %s'
            ) % (decision, approver_name or 'Manager', note or ''),
        )
        return new_status


class StockPicking(models.Model):
    """Extend stock.picking to auto-generate QR-tagged ams.asset records on GRN validation."""

    _inherit = 'stock.picking'

    @staticmethod
    def _infer_asset_category(product):
        """Infer AMS asset category from product code or name."""
        text = f'{product.default_code or ""} {product.name or ""}'.upper()
        if 'LAP' in text:
            return 'LAPTOP'
        if 'PRJ' in text or 'PROJ' in text:
            return 'PROJECTOR'
        return 'ROBOTICS_KIT'

    def _create_assets_from_incoming_grn(self):
        """Create one QR-tagged ams.asset per received unit when PO GRN is validated."""
        Asset = self.env['ams.asset'].sudo()
        for picking in self:
            if (
                picking.state != 'done'
                or picking.picking_type_code != 'incoming'
                or not picking.purchase_id
            ):
                continue

            if Asset.search_count([('picking_id', '=', picking.id)]):
                continue

            unit_counter = 0
            for move in picking.move_ids.filtered(lambda m: m.state == 'done'):
                raw_qty = (
                    move.quantity
                    if hasattr(move, 'quantity')
                    else getattr(move, 'quantity_done', 0)
                )
                qty = int(round(raw_qty or 0))
                if qty <= 0:
                    continue

                unit_price = (
                    move.purchase_line_id.price_unit
                    if move.purchase_line_id
                    else move.product_id.standard_price
                )
                category = self._infer_asset_category(move.product_id)
                code_prefix = move.product_id.default_code or f'PRD{move.product_id.id}'

                for _idx in range(qty):
                    unit_counter += 1
                    asset_code = f'AST-{picking.purchase_id.name}-{code_prefix}-{unit_counter:03d}'
                    while Asset.search_count([('asset_code', '=', asset_code)]):
                        unit_counter += 1
                        asset_code = f'AST-{picking.purchase_id.name}-{code_prefix}-{unit_counter:03d}'

                    Asset.create({
                        'asset_code': asset_code,
                        'name': f'{move.product_id.name} #{unit_counter:03d}',
                        'category': category,
                        'branch_code': 'HN01',
                        'purchase_order_id': picking.purchase_id.id,
                        'picking_id': picking.id,
                        'purchase_value': unit_price,
                        'state': 'AVAILABLE',
                    })

    def button_validate(self):
        """Override GRN validation to enforce FR-AMS-01 asset creation."""
        res = super().button_validate()
        self._create_assets_from_incoming_grn()
        return res
