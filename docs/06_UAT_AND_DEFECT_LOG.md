# 06 — UAT Sign-Off, Defect Log, Live Demo Script & Interview Defense

**Document ID:** `UAT-ERP-CORE-001`  
**Module:** `addons/steam_erp_core` (Odoo 17 Community / PostgreSQL 15)  
**Assessment Date:** `2026-12-21`  
**Artifact Type:** `[BA ↔ DEV ↔ TEST Deliverable]`  
**Related Docs:** [01_BRD_AND_PROCESS_FLOW.md](./01_BRD_AND_PROCESS_FLOW.md) | [02_USER_STORIES_AND_AC.md](./02_USER_STORIES_AND_AC.md) | [03_API_DATA_AND_ERROR_SPEC.md](./03_API_DATA_AND_ERROR_SPEC.md) | [04_RTM.csv](./04_RTM.csv) | [05_TEST_CASES.csv](./05_TEST_CASES.csv)

---

## 1. Consolidated Defect Log (`6/6 Closed`)

| Defect ID | Severity | Module | Summary | Root Cause | Resolution (Grounded in Code) | Verified By | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :---: |
| **`BUG-001`** | Critical | OMS / BPM | Duplicate remote approval clicks could double-decrement classroom seats and double-charge tuition debt on `PENDING_APPROVAL` orders. | `process_remote_approval` lacked terminal-state idempotency checks before adding `unpaid_portion` and confirming. | Added explicit short-circuit checks for `APPROVED` (`CONFIRMED`/`PAID_FULL`) and `REJECTED` (`CANCELLED`) plus `ValidationError` guard in `models/sale_order.py`. | `TC-009`, `TC-010` | **Closed** |
| **`BUG-008`** | Critical | Security / Infra | Hardcoded PostgreSQL password committed in `odoo.conf` exposing DB credentials in source control. | Initial container bootstrap placed static `db_password` directly inside `odoo.conf`. | Removed hardcoded `db_password` from `odoo.conf`; injected `HOST`/`PORT`/`USER`/`PASSWORD` via Docker env and resolved `get_internal_api_key()` from env in `models/erp_utils.py`. | `TC-002`, `TC-062` | **Closed** |
| **`BUG-009`** | High | Security / RBAC | Missing 5-group least-privilege RBAC separation exposed custom LMS/AMS models without role scoping. | Early addon draft lacked dedicated `res.groups` definitions and risked overly broad `base.group_user` permissions. | Defined 5 groups (`admission`, `instructor`, `warehouse`, `accountant`, `manager`) in `security/steam_erp_security.xml`, loaded before CSV in `__manifest__.py`, restricted `base.group_user` to `1/0/0/0`. | `TC-060`, `TC-061` | **Closed** |
| **`BUG-010`** | High | API / OMS | Missing negative, zero, boolean, and non-numeric validation allowed malformed financial payloads into ORM models. | `create_enrollment` and `payment_webhook` cast raw JSON fields directly with `float()` without rejecting `bool` (`float(True) == 1.0`), strings, or negatives. | Implemented `_parse_non_negative_float(value, field_name, allow_zero)` in `controllers/erp_api.py` rejecting `None`, `bool`, strings, negatives, and `0` when `allow_zero=False` (`HTTP 400 ERR_VALIDATION_FAILED`). | `TC-003` | **Closed** |
| **`BUG-011`** | Medium | Procurement / Seed | Missing partial-GRN seed Purchase Order prevented realistic 3-way AP discrepancy testing. | `data/seed_data.xml` initially seeded only full-receipt `PO-2026-0031` (`10/10` on `WH/IN/00045`). | Added partial-receipt `PO-2026-0032` (`10` ordered, `8.0` received on `WH/IN/00046`) in `data/seed_data.xml` and asserted presence in host unit tests. | `TC-051`, `TC-060` | **Closed** |
| **`BUG-012`** | High | AMS | Monthly straight-line depreciation cron could exceed `purchase_value` on the final cycle. | `accumulated_depreciation` added `purchase_value / useful_life_months` without capping at remaining depreciable value. | Updated `cron_compute_monthly_depreciation` in `models/ams_asset.py` to skip fully depreciated assets and clamp with `min(accumulated + monthly, purchase_value)` rounded to 2 decimals. | `TC-046` | **Closed** |

---

## 2. Step-by-Step Interactive Live Demo Script (Zero-Dependency)

Recruiters and reviewers can exercise every core business rule locally in **zero setup** (pure Python 3 stdlib — no Docker, no PostgreSQL, no `pip install`):

### Launch Command
```bash
python demo/run_demo.py
# Open http://localhost:8069 in your browser
```

### 5-Minute Walkthrough Checklist
1. **Tab 1 — OMS & `BR-01` Credit Gate:**
   - Click preset **`5,000,000 VND (Exact Boundary)`** → Submit → observe **HTTP `201 ENROLLMENT_CONFIRMED`**, seat `15 → 14`, and `KIT-RBT-014` locked (`RESERVED`).
   - Re-submit the exact same `idempotency_key` → observe **HTTP `200`** idempotent replay (no duplicate order, no second seat decrement).
   - Click preset **`5,000,001 VND (+1 VND Over Limit)`** → Submit → observe **HTTP `202 PENDING_CREDIT_APPROVAL`**, seats untouched.
   - Click **`Approve (Telegram)`** twice → first call confirms & decrements seat; second call returns idempotent `CONFIRMED`.
   - Click **`Pay Remaining Balance (VietQR)`** → transitions to `PAID_FULL` and displays simulated E-Invoice reference.
2. **Tab 2 — LMS & `BR-03` Auto-Attendance / Offboarding Guard:**
   - Click **`Try Complete (No Check-In)`** → blocked (`BR03_CHECKIN_REQUIRED`).
   - Click **`Instructor Check-In (/checkin)`** → session becomes `IN_PROGRESS`, classroom kits transition to `ASSIGNED` under `EMP-GV-012`.
   - Click **`Complete at 79% Marked`** → blocked (**`ERR_ATTENDANCE_BELOW_THRESHOLD`**).
   - Click **`Complete at 80% Marked`** → **`COMPLETED`**, `hr.attendance` (`LMS_AUTO_SYNC`) created, `PRESENT` eLearning unlocked, `usage_hours` incremented.
   - Click **`Attempt Offboard (EMP-GV-012)`** while an asset is held → blocked (**`ERR_UNRETURNED_ASSETS`** listing QR hash). Click **`Return Asset`**, then retry offboarding → **`OFFBOARDED`** succeeds!
3. **Tab 3 — AMS QR (`FR-AMS-01`) & `BR-02` Kit Lock:**
   - Click **`Validate GRN WH/IN/00046 (8 Kits)`** → generates 8 `ams.asset` records with unique 64-char SHA-256 `qr_hash` values. Click a second time → idempotent (`0` duplicates created).
   - Click **`Run Monthly Depreciation Cron`** repeatedly → straight-line depreciation accumulates and stops cleanly at `purchase_value` (`BUG-012`).
4. **Tab 4 — RBAC 5 Roles & Live JSON Envelope Inspector:**
   - Inspect the live `snake_case` Envelope JSON request/response of every action performed during the session.
   - Review the 5-group least-privilege matrix table (`base.group_user` read-only `1,0,0,0`).
   - Click **`Reset Demo State`** to restore seeded initial data cleanly.

---

## 3. UAT Sign-Off Summary

### 3.1. Automated Verification Matrix

| Test Layer | Suite Location | Scope Verified | Status |
| :--- | :--- | :--- | :--- |
| **Host Unit Tests** | `tests/test_erp_core_unit.py` | Python AST parse, XML well-formedness & seed POs (`PO-2026-0031` / `PO-2026-0032`), manifest load order, 5-group RBAC CSV least-privilege, env header resolution, `_parse_non_negative_float` validation. | **6/6 Passed** *(Host CI)* |
| **Interactive Demo API Tests** | `tests/test_demo_server.py` | Live threaded `demo/run_demo.py` server covering `/health`, `BR-01` exact `5M` vs `5M+1`, idempotent approval/reject, `BR-02` kit locking, `BR-03` `79%` vs `80%` + offboarding `ERR_UNRETURNED_ASSETS`, `FR-AMS-01` idempotent QR creation, depreciation cap, and `PO-2026-0032` `8/10` summary. | **Passed** *(Host CI)* |
| **Odoo `TransactionCase` Suite** | `addons/steam_erp_core/tests/test_steam_erp_core.py` | ORM-level tests for `BR-01`, idempotent Telegram approval, `BR-02`, `BR-03` Parts 1 & 2, and `FR-AMS-03` capped depreciation (`odoo -d odoo_steam_core --test-tags /steam_erp_core --stop-after-init`). | **4/4 Implemented** *(Requires Odoo 17 container)* |

### 3.2. Formal Sign-Off Table

| Role / Stakeholder | Group ID | Review Scope | Status | Date |
| :--- | :--- | :--- | :--- | :--- |
| Technical Business Analyst | Owner (`BA × DEV × TEST`) | Consolidated 6-file Docs, Defect Log, Live Demo, CI Tests | **Approved** | `2026-12-21` |
| Admission Lead | `group_steam_erp_admission` | `BR-01` Enrollment, Credit Gate & Classroom Roster | **Ready for UAT** | Live demo ready |
| Academic / LMS Lead | `group_steam_erp_instructor` | `BR-03` P1 (`80%` Gate), eLearning Unlock, Check-In | **Ready for UAT** | Live demo ready |
| Warehouse & Asset Lead | `group_steam_erp_warehouse` | `FR-AMS-01` Auto QR, `BR-02` Shortage Alert, Maintenance | **Ready for UAT** | Live demo ready |
| Chief Accountant | `group_steam_erp_accountant` | Debt Ledger, Depreciation Cap, `PO-2026-0031`/`0032` AP Feed | **Ready for UAT** | Live demo ready |
| Branch Manager | `group_steam_erp_manager` | Remote Telegram Approval & Offboarding Asset Guard | **Ready for UAT** | Live demo ready |

### 3.3. Residual Risks & Phase 2 Backlog

| Risk ID | Area | Code Observation | Severity | Phase 2 Remediation |
| :--- | :--- | :--- | :--- | :--- |
| `RSK-01` | Config (`odoo.conf`) | `list_db = True` kept for local dev setup. | Medium | Override `list_db = False` in production deployments. |
| `RSK-02` | Multi-Branch GRN (`purchase_order.py`) | Hardcodes `'branch_code': 'HN01'` in `_create_assets_from_incoming_grn()`. | Medium | Derive from `picking.picking_type_id.warehouse_id.code`. |
| `RSK-03` | Concurrency (`sale_order.py`) | `processed_payment_keys` stored as JSON `Text` array on `sale.order`. | Medium | Extract `oms.payment.transaction` model with SQL `UNIQUE(idempotency_key)`. |
| `RSK-04` | Currency Precision (`sale_order.py`) | Uses `fields.Float(digits=(15, 2))` rather than `Monetary`. | Low | Migrate to `fields.Monetary` tied to `currency_id` (VND). |
| `RSK-05` | PO Remote Approval (`purchase_order.py`) | `PurchaseOrder.process_remote_approval` lacks the strict non-pending guard present on `SaleOrder`. | Low | Align state-transition guardrails across both models. |
| `RSK-06` | Asset Schedule Calendar (`ams_asset.py`) | Released assets clear `reserved_classroom_id`, limiting shared multi-slot bookings. | Low | Add `ams.asset.reservation` table keyed by `(asset_id, classroom_id, schedule_slot, date_range)`. |

---

## 4. Technical BA Interview Defense (5 Crisp STAR Bullets)

1. **`BR-01` Boundary Precision (`5,000,000` vs `5,000,001 VND`) — `sale_order.py`:** Eliminated manual credit leakage by specifying strict inequality `total_debt > credit_limit` (with `5M` fallback when `credit_limit <= 0`). Verified exact `5,000,000 VND` returns HTTP `201 CONFIRMED` (locking seat & kit) while `5,000,001 VND` holds resources at HTTP `202 PENDING_APPROVAL` (`TC-004`, `TC-005`).
2. **Idempotency Under Mobile/Webhook Retries (`BUG-001`) — `sale_order.py`:** Hardened `process_remote_approval` with explicit terminal-state short-circuits (`APPROVED` on `CONFIRMED`/`PAID_FULL`, `REJECTED` on `CANCELLED`) so double-tapping Telegram never double-decrements seats or double-charges tuition debt (`TC-009`, `TC-010`).
3. **Python `bool` Validation Trap (`BUG-010`) — `controllers/erp_api.py`:** Caught that `float(True)` silently evaluates to `1.0` in Python. Enforced `isinstance(value, bool)` rejection and `allow_zero=False` checks inside `_parse_non_negative_float`, returning clean HTTP `400 ERR_VALIDATION_FAILED` diagnostics (`TC-003`).
4. **Unbypassable `BR-03` Academic & Asset Guards — `lms_classroom.py`, `hr_employee.py`:** Enforced `>= 80%` marked attendance + instructor check-in *before* unlocking eLearning (`PRESENT` only) and auto-syncing `hr.attendance` (`LMS_AUTO_SYNC`). Placed `ERR_UNRETURNED_ASSETS` directly inside `hr.employee.write()` so offboarding cannot bypass unreturned asset checks via UI, CSV import, or API (`TC-021`–`TC-023`, `TC-049`, `TC-050`).
5. **Security Hygiene, RBAC Proof & Partial-GRN QA (`BUG-008`, `BUG-009`, `BUG-011`) — `odoo.conf`, `ir.model.access.csv`, `seed_data.xml`:** Stripped hardcoded DB password, enforced constant-time `hmac.compare_digest` API auth, locked 5-group least-privilege RBAC (`base.group_user` `1/0/0/0`) via host AST/CSV unit tests, and seeded partial-receipt `PO-2026-0032` (`8/10`) to prove real 3-way AP discrepancy handling (`TC-051`, `TC-060`–`TC-062`).
