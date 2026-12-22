# STEAM ERP — Project 1: Core ERP System of Record (`OMS / LMS / AMS / HRM`)

[![CI](https://github.com/thanhgiang6624/steam-erp-odoo-core/actions/workflows/ci.yml/badge.svg)](https://github.com/thanhgiang6624/steam-erp-odoo-core/actions/workflows/ci.yml)

> **Role:** Technical Business Analyst (`BA × DEV × TEST`)  
> **Bounded Context:** Part 1 of 3 in the STEAM ERP Polyglot Ecosystem (Core System of Record)  
> **Tech Stack:** `Python 3`, `Odoo 17 Community`, `PostgreSQL 15`, `REST JSON Envelope`, `Docker Compose`

---

## 1. Interactive Standalone Demo (Zero Docker, Persistent State)

Launch the unified **Enterprise Light Web UI** and live REST API server in one command using pure **Python 3 stdlib** (no Docker, PostgreSQL, or pip installs required):

```bash
python demo/run_demo.py
# Open http://localhost:8069
```

- **Persistent Local Storage:** Every state change is saved atomically to `demo/data/state.json` (`.tmp` → rename) and survives browser refreshes and server restarts; click **Khôi phục dữ liệu mẫu** in the topbar to reset.
- **4 Interactive Workspaces** ([`demo/index.html`](./demo/index.html) + [`demo/run_demo.py`](./demo/run_demo.py)):
  1. **OMS & `BR-01` Credit Gate:** Exact `5,000,000 VND` vs `5,000,001 VND` presets, idempotent replay, inline Approve/Reject actions, and VietQR payment trigger.
  2. **LMS & `BR-03` Auto-Attendance / Offboarding:** Instructor `/checkin`, `79%` blocked vs `80%` pass (`LMS_AUTO_SYNC` + eLearning unlock), and `ERR_UNRETURNED_ASSETS` offboarding block with asset return flow.
  3. **AMS QR (`FR-AMS-01`) & `BR-02` Kit Lock:** Idempotent GRN validation (`WH/IN/00046` → 8 SHA-256 QR kits), capped monthly depreciation (`BUG-012`), and `PO-2026-0031`/`0032` AP feed.
  4. **5-Role RBAC Matrix & Slide-Over API Trace:** Least-privilege permission breakdown and live `snake_case` JSON Envelope inspector.

---

## 2. Business Problem & Ownership (`BA × DEV × TEST`)

Multi-branch STEAM academies face four high-impact operational leakages when running on spreadsheets and manual chat approvals: uncontrolled tuition credit risk (`> 5,000,000 VND`), Robotics Kit double-booking across class slots, manual instructor payroll with unreturned assets during offboarding, and unindexed procurement receipts (`PO`/`GRN`).

| Discipline | Concrete Deliverables Owned | Key Artifacts |
| :--- | :--- | :--- |
| **Business Analysis (`BA`)** | Elicited cross-domain requirements (`OMS → LMS → AMS → HRM → AP`), authored As-Is/To-Be flows, 10 INVEST User Stories with Gherkin ACs, Screen/Field rules, and 5-role RBAC matrix. | [`docs/BRD.md`](./docs/BRD.md), [`docs/SRS.md`](./docs/SRS.md), [`docs/RTM.csv`](./docs/RTM.csv) |
| **Engineering (`DEV`)** | Implemented custom Odoo 17 module [`addons/steam_erp_core`](./addons/steam_erp_core/__manifest__.py) (10 models, 9 REST endpoints, 2 scheduled crons, 5 RBAC groups) and secret-hardened [`odoo.conf`](./odoo.conf). | [`docs/API_SPEC.md`](./docs/API_SPEC.md), [`erp_api.py`](./addons/steam_erp_core/controllers/erp_api.py), [`docker-compose.yml`](./docker-compose.yml) |
| **Quality Assurance (`TEST`)** | Authored 28 traceable test cases, verified 6 closed defects (`BUG-001`, `BUG-008`–`BUG-012`), and built 13 host-run automated tests plus Odoo `TransactionCase` suite. | [`docs/TEST_CASES.csv`](./docs/TEST_CASES.csv), [`docs/UAT_REPORT.md`](./docs/UAT_REPORT.md), [`tests/test_erp_core_unit.py`](./tests/test_erp_core_unit.py) |

---

## 3. Architecture & Core Business Rules

```mermaid
flowchart LR
    OMS["OMS: sale.order & res.partner"] --> D1{"BR-01: Debt > 5M VND?"}
    D1 -- "No" --> LMS["LMS: lms.classroom & lms.session"]
    D1 -- "Yes" --> BPM["BPM: PENDING_APPROVAL (Telegram)"]
    BPM -->|"APPROVED Callback"| LMS
    LMS -->|"BR-02 Schedule-Aware Slot"| AMS["AMS: ams.asset (RESERVED)"]
    GRN["PO GRN Validate (stock.picking)"] -->|"FR-AMS-01 Auto SHA-256 QR"| AMS
    LMS -->|"BR-03 P1: Check-in + >=80% Marked"| HRM["HRM: hr.attendance (LMS_AUTO_SYNC)"]
    EMP["HRM: Offboarding Guard"] -->|"BR-03 P2: Unreturned Asset"| BLOCK["Block OFFBOARDED (ERR_UNRETURNED_ASSETS)"]
```

| Rule ID | Domain | Enforced Logic & Thresholds | Source |
| :--- | :--- | :--- | :--- |
| **`BR-01`** | OMS (`sale.order`) | Evaluates `current_tuition_debt + max(tuition_fee - paid_amount, 0)` against `5,000,000 VND`. Above limit queues `PENDING_APPROVAL` (`HTTP 202`); within limit confirms (`HTTP 201`), decrements `available_seats`, and triggers `BR-02`. | [`sale_order.py`](./addons/steam_erp_core/models/sale_order.py) |
| **`BR-02`** | AMS (`ams.asset`) | Locks an `AVAILABLE` branch asset (prioritizing `ROBOTICS_KIT`) with zero `schedule_slot` conflict to `RESERVED`, or dispatches `ASSET_SHORTAGE` alert to `omnichannel-hub`. | [`ams_asset.py`](./addons/steam_erp_core/models/ams_asset.py) |
| **`BR-03`** | LMS & HRM | **Part 1:** Blocks session completion unless `instructor_checked_in == True` and `>= 80%` marked; unlocks eLearning (`slide.channel.partner`) and creates `hr.attendance` (`LMS_AUTO_SYNC`). **Part 2:** Blocks `OFFBOARDED` (`ERR_UNRETURNED_ASSETS`) if custodian holds unreturned assets. | [`lms_classroom.py`](./addons/steam_erp_core/models/lms_classroom.py), [`hr_employee.py`](./addons/steam_erp_core/models/hr_employee.py) |
| **`FR-AMS-01`** | Warehouse / AMS | Overrides `stock.picking.button_validate()` to auto-create 1 `ams.asset` per received unit with unique `AST-{PO}-{CODE}-{SEQ}` code and 64-char SHA-256 `qr_hash` (idempotent per `picking_id`). | [`purchase_order.py`](./addons/steam_erp_core/models/purchase_order.py) |
| **RBAC & Crons** | Security / Ops | 5 least-privilege security groups ([`steam_erp_security.xml`](./addons/steam_erp_core/security/steam_erp_security.xml), [`ir.model.access.csv`](./addons/steam_erp_core/security/ir.model.access.csv)) + daily maintenance & capped monthly depreciation crons ([`cron_jobs.xml`](./addons/steam_erp_core/data/cron_jobs.xml)). | [`cron_jobs.xml`](./addons/steam_erp_core/data/cron_jobs.xml) |

---

## 4. REST API & Integration Contracts

All endpoints enforce **`snake_case` JSON Envelope** (`success`, `code`, `message`, `data`/`errors`, `timestamp`), constant-time `X-Internal-Api-Key` verification, and `X-Idempotency-Key` protection (full schemas in [`docs/API_SPEC.md`](./docs/API_SPEC.md)):

| Method | Endpoint | Auth | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/erp/health` | Public | Service liveness & persistence status check |
| `POST` | `/api/v1/erp/oms/enrollments` | `X-Internal-Api-Key` | Idempotent student enrollment & `BR-01` credit evaluation |
| `POST` | `/api/v1/erp/oms/payments/webhook` | `X-Internal-Api-Key` | Idempotent payment update; triggers E-Invoice on `PAID_FULL` |
| `POST` | `/api/v1/erp/bpm/approvals/decision` | `X-Internal-Api-Key` | Remote Telegram Manager approval (`TUITION_CREDIT_LIMIT` / `PURCHASE_ORDER`) |
| `POST` | `/api/v1/erp/hrm/instructor-checkin` | `X-Internal-Api-Key` | Remote instructor `/checkin`, setting `IN_PROGRESS` & assigning kits |
| `GET` | `/api/v1/erp/procurement/po-grn-summary/<po_number>` | `X-Internal-Api-Key` | Feeds PO/GRN lines (`PO-2026-0031` 10/10, `PO-2026-0032` 8/10) to AP Engine |
| `POST` | `/api/v1/erp/procurement/reconciliation-callback` | `X-Internal-Api-Key` | Persists `MATCHED` / `DISCREPANCY` / `READY_TO_PAY` & audit hash |

---

## 5. Full Production Stack (Docker Compose)

Run the full **Odoo 17 + PostgreSQL 15** stack (native Odoo Web UI available at `http://localhost:8069/web`):

```bash
cp .env.example .env
# Set strong POSTGRES_PASSWORD and INTERNAL_SERVICE_SECRET in .env
docker compose up --build -d
curl http://localhost:8069/api/v1/erp/health
```

---

## 6. Automated Test Suites

| Suite | Command | Verified Coverage |
| :--- | :--- | :--- |
| **Host Unit Tests (`Python 3`)** | `python -m unittest discover -s tests -v` | **6/6 tests** ([`tests/test_erp_core_unit.py`](./tests/test_erp_core_unit.py)): Python AST, XML well-formedness, manifest order, 5-group RBAC CSV, env headers, numeric validation |
| **Standalone Demo E2E (`Python 3`)** | `python -m unittest discover -s tests -v` | **7/7 tests** ([`tests/test_demo_server.py`](./tests/test_demo_server.py)): `/health`, `BR-01` exact `5M` vs `5M+1`, `BR-02` shortage, `BR-03` `79%`/`80%` & offboarding guard, `FR-AMS-01` QR, depreciation cap, atomic restart persistence |
| **Odoo Integration (`TransactionCase`)** | `odoo -d odoo_steam_core --test-tags /steam_erp_core --stop-after-init` | Full ORM transaction tests inside Odoo container ([`test_steam_erp_core.py`](./addons/steam_erp_core/tests/test_steam_erp_core.py)) |

---

## 7. BA / DEV / TEST Documentation Index

| # | Document | Discipline | Scope & Deliverables |
| :-: | :--- | :--- | :--- |
| 1 | [`docs/BRD.md`](./docs/BRD.md) | `BA` | Problem Statement, BO/KPIs, Scope (In/Out), RACI, As-Is/To-Be Mermaid Flows, `BR-01`–`BR-03`, `FR-AMS-01`, NFRs |
| 2 | [`docs/SRS.md`](./docs/SRS.md) | `BA` | 10 INVEST User Stories, Gherkin AC (`Given/When/Then`), Boundary Edge Cases, Decision Tables & Screen/Field Specs |
| 3 | [`docs/API_SPEC.md`](./docs/API_SPEC.md) | `DEV / BA` | Mermaid `erDiagram`, 5-Group RBAC Matrix, State Machines, 9 REST API JSON Contracts, Crons & Error Catalog |
| 4 | [`docs/RTM.csv`](./docs/RTM.csv) | `BA ↔ TEST` | Requirements Traceability Matrix (`FR`/`BR`/`NFR` → Model/API → RBAC → `TC-*` IDs) |
| 5 | [`docs/TEST_CASES.csv`](./docs/TEST_CASES.csv) | `TEST` | 28 Functional, Boundary, Security, API & Integration Test Cases with concrete Test Data (RFC 4180) |
| 6 | [`docs/UAT_REPORT.md`](./docs/UAT_REPORT.md) | `BA ↔ DEV ↔ TEST` | Defect Log (`BUG-001`, `BUG-008`–`BUG-012`), Live Demo Script, UAT Sign-Off, Residual Risks & 5 STAR Interview Bullets |

**CI Pipeline:** [`.github/workflows/ci.yml`](./.github/workflows/ci.yml)
