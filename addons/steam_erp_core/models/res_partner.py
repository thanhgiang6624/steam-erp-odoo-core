"""Partner extensions for STEAM students, parents, and equipment vendors."""

from odoo import api, fields, models


class ResPartner(models.Model):
    """Extend res.partner with student tuition debt and vendor tax attributes."""

    _inherit = 'res.partner'

    student_code = fields.Char(string='Student Code', copy=False, index=True)
    tax_code = fields.Char(string='Tax Code', index=True)
    current_tuition_debt = fields.Float(
        string='Current Tuition Debt',
        digits=(15, 2),
        default=0.0,
    )
    credit_limit = fields.Float(
        string='Tuition Credit Limit',
        digits=(15, 2),
        default=5000000.0,
    )
    is_student = fields.Boolean(string='Is Student', default=False)
    is_vendor = fields.Boolean(string='Is Vendor', default=False)
    parent_name = fields.Char(string='Parent Name')
    parent_phone = fields.Char(string='Parent Phone')

    _sql_constraints = [
        ('student_code_unique', 'UNIQUE(student_code)', 'Student code must be unique!'),
    ]

    @api.model
    def generate_next_student_code(self):
        """Generate a sequential unique student code in STU-XXXX format."""
        last_partner = self.sudo().search(
            [('student_code', 'like', 'STU-%')],
            order='id desc',
            limit=1,
        )
        next_num = 1
        if last_partner and last_partner.student_code:
            suffix = last_partner.student_code.split('-')[-1]
            if suffix.isdigit():
                next_num = int(suffix) + 1
        candidate = f'STU-{next_num:04d}'
        while self.sudo().search_count([('student_code', '=', candidate)]):
            next_num += 1
            candidate = f'STU-{next_num:04d}'
        return candidate
