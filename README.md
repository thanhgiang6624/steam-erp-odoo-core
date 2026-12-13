# Project 1: Odoo Core ERP (`steam_erp_core`)

System of Record for the **STEAM ERP Ecosystem**, built on **Odoo 17 Community** (Python) and PostgreSQL (`odoo_steam_core`).

## Scope & Modules

The custom addon `addons/steam_erp_core` unifies four core business domains plus Procurement/AP integration:

1. **OMS (Order Management System)** — `sale.order`, `res.partner`
   - Idempotent course enrollment ingestion (`POST /api/v1/erp/oms/enrollments`).
   - **BR-01 Tuition Credit Limit Guard**: Automatically evaluates `current_tuition_debt + (tuition_fee - paid_amount)` against `credit_limit` (default `5,000,000 VND`). Exceeding the limit transitions the order to `PENDING_APPROVAL` for Telegram remote approval.
   - Idempotent payment webhook handling (`POST /api/v1/erp/oms/payments/webhook`) and automatic C# E-Invoice issuance (`POST /api/v1/einvoice/tuition/issue`) when `PAID_FULL`.
2. **LMS (Learning Management System)** — `lms.classroom`, `lms.session`, `lms.session.attendance`
   - Classroom seat reservation and student roster management.
   - **FR-LMS-02 & BR-03 Part 1**: Completing a session (`action_complete_session_and_attendance`) requires instructor check-in and >= 80% attendance marked, unlocks `slide.channel.partner` for `PRESENT` students, and syncs `hr.attendance`.
3. **AMS (Asset Management System)** — `ams.asset`
   - **FR-AMS-01**: Validating an incoming PO Goods Receipt Note (`stock.picking.button_validate`) automatically creates QR-tagged `ams.asset` records (64-char SHA-256 `qr_hash` + PNG QR image).
   - **BR-02**: Reserves available branch assets by classroom schedule slot upon enrollment confirmation; alerts `project-2-omnichannel-hub` on shortage.
   - **FR-AMS-03**: Scheduled cron jobs for monthly straight-line depreciation and preventive maintenance alerts.
4. **HRM (Human Resource Management)** — `hr.employee`, `hr.attendance`
   - Remote Telegram check-in (`POST /api/v1/erp/hrm/instructor-checkin`) assigning classroom assets to the instructor.
   - **BR-03 Part 2**: Blocks transitioning an employee to `OFFBOARDED` (`ERR_UNRETURNED_ASSETS`) if unreturned assets remain assigned to them.
5. **Procurement & 3-Way AP Matching** — `purchase.order`, `stock.picking`
   - Exposes PO and GRN summary (`GET /api/v1/erp/procurement/po-grn-summary/{po_number}`) to `project-3b-ap-reconciliation`.
   - Receives 3-way matching results via callback (`POST /api/v1/erp/procurement/reconciliation-callback`).

## Configuration & Environment Variables

- Configuration file: [`odoo.conf`](./odoo.conf)
- Docker image: [`Dockerfile`](./Dockerfile)
- Required environment variables (injected at runtime, never hardcoded):
  - `INTERNAL_SERVICE_SECRET` (or `ODOO_API_KEY`): Shared secret for `X-Internal-Api-Key`.
  - `OMNICHANNEL_HUB_URL`: Base URL of `project-2-omnichannel-hub` (default `http://omnichannel-hub:3000`).
  - `EINVOICE_BASE_URL`: Base URL of `project-3a-einvoice-gateway` (default `http://einvoice-gateway:5001`).

## REST API Endpoints

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/v1/erp/health` | Health check |
| `POST` | `/api/v1/erp/oms/enrollments` | Enrollment sync & BR-01 credit check |
| `POST` | `/api/v1/erp/oms/payments/webhook` | Idempotent payment webhook & E-Invoice trigger |
| `POST` | `/api/v1/erp/bpm/approvals/decision` | Remote Telegram approval callback |
| `POST` | `/api/v1/erp/hrm/instructor-checkin` | Instructor check-in & asset assignment |
| `GET` | `/api/v1/erp/procurement/po-grn-summary/<po_number>` | PO & GRN summary for 3-way matching |
| `POST` | `/api/v1/erp/procurement/reconciliation-callback` | AP reconciliation status callback |

## Module Specification

See [`docs/MODULE_SPEC.md`](./docs/MODULE_SPEC.md) for data models, Mermaid BPMN/workflow diagrams, and BR-01..BR-03 rules.
