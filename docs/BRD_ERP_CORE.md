# Business Requirements Document (BRD) — Core ERP (`steam_erp_core`)

**Document ID:** `BRD-ERP-CORE-001`  
**Module:** `addons/steam_erp_core` (Odoo 17 Community)  
**Target Database:** `odoo_steam_core` (PostgreSQL 15)  
**Owner Role:** Technical Business Analyst (BA × DEV × TEST)

---

## 1. Executive Summary & Business Problem

A multi-branch STEAM Education Center operates across **Admissions/Sales (OMS)**, **Academic Operations (LMS)**, **Hardware & Robotics Kit Inventory (AMS)**, **Instructor Timekeeping & Offboarding (HRM)**, and **Supplier Procurement / Accounts Payable (AP)**. Prior to `steam_erp_core`, branch teams relied on disconnected spreadsheets and manual chat approvals, resulting in four critical operational risks:

1. **Tuition Credit Leakage:** Admission staff confirmed enrollments manually without checking existing student debt against the `5,000,000 VND` credit limit, causing unapproved bad debt.
2. **Double-Booked Robotics Kits:** Classroom seats were confirmed without checking physical kit availability or schedule slot collisions in the branch, leading to shortages during live classes.
3. **Attendance & Payroll Discrepancies:** Instructors forgot to mark attendance before closing sessions, while HR manually re-keyed teaching hours into payroll and offboarded staff who still held unreturned company laptops/robotics kits.
4. **Unverified Warehouse Assets & AP Bills:** Received procurement kits (`stock.picking`) were manually labeled without immutable QR hashes, and finance lacked automated PO/GRN visibility for 3-way AP matching.

`steam_erp_core` resolves these gaps by establishing **Odoo 17** as the single transactional **System of Record**, enforcing hard business rules (`BR-01`, `BR-02`, `BR-03`, `FR-AMS-01`) at both UI and REST API boundaries.

---

## 2. Scope & Boundaries

### 2.1. In-Scope (`project-1-odoo-core`)

| Domain | Odoo Models | Core Capabilities |
| :--- | :--- | :--- |
| **OMS (Order Management)** | `sale.order`, `res.partner` | Idempotent enrollment ingestion, BR-01 tuition credit guard, idempotent payment webhook, E-Invoice trigger when `PAID_FULL`. |
| **LMS (Learning Management)** | `lms.classroom`, `lms.session`, `lms.session.attendance`, `slide.channel.partner` | Classroom capacity & seat decrement, session attendance tracking, >= 80% completion gate, automatic eLearning unlock for `PRESENT` students. |
| **AMS (Asset Management)** | `ams.asset`, `stock.picking` | FR-AMS-01 auto QR asset creation on GRN validate, BR-02 schedule-aware asset reservation & shortage alert, FR-AMS-03 daily maintenance & monthly straight-line depreciation crons. |
| **HRM (Human Resources)** | `hr.employee`, `hr.attendance` | Telegram instructor check-in & asset custody assignment, BR-03 Part 1 auto-sync `hr.attendance` (`LMS_AUTO_SYNC`), BR-03 Part 2 offboarding asset guard (`ERR_UNRETURNED_ASSETS`). |
| **Procurement & AP Bridge** | `purchase.order`, `stock.picking` | Remote Telegram PO approval callback, `GET /api/v1/erp/procurement/po-grn-summary/<po_number>` feed, `POST /api/v1/erp/procurement/reconciliation-callback` status update. |

### 2.2. Out-of-Scope (Delegated to Sibling Microservices)

- Public Landing Page UI, Zalo/Telegram Bot conversational UX, and VietQR webhook signature termination (handled by `omnichannel-hub`).
- Vietnamese XML E-Invoice signing & tax authority submission (handled by `einvoice-gateway`).
- Automated 3-way PDF/XML invoice parsing and immutable audit ledger storage (handled by `ap-reconciliation`).

---

## 3. Stakeholders & RBAC Personas

| Role / Group ID | Persona | Primary Responsibilities |
| :--- | :--- | :--- |
| `group_steam_erp_admission` | Admission Staff | Manages student/parent profiles, updates classroom seat details, tracks enrollment credit & payment status. |
| `group_steam_erp_instructor` | Instructor | Checks in via Telegram, marks student attendance in `lms.session`, completes teaching sessions (`BR-03`). |
| `group_steam_erp_warehouse` | Warehouse & Asset Staff | Validates incoming PO GRNs (`FR-AMS-01`), manages `ams.asset` QR codes, maintenance, and asset custody. |
| `group_steam_erp_accountant` | Chief Accountant | Audits tuition debt, `ams.asset` straight-line depreciation, E-Invoice metadata, and 3-way AP reconciliation status. |
| `group_steam_erp_manager` | Branch Manager | Inherits all 4 domain roles; approves/rejects over-limit enrollments (`TUITION_CREDIT_LIMIT`) and `PURCHASE_ORDER` requests via Telegram. |
| `base.group_user` | Internal User (Baseline) | Least-privilege read-only access (`1,0,0,0`) to custom LMS/AMS models. |

---

## 4. End-to-End Process Architecture

```mermaid
flowchart LR
    HUB["Omnichannel Hub (NestJS)"] -->|"POST /enrollments"| OMS["OMS: sale.order & res.partner"]
    OMS -->|"BR-01 Debt <= 5M VND"| LMS["LMS: lms.classroom & lms.session"]
    OMS -->|"BR-01 Debt > 5M VND"| BPM["BPM: PENDING_APPROVAL (Telegram)"]
    BPM -->|"POST /approvals/decision APPROVED"| LMS
    LMS -->|"BR-02 Seat & Schedule Check"| AMS["AMS: ams.asset (RESERVED)"]
    AMS -->|"No Available Kit"| ALERT["POST /hub/notifications/asset-maintenance"]
    HUB -->|"POST /hrm/instructor-checkin"| SES["LMS Session (IN_PROGRESS) & Asset (ASSIGNED)"]
    SES -->|"BR-03 Part 1 (>=80% Marked)"| ELEARN["Unlock slide.channel.partner & Sync hr.attendance"]
    PO["PO GRN Validate (stock.picking)"] -->|"FR-AMS-01"| AMS
    OMS -->|"PAID_FULL"| EINV["C# E-Invoice Gateway"]
    AP["Java AP Engine"] <-->|"GET po-grn-summary / POST callback"| PO
```

---

## 5. Functional Requirements

| Req ID | Module | Requirement Description | Source Artifact |
| :--- | :--- | :--- | :--- |
| `FR-OMS-01` | OMS | Ingest enrollment orders idempotently via `POST /api/v1/erp/oms/enrollments` using `idempotency_key` (body or `X-Idempotency-Key` header). Upsert `res.partner` by `phone`/`email` and assign sequential `STU-XXXX`. | `controllers/erp_api.py`, `models/res_partner.py` |
| `FR-OMS-02` | OMS | Enforce `BR-01` credit limit check on enrollment confirmation; return HTTP `202` (`PENDING_CREDIT_APPROVAL`) when exceeded, or HTTP `201` (`ENROLLMENT_CONFIRMED`) when approved. | `models/sale_order.py` |
| `FR-OMS-03` | OMS | Record partial or full tuition payments idempotently via `POST /api/v1/erp/oms/payments/webhook` using `processed_payment_keys`; when `erp_amount_paid >= amount_total`, set `PAID_FULL` and trigger `POST /api/v1/einvoice/tuition/issue`. | `models/sale_order.py`, `controllers/erp_api.py` |
| `FR-BPM-01` | BPM | Process remote Telegram approval callbacks via `POST /api/v1/erp/bpm/approvals/decision` for `TUITION_CREDIT_LIMIT` and `PURCHASE_ORDER` (`APPROVED`/`REJECTED`), guaranteeing idempotency on repeated clicks. | `controllers/erp_api.py`, `models/sale_order.py`, `models/purchase_order.py` |
| `FR-LMS-01` | LMS | Manage `lms.classroom` capacity (`max_capacity`, `available_seats`), schedule slots (`schedule_slot`), enrolled `student_ids`, and `lms.session` attendance lines (`UNMARKED`, `PRESENT`, `ABSENT`, `EXCUSED`). | `models/lms_classroom.py` |
| `FR-LMS-02` | LMS | On session completion (`action_complete_session_and_attendance`), automatically create `slide.channel.partner` enrollments and set `content_unlocked = True` exclusively for `PRESENT` students. | `models/lms_classroom.py` |
| `FR-AMS-01` | AMS | Override `stock.picking.button_validate()` for incoming PO receipts (`picking_type_code == 'incoming'`, `state == 'done'`) to generate 1 `ams.asset` per received unit with unique `asset_code`, 64-char SHA-256 `qr_hash`, and base64 PNG `qr_code_image`. | `models/purchase_order.py`, `models/ams_asset.py` |
| `FR-AMS-02` | AMS | Enforce `BR-02` schedule-aware asset reservation upon classroom enrollment confirmation and emit `ASSET_SHORTAGE` notifications to `omnichannel-hub` when no `AVAILABLE` asset exists in `branch_code`. | `models/ams_asset.py` |
| `FR-AMS-03` | AMS | Run daily cron `ir_cron_ams_maintenance_alerts` (`usage_hours >= maintenance_threshold_hours` or `next_maintenance_date <= today + 3 days`) and monthly cron `ir_cron_ams_monthly_depreciation` (`purchase_value / useful_life_months`, capped at `purchase_value`). | `data/cron_jobs.xml`, `models/ams_asset.py` |
| `FR-HRM-01` | HRM | Record instructor check-in via `POST /api/v1/erp/hrm/instructor-checkin` (lookup by `employee_code` or `telegram_user_id`), transitioning session & classroom to `IN_PROGRESS` and assigning reserved classroom assets (`ASSIGNED`) to `custodian_employee_id`. | `controllers/erp_api.py` |
| `FR-HRM-02` | HRM | On LMS session completion, auto-create `hr.attendance` with `source = 'LMS_AUTO_SYNC'` and unique `session_code`, increment asset `usage_hours`, and release/reset asset custody. | `models/lms_classroom.py`, `models/hr_attendance.py` |
| `FR-HRM-03` | HRM | Enforce `BR-03` Part 2 on `hr.employee.write()`, blocking transition to `OFFBOARDED` with `ERR_UNRETURNED_ASSETS` if the employee still holds any `ams.asset` where `state not in ('AVAILABLE', 'RETIRED')`. | `models/hr_employee.py` |
| `FR-AP-01` | AP | Expose PO lines and incoming GRN received quantities via `GET /api/v1/erp/procurement/po-grn-summary/<po_number>` for 3-way AP matching. | `controllers/erp_api.py` |
| `FR-AP-02` | AP | Receive 3-way matching outcomes via `POST /api/v1/erp/procurement/reconciliation-callback`, updating `ap_reconciliation_status` (`NOT_MATCHED`, `MATCHED`, `DISCREPANCY`, `READY_TO_PAY`), audit hash, discrepancies, and chatter. | `controllers/erp_api.py`, `models/purchase_order.py` |

---

## 6. Core Business Rules Specification

### 6.1. `BR-01`: Tuition Credit Limit Guard (`sale.order`)

- **Formula:** `total_debt = partner.current_tuition_debt + max(tuition_fee - paid_amount, 0.0)`
- **Default Threshold:** `credit_limit = 5,000,000.0 VND` (configurable per `res.partner`; fallback `5,000,000.0` if `<= 0`).
- **Decision Gate:**
  - If `total_debt <= credit_limit`: Update `current_tuition_debt = total_debt`, confirm `sale.order`, decrement `classroom.available_seats` by 1, add student to open session attendance lines, trigger `BR-02` asset reservation, and if `paid_amount >= tuition_fee > 0`, mark `PAID_FULL` and call E-Invoice Gateway.
  - If `total_debt > credit_limit`: Set `erp_enrollment_state = 'PENDING_APPROVAL'`, generate `approval_request_id` (`APR-YYYY-XXXX`), hold seats/assets unreserved until Branch Manager submits `APPROVED` via `POST /api/v1/erp/bpm/approvals/decision`.

### 6.2. `BR-02`: Schedule-Aware Classroom Asset Reservation (`ams.asset`)

- Search `ams.asset` where `branch_code == classroom.branch_code` and `state == 'AVAILABLE'`.
- Prioritize `ROBOTICS_KIT` before `LAPTOP` / `PROJECTOR`.
- Verify no `schedule_slot` conflict with `reserved_classroom_id`.
- Transition selected asset to `state = 'RESERVED'`, `reserved_classroom_id = classroom.id`.
- If none found, send `POST {OMNICHANNEL_HUB_URL}/api/v1/hub/notifications/asset-maintenance` with `maintenance_type = 'ASSET_SHORTAGE'`.

### 6.3. `BR-03`: Session Completion & Offboarding Asset Guard

- **Part 1 (Session Completion):**
  1. `session.state` must not already be `COMPLETED`.
  2. `session.instructor_checked_in` must be `True`.
  3. If `total_students > 0`, `(marked_count / total_students) >= 0.80` (where `status != 'UNMARKED'`).
  4. Unlocks `slide.channel.partner` for `PRESENT` students, creates `hr.attendance` (`LMS_AUTO_SYNC`), increments `usage_hours`, and releases/resets classroom assets.
- **Part 2 (Offboarding Guard):**
  1. Intercepts `hr.employee.write({'employment_status': 'OFFBOARDED'})`.
  2. Queries `ams.asset` with `custodian_employee_id = emp.id` and `state not in ('AVAILABLE', 'RETIRED')`.
  3. Raises `ValidationError` prefixed with `ERR_UNRETURNED_ASSETS` listing every unreturned `asset_code` and `qr_hash`.

### 6.4. `FR-AMS-01`: Automated QR Asset Generation on GRN Validation

- Triggered inside `stock.picking.button_validate()` when `state == 'done'`, `picking_type_code == 'incoming'`, and `purchase_id` is set.
- Guarded against duplicate execution per `picking_id`.
- Infers `category` (`LAPTOP` if `'LAP'` in code/name, `PROJECTOR` if `'PRJ'`/`'PROJ'`, else `ROBOTICS_KIT`), generates unique `AST-{PO}-{CODE}-{SEQ:03d}` code, 64-char SHA-256 `qr_hash`, and base64 PNG `qr_code_image`.

---

## 7. Non-Functional & Security Requirements

| Category | Requirement | Implementation Reference |
| :--- | :--- | :--- |
| **API Contract** | All REST JSON payloads use `snake_case` keys and Envelope Pattern (`success`, `code`, `message`, `data`/`errors`, `timestamp` UTC ISO-8601 `Z`). | `controllers/erp_api.py`, `models/erp_utils.py` |
| **Service Auth** | Constant-time verification (`hmac.compare_digest`) of `X-Internal-Api-Key` against `INTERNAL_SERVICE_SECRET` / `ODOO_API_KEY` env vars. | `controllers/erp_api.py`, `models/erp_utils.py` |
| **Idempotency** | Enrollment (`sale.order.idempotency_key` SQL `UNIQUE`), Payment (`processed_payment_keys`), Approval (`process_remote_approval`), GRN (`picking_id` guard), Attendance (`hr.attendance.session_code` SQL `UNIQUE`). | `models/sale_order.py`, `models/purchase_order.py`, `models/hr_attendance.py` |
| **Secrets Hygiene** | Zero hardcoded DB passwords or API keys in `odoo.conf` or Python source; injected via `.env` / Docker environment variables (`HOST`, `PORT`, `USER`, `PASSWORD`). | `odoo.conf`, `docker-compose.yml`, `.env.example` |
| **Auditability** | `mail.thread` chatter logging on `lms.classroom`, `lms.session`, `ams.asset`, `sale.order`, `purchase.order`. | `models/*.py` |
