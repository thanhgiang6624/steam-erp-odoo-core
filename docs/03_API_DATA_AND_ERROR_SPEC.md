# 03 — API Contracts, Data Model, RBAC & Error Code Specification

**Document ID:** `SPEC-ERP-CORE-001`  
**Module:** `addons/steam_erp_core` (Odoo 17 Community / PostgreSQL 15)  
**Artifact Type:** `[DEV / Architecture Specification]`  
**Related Docs:** [01_BRD_AND_PROCESS_FLOW.md](./01_BRD_AND_PROCESS_FLOW.md) | [02_USER_STORIES_AND_AC.md](./02_USER_STORIES_AND_AC.md) | [04_RTM.csv](./04_RTM.csv) | [05_TEST_CASES.csv](./05_TEST_CASES.csv) | [06_UAT_AND_DEFECT_LOG.md](./06_UAT_AND_DEFECT_LOG.md)

---

## 1. Entity-Relationship Diagram (ERD)

```mermaid
erDiagram
    RES_PARTNER {
        int id PK
        string name
        string student_code UK
        string tax_code
        float current_tuition_debt
        float credit_limit
        bool is_student
        bool is_vendor
        string parent_name
        string parent_phone
    }
    SALE_ORDER {
        int id PK
        string name
        int partner_id FK
        int classroom_id FK
        string idempotency_key UK
        float erp_amount_paid
        string erp_enrollment_state
        string approval_request_id
        string einvoice_number
        string einvoice_lookup_code
        text processed_payment_keys
    }
    LMS_CLASSROOM {
        int id PK
        string code UK
        string name
        string course_code
        int slide_channel_id FK
        int instructor_id FK
        string branch_code
        int max_capacity
        int available_seats
        string schedule_slot
        string state
    }
    LMS_SESSION {
        int id PK
        string session_code UK
        int classroom_id FK
        int instructor_id FK
        date session_date
        float start_time
        float end_time
        bool instructor_checked_in
        datetime instructor_checkin_time
        string state
    }
    LMS_SESSION_ATTENDANCE {
        int id PK
        int session_id FK
        int student_id FK
        string status
        bool content_unlocked
    }
    AMS_ASSET {
        int id PK
        string asset_code UK
        string qr_hash UK
        binary qr_code_image
        string category
        string branch_code
        int reserved_classroom_id FK
        int custodian_employee_id FK
        int purchase_order_id FK
        int picking_id FK
        float purchase_value
        float accumulated_depreciation
        int useful_life_months
        int usage_hours
        int maintenance_threshold_hours
        date next_maintenance_date
        string state
    }
    HR_EMPLOYEE {
        int id PK
        string name
        string employee_code UK
        string telegram_user_id UK
        string job_role
        string employment_status
    }
    HR_ATTENDANCE {
        int id PK
        int employee_id FK
        int classroom_id FK
        string session_code UK
        datetime check_in
        datetime check_out
        string source
    }
    PURCHASE_ORDER {
        int id PK
        string name
        int partner_id FK
        string ap_reconciliation_status
        string reconciliation_id
        string supplier_invoice_number
        string reconciliation_audit_hash
        text reconciliation_discrepancies
        string approval_request_id
    }
    STOCK_PICKING {
        int id PK
        string name
        int purchase_id FK
        string picking_type_code
        string state
        datetime date_done
    }

    RES_PARTNER ||--o{ SALE_ORDER : "enrolls"
    LMS_CLASSROOM ||--o{ SALE_ORDER : "hosts"
    LMS_CLASSROOM ||--o{ LMS_SESSION : "contains"
    LMS_CLASSROOM ||--o{ AMS_ASSET : "reserves"
    LMS_CLASSROOM }o--o{ RES_PARTNER : "student_ids"
    LMS_SESSION ||--o{ LMS_SESSION_ATTENDANCE : "tracks"
    RES_PARTNER ||--o{ LMS_SESSION_ATTENDANCE : "attends"
    HR_EMPLOYEE ||--o{ LMS_CLASSROOM : "instructs"
    HR_EMPLOYEE ||--o{ LMS_SESSION : "teaches"
    HR_EMPLOYEE ||--o{ HR_ATTENDANCE : "logs"
    HR_EMPLOYEE ||--o{ AMS_ASSET : "custodian"
    LMS_CLASSROOM ||--o{ HR_ATTENDANCE : "linked_class"
    RES_PARTNER ||--o{ PURCHASE_ORDER : "supplies"
    PURCHASE_ORDER ||--o{ STOCK_PICKING : "receives"
    PURCHASE_ORDER ||--o{ AMS_ASSET : "sources"
    STOCK_PICKING ||--o{ AMS_ASSET : "generates_qr"
```

---

## 2. State Machines

### 2.1. Enrollment Order (`sale.order.erp_enrollment_state`)
- `DRAFT` → `CONFIRMED` *(when `BR-01` `total_debt <= credit_limit`)*
- `DRAFT` → `PAID_FULL` *(when `BR-01` passes and `paid_amount >= tuition_fee > 0`)*
- `DRAFT` → `PENDING_APPROVAL` *(when `BR-01` `total_debt > credit_limit`)*
- `PENDING_APPROVAL` → `CONFIRMED` *(remote Telegram `APPROVED`)*
- `PENDING_APPROVAL` → `CANCELLED` *(remote Telegram `REJECTED`)*
- `CONFIRMED` → `PAID_FULL` *(payment webhook settles remaining balance; triggers E-Invoice)*

### 2.2. Classroom & Session (`lms.classroom.state`, `lms.session.state`)
- **Classroom:** `OPEN` → `IN_PROGRESS` *(instructor check-in)* → `COMPLETED`
- **Session:** `SCHEDULED` → `IN_PROGRESS` *(instructor check-in)* → `COMPLETED` *(`BR-03` Part 1 gate passed)*

### 2.3. Classroom Equipment (`ams.asset.state`)
- `AVAILABLE` → `RESERVED` *(`BR-02` enrollment confirmation)* → `ASSIGNED` *(instructor check-in)*
- `ASSIGNED` → `RESERVED` *(session completed with other open sessions remaining; custodian cleared)*
- `ASSIGNED` / `RESERVED` → `AVAILABLE` *(all open sessions completed or manually returned)*
- Any active state → `MAINTENANCE` → `AVAILABLE` / `RETIRED`

### 2.4. Purchase Order 3-Way AP Status (`purchase.order.ap_reconciliation_status`)
- `NOT_MATCHED` → `MATCHED` | `DISCREPANCY` | `READY_TO_PAY` *(updated via reconciliation callback; `payment_authorization == 'READY_TO_PAY'` takes precedence)*

### 2.5. Employee Offboarding Status (`hr.employee.employment_status`)
- `ACTIVE` → `OFFBOARDING` → `OFFBOARDED` *(strictly blocked by `BR-03` Part 2 if custodian holds any asset where `state not in ('AVAILABLE', 'RETIRED')`)*

---

## 3. Full 5-Group Least-Privilege RBAC Matrix

Defined in `addons/steam_erp_core/security/steam_erp_security.xml` (loaded strictly before `ir.model.access.csv` in `__manifest__.py`).

| ACL ID | Model Name | Group ID | Group Name | Implied Groups | R | W | C | D | Least-Privilege Rationale |
| :--- | :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `access_lms_classroom_user` | `lms.classroom` | `base.group_user` | Internal User (Baseline) | none | `1` | `0` | `0` | `0` | Baseline read-only visibility of classroom schedules |
| `access_lms_classroom_admission` | `lms.classroom` | `group_steam_erp_admission` | Admission Staff | `base.group_user` | `1` | `1` | `0` | `0` | Update enrollment details without creating/deleting classrooms |
| `access_lms_classroom_instructor` | `lms.classroom` | `group_steam_erp_instructor` | Instructor | `base.group_user` | `1` | `0` | `0` | `0` | View assigned classrooms & rosters without modifying capacity |
| `access_lms_classroom_manager` | `lms.classroom` | `group_steam_erp_manager` | Branch Manager | all 4 custom groups | `1` | `1` | `1` | `1` | Full CRUD lifecycle control over classrooms |
| `access_lms_session_user` | `lms.session` | `base.group_user` | Internal User (Baseline) | none | `1` | `0` | `0` | `0` | Baseline read-only session schedule view |
| `access_lms_session_instructor` | `lms.session` | `group_steam_erp_instructor` | Instructor | `base.group_user` | `1` | `1` | `1` | `0` | Create/update sessions & complete attendance without deleting |
| `access_lms_session_manager` | `lms.session` | `group_steam_erp_manager` | Branch Manager | all 4 custom groups | `1` | `1` | `1` | `1` | Full CRUD control over teaching sessions |
| `access_lms_session_attendance_user` | `lms.session.attendance` | `base.group_user` | Internal User (Baseline) | none | `1` | `0` | `0` | `0` | Baseline read-only attendance view |
| `access_lms_session_attendance_instructor` | `lms.session.attendance` | `group_steam_erp_instructor` | Instructor | `base.group_user` | `1` | `1` | `1` | `0` | Mark `PRESENT`/`ABSENT`/`EXCUSED` without deleting history |
| `access_lms_session_attendance_manager` | `lms.session.attendance` | `group_steam_erp_manager` | Branch Manager | all 4 custom groups | `1` | `1` | `1` | `1` | Full CRUD control over attendance records |
| `access_ams_asset_user` | `ams.asset` | `base.group_user` | Internal User (Baseline) | none | `1` | `0` | `0` | `0` | Baseline read-only asset & QR registry view |
| `access_ams_asset_warehouse` | `ams.asset` | `group_steam_erp_warehouse` | Warehouse & Asset Staff | `base.group_user` | `1` | `1` | `1` | `0` | Create/update QR assets & maintenance without deleting audit trail |
| `access_ams_asset_accountant` | `ams.asset` | `group_steam_erp_accountant` | Chief Accountant | `base.group_user` | `1` | `0` | `0` | `0` | Read-only audit access to `purchase_value` & depreciation |
| `access_ams_asset_manager` | `ams.asset` | `group_steam_erp_manager` | Branch Manager | all 4 custom groups | `1` | `1` | `1` | `1` | Full CRUD control over classroom equipment assets |

---

## 4. Standard JSON Envelope & Common Headers

All REST endpoints return **`snake_case` JSON** wrapped in the standard Envelope Pattern:

```json
{
  "success": true,
  "code": "SUCCESS",
  "message": "Operation succeeded",
  "data": {},
  "timestamp": "2026-12-21T10:00:00Z"
}
```

Error envelope:

```json
{
  "success": false,
  "code": "ERR_VALIDATION_FAILED",
  "message": "Missing or invalid required fields.",
  "errors": [
    {
      "field": "tuition_fee",
      "detail": "tuition_fee must be >= 0"
    }
  ],
  "timestamp": "2026-12-21T10:00:00Z"
}
```

**Security & Idempotency Headers:**
- `Content-Type: application/json`
- `X-Internal-Api-Key: <INTERNAL_SERVICE_SECRET>` *(required on all endpoints except `GET /api/v1/erp/health`; verified via `hmac.compare_digest`)*
- `X-Idempotency-Key: <unique-key>` *(accepted on enrollment & payment webhooks; fallback to body `idempotency_key`)*

---

## 5. Full 9 REST API JSON Contracts

| # | Direction | Method & Path | Auth | Success Code(s) |
| :-: | :--- | :--- | :---: | :--- |
| 1 | Public | `GET /api/v1/erp/health` | None | `200` (`SUCCESS`) |
| 2 | Inbound | `POST /api/v1/erp/oms/enrollments` | Internal Key | `200` (replay), `201` (`ENROLLMENT_CONFIRMED`), `202` (`PENDING_CREDIT_APPROVAL`) |
| 3 | Inbound | `POST /api/v1/erp/oms/payments/webhook` | Internal Key | `200` (`PAYMENT_RECORDED`) |
| 4 | Inbound | `POST /api/v1/erp/bpm/approvals/decision` | Internal Key | `200` (`APPROVAL_PROCESSED`) |
| 5 | Inbound | `POST /api/v1/erp/hrm/instructor-checkin` | Internal Key | `200` (`CHECKIN_RECORDED`) |
| 6 | Inbound | `GET /api/v1/erp/procurement/po-grn-summary/<po_number>` | Internal Key | `200` (`SUCCESS`) |
| 7 | Inbound | `POST /api/v1/erp/procurement/reconciliation-callback` | Internal Key | `200` (`AP_STATUS_UPDATED`) |
| 8 | Outbound | `POST {OMNICHANNEL_HUB_URL}/api/v1/hub/notifications/asset-maintenance` | Internal Key | `200` / `201` (best-effort) |
| 9 | Outbound | `POST {EINVOICE_BASE_URL}/api/v1/einvoice/tuition/issue` | Internal Key | `200` / `201` (`einvoice_*` saved on `sale.order`) |

### 5.1. `GET /api/v1/erp/health`
Response (`200`):
```json
{
  "success": true,
  "code": "SUCCESS",
  "message": "Odoo Core ERP is healthy.",
  "data": { "service": "steam_erp_core", "status": "UP" },
  "timestamp": "2026-12-21T10:00:00Z"
}
```

### 5.2. `POST /api/v1/erp/oms/enrollments`
Request:
```json
{
  "idempotency_key": "IDEMP-ENR-001",
  "source_channel": "LANDING_PAGE_STEAM",
  "student": {
    "full_name": "Nguyễn Minh An",
    "phone": "0912345678",
    "email": "an.nguyen@example.com",
    "parent_name": "Nguyễn Văn Bình",
    "parent_phone": "0987654321"
  },
  "course_code": "STEAM-ROBOTICS-101",
  "classroom_code": "CLS-HN01-T7CN",
  "tuition_fee": 8500000,
  "paid_amount": 3500000
}
```
Response (`201` `ENROLLMENT_CONFIRMED` when `total_debt <= 5,000,000`; `202` `PENDING_CREDIT_APPROVAL` when `> 5,000,000`):
```json
{
  "success": true,
  "code": "ENROLLMENT_CONFIRMED",
  "message": "Tạo đơn tuyển sinh, giữ chỗ lớp và khóa thiết bị thành công.",
  "data": {
    "order_id": 1,
    "order_name": "SO-2026-0001",
    "student_code": "STU-0001",
    "current_debt": 5000000.0,
    "status": "CONFIRMED",
    "reserved_asset_codes": ["KIT-RBT-014"]
  },
  "timestamp": "2026-12-21T10:00:00Z"
}
```

### 5.3. `POST /api/v1/erp/oms/payments/webhook`
Request:
```json
{
  "idempotency_key": "PAY-2026-001",
  "order_name": "SO-2026-0001",
  "amount": 5000000,
  "gateway": "VIETQR",
  "transaction_ref": "FT26355123456"
}
```
Response (`200`):
```json
{
  "success": true,
  "code": "PAYMENT_RECORDED",
  "message": "Ghi nhận thanh toán và kích hoạt lệnh xuất hóa đơn điện tử thành công.",
  "data": {
    "order_name": "SO-2026-0001",
    "payment_id": 1,
    "remaining_debt": 0.0,
    "order_status": "PAID_FULL",
    "einvoice_triggered": true
  },
  "timestamp": "2026-12-21T10:00:00Z"
}
```

### 5.4. `POST /api/v1/erp/bpm/approvals/decision`
Request:
```json
{
  "approval_request_id": "APR-2026-0002",
  "approval_type": "TUITION_CREDIT_LIMIT",
  "reference_code": "SO-2026-0002",
  "decision": "APPROVED",
  "approver_name": "Trần Quốc Bảo",
  "note": "Approved installment plan"
}
```
Response (`200`):
```json
{
  "success": true,
  "code": "APPROVAL_PROCESSED",
  "message": "Đã cập nhật kết quả phê duyệt APPROVED cho chứng từ SO-2026-0002.",
  "data": {
    "approval_request_id": "APR-2026-0002",
    "reference_code": "SO-2026-0002",
    "new_document_status": "CONFIRMED"
  },
  "timestamp": "2026-12-21T10:00:00Z"
}
```

### 5.5. `POST /api/v1/erp/hrm/instructor-checkin`
Request:
```json
{
  "instructor_code": "EMP-GV-012",
  "telegram_user_id": "554433221",
  "session_code": "SES-20261212-01",
  "classroom_code": "CLS-HN01-T7CN",
  "checkin_time": "2026-12-21T01:00:00Z"
}
```
Response (`200`):
```json
{
  "success": true,
  "code": "CHECKIN_RECORDED",
  "message": "Giảng viên đã check-in thành công. Thiết bị phòng học đã sẵn sàng.",
  "data": {
    "session_code": "SES-20261212-01",
    "instructor_name": "Lê Hoàng Nam",
    "assigned_assets": ["LAP-001", "PRJ-002"],
    "attendance_status": "IN_PROGRESS"
  },
  "timestamp": "2026-12-21T10:00:00Z"
}
```

### 5.6. `GET /api/v1/erp/procurement/po-grn-summary/<po_number>`
Response (`200`, seeded `PO-2026-0032` partial delivery `8/10`):
```json
{
  "success": true,
  "code": "SUCCESS",
  "message": "Lấy dữ liệu PO và GRN thành công.",
  "data": {
    "po_number": "PO-2026-0032",
    "vendor_tax_code": "0108889999",
    "vendor_name": "Công ty TNHH Thiết bị Giáo dục Công nghệ Việt",
    "po_status": "PURCHASE_CONFIRMED",
    "po_lines": [
      {
        "product_code": "KIT-SPIKE-PRIME",
        "product_name": "Bộ Lego Education Spike Prime",
        "ordered_qty": 10.0,
        "po_unit_price": 11500000.0,
        "vat_rate": 0
      }
    ],
    "grn_documents": [
      {
        "grn_number": "WH/IN/00046",
        "received_date": "2026-12-12T10:15:00Z",
        "state": "DONE",
        "received_lines": [
          { "product_code": "KIT-SPIKE-PRIME", "received_qty": 8.0 }
        ]
      }
    ]
  },
  "timestamp": "2026-12-21T10:00:00Z"
}
```

### 5.7. `POST /api/v1/erp/procurement/reconciliation-callback`
Request:
```json
{
  "po_number": "PO-2026-0032",
  "reconciliation_id": "REC-2026-0032",
  "supplier_invoice_number": "HD-VT-2026-099",
  "match_status": "DISCREPANCY",
  "payment_authorization": "HOLD",
  "audit_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "discrepancies": [
    { "field": "received_qty", "ordered": 10, "received": 8, "invoiced": 10 }
  ]
}
```
Response (`200`):
```json
{
  "success": true,
  "code": "AP_STATUS_UPDATED",
  "message": "Đã cập nhật trạng thái công nợ nhà cung cấp trên Odoo.",
  "data": { "po_number": "PO-2026-0032", "vendor_bill_status": "DISCREPANCY" },
  "timestamp": "2026-12-21T10:00:00Z"
}
```

### 5.8. Outbound — `POST {OMNICHANNEL_HUB_URL}/api/v1/hub/notifications/asset-maintenance`
```json
{
  "alert_id": "MNT-SHORTAGE-CLS-HN01-T7CN-A1B2C3",
  "asset_code": "SHORTAGE-HN01",
  "asset_name": "Thiếu thiết bị cho lớp CLS-HN01-T7CN",
  "branch_name": "HN01",
  "maintenance_type": "ASSET_SHORTAGE",
  "due_date": "2026-12-21",
  "usage_hours": 0
}
```
*(Also used by `ir_cron_ams_maintenance_alerts` with `maintenance_type: "PREVENTIVE_CYCLE"`.)*

### 5.9. Outbound — `POST {EINVOICE_BASE_URL}/api/v1/einvoice/tuition/issue`
```json
{
  "idempotency_key": "INV-SO-2026-0001",
  "order_name": "SO-2026-0001",
  "issue_date": "2026-12-21T10:00:00Z",
  "buyer": {
    "buyer_name": "Nguyễn Văn Bình",
    "student_name": "Nguyễn Minh An",
    "tax_code": "",
    "address": "Hà Nội",
    "email": "an.nguyen@example.com"
  },
  "items": [
    {
      "line_no": 1,
      "item_code": "STEAM-ROBOTICS-101",
      "item_name": "Khóa học Lập trình Robotics Cơ bản (16 buổi)",
      "unit": "Khóa",
      "quantity": 1.0,
      "unit_price": 8500000.0,
      "vat_rate": 0,
      "line_total": 8500000.0
    }
  ],
  "total_amount": 8500000.0,
  "currency": "VND"
}
```

---

## 6. Scheduled Jobs (`addons/steam_erp_core/data/cron_jobs.xml`)

| Cron XML ID | Interval | Method | Business Logic |
| :--- | :--- | :--- | :--- |
| `ir_cron_ams_maintenance_alerts` | Daily (`1 days`) | `ams.asset.cron_send_maintenance_alerts()` | Selects non-`RETIRED` assets where `usage_hours >= maintenance_threshold_hours` (default `100h`) OR `next_maintenance_date <= today + 3 days`; posts `PREVENTIVE_CYCLE` alert to Omnichannel Hub. |
| `ir_cron_ams_monthly_depreciation` | Monthly (`1 months`) | `ams.asset.cron_compute_monthly_depreciation()` | Selects non-`RETIRED` assets with `purchase_value > 0` and `accumulated_depreciation < purchase_value`; adds `purchase_value / useful_life_months` (default `36`), clamped strictly with `min(..., purchase_value)` rounded to 2 decimals (`BUG-012`). |

---

## 7. Complete Error & Status Code Catalog

| Code | Category | HTTP / Odoo | Source | Trigger Condition | Remediation |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `SUCCESS` | API_SUCCESS | `200` | `controllers/erp_api.py` | Health probe passes or PO/GRN summary retrieved | None |
| `ENROLLMENT_CONFIRMED` | API_SUCCESS | `200` / `201` | `controllers/erp_api.py` | `BR-01` passed (`total_debt <= credit_limit`) or replay | Proceed to payment / onboarding |
| `PENDING_CREDIT_APPROVAL` | API_SUCCESS | `200` / `202` | `controllers/erp_api.py` | `BR-01` exceeded (`total_debt > credit_limit`) | Wait for Manager Telegram decision |
| `PAYMENT_RECORDED` | API_SUCCESS | `200` | `controllers/erp_api.py` | Payment recorded (or idempotent replay) | Inspect `einvoice_triggered` & `remaining_debt` |
| `APPROVAL_PROCESSED` | API_SUCCESS | `200` | `controllers/erp_api.py` | `APPROVED` / `REJECTED` applied (or replay) | Check `new_document_status` |
| `CHECKIN_RECORDED` | API_SUCCESS | `200` | `controllers/erp_api.py` | Instructor checked in & assets `ASSIGNED` | Proceed to teaching & attendance |
| `AP_STATUS_UPDATED` | API_SUCCESS | `200` | `controllers/erp_api.py` | PO updated with 3-way match outcome & chatter | Review `ap_reconciliation_status` |
| `ERR_UNAUTHORIZED` | API_ERROR | `401` | `controllers/erp_api.py` | Missing/invalid `X-Internal-Api-Key` | Supply matching env secret |
| `ERR_INVALID_JSON` | API_ERROR | `400` | `controllers/erp_api.py` | Malformed JSON or non-object root | Send valid UTF-8 JSON object |
| `ERR_VALIDATION_FAILED` | API_ERROR | `400` | `controllers/erp_api.py` | Missing fields, bad enum, bool/non-numeric/negative amount | Inspect `errors[]` field list |
| `ERR_CLASSROOM_NOT_FOUND` | API_ERROR | `404` | `controllers/erp_api.py` | Unknown `classroom_code` | Verify `lms.classroom.code` |
| `ERR_NO_AVAILABLE_SEATS` | API_ERROR | `409` | `controllers/erp_api.py` | `classroom.available_seats <= 0` | Choose another class or raise capacity |
| `ERR_COURSE_NOT_FOUND` | API_ERROR | `404` | `controllers/erp_api.py` | Unknown `course_code` | Ensure product `default_code` matches |
| `ERR_ENROLLMENT_FAILED` | API_ERROR | `422` | `controllers/erp_api.py` | `ValidationError`/`UserError` during SO confirmation | Check seat/order constraints |
| `ERR_ORDER_NOT_FOUND` | API_ERROR | `404` | `controllers/erp_api.py` | Unknown `order_name` / `approval_request_id` | Verify `sale.order` reference |
| `ERR_PAYMENT_FAILED` | API_ERROR | `422` | `controllers/erp_api.py` | `amount <= 0` or order is `CANCELLED` | Send positive amount for active order |
| `ERR_APPROVAL_FAILED` | API_ERROR | `422` | `controllers/erp_api.py` | Order not `PENDING_APPROVAL` and not idempotent | Check order state |
| `ERR_PO_NOT_FOUND` | API_ERROR | `404` | `controllers/erp_api.py` | Unknown `po_number` | Verify `purchase.order.name` |
| `ERR_INVALID_APPROVAL_TYPE` | API_ERROR | `400` | `controllers/erp_api.py` | Unsupported `approval_type` | Use `TUITION_CREDIT_LIMIT` or `PURCHASE_ORDER` |
| `ERR_INSTRUCTOR_NOT_FOUND` | API_ERROR | `404` | `controllers/erp_api.py` | Unknown `employee_code` / `telegram_user_id` | Verify `hr.employee` mapping |
| `ERR_SESSION_NOT_FOUND` | API_ERROR | `404` | `controllers/erp_api.py` | Unknown `session_code` | Verify `lms.session.session_code` |
| `ERR_UNRETURNED_ASSETS` | MODEL_VALIDATION | `ValidationError` | `models/hr_employee.py` | Offboarding employee holding non-`AVAILABLE`/`RETIRED` asset | Return all custody assets before offboarding |
| `BR03_CHECKIN_REQUIRED` | MODEL_VALIDATION | `ValidationError` | `models/lms_classroom.py` | Complete session without `instructor_checked_in == True` | Perform instructor check-in first |
| `ERR_ATTENDANCE_BELOW_THRESHOLD` | MODEL_VALIDATION / DEMO_API | `ValidationError` / `422` | `models/lms_classroom.py`, `demo/run_demo.py` | Marked attendance `< 80%` of session students | Mark `>= 80%` of roster before closing |
| `SESSION_ALREADY_COMPLETED` | MODEL_VALIDATION | `ValidationError` | `models/lms_classroom.py` | Re-completing an already `COMPLETED` session | Do not re-close completed sessions |
