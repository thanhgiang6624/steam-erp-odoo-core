# Screen Specification — Core ERP (`steam_erp_core`)

**Document ID:** `SCREEN-ERP-CORE-001`  
**Module:** `addons/steam_erp_core` (Odoo 17 Web Client)  
**Source Views:** `views/menus.xml`, `views/lms_classroom_views.xml`, `views/ams_asset_views.xml`, `views/erp_inherit_views.xml`

---

## 1. Navigation & Menu Hierarchy

Defined in `views/menus.xml`:

```mermaid
flowchart LR
    ROOT["STEAM ERP (menu_steam_erp_root)"] --> LMS["LMS Đào tạo (menu_steam_lms_root)"]
    ROOT --> AMS["AMS Tài sản (menu_steam_ams_root)"]
    LMS --> CLS["Classrooms (action_lms_classroom)"]
    LMS --> SES["Teaching Sessions (action_lms_session)"]
    AMS --> AST["Assets & QR Kits (action_ams_asset)"]
```

Inherited standard Odoo menus also expose custom notebook tabs:
- **Contacts (`res.partner`)** → Tab: `STEAM ERP` (`view_partner_form_steam_erp`)
- **Sales Orders (`sale.order`)** → Tab: `OMS & E-Invoice` (`view_order_form_steam_erp`)
- **Employees (`hr.employee`)** → Tab: `STEAM HRM & Telegram` (`view_employee_form_steam_erp`)
- **Attendances (`hr.attendance`)** → Inline fields after `check_out` (`view_attendance_form_steam_erp`)
- **Purchase Orders (`purchase.order`)** → Tab: `3-Way AP Reconciliation` (`view_purchase_order_form_steam_erp`)

---

## 2. Custom Standalone Screens

### 2.1. SCR-LMS-01: Classrooms List & Form (`lms.classroom`)

- **XML IDs:** `view_lms_classroom_tree`, `view_lms_classroom_form`, `action_lms_classroom`
- **Access Roles:** Read (`base.group_user`, `group_steam_erp_instructor`), Read/Write (`group_steam_erp_admission`), Full CRUD (`group_steam_erp_manager`).
- **Statusbar:** `OPEN` → `IN_PROGRESS` → `COMPLETED`

#### List View Columns (`view_lms_classroom_tree`)
| Sequence | Field | Label | Widget |
| :--- | :--- | :--- | :--- |
| 1 | `code` | Classroom Code | Char |
| 2 | `name` | Classroom Name | Char |
| 3 | `course_code` | Course Code | Char |
| 4 | `branch_code` | Branch Code | Char |
| 5 | `instructor_id` | Instructor | Many2one (`hr.employee`) |
| 6 | `schedule_slot` | Schedule Slot | Char |
| 7 | `available_seats` | Available Seats | Integer |
| 8 | `max_capacity` | Max Capacity | Integer |
| 9 | `state` | State | `badge` |

#### Form View Layout (`view_lms_classroom_form`)
- **Title Block:** `code` (`<h1>`, placeholder `CLS-HN01-T7CN`), `name` (`<h3>`).
- **Left Group:** `course_code`, `slide_channel_id`, `instructor_id`, `branch_code`.
- **Right Group:** `schedule_slot`, `max_capacity`, `available_seats`.
- **Notebook Pages:**
  1. `Sessions` (`session_ids`): `session_code`, `session_date`, `start_time` (`float_time`), `end_time` (`float_time`), `instructor_checked_in`, `state` (`badge`).
  2. `Enrolled Students` (`student_ids`): `student_code`, `name`, `phone`, `current_tuition_debt`.
  3. `Reserved Assets` (`reserved_asset_ids`): `asset_code`, `name`, `category`, `custodian_employee_id`, `state` (`badge`).
- **Chatter:** `message_follower_ids`, `activity_ids`, `message_ids`.

---

### 2.2. SCR-LMS-02: Teaching Sessions List & Form (`lms.session`)

- **XML IDs:** `view_lms_session_tree`, `view_lms_session_form`, `action_lms_session`
- **Access Roles:** Read (`base.group_user`), Read/Write/Create (`group_steam_erp_instructor`), Full CRUD (`group_steam_erp_manager`).
- **Statusbar:** `SCHEDULED` → `IN_PROGRESS` → `COMPLETED`

#### Header Action Button
| Button Name | Label | Type | Visibility Condition | Business Logic |
| :--- | :--- | :--- | :--- | :--- |
| `action_complete_session_and_attendance` | `Hoàn tất buổi dạy & Chốt điểm danh` | `object` (`btn-primary`) | `invisible="state == 'COMPLETED'"` | Enforces `BR-03` Part 1 (requires `instructor_checked_in == True` and `>= 80%` marked attendance lines), unlocks `slide.channel.partner` for `PRESENT`, syncs `hr.attendance`, updates `ams.asset` `usage_hours` & custody. |

#### Form View Fields (`view_lms_session_form`)
- **Title Block:** `session_code` (`<h1>`).
- **Left Group:** `classroom_id`, `instructor_id`, `session_date`.
- **Right Group:** `start_time` (`float_time`), `end_time` (`float_time`), `instructor_checked_in`, `instructor_checkin_time`.
- **Notebook Page — `Student Attendance` (`attendance_line_ids`, editable bottom):**
  - `student_id` (Many2one `res.partner`)
  - `status` (`UNMARKED` | `PRESENT` | `ABSENT` | `EXCUSED`)
  - `content_unlocked` (`readonly="1"`, automatically toggled to `True` on session completion for `PRESENT` rows)

---

### 2.3. SCR-AMS-01: Assets & QR Kits List & Form (`ams.asset`)

- **XML IDs:** `view_ams_asset_tree`, `view_ams_asset_form`, `action_ams_asset`
- **Access Roles:** Read (`base.group_user`, `group_steam_erp_accountant`), Read/Write/Create (`group_steam_erp_warehouse`), Full CRUD (`group_steam_erp_manager`).
- **Statusbar:** `AVAILABLE` → `RESERVED` → `ASSIGNED` → `MAINTENANCE` → `RETIRED`

#### Header Action Button
| Button Name | Label | Type | Behavior |
| :--- | :--- | :--- | :--- |
| `generate_qr_hash_and_image` | `Generate QR Code` | `object` (`btn-secondary`) | Populates missing 64-char SHA-256 `qr_hash` and base64 PNG `qr_code_image`. |

#### List View Columns (`view_ams_asset_tree`)
`asset_code`, `name`, `category`, `branch_code`, `reserved_classroom_id`, `custodian_employee_id`, `usage_hours`, `maintenance_threshold_hours`, `state` (`badge`).

#### Form View Layout (`view_ams_asset_form`)
- **Avatar Widget:** `qr_code_image` (`widget="image"`, `class="oe_avatar"`).
- **Title Block:** `asset_code` (`<h1>`, placeholder `KIT-RBT-014`), `name` (`<h3>`).
- **Group `Identification & Assignment`:** `qr_hash` (`readonly="1"`), `category` (`LAPTOP` | `ROBOTICS_KIT` | `PROJECTOR`), `branch_code`, `branch_name`, `reserved_classroom_id`, `custodian_employee_id`.
- **Group `Lifecycle & Depreciation`:** `purchase_order_id`, `picking_id`, `purchase_value`, `accumulated_depreciation`, `useful_life_months`, `usage_hours`, `maintenance_threshold_hours`, `next_maintenance_date`.

---

## 3. Inherited Odoo Screen Extensions (`views/erp_inherit_views.xml`)

| Screen ID | Inherited Base View | Model | Extension Location | Fields Exposed |
| :--- | :--- | :--- | :--- | :--- |
| `view_partner_form_steam_erp` | `base.view_partner_form` | `res.partner` | Notebook page `STEAM ERP` | **Student / Parent Profile:** `is_student`, `student_code`, `parent_name`, `parent_phone`, `current_tuition_debt`, `credit_limit`. **Vendor Tax Profile:** `is_vendor`, `tax_code`. |
| `view_order_form_steam_erp` | `sale.view_order_form` | `sale.order` | Notebook page `OMS & E-Invoice` | **Enrollment & Credit:** `classroom_id`, `erp_enrollment_state`, `erp_amount_paid`, `idempotency_key` (RO), `approval_request_id` (RO). **E-Invoice Metadata:** `einvoice_template` (RO), `einvoice_number` (RO), `einvoice_lookup_code` (RO), `einvoice_xml_path` (RO). |
| `view_employee_form_steam_erp` | `hr.view_employee_form` | `hr.employee` | Notebook page `STEAM HRM & Telegram` | `employee_code`, `telegram_user_id`, `job_role` (`INSTRUCTOR`/`STAFF`/`MANAGER`), `employment_status` (`ACTIVE`/`OFFBOARDING`/`OFFBOARDED` — guarded by `BR-03` Part 2). |
| `view_attendance_form_steam_erp` | `hr_attendance.hr_attendance_view_form` | `hr.attendance` | After `check_out` field | `classroom_id`, `session_code`, `source` (`LMS_AUTO_SYNC`/`MANUAL`). |
| `view_purchase_order_form_steam_erp` | `purchase.purchase_order_form` | `purchase.order` | Notebook page `3-Way AP Reconciliation` | `ap_reconciliation_status` (`NOT_MATCHED`/`MATCHED`/`DISCREPANCY`/`READY_TO_PAY`), `reconciliation_id` (RO), `supplier_invoice_number` (RO), `approval_request_id` (RO), `reconciliation_audit_hash` (RO), `reconciliation_discrepancies` (RO). |

---

## 4. UI State & Error Feedback Expectations

| Action / Transition | Guard Condition | User-Visible Feedback |
| :--- | :--- | :--- |
| Click `Hoàn tất buổi dạy & Chốt điểm danh` | `instructor_checked_in == False` | Odoo `ValidationError` dialog: `"BR-03: Instructor must check in before completing session <session_code>."` |
| Click `Hoàn tất buổi dạy & Chốt điểm danh` | Marked attendance `< 80%` | Odoo `ValidationError` dialog: `"BR-03: At least 80% of students must be marked before completing session <session_code>."` |
| Change `hr.employee.employment_status` to `OFFBOARDED` | Custodian holds asset in `RESERVED` / `ASSIGNED` / `MAINTENANCE` | Odoo `ValidationError` dialog prefixed with `ERR_UNRETURNED_ASSETS` listing unreturned `asset_code` and `qr_hash`. |
| Validate Incoming PO GRN (`stock.picking.button_validate`) | `picking_type_code == 'incoming'` and `purchase_id` present | Automatically generates QR-tagged `ams.asset` records visible immediately under `AMS Tài sản -> Assets & QR Kits`. |
