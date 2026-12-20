# CV Experience #1 — Technical Business Analyst (Core ERP Implementation: OMS, LMS, AMS, HRM)

> **System of Record (`steam_erp_core`)** — Odoo 17 Community & PostgreSQL 15 core ERP module unifying Student Enrollment & Tuition Credit Control (**OMS**), Classroom & eLearning Operations (**LMS**), QR-Tagged Robotics Equipment Lifecycle (**AMS**), Instructor Check-in & Offboarding Guards (**HRM**), and **3-Way AP Procurement Bridge**.

---

## 1. Business Problem

A multi-branch STEAM Education Center faced severe operational and financial leakage across fragmented spreadsheets and manual chat approvals:

- **Uncontrolled Tuition Credit Risk:** Admissions enrolled students manually without checking accumulated debt against the `5,000,000 VND` tuition credit threshold.
- **Equipment Double-Booking & Stockouts:** Classroom seats were sold without verifying branch Robotics Kit availability or schedule slot collisions.
- **Attendance, Payroll & Asset Loss:** Instructors skipped attendance marking before closing sessions, HR re-entered teaching hours manually, and departing staff could be marked `OFFBOARDED` while still holding assigned laptops or robotics kits.
- **Manual Warehouse Tagging & AP Blind Spots:** Received procurement goods (`stock.picking`) lacked automated QR tracking, and Finance lacked structured PO/GRN feeds for 3-way Accounts Payable reconciliation.

**Solution:** Engineered `addons/steam_erp_core` on **Odoo 17** as a transactional System of Record enforcing automated business gates (`BR-01`, `BR-02`, `BR-03`, `FR-AMS-01`), idempotent REST APIs (`snake_case` Envelope Pattern), and 5-group least-privilege RBAC.

---

## 2. Role & Ownership (BA × DEV × TEST)

| Discipline | Concrete Deliverables Owned in `project-1-odoo-core` | Artifacts |
| :--- | :--- | :--- |
| **Business Analysis (BA)** | Elicited cross-domain requirements (`OMS -> LMS -> AMS -> HRM -> AP`), authored BPMN/state-machine specs, defined UI/Screen field contracts, standardized API error catalog, and traced requirements end-to-end. | [`BRD_ERP_CORE.md`](./docs/BRD_ERP_CORE.md), [`SCREEN_SPEC_ERP_CORE.md`](./docs/SCREEN_SPEC_ERP_CORE.md), [`MODULE_SPEC.md`](./docs/MODULE_SPEC.md), [`RTM_CORE.csv`](./docs/RTM_CORE.csv), [`ERROR_CODE_CATALOG.csv`](./docs/ERROR_CODE_CATALOG.csv) |
| **Engineering (DEV)** | Implemented custom Odoo 17 models (`lms.classroom`, `lms.session`, `lms.session.attendance`, `ams.asset`), inherited extensions (`res.partner`, `sale.order`, `hr.employee`, `hr.attendance`, `purchase.order`, `stock.picking`), REST controller (`SteamErpApiController`), daily/monthly cron jobs, and Docker/env-secret hardening (`BUG-008`). | [`addons/steam_erp_core`](./addons/steam_erp_core/__manifest__.py), [`erp_api.py`](./addons/steam_erp_core/controllers/erp_api.py), [`odoo.conf`](./odoo.conf), [`docker-compose.yml`](./docker-compose.yml) |
| **Quality Assurance (TEST)** | Designed 5-role RBAC least-privilege matrix and comprehensive test matrix (`TC-001`..`TC-062`), built standalone host unit tests (AST, XML, RBAC CSV, env/header, validation) and Odoo `TransactionCase` integration tests. | [`RBAC_MATRIX.csv`](./docs/RBAC_MATRIX.csv), [`TEST_CASES_CORE.csv`](./docs/TEST_CASES_CORE.csv), [`test_erp_core_unit.py`](./tests/test_erp_core_unit.py), [`test_steam_erp_core.py`](./addons/steam_erp_core/tests/test_steam_erp_core.py) |

---

## 3. Core Business Rules (`BR-01`, `BR-02`, `BR-03`, `FR-AMS-01`)

```mermaid
flowchart LR
    OMS["OMS: sale.order & res.partner"] -->|"BR-01 Debt <= 5M VND"| LMS["LMS: lms.classroom & lms.session"]
    OMS -->|"BR-01 Debt > 5M VND"| BPM["BPM: PENDING_APPROVAL (Telegram)"]
    BPM -->|"APPROVED Callback"| LMS
    LMS -->|"BR-02 Schedule-Aware Slot"| AMS["AMS: ams.asset (RESERVED)"]
    GRN["PO GRN Validate (stock.picking)"] -->|"FR-AMS-01 Auto SHA-256 QR"| AMS
    LMS -->|"BR-03 Part 1: Check-in + >=80% Marked"| HRM["HRM: hr.attendance (LMS_AUTO_SYNC) & eLearning Unlock"]
    EMP["HRM: Offboarding Guard"] -->|"BR-03 Part 2: Unreturned Asset"| BLOCK["Block OFFBOARDED (ERR_UNRETURNED_ASSETS)"]
```

| Rule ID | Domain | Enforced Logic & Thresholds | Implementation |
| :--- | :--- | :--- | :--- |
| **`BR-01`** | OMS (`sale.order`) | Evaluates `current_tuition_debt + max(tuition_fee - paid_amount, 0)` against `credit_limit` (default `5,000,000 VND`). Above limit transitions order to `PENDING_APPROVAL` (HTTP `202`) for remote Branch Manager approval; within limit confirms order, decrements `available_seats`, and triggers `BR-02`. | [`sale_order.py`](./addons/steam_erp_core/models/sale_order.py) |
| **`BR-02`** | AMS (`ams.asset`) | Searches `AVAILABLE` branch assets prioritizing `ROBOTICS_KIT`, verifies zero `schedule_slot` conflicts, and transitions to `RESERVED`. If none available, dispatches `ASSET_SHORTAGE` alert to `omnichannel-hub`. | [`ams_asset.py`](./addons/steam_erp_core/models/ams_asset.py) |
| **`BR-03`** | LMS & HRM | **Part 1:** Blocks session completion unless `instructor_checked_in == True` and `>= 80%` of students are marked; unlocks `slide.channel.partner` for `PRESENT` students, creates `hr.attendance` (`LMS_AUTO_SYNC`), and updates asset `usage_hours`. **Part 2:** Blocks setting `hr.employee.employment_status = 'OFFBOARDED'` (`ERR_UNRETURNED_ASSETS`) if custodian holds unreturned assets. | [`lms_classroom.py`](./addons/steam_erp_core/models/lms_classroom.py), [`hr_employee.py`](./addons/steam_erp_core/models/hr_employee.py) |
| **`FR-AMS-01`** | Warehouse / AMS | Overrides `stock.picking.button_validate()` on incoming PO receipts to auto-create 1 `ams.asset` per received unit with unique `AST-{PO}-{CODE}-{SEQ}` code, 64-char SHA-256 `qr_hash`, and base64 PNG `qr_code_image` (idempotent per `picking_id`). | [`purchase_order.py`](./addons/steam_erp_core/models/purchase_order.py) |

Additional automated jobs in [`cron_jobs.xml`](./addons/steam_erp_core/data/cron_jobs.xml):
- **Daily (`ir_cron_ams_maintenance_alerts`):** Alerts when `usage_hours >= maintenance_threshold_hours` (`100h` default) or `next_maintenance_date <= today + 3 days`.
- **Monthly (`ir_cron_ams_monthly_depreciation`):** Straight-line depreciation (`purchase_value / useful_life_months`, default `36` months), capped at `purchase_value`.

---

## 4. RBAC — 5 Least-Privilege Security Groups

Defined in [`steam_erp_security.xml`](./addons/steam_erp_core/security/steam_erp_security.xml) and [`ir.model.access.csv`](./addons/steam_erp_core/security/ir.model.access.csv) (full permission breakdown in [`docs/RBAC_MATRIX.csv`](./docs/RBAC_MATRIX.csv)):

| Group ID | Role Name | `lms.classroom` | `lms.session` | `lms.session.attendance` | `ams.asset` |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `base.group_user` | Internal User (Baseline) | `R` | `R` | `R` | `R` |
| `group_steam_erp_admission` | Admission Staff | `R, W` | `R` (base) | `R` (base) | `R` (base) |
| `group_steam_erp_instructor` | Instructor | `R` | `R, W, C` | `R, W, C` | `R` (base) |
| `group_steam_erp_warehouse` | Warehouse & Asset Staff | `R` (base) | `R` (base) | `R` (base) | `R, W, C` |
| `group_steam_erp_accountant` | Chief Accountant | `R` (base) | `R` (base) | `R` (base) | `R` |
| `group_steam_erp_manager` | Branch Manager *(implies all 4 groups)* | `R, W, C, D` | `R, W, C, D` | `R, W, C, D` | `R, W, C, D` |

---

## 5. Integration Context with Sibling Services (`omnichannel-hub` & `ap-reconciliation`)

All REST contracts use **`snake_case` JSON payloads**, the **Envelope Pattern** (`success`, `code`, `message`, `data`/`errors`, `timestamp`), constant-time `X-Internal-Api-Key` verification, and `X-Idempotency-Key` protection:

| Direction | Peer Service | Endpoint / Trigger | Purpose |
| :--- | :--- | :--- | :--- |
| **Inbound** | `omnichannel-hub` | `POST /api/v1/erp/oms/enrollments` | Idempotent student enrollment & `BR-01` credit evaluation |
| **Inbound** | `omnichannel-hub` | `POST /api/v1/erp/oms/payments/webhook` | Idempotent tuition payment update; triggers E-Invoice when `PAID_FULL` |
| **Inbound** | `omnichannel-hub` | `POST /api/v1/erp/bpm/approvals/decision` | Remote Telegram Manager approval (`TUITION_CREDIT_LIMIT` / `PURCHASE_ORDER`) |
| **Inbound** | `omnichannel-hub` | `POST /api/v1/erp/hrm/instructor-checkin` | Remote instructor `/checkin`, setting session `IN_PROGRESS` & assigning classroom kits |
| **Outbound** | `omnichannel-hub` | `POST {OMNICHANNEL_HUB_URL}/api/v1/hub/notifications/asset-maintenance` | Dispatches `BR-02` `ASSET_SHORTAGE` and `FR-AMS-03` `PREVENTIVE_CYCLE` alerts |
| **Outbound** | `einvoice-gateway` | `POST {EINVOICE_BASE_URL}/api/v1/einvoice/tuition/issue` | Issues tuition electronic invoice automatically on `PAID_FULL` |
| **Inbound** | `ap-reconciliation` | `GET /api/v1/erp/procurement/po-grn-summary/<po_number>` | Feeds PO lines & incoming GRN quantities (`PO-2026-0031`, `PO-2026-0032`) for 3-way matching |
| **Inbound** | `ap-reconciliation` | `POST /api/v1/erp/procurement/reconciliation-callback` | Persists `MATCHED` / `DISCREPANCY` / `READY_TO_PAY`, audit hash, and chatter trail |
| **Public** | Monitoring / Docker | `GET /api/v1/erp/health` | Service liveness check (`status: UP`) |

---

## 6. Standalone Quick Start

1. **Configure environment variables** (never commit `.env`; [`odoo.conf`](./odoo.conf) intentionally omits `db_password` so Docker injects `HOST`, `PORT`, `USER`, `PASSWORD` at runtime):

   ```bash
   cp .env.example .env
   # Edit .env and set strong POSTGRES_PASSWORD and INTERNAL_SERVICE_SECRET
   ```

2. **Launch PostgreSQL 15 + Odoo 17 Core** via [`docker-compose.yml`](./docker-compose.yml):

   ```bash
   docker compose up -d --build
   ```

3. **Verify service health:**

   ```bash
   curl http://localhost:8069/api/v1/erp/health
   ```

---

## 7. Automated Tests

1. **Host Unit Tests (Zero Odoo runtime required)** — validates Python AST across all addon modules, XML well-formedness & seed PO/GRN records, manifest load order, 5-group RBAC least-privilege CSV rules, env-based header resolution, and controller numeric input validation:

   ```bash
   python -m unittest discover -s tests -v
   ```

   *(From monorepo root: `python -m unittest discover -s project-1-odoo-core/tests -v`)*

2. **Odoo Integration Tests (`TransactionCase`)** — verifies `BR-01` exact & over-limit flows, idempotent remote approval/rejection, `BR-02` kit reservation, `BR-03` 80% attendance + offboarding asset block (`ERR_UNRETURNED_ASSETS`), and `FR-AMS-03` capped monthly depreciation inside an Odoo container:

   ```bash
   odoo -d odoo_steam_core --test-tags /steam_erp_core --stop-after-init
   ```

   Test source: [`test_steam_erp_core.py`](./addons/steam_erp_core/tests/test_steam_erp_core.py)

---

## 8. BA & QA Documentation Index

- [`docs/BRD_ERP_CORE.md`](./docs/BRD_ERP_CORE.md) — Business Requirements Document (Scope, Personas, Process Flow, FRs, BR-01..BR-03, NFRs)
- [`docs/USER_STORIES_AND_AC.md`](./docs/USER_STORIES_AND_AC.md) — 10 INVEST-Compliant User Stories & Gherkin Acceptance Criteria (`Given / When / Then`)
- [`docs/SCREEN_SPEC_ERP_CORE.md`](./docs/SCREEN_SPEC_ERP_CORE.md) — Screen & Field Specification for all standalone and inherited Odoo views
- [`docs/MODULE_SPEC.md`](./docs/MODULE_SPEC.md) — Technical Data Model & Workflow Diagrams
- [`docs/RTM_CORE.csv`](./docs/RTM_CORE.csv) — Requirements Traceability Matrix (`FR`/`BR`/`NFR` → Models/APIs → RBAC → Test Cases)
- [`docs/RBAC_MATRIX.csv`](./docs/RBAC_MATRIX.csv) — 5-Group RBAC Permission Matrix aligned with `ir.model.access.csv`
- [`docs/TEST_CASES_CORE.csv`](./docs/TEST_CASES_CORE.csv) — Functional, API, Security & Integration Test Cases (`TC-001`..`TC-062`)
- [`docs/DEFECT_LOG_CORE.csv`](./docs/DEFECT_LOG_CORE.csv) — BA × DEV × TEST Defect Log (`BUG-001`, `BUG-008`..`BUG-012`) verified by test cases
- [`docs/ERROR_CODE_CATALOG.csv`](./docs/ERROR_CODE_CATALOG.csv) — Standardized API Envelope Codes & Model `ValidationError` Catalog
- [`docs/UAT_SIGNOFF_AND_INTERVIEW_DEFENSE.md`](./docs/UAT_SIGNOFF_AND_INTERVIEW_DEFENSE.md) — Executive UAT Sign-Off Report, Residual Risks & 10 Technical BA Interview Q&As
- [`.github/workflows/ci.yml`](./.github/workflows/ci.yml) — GitHub Actions CI workflow running standalone host unit tests on Python 3.11
