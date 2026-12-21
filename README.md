# CV Experience #1 — Technical Business Analyst (Core ERP Implementation: OMS, LMS, AMS, HRM)

> **System of Record (`steam_erp_core`)** — Odoo 17 Community & PostgreSQL 15 core ERP module unifying Student Enrollment & Tuition Credit Control (**OMS**), Classroom & eLearning Operations (**LMS**), QR-Tagged Robotics Equipment Lifecycle (**AMS**), Instructor Check-in & Offboarding Guards (**HRM**), and **3-Way AP Procurement Bridge**.

---

## 1. Run Standalone Live Demo (Zero Docker / Zero Installs)

Experience every core business rule (`BR-01`, `BR-02`, `BR-03`, `FR-AMS-01`, 3-Way AP Bridge, and 5-Group RBAC) instantly using pure **Python 3 stdlib**:

```bash
python demo/run_demo.py
# Open http://localhost:8069 in your browser
```

- **Tab 1 — OMS & `BR-01` Credit Gate:** Exact `5,000,000 VND` vs `5,000,001 VND` presets, idempotent replay, Telegram Approve/Reject buttons, VietQR payment webhook & simulated E-Invoice trigger.
- **Tab 2 — LMS & `BR-03` Auto-Attendance / Offboarding:** Instructor `/checkin`, `79%` blocked vs `80%` pass (`LMS_AUTO_SYNC` + eLearning unlock), `ERR_UNRETURNED_ASSETS` offboarding block + Return Asset flow.
- **Tab 3 — AMS QR (`FR-AMS-01`) & `BR-02` Kit Lock:** Idempotent GRN validation (`PO-2026-0032` `WH/IN/00046` → 8 SHA-256 QR kits), straight-line depreciation cap (`BUG-012`), `PO-2026-0031`/`0032` AP feed.
- **Tab 4 — RBAC 5 Roles & Live JSON Envelope Inspector:** Real-time `snake_case` JSON request/response log, 5-group matrix, and Reset Demo button.

Demo sources: [`demo/run_demo.py`](./demo/run_demo.py) · [`demo/index.html`](./demo/index.html)

---

## 2. Business Problem & Solution

A multi-branch STEAM Education Center faced severe operational and financial leakage across fragmented spreadsheets and manual chat approvals:

- **Uncontrolled Tuition Credit Risk:** Admissions enrolled students manually without checking accumulated debt against the `5,000,000 VND` threshold.
- **Equipment Double-Booking & Stockouts:** Classroom seats were sold without verifying branch Robotics Kit availability or schedule slot collisions.
- **Attendance, Payroll & Asset Loss:** Instructors skipped attendance marking before closing sessions, HR re-entered teaching hours manually, and departing staff could be marked `OFFBOARDED` while holding assigned laptops or Robotics Kits.
- **Manual Warehouse Tagging & AP Blind Spots:** Received procurement goods (`stock.picking`) lacked automated QR tracking, and Finance lacked structured PO/GRN feeds for 3-way AP reconciliation.

**Solution:** Engineered [`addons/steam_erp_core`](./addons/steam_erp_core/__manifest__.py) on **Odoo 17** as a transactional System of Record enforcing automated business gates (`BR-01`, `BR-02`, `BR-03`, `FR-AMS-01`), idempotent REST APIs (`snake_case` Envelope Pattern), and 5-group least-privilege RBAC.

---

## 3. Core Business Rules (`BR-01`, `BR-02`, `BR-03`, `FR-AMS-01`)

```mermaid
flowchart LR
    OMS["OMS: sale.order & res.partner"] --> D1{"BR-01: Debt > 5M VND?"}
    D1 -- "No" --> LMS["LMS: lms.classroom & lms.session"]
    D1 -- "Yes" --> BPM["BPM: PENDING_APPROVAL (Telegram)"]
    BPM -->|"APPROVED Callback"| LMS
    LMS -->|"BR-02 Schedule-Aware Slot"| AMS["AMS: ams.asset (RESERVED)"]
    GRN["PO GRN Validate (stock.picking)"] -->|"FR-AMS-01 Auto SHA-256 QR"| AMS
    LMS -->|"BR-03 P1: Check-in + >=80% Marked"| HRM["HRM: hr.attendance (LMS_AUTO_SYNC) & eLearning Unlock"]
    EMP["HRM: Offboarding Guard"] -->|"BR-03 P2: Unreturned Asset"| BLOCK["Block OFFBOARDED (ERR_UNRETURNED_ASSETS)"]
```

| Rule ID | Domain | Enforced Logic & Thresholds | Implementation |
| :--- | :--- | :--- | :--- |
| **`BR-01`** | OMS (`sale.order`) | Evaluates `current_tuition_debt + max(tuition_fee - paid_amount, 0)` against `credit_limit` (default `5,000,000 VND`). Above limit queues `PENDING_APPROVAL` (HTTP `202`); within limit confirms (HTTP `201`), decrements `available_seats`, and triggers `BR-02`. | [`sale_order.py`](./addons/steam_erp_core/models/sale_order.py) |
| **`BR-02`** | AMS (`ams.asset`) | Searches `AVAILABLE` branch assets prioritizing `ROBOTICS_KIT`, verifies zero `schedule_slot` conflicts, transitions to `RESERVED`, or dispatches `ASSET_SHORTAGE` alert to `omnichannel-hub`. | [`ams_asset.py`](./addons/steam_erp_core/models/ams_asset.py) |
| **`BR-03`** | LMS & HRM | **Part 1:** Blocks session completion unless `instructor_checked_in == True` and `>= 80%` marked; unlocks `slide.channel.partner` for `PRESENT`, syncs `hr.attendance` (`LMS_AUTO_SYNC`), updates `usage_hours`. **Part 2:** Blocks `OFFBOARDED` (`ERR_UNRETURNED_ASSETS`) if custodian holds unreturned assets. | [`lms_classroom.py`](./addons/steam_erp_core/models/lms_classroom.py), [`hr_employee.py`](./addons/steam_erp_core/models/hr_employee.py) |
| **`FR-AMS-01`** | Warehouse / AMS | Overrides `stock.picking.button_validate()` on incoming PO receipts to auto-create 1 `ams.asset` per unit with unique `AST-{PO}-{CODE}-{SEQ}` code, 64-char SHA-256 `qr_hash`, and base64 PNG QR (idempotent per `picking_id`). | [`purchase_order.py`](./addons/steam_erp_core/models/purchase_order.py) |

Automated scheduled jobs in [`cron_jobs.xml`](./addons/steam_erp_core/data/cron_jobs.xml):
- **Daily (`ir_cron_ams_maintenance_alerts`):** Alerts when `usage_hours >= maintenance_threshold_hours` (`100h` default) or `next_maintenance_date <= today + 3 days`.
- **Monthly (`ir_cron_ams_monthly_depreciation`):** Straight-line depreciation (`purchase_value / useful_life_months`, default `36`), capped at `purchase_value` (`BUG-012`).

---

## 4. RBAC — 5 Least-Privilege Security Groups

Defined in [`steam_erp_security.xml`](./addons/steam_erp_core/security/steam_erp_security.xml) and [`ir.model.access.csv`](./addons/steam_erp_core/security/ir.model.access.csv):

| Group ID | Role Name | `lms.classroom` | `lms.session` | `lms.session.attendance` | `ams.asset` |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `base.group_user` | Internal User (Baseline) | `R` | `R` | `R` | `R` |
| `group_steam_erp_admission` | Admission Staff | `R, W` | `R` (base) | `R` (base) | `R` (base) |
| `group_steam_erp_instructor` | Instructor | `R` | `R, W, C` | `R, W, C` | `R` (base) |
| `group_steam_erp_warehouse` | Warehouse & Asset Staff | `R` (base) | `R` (base) | `R` (base) | `R, W, C` |
| `group_steam_erp_accountant` | Chief Accountant | `R` (base) | `R` (base) | `R` (base) | `R` |
| `group_steam_erp_manager` | Branch Manager *(implies all 4 groups)* | `R, W, C, D` | `R, W, C, D` | `R, W, C, D` | `R, W, C, D` |

---

## 5. REST API Contracts (9 Endpoints)

All payloads use **`snake_case` JSON**, **Envelope Pattern** (`success`, `code`, `message`, `data`/`errors`, `timestamp`), constant-time `X-Internal-Api-Key` auth, and `X-Idempotency-Key` protection (full JSON schemas in [`docs/03_API_DATA_AND_ERROR_SPEC.md`](./docs/03_API_DATA_AND_ERROR_SPEC.md)):

| Direction | Peer Service | Endpoint | Purpose |
| :--- | :--- | :--- | :--- |
| **Public** | Monitoring / Docker | `GET /api/v1/erp/health` | Service liveness check (`status: UP`) |
| **Inbound** | `omnichannel-hub` | `POST /api/v1/erp/oms/enrollments` | Idempotent student enrollment & `BR-01` credit evaluation |
| **Inbound** | `omnichannel-hub` | `POST /api/v1/erp/oms/payments/webhook` | Idempotent payment update; triggers E-Invoice when `PAID_FULL` |
| **Inbound** | `omnichannel-hub` | `POST /api/v1/erp/bpm/approvals/decision` | Remote Telegram approval (`TUITION_CREDIT_LIMIT` / `PURCHASE_ORDER`) |
| **Inbound** | `omnichannel-hub` | `POST /api/v1/erp/hrm/instructor-checkin` | Remote instructor `/checkin`, setting `IN_PROGRESS` & assigning kits |
| **Inbound** | `ap-reconciliation` | `GET /api/v1/erp/procurement/po-grn-summary/<po_number>` | Feeds PO/GRN lines (`PO-2026-0031` 10/10, `PO-2026-0032` 8/10) |
| **Inbound** | `ap-reconciliation` | `POST /api/v1/erp/procurement/reconciliation-callback` | Persists `MATCHED` / `DISCREPANCY` / `READY_TO_PAY`, audit hash & chatter |
| **Outbound** | `omnichannel-hub` | `POST {OMNICHANNEL_HUB_URL}/api/v1/hub/notifications/asset-maintenance` | Dispatches `ASSET_SHORTAGE` and `PREVENTIVE_CYCLE` alerts |
| **Outbound** | `einvoice-gateway` | `POST {EINVOICE_BASE_URL}/api/v1/einvoice/tuition/issue` | Issues tuition E-Invoice automatically on `PAID_FULL` |

---

## 6. Automated Tests & Docker Quick Start

### Host Test Suites (Zero Odoo / Docker Required)
Runs both [`tests/test_erp_core_unit.py`](./tests/test_erp_core_unit.py) (AST, XML, manifest, RBAC CSV, env headers, numeric validation) and [`tests/test_demo_server.py`](./tests/test_demo_server.py) (live standalone demo server exercising `BR-01`, `BR-02`, `BR-03`, `FR-AMS-01`, depreciation cap, and `PO-2026-0032` 8/10 summary):

```bash
python -m unittest discover -s tests -v
```

### Full Odoo 17 + PostgreSQL 15 Container Stack
1. Copy `.env.example` to `.env` and set strong `POSTGRES_PASSWORD` and `INTERNAL_SERVICE_SECRET` ([`odoo.conf`](./odoo.conf) intentionally omits `db_password` for runtime env injection).
2. Start stack via [`docker-compose.yml`](./docker-compose.yml):
   ```bash
   docker compose up -d --build
   curl http://localhost:8069/api/v1/erp/health
   ```
3. Run Odoo `TransactionCase` suite ([`test_steam_erp_core.py`](./addons/steam_erp_core/tests/test_steam_erp_core.py)):
   ```bash
   odoo -d odoo_steam_core --test-tags /steam_erp_core --stop-after-init
   ```

---

## 7. Standard 6-File BA / DEV / TEST Documentation Index

| # | Deliverable | Discipline | Contents |
| :-: | :--- | :--- | :--- |
| 1 | [`docs/01_BRD_AND_PROCESS_FLOW.md`](./docs/01_BRD_AND_PROCESS_FLOW.md) | `BA` | Problem Statement, BO/KPIs, Scope (In/Out), RACI, As-Is vs To-Be Mermaid Flows, `BR-01`–`BR-03`, `FR-AMS-01`, NFRs |
| 2 | [`docs/02_USER_STORIES_AND_AC.md`](./docs/02_USER_STORIES_AND_AC.md) | `BA` | 10 INVEST User Stories + Gherkin AC (`Given/When/Then`), Boundary Edge Cases, Decision Tables & Screen/Field Specs |
| 3 | [`docs/03_API_DATA_AND_ERROR_SPEC.md`](./docs/03_API_DATA_AND_ERROR_SPEC.md) | `DEV / BA` | Mermaid `erDiagram`, 5-Group RBAC Matrix, State Machines, Full 9 REST API JSON Contracts, Crons & Error Catalog |
| 4 | [`docs/04_RTM.csv`](./docs/04_RTM.csv) | `BA ↔ TEST` | Requirements Traceability Matrix (`FR`/`BR`/`NFR` → Model/API → RBAC → `TC-*` IDs) |
| 5 | [`docs/05_TEST_CASES.csv`](./docs/05_TEST_CASES.csv) | `TEST` | Comprehensive Functional, Boundary, Security, API & Integration Test Cases with concrete Test Data (RFC 4180) |
| 6 | [`docs/06_UAT_AND_DEFECT_LOG.md`](./docs/06_UAT_AND_DEFECT_LOG.md) | `BA ↔ DEV ↔ TEST` | Defect Log (`BUG-001`, `BUG-008`–`BUG-012`), Live Demo Script, UAT Sign-Off, Residual Risks & 5 STAR Interview Bullets |

CI Workflow: [`.github/workflows/ci.yml`](./.github/workflows/ci.yml)
