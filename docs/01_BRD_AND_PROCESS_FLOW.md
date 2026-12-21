# 01 — Business Requirements Document (BRD) & Process Flow

**Document ID:** `BRD-ERP-CORE-001`  
**Module:** `addons/steam_erp_core` (Odoo 17 Community / PostgreSQL 15)  
**Target Database:** `odoo_steam_core`  
**Owner Role:** Technical Business Analyst (BA × DEV × TEST)  
**Artifact Type:** `[BA Document]`  
**Related Docs:** [02_USER_STORIES_AND_AC.md](./02_USER_STORIES_AND_AC.md) | [03_API_DATA_AND_ERROR_SPEC.md](./03_API_DATA_AND_ERROR_SPEC.md) | [04_RTM.csv](./04_RTM.csv) | [05_TEST_CASES.csv](./05_TEST_CASES.csv) | [06_UAT_AND_DEFECT_LOG.md](./06_UAT_AND_DEFECT_LOG.md)

---

## 1. Problem Statement & Executive Summary

A multi-branch STEAM Education Center operates across five tightly coupled operational domains: **Admissions & Sales (OMS)**, **Academic & eLearning Operations (LMS)**, **Hardware & Robotics Kit Lifecycle (AMS)**, **Instructor Timekeeping & Offboarding (HRM)**, and **Supplier Procurement / Accounts Payable (AP)**.

Prior to `steam_erp_core`, branch staff relied on fragmented spreadsheets, verbal checks, and manual chat approvals. This created four quantifiable operational and financial leakages:

1. **Uncontrolled Tuition Credit Risk:** Admissions confirmed student enrollments manually without evaluating accumulated student debt against the `5,000,000 VND` credit threshold, creating unapproved bad debt.
2. **Equipment Double-Booking & Stockouts:** Classroom seats were sold without verifying branch Robotics Kit availability or `schedule_slot` collisions, causing live-class shortages.
3. **Attendance, Payroll & Asset Loss:** Instructors skipped attendance marking before closing sessions, HR re-keyed teaching hours manually, and departing staff could be marked `OFFBOARDED` while still holding assigned laptops or Robotics Kits.
4. **Manual Warehouse Tagging & AP Blind Spots:** Received procurement goods (`stock.picking`) lacked automated SHA-256 QR tracking, and Finance lacked structured PO/GRN feeds for 3-way Accounts Payable reconciliation.

**Solution:** Establish **Odoo 17 Community (`addons/steam_erp_core`)** as the single transactional **System of Record**, enforcing hard automated business gates (`BR-01`, `BR-02`, `BR-03`, `FR-AMS-01`), idempotent `snake_case` REST APIs, and 5-group least-privilege RBAC across both UI and inter-service integration boundaries.

---

## 2. Business Objectives & KPIs

| Objective ID | Business Objective | Baseline (As-Is) | Target / Actual (To-Be) | Control Mechanism |
| :--- | :--- | :--- | :--- | :--- |
| **`BO-01`** | Eliminate unapproved over-limit tuition debt (`> 5,000,000 VND`) | Manual checking; inconsistent enforcement | **0%** silently confirmed (`HTTP 202 PENDING_APPROVAL`) | `BR-01` in `sale_order.py` |
| **`BO-02`** | Prevent duplicate orders, payments, and double seat decrements on retry | Manual reconciliation on network/chat retries | **0** duplicate SOs, payments, or approvals | SQL `UNIQUE(idempotency_key)`, `processed_payment_keys`, terminal-state short-circuit |
| **`BO-03`** | Guarantee classroom hardware availability & early shortage visibility | Unverified bookings; live-class surprises | Automated branch-aware `ROBOTICS_KIT` lock + `ASSET_SHORTAGE` alert | `BR-02` in `ams_asset.py` |
| **`BO-04`** | Enforce academic attendance integrity & eliminate manual payroll re-entry | Frequent blank rosters; manual timesheets | **Blocked** below `80%` marked or without check-in; auto-synced `LMS_AUTO_SYNC` | `BR-03` Part 1 in `lms_classroom.py` |
| **`BO-05`** | Eliminate unreturned asset loss on staff offboarding | Offline IT/warehouse checklist gaps | **Blocked** with `ERR_UNRETURNED_ASSETS` + QR hash list | `BR-03` Part 2 in `hr_employee.py` |
| **`BO-06`** | Automate QR tagging on GRN receipt & enable 3-way AP discrepancy testing | Manual labeling; only full-receipt samples | **1 `ams.asset` + SHA-256 QR per GRN unit**; `10/10` & `8/10` PO feeds | `FR-AMS-01` (`purchase_order.py`), `seed_data.xml` |
| **`BO-07`** | Eliminate hardcoded DB/API secrets in source control | Static password in `odoo.conf` | **0** hardcoded secrets (runtime env injection + constant-time auth) | `odoo.conf`, `erp_utils.py` (`BUG-008`) |

---

## 3. Scope & Boundaries

### 3.1. In-Scope (`project-1-odoo-core`)

| Domain | Odoo Models | Core Capabilities |
| :--- | :--- | :--- |
| **OMS (Order Management)** | `sale.order`, `res.partner` | Idempotent enrollment ingestion, `STU-XXXX` upsert, `BR-01` tuition credit guard, idempotent payment webhook, E-Invoice trigger when `PAID_FULL`. |
| **BPM (Approval Bridge)** | `sale.order`, `purchase.order` | Remote Telegram manager approval callback (`TUITION_CREDIT_LIMIT` and `PURCHASE_ORDER`), idempotent `APPROVED`/`REJECTED` handling. |
| **LMS (Learning Management)** | `lms.classroom`, `lms.session`, `lms.session.attendance`, `slide.channel.partner` | Classroom capacity & seat decrement, session attendance roster (`UNMARKED`/`PRESENT`/`ABSENT`/`EXCUSED`), `>= 80%` completion gate, automatic eLearning unlock for `PRESENT` students. |
| **AMS (Asset Management)** | `ams.asset`, `stock.picking` | `FR-AMS-01` auto SHA-256 QR asset creation on incoming PO GRN validation, `BR-02` schedule-aware asset reservation & shortage alert, `FR-AMS-03` daily maintenance & monthly straight-line depreciation crons. |
| **HRM (Human Resources)** | `hr.employee`, `hr.attendance` | Telegram instructor check-in & asset custody assignment, `BR-03` Part 1 auto-sync `hr.attendance` (`LMS_AUTO_SYNC`), `BR-03` Part 2 offboarding asset guard (`ERR_UNRETURNED_ASSETS`). |
| **Procurement & AP Bridge** | `purchase.order`, `stock.picking` | `GET /api/v1/erp/procurement/po-grn-summary/<po_number>` feed (`PO-2026-0031`, `PO-2026-0032`), `POST /api/v1/erp/procurement/reconciliation-callback` status/hash/chatter persistence. |

### 3.2. Out-of-Scope (Delegated to Sibling Services)

- Public Landing Page UI, Zalo/Telegram Bot conversational UX, and VietQR webhook signature termination (delegated to `omnichannel-hub`).
- Vietnamese XML E-Invoice digital signing and tax authority submission (delegated to `einvoice-gateway`).
- Automated PDF/XML supplier invoice parsing, 3-way tolerance engine (`BigDecimal 0.5%`), and append-only audit ledger storage (delegated to `ap-reconciliation`).

---

## 4. Stakeholders & RACI Matrix

| Role / Group ID | Persona | Enrollment (`BR-01`) | Remote Approval | LMS Session (`BR-03` P1) | GRN & Asset (`FR-AMS-01` / `BR-02`) | Offboarding (`BR-03` P2) | 3-Way AP & Depreciation |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `group_steam_erp_admission` | Admission Staff | **R** | I | I | I | — | — |
| `group_steam_erp_instructor` | Instructor | I | — | **R** | I | C | — |
| `group_steam_erp_warehouse` | Warehouse & Asset Staff | — | — | I | **R** | **C** | I |
| `group_steam_erp_accountant` | Chief Accountant | **C** | I | — | I | I | **R** |
| `group_steam_erp_manager` | Branch Manager *(implies all 4)* | **A** | **A / R** | **A** | **A** | **A / R** | **A** |
| `base.group_user` | Internal User (Baseline) | I *(RO)* | — | I *(RO)* | I *(RO)* | — | — |

*(Legend: **R** = Responsible, **A** = Accountable, **C** = Consulted, **I** = Informed, RO = Read-Only `1,0,0,0`)*

---

## 5. As-Is vs To-Be Process Flow

### 5.1. As-Is Process (Manual & Fragmented)

```mermaid
flowchart LR
    A1["Lead arrives via Zalo/Phone"] --> A2["Admission logs in spreadsheet"]
    A2 --> A3["Manual chat check for debt"]
    A3 --> A4["Manual seat count & kit guess"]
    A4 --> A5["Paper/blank attendance sheet"]
    A5 --> A6["Manual HR payroll re-keying"]
    A6 --> A7["Unchecked staff offboarding"]
```

### 5.2. To-Be End-to-End Automated Process (`steam_erp_core`)

```mermaid
flowchart TD
    S0["POST /api/v1/erp/oms/enrollments"] --> D1{"idempotency_key exists?"}
    D1 -- "Yes" --> R_OLD["Return HTTP 200 Existing State"]
    D1 -- "No" --> C1["Evaluate BR-01: current_debt + unpaid_fee"]
    C1 --> D2{"total_debt > credit_limit (5M VND)?"}
    D2 -- "Yes" --> P_APP["Set PENDING_APPROVAL (HTTP 202)"]
    P_APP --> D3{"Manager Telegram Decision == APPROVED?"}
    D3 -- "No (REJECTED)" --> CANC["Set CANCELLED; seats untouched"]
    D3 -- "Yes (APPROVED)" --> CONF["Confirm SO, decrement seat, seed roster"]
    D2 -- "No" --> CONF
    CONF --> D4{"BR-02: AVAILABLE branch kit (no slot conflict)?"}
    D4 -- "Yes" --> RES["Reserve ROBOTICS_KIT (RESERVED)"]
    D4 -- "No" --> ALT["Dispatch ASSET_SHORTAGE to Omnichannel Hub"]
    RES --> CHK["Instructor /checkin -> IN_PROGRESS, Asset ASSIGNED"]
    ALT --> CHK
    CHK --> D5{"BR-03 P1: Checked in?"}
    D5 -- "No" --> ERR1["Raise ValidationError (Check-in required)"]
    D5 -- "Yes" --> D6{"Marked attendance >= 80%?"}
    D6 -- "No" --> ERR2["Raise ValidationError (>= 80% required)"]
    D6 -- "Yes" --> SYNC["Unlock eLearning (PRESENT), Sync hr.attendance, Release assets"]
```

### 5.3. GRN QR Generation (`FR-AMS-01`) & Offboarding Guard (`BR-03` Part 2)

```mermaid
flowchart TD
    G1["stock.picking.button_validate()"] --> GD1{"Incoming PO picking & state == done?"}
    GD1 -- "No" --> G_SKIP["Skip QR generation"]
    GD1 -- "Yes" --> GD2{"Assets already exist for picking_id?"}
    GD2 -- "Yes" --> G_IDEMP["Idempotent skip (zero duplicates)"]
    GD2 -- "No" --> G_NEW["Create 1 ams.asset/unit + 64-char SHA-256 qr_hash"]

    O1["hr.employee.write(OFFBOARDED)"] --> OD1{"Holds asset not in (AVAILABLE, RETIRED)?"}
    OD1 -- "Yes" --> O_BLK["Raise ERR_UNRETURNED_ASSETS with QR hashes"]
    OD1 -- "No" --> O_OK["Allow OFFBOARDED transition"]
```

---

## 6. Functional Requirements Summary

| Req ID | Module | Requirement Summary | Code Anchor |
| :--- | :--- | :--- | :--- |
| `FR-OMS-01` | OMS | Ingest enrollment orders idempotently (`idempotency_key` / `X-Idempotency-Key`), validate numeric fields, upsert `res.partner` with sequential `STU-XXXX`. | `controllers/erp_api.py`, `models/res_partner.py` |
| `FR-OMS-02` | OMS | Enforce `BR-01` tuition credit limit (`5,000,000 VND`); return HTTP `201` (`ENROLLMENT_CONFIRMED`) or HTTP `202` (`PENDING_CREDIT_APPROVAL`). | `models/sale_order.py` |
| `FR-OMS-03` | OMS | Record payments idempotently via `processed_payment_keys`; set `PAID_FULL` and trigger `POST /api/v1/einvoice/tuition/issue` when paid in full. | `models/sale_order.py`, `controllers/erp_api.py` |
| `FR-BPM-01` | BPM | Process remote Telegram approval callbacks (`TUITION_CREDIT_LIMIT` / `PURCHASE_ORDER`, `APPROVED`/`REJECTED`) idempotently. | `controllers/erp_api.py`, `models/sale_order.py`, `models/purchase_order.py` |
| `FR-LMS-01` | LMS | Manage `lms.classroom` capacity (`max_capacity`, `available_seats`), schedule slots, student roster, and open session attendance lines. | `models/lms_classroom.py` |
| `FR-LMS-02` | LMS | Enforce `BR-03` Part 1 completion gate (`check-in` + `>= 80%` marked) and unlock `slide.channel.partner` exclusively for `PRESENT` students. | `models/lms_classroom.py` |
| `FR-AMS-01` | AMS | Override `stock.picking.button_validate()` to auto-create 1 QR-tagged `ams.asset` per received unit (`AST-{PO}-{CODE}-{SEQ}` + SHA-256 `qr_hash`, idempotent per `picking_id`). | `models/purchase_order.py`, `models/ams_asset.py` |
| `FR-AMS-02` | AMS | Enforce `BR-02` schedule-aware branch asset reservation prioritizing `ROBOTICS_KIT`; emit `ASSET_SHORTAGE` alert when unavailable. | `models/ams_asset.py` |
| `FR-AMS-03` | AMS | Run daily cron `ir_cron_ams_maintenance_alerts` (`>= 100h` or `<= today + 3d`) and monthly cron `ir_cron_ams_monthly_depreciation` (capped at `purchase_value`). | `data/cron_jobs.xml`, `models/ams_asset.py` |
| `FR-HRM-01` | HRM | Record instructor Telegram check-in (`employee_code` or `telegram_user_id`), set session/classroom `IN_PROGRESS`, assign reserved assets to custodian. | `controllers/erp_api.py` |
| `FR-HRM-02` | HRM | Auto-create unique `hr.attendance` (`source='LMS_AUTO_SYNC'`, `UNIQUE(session_code)`), increment `usage_hours`, and release/reset classroom assets. | `models/lms_classroom.py`, `models/hr_attendance.py` |
| `FR-HRM-03` | HRM | Enforce `BR-03` Part 2 on `hr.employee.write()`, blocking `OFFBOARDED` with `ERR_UNRETURNED_ASSETS` if unreturned assets remain assigned. | `models/hr_employee.py` |
| `FR-AP-01` | AP | Expose PO lines and incoming GRN quantities (`PO-2026-0031`, `PO-2026-0032`) via `GET /api/v1/erp/procurement/po-grn-summary/<po_number>`. | `controllers/erp_api.py` |
| `FR-AP-02` | AP | Receive 3-way AP matching callback (`NOT_MATCHED`, `MATCHED`, `DISCREPANCY`, `READY_TO_PAY`), persist audit hash, discrepancies, and chatter. | `controllers/erp_api.py`, `models/purchase_order.py` |

---

## 7. Core Business Rules Catalog

### 7.1. `BR-01` — Tuition Credit Limit Guard (`sale.order`)
- **Formula:** `total_debt = (partner.current_tuition_debt or 0.0) + max(tuition_fee - paid_amount, 0.0)`
- **Default Threshold:** `credit_limit = 5,000,000.0 VND` (fallback to `5,000,000.0` if `partner.credit_limit <= 0`).
- **Rule:**
  - `total_debt <= credit_limit`: Update `current_tuition_debt`, confirm `sale.order`, decrement `classroom.available_seats` by `1`, enroll student into open session attendance lines, invoke `BR-02`. If `tuition_fee > 0` and `paid_amount >= tuition_fee`, set `PAID_FULL` and trigger E-Invoice Gateway.
  - `total_debt > credit_limit`: Set `erp_enrollment_state = 'PENDING_APPROVAL'`, generate `approval_request_id` (`APR-YYYY-XXXX`), hold seats/assets unreserved until Branch Manager submits `APPROVED`.

### 7.2. `BR-02` — Schedule-Aware Classroom Asset Reservation (`ams.asset`)
- Query `ams.asset` matching `branch_code == classroom.branch_code` and `state == 'AVAILABLE'`.
- Prioritize `ROBOTICS_KIT` ahead of `LAPTOP` and `PROJECTOR`.
- Skip any candidate whose `reserved_classroom_id.schedule_slot` equals `classroom.schedule_slot`.
- Transition selected asset to `state = 'RESERVED'`, `reserved_classroom_id = classroom.id`.
- If none available, emit `POST {OMNICHANNEL_HUB_URL}/api/v1/hub/notifications/asset-maintenance` with `maintenance_type = 'ASSET_SHORTAGE'` without blocking enrollment confirmation.

### 7.3. `BR-03` — Session Completion Gate & Offboarding Asset Guard
- **Part 1 (`lms.session.action_complete_session_and_attendance`):**
  1. Reject already-`COMPLETED` sessions.
  2. Require `instructor_checked_in == True`.
  3. If `total_students > 0`, require `(marked_count / total_students) >= 0.80` (`status != 'UNMARKED'`).
  4. Unlock `slide.channel.partner` (`content_unlocked = True`) exclusively for `PRESENT` students.
  5. Create `hr.attendance` (`source = 'LMS_AUTO_SYNC'`, `UNIQUE(session_code)`).
  6. Increment `usage_hours` on classroom assets; if no other open sessions remain, reset to `AVAILABLE` and clear classroom & custodian; otherwise reset `ASSIGNED` to `RESERVED` and clear custodian.
- **Part 2 (`hr.employee.write`):**
  1. Intercept updates setting `employment_status = 'OFFBOARDED'`.
  2. Query `ams.asset` where `custodian_employee_id == emp.id` and `state not in ('AVAILABLE', 'RETIRED')`.
  3. Block with `ValidationError` prefixed `ERR_UNRETURNED_ASSETS` listing every unreturned `asset_code` and `qr_hash`.

### 7.4. `FR-AMS-01` — Idempotent Auto-Generation of QR Assets on GRN Validation
- Triggered inside `stock.picking.button_validate()` when `state == 'done'`, `picking_type_code == 'incoming'`, and `purchase_id` is set.
- Guarded against duplicate creation per `picking_id`.
- Infers category: `'LAP'` → `LAPTOP`, `'PRJ'` / `'PROJ'` → `PROJECTOR`, else `ROBOTICS_KIT`.
- Generates unique `AST-{PO}-{CODE}-{SEQ:03d}` code, 64-char SHA-256 `qr_hash`, and base64 PNG `qr_code_image` (when `qrcode` library is available).

---

## 8. Non-Functional & Security Requirements (NFRs)

| NFR ID | Category | Requirement | Implementation Reference |
| :--- | :--- | :--- | :--- |
| `NFR-SEC-01` | API Contract | All REST JSON payloads use `snake_case` keys and Envelope Pattern (`success`, `code`, `message`, `data`/`errors`, `timestamp` UTC ISO-8601 `Z`). Health endpoint `/api/v1/erp/health` is public. | `controllers/erp_api.py`, `models/erp_utils.py` |
| `NFR-SEC-02` | Auth & Secrets | Constant-time `X-Internal-Api-Key` verification (`hmac.compare_digest`) against `INTERNAL_SERVICE_SECRET` / `ODOO_API_KEY`. Zero hardcoded DB passwords or API keys in `odoo.conf` or Python source. | `controllers/erp_api.py`, `models/erp_utils.py`, `odoo.conf`, `docker-compose.yml` |
| `NFR-SEC-03` | RBAC & Integrity | 5 custom RBAC groups (`admission`, `instructor`, `warehouse`, `accountant`, `manager`), security XML loaded strictly before `ir.model.access.csv`, and `base.group_user` restricted to read-only (`1,0,0,0`). | `security/steam_erp_security.xml`, `security/ir.model.access.csv`, `__manifest__.py` |
| `NFR-REL-01` | Idempotency | Duplicate-safe operations across enrollment (`UNIQUE(idempotency_key)`), payment (`processed_payment_keys`), remote approval (terminal-state short-circuit), GRN (`picking_id` guard), and attendance (`UNIQUE(session_code)`). | `models/sale_order.py`, `models/purchase_order.py`, `models/hr_attendance.py` |
| `NFR-AUD-01` | Auditability | `mail.thread` chatter logging on `lms.classroom`, `lms.session`, `ams.asset`, `sale.order`, and `purchase.order` plus AP reconciliation `audit_hash`. | `models/*.py` |
