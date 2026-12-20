"""LMS classroom, teaching session, and attendance models enforcing BR-03 Part 1."""

from datetime import timedelta

from odoo import _, fields, models
from odoo.exceptions import ValidationError


class LmsClassroom(models.Model):
    """STEAM classroom linked to eLearning course, instructor, students, and assets."""

    _name = 'lms.classroom'
    _description = 'STEAM LMS Classroom'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'code asc'

    code = fields.Char(string='Classroom Code', required=True, copy=False, index=True)
    name = fields.Char(string='Classroom Name', required=True)
    course_code = fields.Char(string='Course Code', required=True, index=True)
    slide_channel_id = fields.Many2one(
        'slide.channel',
        string='eLearning Channel',
        ondelete='set null',
    )
    instructor_id = fields.Many2one(
        'hr.employee',
        string='Instructor',
        ondelete='set null',
        tracking=True,
    )
    branch_code = fields.Char(string='Branch Code', required=True, default='HN01')
    max_capacity = fields.Integer(string='Max Capacity', default=15)
    available_seats = fields.Integer(string='Available Seats', default=15)
    schedule_slot = fields.Char(string='Schedule Slot', help='e.g. T7_CN_0800_1000')
    state = fields.Selection(
        [
            ('OPEN', 'Open'),
            ('IN_PROGRESS', 'In Progress'),
            ('COMPLETED', 'Completed'),
        ],
        string='State',
        default='OPEN',
        required=True,
        tracking=True,
    )
    student_ids = fields.Many2many(
        'res.partner',
        'lms_classroom_student_rel',
        'classroom_id',
        'partner_id',
        string='Enrolled Students',
    )
    reserved_asset_ids = fields.One2many(
        'ams.asset',
        'reserved_classroom_id',
        string='Reserved Assets',
    )
    session_ids = fields.One2many(
        'lms.session',
        'classroom_id',
        string='Sessions',
    )

    _sql_constraints = [
        ('code_unique', 'UNIQUE(code)', 'Classroom code must be unique!'),
    ]


class LmsSession(models.Model):
    """Individual teaching session inside an LMS classroom."""

    _name = 'lms.session'
    _description = 'STEAM LMS Session'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'session_date desc, start_time asc'

    session_code = fields.Char(string='Session Code', required=True, copy=False, index=True)
    classroom_id = fields.Many2one(
        'lms.classroom',
        string='Classroom',
        required=True,
        ondelete='cascade',
    )
    instructor_id = fields.Many2one(
        'hr.employee',
        string='Instructor',
        ondelete='set null',
    )
    session_date = fields.Date(
        string='Session Date',
        required=True,
        default=fields.Date.context_today,
    )
    start_time = fields.Float(string='Start Time', default=8.0)
    end_time = fields.Float(string='End Time', default=10.0)
    instructor_checked_in = fields.Boolean(string='Instructor Checked In', default=False)
    instructor_checkin_time = fields.Datetime(string='Instructor Check-in Time')
    state = fields.Selection(
        [
            ('SCHEDULED', 'Scheduled'),
            ('IN_PROGRESS', 'In Progress'),
            ('COMPLETED', 'Completed'),
        ],
        string='State',
        default='SCHEDULED',
        required=True,
        tracking=True,
    )
    attendance_line_ids = fields.One2many(
        'lms.session.attendance',
        'session_id',
        string='Student Attendance',
    )

    _sql_constraints = [
        ('session_code_unique', 'UNIQUE(session_code)', 'Session code must be unique!'),
    ]

    def _unlock_elearning_content(self, channel, present_lines):
        """Grant slide.channel.partner access to PRESENT students (FR-LMS-02)."""
        ChannelPartner = self.env['slide.channel.partner'].sudo()
        for line in present_lines:
            if channel:
                existing = ChannelPartner.search([
                    ('channel_id', '=', channel.id),
                    ('partner_id', '=', line.student_id.id),
                ], limit=1)
                if not existing:
                    ChannelPartner.create({
                        'channel_id': channel.id,
                        'partner_id': line.student_id.id,
                    })
            line.write({'content_unlocked': True})

    def _sync_instructor_attendance(self, session):
        """Create hr.attendance from completed LMS session (FR-HRM-02)."""
        employee = session.instructor_id or session.classroom_id.instructor_id
        if not employee:
            return
        HrAttendance = self.env['hr.attendance'].sudo()
        if HrAttendance.search_count([('session_code', '=', session.session_code)]):
            return
        check_in = session.instructor_checkin_time or fields.Datetime.now()
        duration_hours = (
            session.end_time - session.start_time
            if session.end_time > session.start_time
            else 2.0
        )
        check_out = check_in + timedelta(hours=max(duration_hours, 0.5))
        HrAttendance.create({
            'employee_id': employee.id,
            'classroom_id': session.classroom_id.id,
            'session_code': session.session_code,
            'check_in': check_in,
            'check_out': check_out,
            'source': 'LMS_AUTO_SYNC',
        })

    def _update_session_assets(self, session):
        """Increment usage_hours and release/reset classroom asset custody."""
        duration_hours = int(round(
            max(session.end_time - session.start_time, 1.0)
            if session.end_time > session.start_time
            else 2.0
        ))
        classroom = session.classroom_id
        all_other_open = classroom.session_ids.filtered(
            lambda s: s.id != session.id and s.state != 'COMPLETED'
        )
        release_classroom_reservation = classroom.state == 'COMPLETED' or not all_other_open

        for asset in classroom.reserved_asset_ids:
            vals = {'usage_hours': asset.usage_hours + duration_hours}
            if release_classroom_reservation:
                vals.update({
                    'state': 'AVAILABLE',
                    'reserved_classroom_id': False,
                    'custodian_employee_id': False,
                })
            elif asset.state == 'ASSIGNED':
                vals.update({
                    'state': 'RESERVED',
                    'custodian_employee_id': False,
                })
            asset.sudo().write(vals)

    def action_complete_session_and_attendance(self):
        """Enforce BR-03 Part 1, unlock eLearning, sync HR attendance, and update assets."""
        for session in self:
            if session.state == 'COMPLETED':
                raise ValidationError(
                    _('Session %s is already completed.') % session.session_code
                )
            if not session.instructor_checked_in:
                raise ValidationError(
                    _('BR-03: Instructor must check in before completing session %s.')
                    % session.session_code
                )

            total_students = len(session.attendance_line_ids)
            if total_students > 0:
                marked_count = len(
                    session.attendance_line_ids.filtered(lambda l: l.status != 'UNMARKED')
                )
                ratio = marked_count / total_students
                if ratio < 0.8:
                    raise ValidationError(
                        _(
                            'BR-03: At least 80%% of students must be marked before completing '
                            'session %s (currently %.0f%%).'
                        ) % (session.session_code, ratio * 100)
                    )

            present_lines = session.attendance_line_ids.filtered(lambda l: l.status == 'PRESENT')
            self._unlock_elearning_content(session.classroom_id.slide_channel_id, present_lines)
            self._sync_instructor_attendance(session)
            session.write({'state': 'COMPLETED'})
            self._update_session_assets(session)
        return True


class LmsSessionAttendance(models.Model):
    """Student attendance line for a teaching session."""

    _name = 'lms.session.attendance'
    _description = 'STEAM LMS Session Attendance'

    session_id = fields.Many2one(
        'lms.session',
        string='Session',
        required=True,
        ondelete='cascade',
    )
    student_id = fields.Many2one(
        'res.partner',
        string='Student',
        required=True,
        ondelete='cascade',
    )
    status = fields.Selection(
        [
            ('UNMARKED', 'Unmarked'),
            ('PRESENT', 'Present'),
            ('ABSENT', 'Absent'),
            ('EXCUSED', 'Excused'),
        ],
        string='Status',
        default='UNMARKED',
        required=True,
    )
    content_unlocked = fields.Boolean(string='Content Unlocked', default=False)
