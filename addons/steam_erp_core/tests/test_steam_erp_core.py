"""Odoo TransactionCase integration tests for steam_erp_core (BR-01..BR-03, FR-AMS-01)."""

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestSteamErpCore(TransactionCase):
    """Verify OMS credit limit, LMS attendance sync, AMS QR assets, and HRM guards."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.course = cls.env['product.product'].create({
            'name': 'Robotics Test Course',
            'default_code': 'TEST-RBT-101',
            'type': 'service',
            'list_price': 8500000.0,
        })
        cls.kit_product = cls.env['product.product'].create({
            'name': 'Test Spike Kit',
            'default_code': 'TEST-KIT-01',
            'type': 'product',
            'standard_price': 11500000.0,
        })
        cls.instructor = cls.env['hr.employee'].create({
            'name': 'Instructor Test',
            'employee_code': 'EMP-TEST-01',
            'telegram_user_id': '99001122',
            'job_role': 'INSTRUCTOR',
        })
        cls.channel = cls.env['slide.channel'].create({
            'name': 'Test Robotics Channel',
            'channel_type': 'training',
            'enroll': 'invite',
        })
        cls.classroom = cls.env['lms.classroom'].create({
            'code': 'CLS-TEST-01',
            'name': 'Test Class',
            'course_code': 'TEST-RBT-101',
            'slide_channel_id': cls.channel.id,
            'instructor_id': cls.instructor.id,
            'branch_code': 'HN99',
            'max_capacity': 10,
            'available_seats': 10,
            'schedule_slot': 'T7_0800_1000',
        })
        cls.asset = cls.env['ams.asset'].create({
            'asset_code': 'KIT-TEST-01',
            'name': 'Test Kit 01',
            'category': 'ROBOTICS_KIT',
            'branch_code': 'HN99',
            'purchase_value': 3600000.0,
            'useful_life_months': 36,
            'state': 'AVAILABLE',
        })

    def _create_student_and_order(self, idx, tuition_fee=8500000.0, existing_debt=0.0):
        student = self.env['res.partner'].create({
            'name': f'Student {idx}',
            'student_code': f'STU-T{idx:03d}',
            'is_student': True,
            'current_tuition_debt': existing_debt,
            'credit_limit': 5000000.0,
        })
        order = self.env['sale.order'].create({
            'partner_id': student.id,
            'classroom_id': self.classroom.id,
            'idempotency_key': f'IDEMP-TEST-{idx}',
            'order_line': [(0, 0, {
                'product_id': self.course.id,
                'name': self.course.name,
                'product_uom_qty': 1.0,
                'price_unit': tuition_fee,
            })],
        })
        return student, order

    def test_br01_exact_credit_limit_confirms_and_reserves_asset(self):
        """TC-004, TC-012, TC-014: total_debt == 5,000,000 confirms & reserves kit."""
        student, order = self._create_student_and_order(1, tuition_fee=8500000.0)
        res = order.evaluate_credit_and_confirm(paid_amount=3500000.0)
        self.assertTrue(res['approved'])
        self.assertEqual(order.erp_enrollment_state, 'CONFIRMED')
        self.assertEqual(student.current_tuition_debt, 5000000.0)
        self.assertEqual(self.classroom.available_seats, 9)
        self.assertEqual(self.asset.state, 'RESERVED')

    def test_br01_exceed_limit_pending_and_idempotent_approval(self):
        """TC-005, TC-009, TC-010: >5M goes PENDING_APPROVAL; double approval is idempotent."""
        student, order = self._create_student_and_order(2, tuition_fee=8500000.0)
        res = order.evaluate_credit_and_confirm(paid_amount=3499999.0)
        self.assertFalse(res['approved'])
        self.assertEqual(order.erp_enrollment_state, 'PENDING_APPROVAL')
        seats_before = self.classroom.available_seats

        order.process_remote_approval('APPROVED', 'Manager', 'OK')
        self.assertEqual(order.erp_enrollment_state, 'CONFIRMED')
        self.assertEqual(self.classroom.available_seats, seats_before - 1)
        debt_after_first = student.current_tuition_debt

        # Second APPROVED call must be idempotent
        order.process_remote_approval('APPROVED', 'Manager', 'Duplicate click')
        self.assertEqual(self.classroom.available_seats, seats_before - 1)
        self.assertEqual(student.current_tuition_debt, debt_after_first)

        # Rejecting another pending order cancels without seat reduction
        _s3, order3 = self._create_student_and_order(3, tuition_fee=8500000.0)
        order3.evaluate_credit_and_confirm(paid_amount=0.0)
        seats_now = self.classroom.available_seats
        order3.process_remote_approval('REJECTED', 'Manager', 'Too risky')
        self.assertEqual(order3.erp_enrollment_state, 'CANCELLED')
        self.assertEqual(self.classroom.available_seats, seats_now)

    def test_br03_session_completion_and_offboarding_guard(self):
        """TC-021, TC-022, TC-023, TC-049, TC-050: 80% attendance + offboarding asset block."""
        students = [
            self.env['res.partner'].create({'name': f'Att SV {i}', 'is_student': True})
            for i in range(5)
        ]
        session = self.env['lms.session'].create({
            'session_code': 'SES-TEST-01',
            'classroom_id': self.classroom.id,
            'instructor_id': self.instructor.id,
            'start_time': 8.0,
            'end_time': 10.0,
        })
        lines = [
            self.env['lms.session.attendance'].create({
                'session_id': session.id,
                'student_id': st.id,
                'status': 'UNMARKED',
            })
            for st in students
        ]

        # Must check in first
        with self.assertRaises(ValidationError):
            session.action_complete_session_and_attendance()

        session.write({'instructor_checked_in': True})
        for line in lines[:3]:
            line.write({'status': 'PRESENT'})

        # 3/5 = 60% < 80% -> blocked
        with self.assertRaises(ValidationError):
            session.action_complete_session_and_attendance()

        # 4/5 = 80% -> allowed
        lines[3].write({'status': 'ABSENT'})
        session.action_complete_session_and_attendance()
        self.assertEqual(session.state, 'COMPLETED')
        self.assertEqual(
            self.env['hr.attendance'].search_count([('session_code', '=', 'SES-TEST-01')]),
            1,
        )

        # Re-completion blocked
        with self.assertRaises(ValidationError):
            session.action_complete_session_and_attendance()

        # Offboarding guard (BR-03 Part 2)
        self.asset.write({'state': 'ASSIGNED', 'custodian_employee_id': self.instructor.id})
        with self.assertRaises(ValidationError) as ctx:
            self.instructor.write({'employment_status': 'OFFBOARDED'})
        self.assertIn('ERR_UNRETURNED_ASSETS', str(ctx.exception))

        self.asset.write({'state': 'AVAILABLE', 'custodian_employee_id': False})
        self.instructor.write({'employment_status': 'OFFBOARDED'})
        self.assertEqual(self.instructor.employment_status, 'OFFBOARDED')

    def test_ams_monthly_depreciation_capped(self):
        """TC-046: straight-line monthly depreciation capped at purchase_value."""
        self.asset.write({'accumulated_depreciation': 3550000.0, 'state': 'AVAILABLE'})
        self.env['ams.asset'].cron_compute_monthly_depreciation()
        self.assertEqual(self.asset.accumulated_depreciation, 3600000.0)
