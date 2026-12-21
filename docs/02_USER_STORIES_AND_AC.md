# 02 — User Stories, Acceptance Criteria & Screen Specifications

**Document ID:** `US-ERP-CORE-001`  
**Module:** `addons/steam_erp_core` (Odoo 17 Community)  
**Standards:** INVEST User Stories, Gherkin (`Given / When / Then`), Decision Tables & Field Validation Specs  
**Artifact Type:** `[BA Document]`  
**Related Docs:** [01_BRD_AND_PROCESS_FLOW.md](./01_BRD_AND_PROCESS_FLOW.md) | [03_API_DATA_AND_ERROR_SPEC.md](./03_API_DATA_AND_ERROR_SPEC.md) | [04_RTM.csv](./04_RTM.csv) | [05_TEST_CASES.csv](./05_TEST_CASES.csv) | [06_UAT_AND_DEFECT_LOG.md](./06_UAT_AND_DEFECT_LOG.md)

---

## 1. Story Inventory & Traceability Summary

| Story ID | Domain | Short Title | Linked FR / BR / NFR | Linked Test Cases | Priority |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `US-01` | OMS | Idempotent Student Enrollment & Sequential `STU-XXXX` Upsert | `FR-OMS-01`, `NFR-SEC-01`, `NFR-SEC-02` | `TC-001`, `TC-002`, `TC-003`, `TC-006`, `TC-007` | Critical |
| `US-02` | OMS | Tuition Credit Limit Gate (`BR-01`: `5,000,000` vs `5,000,001 VND`) | `FR-OMS-02`, `BR-01` | `TC-004`, `TC-005` | Critical |
| `US-03` | OMS / BPM | Idempotent Payment Webhook & Remote Telegram Approval Decision | `FR-OMS-03`, `FR-BPM-01`, `BR-01` | `TC-008`, `TC-009`, `TC-010`, `TC-011` | Critical |
| `US-04` | LMS | Classroom Seat Decrement & Attendance Roster Provisioning | `FR-LMS-01`, `BR-02` | `TC-014` | High |
| `US-05` | LMS | Session Completion Gate (`BR-03` P1: `79%` vs `80%`) & eLearning Unlock | `FR-LMS-02`, `BR-03` | `TC-021`, `TC-022`, `TC-023` | Critical |
| `US-06` | AMS | Idempotent Auto-Generation of SHA-256 QR Assets on GRN Validation | `FR-AMS-01` | `TC-031` | Critical |
| `US-07` | AMS | Schedule-Aware Equipment Reservation & `ASSET_SHORTAGE` Alerting | `FR-AMS-02`, `BR-02` | `TC-012`, `TC-013` | Critical |
| `US-08` | AMS | Preventive Maintenance Alerts & Capped Monthly Depreciation Crons | `FR-AMS-03` | `TC-045`, `TC-046` | High |
| `US-09` | HRM | Instructor Check-In, Auto-Synced Attendance & Offboarding Asset Guard | `FR-HRM-01`, `FR-HRM-02`, `FR-HRM-03`, `BR-03` | `TC-015`, `TC-023`, `TC-049`, `TC-050` | Critical |
| `US-10` | Procurement / AP | PO/GRN Summary Feed & 3-Way AP Reconciliation Callback | `FR-AP-01`, `FR-AP-02` | `TC-051`, `TC-052` | High |

---

## 2. Detailed User Stories & Gherkin Acceptance Criteria

### `US-01` — Idempotent Student Enrollment & Sequential `STU-XXXX` Upsert (OMS)

**As an** Admission Staff member (`group_steam_erp_admission`) integrating via Omnichannel Hub,  
**I want** incoming student enrollments submitted to `POST /api/v1/erp/oms/enrollments` to validate numeric inputs, upsert `res.partner` with a sequential `STU-XXXX` code, and enforce idempotency on `idempotency_key`,  
**So that** network retries never create duplicate `sale.order` records, double-decrement classroom seats, or corrupt tuition debt ledgers.

```gherkin
Feature: Idempotent Student Enrollment Ingestion

  Scenario: Happy path - New enrollment creates student code and returns envelope
    Given a valid "X-Internal-Api-Key" header matching INTERNAL_SERVICE_SECRET
    And classroom "CLS-HN01-T7CN" exists with available_seats > 0
    And course product "STEAM-ROBOTICS-101" exists
    When the Hub sends POST /api/v1/erp/oms/enrollments with idempotency_key "IDEMP-001", tuition_fee 8500000, and paid_amount 4000000
    Then the system creates or updates res.partner with a unique student_code matching "STU-XXXX"
    And creates a sale.order linked to classroom "CLS-HN01-T7CN"
    And returns HTTP 201 with success=true, code="ENROLLMENT_CONFIRMED", and UTC ISO-8601 timestamp ending in "Z"

  Scenario: Security - Missing or invalid internal API key
    Given an enrollment request without "X-Internal-Api-Key" or with an incorrect secret
    When the caller sends POST /api/v1/erp/oms/enrollments
    Then constant-time verification via hmac.compare_digest rejects the call
    And returns HTTP 401 with success=false and code="ERR_UNAUTHORIZED"

  Scenario: Negative - Non-numeric, boolean, or negative tuition_fee / paid_amount
    Given an authenticated enrollment request payload
    When tuition_fee is "abc", -10, or true (or paid_amount is negative)
    Then _parse_non_negative_float rejects the invalid field
    And returns HTTP 400 with code="ERR_VALIDATION_FAILED" and offending field details in errors[]

  Scenario: Idempotency - Replayed idempotency_key returns existing order without side effects
    Given a sale.order already exists with idempotency_key "IDEMP-001" in state "CONFIRMED"
    When the Hub replays POST /api/v1/erp/oms/enrollments with idempotency_key "IDEMP-001"
    Then the system returns HTTP 200 with the existing order_id, order_name, and student_code
    And no duplicate sale.order is created and classroom available_seats is not decremented again

  Scenario: Negative - Unknown classroom/course or full classroom seats
    Given classroom "CLS-FULL" has available_seats equal to 0 (or classroom_code does not exist)
    When the Hub sends POST /api/v1/erp/oms/enrollments for that classroom
    Then the API returns HTTP 409 "ERR_NO_AVAILABLE_SEATS" when full, or HTTP 404 "ERR_CLASSROOM_NOT_FOUND" / "ERR_COURSE_NOT_FOUND" when missing
```

---

### `US-02` — Tuition Credit Limit Gate (`BR-01`) (OMS)

**As a** Chief Accountant (`group_steam_erp_accountant`) and Branch Manager (`group_steam_erp_manager`),  
**I want** every enrollment to evaluate `current_tuition_debt + max(tuition_fee - paid_amount, 0)` against `credit_limit` (default `5,000,000 VND`),  
**So that** enrollments exceeding the credit limit are held for remote manager approval instead of creating unapproved bad debt.

```gherkin
Feature: BR-01 Tuition Credit Limit Guard

  Scenario: Exact boundary - Projected debt equal to 5,000,000 VND confirms immediately
    Given a student has current_tuition_debt 0 and credit_limit 5000000
    And classroom "CLS-TEST-01" has available_seats 10 and an AVAILABLE branch ROBOTICS_KIT
    When evaluate_credit_and_confirm is called with tuition_fee 8500000 and paid_amount 3500000
    Then total_debt equals exactly 5000000.0
    And erp_enrollment_state becomes "CONFIRMED" (HTTP 201 "ENROLLMENT_CONFIRMED")
    And student.current_tuition_debt is updated to 5000000.0
    And classroom.available_seats decreases from 10 to 9 and 1 kit moves to "RESERVED"

  Scenario: Over-limit boundary - Projected debt of 5,000,001 VND triggers PENDING_APPROVAL
    Given a student has current_tuition_debt 0 and credit_limit 5000000
    And classroom "CLS-TEST-01" has available_seats 10
    When evaluate_credit_and_confirm is called with tuition_fee 8500000 and paid_amount 3499999
    Then total_debt equals 5000001.0 strictly exceeding credit_limit 5000000.0
    And erp_enrollment_state is set to "PENDING_APPROVAL" with approval_request_id "APR-YYYY-XXXX"
    And the API returns HTTP 202 with code="PENDING_CREDIT_APPROVAL"
    And classroom.available_seats remains 10, student debt is unchanged, and no asset is reserved yet

  Scenario: Edge case - Partner credit_limit configured as 0 falls back to 5,000,000 VND
    Given a student record has credit_limit set to 0.0
    When evaluate_credit_and_confirm evaluates unpaid tuition
    Then the system applies the default fallback credit_limit of 5000000.0 VND
```

---

### `US-03` — Idempotent Payment Webhook & Remote Manager Approval (OMS / BPM)

**As a** Branch Manager (`group_steam_erp_manager`) and Chief Accountant (`group_steam_erp_accountant`),  
**I want** VietQR/MoMo payment webhooks and remote Telegram approval decisions (`APPROVED` / `REJECTED`) to execute idempotently and trigger E-Invoice issuance when `PAID_FULL`,  
**So that** double-clicks or replayed webhooks never double-deduct debt or double-decrement seats.

```gherkin
Feature: Idempotent Payment Processing and Remote Approval Decisions

  Scenario: Happy path - Payment settles order to PAID_FULL and triggers E-Invoice
    Given a confirmed sale.order with amount_total 8500000 and remaining unpaid balance 5000000
    When POST /api/v1/erp/oms/payments/webhook arrives with idempotency_key "PAY-001" and amount 5000000
    Then student.current_tuition_debt decreases by 5000000 (floored at 0.0)
    And erp_enrollment_state becomes "PAID_FULL"
    And _trigger_einvoice_gateway posts to /api/v1/einvoice/tuition/issue with idempotency_key "INV-<order_name>"
    And the API returns HTTP 200 with code="PAYMENT_RECORDED"

  Scenario: Idempotency - Replayed payment webhook does not double-deduct debt
    Given "PAY-001" is already stored inside sale.order.processed_payment_keys
    When the gateway replays POST /api/v1/erp/oms/payments/webhook with idempotency_key "PAY-001"
    Then record_payment_idempotent returns duplicate=true with existing remaining_debt
    And student.current_tuition_debt and erp_amount_paid remain unchanged

  Scenario: Negative - Zero, negative, or CANCELLED order payment is rejected
    Given a payment webhook payload with amount 0 or -50000 (or targeting a CANCELLED order)
    When the webhook is processed
    Then amount <= 0 returns HTTP 400 "ERR_VALIDATION_FAILED" (or HTTP 422 "ERR_PAYMENT_FAILED" at model level)
    And payments against a CANCELLED order return HTTP 422 "ERR_PAYMENT_FAILED"

  Scenario: Happy path & Idempotency - Double Telegram APPROVED click only applies once
    Given a sale.order is in "PENDING_APPROVAL" state and classroom available_seats is 10
    When process_remote_approval("APPROVED", "Manager", "OK") is called twice
    Then the first call sets erp_enrollment_state="CONFIRMED", adds unpaid debt, decrements seats to 9, and logs chatter
    And the second call returns "CONFIRMED" cleanly without decrementing seats below 9 or adding debt twice

  Scenario: Rejection path - REJECTED decision cancels pending order without losing seats
    Given a sale.order is in "PENDING_APPROVAL" state and classroom available_seats is 9
    When process_remote_approval("REJECTED", "Manager", "Too risky") is called
    Then the order is cancelled with erp_enrollment_state="CANCELLED"
    And classroom available_seats remains 9

  Scenario: Negative - Unsupported approval_type rejected cleanly
    Given an authenticated caller sends POST /api/v1/erp/bpm/approvals/decision with approval_type "UNKNOWN"
    When approval_decision validates the request
    Then the API returns HTTP 400 with code="ERR_INVALID_APPROVAL_TYPE"
```

---

### `US-04` — Classroom Seat Decrement & Attendance Roster Provisioning (LMS)

**As an** Admission Staff member (`group_steam_erp_admission`) or Instructor (`group_steam_erp_instructor`),  
**I want** confirming an enrollment to atomically decrement `available_seats`, append the student to `classroom.student_ids`, and seed `UNMARKED` attendance lines on open sessions,  
**So that** instructors immediately see an accurate class roster and classrooms never oversell seats.

```gherkin
Feature: Automated Classroom Roster Provisioning on Enrollment Confirmation

  Scenario: Happy path - Confirming enrollment updates seat count and open session rosters
    Given classroom "CLS-TEST-01" has available_seats 10 and an open session "SES-01" in state "SCHEDULED"
    When a student's enrollment order is confirmed
    Then classroom.available_seats decreases from 10 to 9
    And the student is added to classroom.student_ids
    And an lms.session.attendance line with status="UNMARKED" is created for "SES-01" without duplicating existing lines

  Scenario: Negative - Confirming against a full classroom raises ValidationError
    Given classroom "CLS-TEST-01" has available_seats equal to 0
    When _confirm_enrollment_and_reserve_resources is invoked for a new order
    Then the system raises ValidationError stating the classroom has no available seats
    And no attendance line or asset reservation is created
```

---

### `US-05` — Session Completion Gate (`BR-03` Part 1) & eLearning Unlock (LMS)

**As an** Instructor (`group_steam_erp_instructor`),  
**I want** the system to block completing an `lms.session` until I have checked in and marked at least `80%` of students, then unlock eLearning content exclusively for `PRESENT` students and sync my teaching hours,  
**So that** students only receive materials after attending and academic records stay audit-ready for payroll.

```gherkin
Feature: BR-03 Part 1 Session Completion Gate and eLearning Unlock

  Scenario: Negative - Completing session without instructor check-in is blocked
    Given session "SES-TEST-01" has instructor_checked_in=false
    When the instructor invokes action_complete_session_and_attendance
    Then the system raises ValidationError ("BR-03: Instructor must check in before completing session...")
    And session.state remains unchanged (no HR attendance or eLearning unlock occurs)

  Scenario: Boundary negative - Marked attendance at 79% (or 60%) is blocked
    Given session "SES-TEST-01" has instructor_checked_in=true
    And the attendance marking ratio is 79% (e.g., 79 of 100 marked, or 3 of 5 = 60% marked)
    When action_complete_session_and_attendance is called
    Then ratio < 0.8 triggers ValidationError ("BR-03: At least 80% of students must be marked...")
    And session.state is not transitioned to "COMPLETED"

  Scenario: Boundary happy path - Marked attendance at exactly 80% completes session and unlocks PRESENT only
    Given session "SES-TEST-01" has instructor_checked_in=true and 5 enrolled students
    And 3 students are marked "PRESENT", 1 is marked "ABSENT", and 1 remains "UNMARKED" (4/5 = 80%)
    When action_complete_session_and_attendance is called
    Then session.state transitions to "COMPLETED"
    And slide.channel.partner records are created with content_unlocked=true ONLY for the 3 "PRESENT" students
    And the "ABSENT" and "UNMARKED" students remain content_unlocked=false

  Scenario: Negative - Re-completing an already COMPLETED session is blocked
    Given session "SES-TEST-01" is already in state "COMPLETED"
    When action_complete_session_and_attendance is invoked again
    Then the system raises ValidationError ("Session SES-TEST-01 is already completed.")
```

---

### `US-06` — Idempotent Auto-Generation of SHA-256 QR Assets on GRN Validation (AMS)

**As a** Warehouse & Asset Staff member (`group_steam_erp_warehouse`),  
**I want** validating an incoming PO GRN (`stock.picking.button_validate()`) to auto-generate one `ams.asset` per received unit with a unique `AST-{PO}-{CODE}-{SEQ}` code, 64-character SHA-256 `qr_hash`, and PNG QR code image,  
**So that** newly procured hardware is immediately traceable without manual labeling errors or duplicate tags.

```gherkin
Feature: FR-AMS-01 Idempotent QR Asset Creation on GRN Validation

  Scenario: Happy path - Incoming PO GRN creates one QR-tagged asset per received unit
    Given an incoming stock.picking linked to purchase.order "PO-2026-0031"
    And a done stock.move contains 10 units of product "KIT-SPIKE-PRIME" at unit_price 11500000
    When button_validate() transitions the picking to state="done"
    Then exactly 10 ams.asset records are created in state "AVAILABLE"
    And each asset receives a unique asset_code matching "AST-PO-2026-0031-KIT-SPIKE-PRIME-XXX"
    And each asset has a unique 64-character SHA-256 qr_hash and a base64 PNG qr_code_image (when qrcode library is present)
    And category is inferred as "ROBOTICS_KIT" ("LAPTOP" for "LAP", "PROJECTOR" for "PRJ"/"PROJ")

  Scenario: Idempotency - Re-running GRN asset creation for the same picking creates zero duplicates
    Given ams.asset records already exist with picking_id equal to the validated GRN
    When _create_assets_from_incoming_grn() or button_validate() runs again for that picking
    Then Asset.search_count([('picking_id', '=', picking.id)]) is non-zero and skips creation
    And zero duplicate asset records are generated

  Scenario: Boundary - Zero done quantity or non-incoming/non-PO picking is ignored
    Given a stock.picking is outgoing, internal, missing purchase_id, or has move quantity 0
    When button_validate() completes
    Then zero ams.asset records are created
```

---

### `US-07` — Schedule-Aware Equipment Reservation & Shortage Alerting (AMS)

**As a** Warehouse & Asset Staff member (`group_steam_erp_warehouse`),  
**I want** `BR-02` to reserve an `AVAILABLE` branch asset prioritizing `ROBOTICS_KIT` without `schedule_slot` conflicts — and alert Omnichannel Hub if none exist — on enrollment confirmation,  
**So that** instructors never face missing Robotics Kits and operations gets instant shortage visibility.

```gherkin
Feature: BR-02 Schedule-Aware Classroom Asset Reservation

  Scenario: Happy path - Prefers ROBOTICS_KIT over LAPTOP/PROJECTOR in same branch
    Given branch "HN99" has an AVAILABLE "LAPTOP" and an AVAILABLE "ROBOTICS_KIT"
    When reserve_for_classroom is called for classroom "CLS-TEST-01" in branch "HN99"
    Then the "ROBOTICS_KIT" is selected over the "LAPTOP"
    And its state changes from "AVAILABLE" to "RESERVED" with reserved_classroom_id set to "CLS-TEST-01"

  Scenario: Edge case - Conflicting schedule_slot is skipped
    Given a candidate asset is linked to a reserved_classroom_id sharing the exact same schedule_slot as the target classroom
    When reserve_for_classroom evaluates candidates
    Then that conflicting asset is skipped in favor of a non-conflicting AVAILABLE asset

  Scenario: Negative / Alerting - Zero available kits triggers ASSET_SHORTAGE notification
    Given branch "HN99" has zero AVAILABLE assets (or all available assets conflict on schedule_slot)
    When reserve_for_classroom executes
    Then an empty recordset is returned without blocking the order confirmation
    And _send_asset_alert posts maintenance_type="ASSET_SHORTAGE" to {OMNICHANNEL_HUB_URL}/api/v1/hub/notifications/asset-maintenance
```

---

### `US-08` — Preventive Maintenance Alerts & Capped Monthly Depreciation Crons (AMS)

**As a** Chief Accountant (`group_steam_erp_accountant`) and Warehouse Staff member (`group_steam_erp_warehouse`),  
**I want** automated daily maintenance alert crons and monthly straight-line depreciation crons capped at `purchase_value`,  
**So that** equipment breakdowns are prevented early and book values never go negative.

```gherkin
Feature: FR-AMS-03 Automated Maintenance Alerts and Monthly Depreciation

  Scenario: Happy path - Daily cron alerts overdue usage or maintenance due within 3 days
    Given an active (non-RETIRED) asset has usage_hours >= maintenance_threshold_hours (default 100h) or next_maintenance_date <= today + 3 days
    When cron_send_maintenance_alerts() runs
    Then it posts a "PREVENTIVE_CYCLE" alert payload containing alert_id, asset_code, branch_name, due_date, and usage_hours to Omnichannel Hub
    And "RETIRED" assets are excluded from alerting

  Scenario: Boundary - Straight-line monthly depreciation is capped cleanly at purchase_value
    Given an active asset has purchase_value 3600000.0, useful_life_months 36, and accumulated_depreciation 3550000.0
    When cron_compute_monthly_depreciation() runs (monthly charge 100000.0 exceeds remaining 50000.0)
    Then accumulated_depreciation is capped at exactly 3600000.0
    And subsequent cron runs skip the fully depreciated asset
```

---

### `US-09` — Instructor Check-In, Auto-Synced Attendance & Offboarding Asset Guard (HRM)

**As a** Branch Manager (`group_steam_erp_manager`) and Instructor (`group_steam_erp_instructor`),  
**I want** Telegram check-ins to assign reserved classroom assets to the instructor, session completion to auto-create unique `hr.attendance` (`LMS_AUTO_SYNC`), and offboarding to be blocked while unreturned assets remain assigned,  
**So that** payroll is accurate and departing employees cannot keep company hardware.

```gherkin
Feature: HRM Instructor Check-In, Attendance Sync, and BR-03 Offboarding Guard

  Scenario: Happy path - Remote instructor check-in transitions session and assigns assets
    Given an hr.employee matches employee_code or telegram_user_id and session "SES-01" exists
    When POST /api/v1/erp/hrm/instructor-checkin is received
    Then session.state becomes "IN_PROGRESS" with instructor_checked_in=true
    And classroom.state becomes "IN_PROGRESS"
    And all RESERVED classroom assets transition to "ASSIGNED" with custodian_employee_id set to the instructor
    And returns HTTP 200 "CHECKIN_RECORDED"

  Scenario: Happy path - Session completion auto-syncs hr.attendance once and increments usage_hours
    Given an instructor completes session "SES-TEST-01" lasting 2.0 hours
    When _sync_instructor_attendance and _update_session_assets execute
    Then exactly 1 hr.attendance record is created with source="LMS_AUTO_SYNC" and unique session_code "SES-TEST-01"
    And assigned classroom asset usage_hours increases by 2 hours
    And if no other open sessions remain, assets release back to "AVAILABLE" with custodian cleared

  Scenario: Negative - Offboarding blocked with ERR_UNRETURNED_ASSETS when holding assets
    Given instructor "EMP-TEST-01" is custodian of an ams.asset in state "ASSIGNED" (not in AVAILABLE/RETIRED)
    When a user attempts hr.employee.write({'employment_status': 'OFFBOARDED'})
    Then the system raises ValidationError containing "ERR_UNRETURNED_ASSETS" plus every unreturned asset_code and qr_hash
    And employment_status remains unchanged

  Scenario: Happy path - Offboarding succeeds after all custody assets are returned
    Given all previously assigned assets for "EMP-TEST-01" are returned to state "AVAILABLE" with custodian_employee_id cleared
    When hr.employee.write({'employment_status': 'OFFBOARDED'}) is executed
    Then employment_status updates cleanly to "OFFBOARDED"
```

---

### `US-10` — PO/GRN Summary Feed & 3-Way AP Reconciliation Callback (Procurement / AP)

**As a** Chief Accountant (`group_steam_erp_accountant`),  
**I want** Odoo to expose Purchase Order lines and incoming GRN received quantities via REST and accept reconciliation callbacks from the AP Engine,  
**So that** partial deliveries such as `PO-2026-0032` (`8/10` received on `WH/IN/00046`) are automatically flagged as `DISCREPANCY` while matched POs become `READY_TO_PAY`.

```gherkin
Feature: 3-Way AP Procurement Bridge

  Scenario: Happy path - GET po-grn-summary exposes full and partial GRN quantities
    Given seed purchase orders "PO-2026-0031" (10/10 on WH/IN/00045) and "PO-2026-0032" (8/10 on WH/IN/00046) exist
    When the AP Engine sends authenticated GET /api/v1/erp/procurement/po-grn-summary/PO-2026-0032
    Then the API returns HTTP 200 with code="SUCCESS"
    And po_lines contains ordered_qty=10.0 and po_unit_price=11500000.0
    And grn_documents contains "WH/IN/00046" with state="DONE" and received_qty=8.0

  Scenario: Negative - Unknown PO number returns ERR_PO_NOT_FOUND
    Given no purchase.order matches "PO-9999-MISSING"
    When GET /api/v1/erp/procurement/po-grn-summary/PO-9999-MISSING is called
    Then the API returns HTTP 404 with code="ERR_PO_NOT_FOUND"

  Scenario: Happy path - Reconciliation callback updates PO status, audit hash, and chatter
    Given purchase.order "PO-2026-0032" exists in Odoo
    When the AP Engine sends POST /api/v1/erp/procurement/reconciliation-callback with match_status="DISCREPANCY", audit_hash, and discrepancies[]
    Then purchase.order.ap_reconciliation_status updates to "DISCREPANCY"
    And reconciliation_id, supplier_invoice_number, reconciliation_audit_hash, and JSON discrepancies are persisted
    And a chatter audit entry is posted via message_post
    And the API returns HTTP 200 with code="AP_STATUS_UPDATED"
```

---

## 3. Decision Tables

### 3.1. `BR-01` Credit Gate & Seat Reservation Decision Table

| Existing Debt | Tuition Fee | Paid Amount | Projected Debt | Credit Limit | Outcome Status | HTTP | Seat Decrement | Asset Lock (`BR-02`) | E-Invoice |
| ---: | ---: | ---: | ---: | ---: | :--- | :---: | :---: | :---: | :---: |
| `0` | `8,500,000` | `8,500,000` | `0` | `5,000,000` | `PAID_FULL` | `201` | `-1` | Yes | Triggered |
| `0` | `8,500,000` | `3,500,000` | `5,000,000` | `5,000,000` | `CONFIRMED` | `201` | `-1` | Yes | No |
| `0` | `8,500,000` | `3,499,999` | `5,000,001` | `5,000,000` | `PENDING_APPROVAL` | `202` | `0` (held) | No (held) | No |
| `2,000,000` | `8,500,000` | `5,000,000` | `5,500,000` | `5,000,000` | `PENDING_APPROVAL` | `202` | `0` (held) | No (held) | No |
| `0` | `8,500,000` | `4,000,000` | `4,500,000` | `0` *(fallback `5M`)* | `CONFIRMED` | `201` | `-1` | Yes | No |

### 3.2. `BR-03` Part 1 Session Completion Decision Table

| Session State | `instructor_checked_in` | Total Students | Marked (`!= UNMARKED`) | Ratio | Result | eLearning Unlock | `hr.attendance` | Asset Action |
| :--- | :---: | ---: | ---: | ---: | :--- | :--- | :---: | :--- |
| `COMPLETED` | `True` | `5` | `5` | `100%` | Blocked (`ValidationError`) | No | No | None |
| `SCHEDULED` | `False` | `5` | `5` | `100%` | Blocked (`BR03_CHECKIN_REQUIRED`) | No | No | None |
| `IN_PROGRESS` | `True` | `100` | `79` | `79%` | Blocked (`BR03_ATTENDANCE_THRESHOLD`) | No | No | None |
| `IN_PROGRESS` | `True` | `5` | `4` *(3P/1A/1U)* | `80%` | `COMPLETED` | `3` `PRESENT` only | `LMS_AUTO_SYNC` | `+hours` & release/reset |
| `IN_PROGRESS` | `True` | `0` | `0` | N/A | `COMPLETED` | None | `LMS_AUTO_SYNC` | `+hours` & release/reset |

### 3.3. `FR-AMS-01` Asset Category Inference Table

| Product `default_code` / `name` contains | Inferred `category` | Example Asset Code |
| :--- | :--- | :--- |
| `LAP` (case-insensitive) | `LAPTOP` | `AST-PO-2026-0040-LAP-DELL-001` |
| `PRJ` or `PROJ` (case-insensitive) | `PROJECTOR` | `AST-PO-2026-0041-PRJ-EPSON-001` |
| Anything else | `ROBOTICS_KIT` | `AST-PO-2026-0031-KIT-SPIKE-PRIME-001` |

---

## 4. Screen & Field Validation Specifications

### 4.1. Navigation Hierarchy (`views/menus.xml`)

- **`STEAM ERP` (`menu_steam_erp_root`)**
  - **`LMS Đào tạo` (`menu_steam_lms_root`)** → `Classrooms` (`action_lms_classroom`), `Teaching Sessions` (`action_lms_session`)
  - **`AMS Tài sản` (`menu_steam_ams_root`)** → `Assets & QR Kits` (`action_ams_asset`)
- **Inherited Odoo Menus:** Contacts (`STEAM ERP`), Sales Orders (`OMS & E-Invoice`), Employees (`STEAM HRM & Telegram`), Attendances (inline after `check_out`), Purchase Orders (`3-Way AP Reconciliation`).

### 4.2. Standalone Odoo Views

| Screen ID | Model | Views / Statusbar | Key Fields & Actions |
| :--- | :--- | :--- | :--- |
| **`SCR-LMS-01`** | `lms.classroom` | Tree (`code`, `name`, `course_code`, `branch_code`, `instructor_id`, `schedule_slot`, `available_seats`, `max_capacity`, `state` badge) & Form (`OPEN` → `IN_PROGRESS` → `COMPLETED`) | Notebook tabs: `Sessions`, `Enrolled Students`, `Reserved Assets`; `mail.thread` chatter. |
| **`SCR-LMS-02`** | `lms.session` | Tree & Form (`SCHEDULED` → `IN_PROGRESS` → `COMPLETED`) | Header button `action_complete_session_and_attendance` (`Hoàn tất buổi dạy & Chốt điểm danh`, hidden when `COMPLETED`). Editable-bottom `attendance_line_ids` (`student_id`, `status`, `content_unlocked` RO). |
| **`SCR-AMS-01`** | `ams.asset` | Tree & Form (`AVAILABLE` → `RESERVED` → `ASSIGNED` → `MAINTENANCE` → `RETIRED`) | Header button `generate_qr_hash_and_image`. Avatar `qr_code_image`, `qr_hash` (RO), `category`, `branch_code`, `reserved_classroom_id`, `custodian_employee_id`, `purchase_value`, `accumulated_depreciation`, `useful_life_months`, `usage_hours`, `maintenance_threshold_hours`, `next_maintenance_date`. |

### 4.3. Inherited Odoo View Extensions (`views/erp_inherit_views.xml`)

| Screen ID | Base View / Model | Location | Fields & Validation Notes |
| :--- | :--- | :--- | :--- |
| `view_partner_form_steam_erp` | `base.view_partner_form` (`res.partner`) | Tab `STEAM ERP` | `is_student`, `student_code` (unique), `parent_name`, `parent_phone`, `current_tuition_debt`, `credit_limit` (default `5,000,000.0`), `is_vendor`, `tax_code`. |
| `view_order_form_steam_erp` | `sale.view_order_form` (`sale.order`) | Tab `OMS & E-Invoice` | `classroom_id`, `erp_enrollment_state`, `erp_amount_paid`, `idempotency_key` (RO, unique), `approval_request_id` (RO), `einvoice_template` (RO), `einvoice_number` (RO), `einvoice_lookup_code` (RO), `einvoice_xml_path` (RO). |
| `view_employee_form_steam_erp` | `hr.view_employee_form` (`hr.employee`) | Tab `STEAM HRM & Telegram` | `employee_code` (unique), `telegram_user_id` (unique), `job_role` (`INSTRUCTOR`/`STAFF`/`MANAGER`), `employment_status` (`ACTIVE`/`OFFBOARDING`/`OFFBOARDED` — guarded by `BR-03` Part 2). |
| `view_attendance_form_steam_erp` | `hr_attendance.hr_attendance_view_form` (`hr.attendance`) | After `check_out` | `classroom_id`, `session_code` (unique), `source` (`LMS_AUTO_SYNC`/`MANUAL`). |
| `view_purchase_order_form_steam_erp` | `purchase.purchase_order_form` (`purchase.order`) | Tab `3-Way AP Reconciliation` | `ap_reconciliation_status`, `reconciliation_id` (RO), `supplier_invoice_number` (RO), `approval_request_id` (RO), `reconciliation_audit_hash` (RO), `reconciliation_discrepancies` (RO). |

### 4.4. Field Validation Rules (UI & API)

| Field | Validation Rule | Error Behavior |
| :--- | :--- | :--- |
| `tuition_fee`, `paid_amount` | Must be valid numeric (`not None`, `not bool`), `>= 0`. | HTTP `400 ERR_VALIDATION_FAILED` with `errors[].field`. |
| `amount` (payment webhook) | Must be valid numeric (`not None`, `not bool`), `> 0`. | HTTP `400 ERR_VALIDATION_FAILED` (API) / HTTP `422 ERR_PAYMENT_FAILED` (model). |
| `decision` (approval) | Enum strictly in `('APPROVED', 'REJECTED')`. | HTTP `400 ERR_VALIDATION_FAILED`. |
| `approval_type` | Enum strictly in `('TUITION_CREDIT_LIMIT', 'PURCHASE_ORDER')`. | HTTP `400 ERR_INVALID_APPROVAL_TYPE`. |
| `employment_status = 'OFFBOARDED'` | Zero assigned `ams.asset` in state not in `('AVAILABLE', 'RETIRED')`. | Odoo `ValidationError` prefixed `ERR_UNRETURNED_ASSETS` with QR hashes. |
| `lms.session` completion | `state != 'COMPLETED'`, `instructor_checked_in == True`, marked ratio `>= 0.80`. | Odoo `ValidationError` (`BR03_CHECKIN_REQUIRED` / `BR03_ATTENDANCE_THRESHOLD` / `SESSION_ALREADY_COMPLETED`). |
