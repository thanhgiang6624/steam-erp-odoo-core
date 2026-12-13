"""HR Employee extensions with Telegram mapping and BR-03 offboarding asset guard."""

from odoo import _, fields, models
from odoo.exceptions import ValidationError


class HrEmployee(models.Model):
    """Extend hr.employee with role, Telegram identity, and asset return check."""

    _inherit = 'hr.employee'

    employee_code = fields.Char(string='Employee Code', copy=False, index=True)
    telegram_user_id = fields.Char(string='Telegram User ID', copy=False, index=True)
    job_role = fields.Selection(
        [
            ('INSTRUCTOR', 'Instructor'),
            ('STAFF', 'Staff'),
            ('MANAGER', 'Manager'),
        ],
        string='Job Role',
        default='STAFF',
    )
    employment_status = fields.Selection(
        [
            ('ACTIVE', 'Active'),
            ('OFFBOARDING', 'Offboarding'),
            ('OFFBOARDED', 'Offboarded'),
        ],
        string='Employment Status',
        default='ACTIVE',
    )

    _sql_constraints = [
        ('employee_code_unique', 'UNIQUE(employee_code)', 'Employee code must be unique!'),
        ('telegram_user_id_unique', 'UNIQUE(telegram_user_id)', 'Telegram user ID must be unique!'),
    ]

    def write(self, vals):
        """Enforce BR-03 Part 2: block OFFBOARDED if custodian holds unreturned assets."""
        if vals.get('employment_status') == 'OFFBOARDED':
            Asset = self.env['ams.asset'].sudo()
            for emp in self:
                unreturned = Asset.search([
                    ('custodian_employee_id', '=', emp.id),
                    ('state', 'not in', ('AVAILABLE', 'RETIRED')),
                ])
                if unreturned:
                    details = ', '.join(
                        f'{asset.asset_code} (QR: {asset.qr_hash})'
                        for asset in unreturned
                    )
                    raise ValidationError(
                        _(
                            'ERR_UNRETURNED_ASSETS: Cannot set employee %s to OFFBOARDED '
                            'while unreturned assets remain assigned: %s'
                        ) % (emp.name, details)
                    )
        return super().write(vals)
