# MODULE_SPEC.md — `steam_erp_core` Technical & BA Specification

## 1. Cross-Module Architecture (`OMS -> LMS -> AMS -> HRM`)

The `steam_erp_core` Odoo 17 addon acts as the transactional System of Record connecting student enrollment, classroom operations, physical equipment lifecycle, instructor attendance, and supplier 3-way AP matching.

```mermaid
flowchart LR
    OMS["OMS: sale.order & res.partner"] -->|"BR-01 Credit Check Passed"| LMS["LMS: lms.classroom & lms.session"]
    OMS -->|"BR-01 Exceeded > 5M VND"| BPM["BPM: PENDING_APPROVAL via Telegram"]
    BPM -->|"APPROVED"| LMS
    LMS -->|"BR-02 Seat & Schedule Slot"| AMS["AMS: ams.asset QR Reservation"]
    HRM_IN["HRM: Telegram /checkin"] -->|"Assign Custodian"| AMS
    LMS -->|"BR-03 Part 1: >=80% Attendance + Check-in"| HRM_OUT["HRM: hr.attendance (LMS_AUTO_SYNC)"]
    LMS -->|"FR-LMS-02: Unlock PRESENT"| ELEARN["website_slides: slide.channel.partner"]
    PO["Procurement: purchase.order & GRN"] -->|"FR-AMS-01: GRN Validate"| AMS
    OMS -->|"PAID_FULL"| EINV["C# E-Invoice Gateway"]
```

---

## 2. Business Rules (`BR-01` .. `BR-03`)

### 2.1. BR-01: Tuition Credit Limit Control (`sale.order`)

```mermaid
flowchart TD
    Start["Receive POST /api/v1/erp/oms/enrollments"] --> Idemp{"idempotency_key exists?"}
    Idemp -- Yes --> ReturnOld["Return HTTP 200 Existing State"]
    Idemp -- No --> Calc["total_debt = current_tuition_debt + max(tuition_fee - paid_amount, 0)"]
    Calc --> Check{"total_debt > credit_limit (5,000,000 VND)?"}
    Check -- Yes --> Pending["Set erp_enrollment_state = PENDING_APPROVAL; Return HTTP 202"]
    Check -- No --> Confirm["Update debt, Confirm SO, Decrement seats, Call BR-02; Return HTTP 201"]
```

### 2.2. BR-02: Schedule-Aware Classroom Asset Reservation (`ams.asset`)

- When an enrollment is confirmed for `classroom`, `ams.asset.reserve_for_classroom(classroom)` searches `ams.asset` in `classroom.branch_code` with `state = 'AVAILABLE'`, prioritizing `ROBOTICS_KIT`, and checks there is no conflict on `schedule_slot`.
- If found, the asset transitions to `RESERVED` and binds `reserved_classroom_id = classroom.id`.
- If no asset is available, a shortage alert (`ASSET_SHORTAGE`) is dispatched to `POST {OMNICHANNEL_HUB_URL}/api/v1/hub/notifications/asset-maintenance`.

### 2.3. BR-03: Session Attendance Sync & Offboarding Asset Guard

```mermaid
flowchart TD
    subgraph Part1["BR-03 Part 1: Session Completion"]
        S1["Instructor triggers action_complete_session_and_attendance"] --> C1{"instructor_checked_in == True?"}
        C1 -- No --> E1["Raise ValidationError"]
        C1 -- Yes --> C2{"Marked students >= 80%?"}
        C2 -- No --> E2["Raise ValidationError"]
        C2 -- Yes --> U1["Unlock slide.channel.partner for PRESENT students"]
        U1 --> A1["Create hr.attendance (source=LMS_AUTO_SYNC)"]
        A1 --> R1["Increment asset usage_hours & release/reset state"]
    end

    subgraph Part2["BR-03 Part 2: Employee Offboarding"]
        O1["hr.employee.write(employment_status='OFFBOARDED')"] --> Q1["Search ams.asset where custodian=emp and state not in (AVAILABLE, RETIRED)"]
        Q1 --> H1{"Any unreturned asset?"}
        H1 -- Yes --> Err["Raise ValidationError ERR_UNRETURNED_ASSETS with codes & QR hashes"]
        H1 -- No --> Done["Allow OFFBOARDED update"]
    end
```

---

## 3. Data Model Summary

| Model | Inheritance | Key Fields | Constraints |
| :--- | :--- | :--- | :--- |
| `res.partner` | `_inherit` | `student_code`, `tax_code`, `current_tuition_debt`, `credit_limit`, `is_student`, `is_vendor`, `parent_name`, `parent_phone` | `UNIQUE(student_code)` |
| `sale.order` | `_inherit` | `classroom_id`, `idempotency_key`, `amount_paid`, `erp_enrollment_state`, `approval_request_id`, `einvoice_*`, `processed_payment_keys` | `UNIQUE(idempotency_key)` |
| `lms.classroom` | `_name` | `code`, `name`, `course_code`, `slide_channel_id`, `instructor_id`, `branch_code`, `max_capacity`, `available_seats`, `schedule_slot`, `state` | `UNIQUE(code)` |
| `lms.session` | `_name` | `session_code`, `classroom_id`, `instructor_id`, `session_date`, `start_time`, `end_time`, `instructor_checked_in`, `instructor_checkin_time`, `state` | `UNIQUE(session_code)` |
| `lms.session.attendance` | `_name` | `session_id`, `student_id`, `status`, `content_unlocked` | — |
| `ams.asset` | `_name` | `asset_code`, `qr_hash`, `qr_code_image`, `category`, `branch_code`, `reserved_classroom_id`, `custodian_employee_id`, `purchase_order_id`, `picking_id`, `purchase_value`, `accumulated_depreciation`, `usage_hours`, `maintenance_threshold_hours`, `next_maintenance_date`, `state` | `UNIQUE(asset_code)`, `UNIQUE(qr_hash)` |
| `hr.employee` | `_inherit` | `employee_code`, `telegram_user_id`, `job_role`, `employment_status` | `UNIQUE(employee_code)`, `UNIQUE(telegram_user_id)` |
| `hr.attendance` | `_inherit` | `classroom_id`, `session_code`, `source` | `UNIQUE(session_code)` |
| `purchase.order` | `_inherit` | `ap_reconciliation_status`, `reconciliation_id`, `supplier_invoice_number`, `reconciliation_audit_hash`, `reconciliation_discrepancies` | — |
| `stock.picking` | `_inherit` | Overrides `button_validate()` for FR-AMS-01 | — |

---

## 4. Scheduled Jobs (Cron)

1. **`ir_cron_ams_maintenance_alerts`** (Daily): Evaluates `usage_hours >= maintenance_threshold_hours` or `next_maintenance_date <= today + 3 days`, dispatching preventive maintenance payloads to `POST /api/v1/hub/notifications/asset-maintenance`.
2. **`ir_cron_ams_monthly_depreciation`** (Monthly): Computes straight-line monthly depreciation (`purchase_value / useful_life_months`) capped at `purchase_value`.
