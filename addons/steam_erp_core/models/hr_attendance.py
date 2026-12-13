"""HR Attendance extensions for automated LMS session attendance sync."""

from odoo import fields, models


class HrAttendance(models.Model):
    """Extend hr.attendance to track LMS classroom and session source."""

    _inherit = 'hr.attendance'

    classroom_id = fields.Many2one('lms.classroom', string='Classroom', ondelete='set null')
    session_code = fields.Char(string='Session Code', copy=False, index=True)
    source = fields.Selection(
        [
            ('LMS_AUTO_SYNC', 'LMS Auto Sync'),
            ('MANUAL', 'Manual'),
        ],
        string='Source',
        default='MANUAL',
        required=True,
    )

    _sql_constraints = [
        ('session_code_unique', 'UNIQUE(session_code)', 'Attendance already recorded for this session!'),
    ]
