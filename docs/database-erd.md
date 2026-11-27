# قاعدة البيانات: ERD والعلاقات (Database ERD and relations)

كل اللي هنا متولّد من `backend/app/models.py` بالأمر `python scripts/erd.py`، مش مرسوم بالإيد، فلو موديل اتغيّر شغّل الأمر تاني وهيتحدّث الـ dot والصور والجداول.

عدد الجداول **39**، علاقات FK **88**، قيود unique **2**، فهارس صريحة **101**.

## الصور حسب المنطقة

### المستخدمين والإعدادات

![المستخدمين والإعدادات](erd/auth-users.png)

### الموظفين والشيفتات والرواتب

![الموظفين والشيفتات والرواتب](erd/staff-shifts-payroll.png)

### نقطة البيع والمبيعات

![نقطة البيع والمبيعات](erd/pos-sales.png)

### المخزون والمشتريات والموردين

![المخزون والمشتريات والموردين](erd/inventory-purchasing.png)

### المالية

![المالية](erd/finance.png)

### التدقيق والإشعارات

![التدقيق والإشعارات](erd/audit-notifications.png)

## Mermaid

```mermaid
erDiagram
  medicines ||--o{ medicine_images : "medicine_id"
  branches ||--o{ notifications : "branch_id"
  branches ||--o{ users : "branch_id"
  users ||--o{ employee_advances : "user_id"
  users ||--o{ employee_advances : "created_by"
  users ||--o{ leaves : "user_id"
  branches ||--o{ leaves : "branch_id"
  users ||--o{ leaves : "created_by"
  users ||--o{ payroll_bonuses : "user_id"
  users ||--o{ payroll_bonuses : "created_by"
  users ||--o{ payroll_month_locks : "locked_by"
  suppliers ||--o{ purchase_orders : "supplier_id"
  branches ||--o{ purchase_orders : "branch_id"
  users ||--o{ purchase_orders : "created_by"
  users ||--o{ rota_entries : "user_id"
  users ||--o{ rota_entries : "created_by"
  users ||--o{ salary_history : "user_id"
  users ||--o{ salary_history : "changed_by"
  users ||--o{ work_sessions : "user_id"
  branches ||--o{ work_sessions : "branch_id"
  employee_advances ||--o{ advance_installments : "advance_id"
  users ||--o{ attendance : "user_id"
  branches ||--o{ attendance : "branch_id"
  work_sessions ||--o{ attendance : "session_id"
  users ||--o{ audit_logs : "user_id"
  work_sessions ||--o{ audit_logs : "session_id"
  branches ||--o{ audit_logs : "branch_id"
  branches ||--o{ expenses : "branch_id"
  users ||--o{ expenses : "recorded_by"
  work_sessions ||--o{ expenses : "session_id"
  medicines ||--o{ medicine_batches : "medicine_id"
  branches ||--o{ medicine_batches : "branch_id"
  suppliers ||--o{ medicine_batches : "supplier_id"
  purchase_orders ||--o{ medicine_batches : "purchase_order_id"
  purchase_orders ||--o{ purchase_order_items : "purchase_order_id"
  medicines ||--o{ purchase_order_items : "medicine_id"
  branches ||--o{ sales : "branch_id"
  customers ||--o{ sales : "customer_id"
  users ||--o{ sales : "cashier_id"
  work_sessions ||--o{ sales : "session_id"
  drivers ||--o{ sales : "driver_id"
  branches ||--o{ shifts : "branch_id"
  users ||--o{ shifts : "opened_by"
  users ||--o{ shifts : "closed_by"
  users ||--o{ shifts : "reopened_by"
  work_sessions ||--o{ shifts : "opened_session_id"
  work_sessions ||--o{ shifts : "closed_session_id"
  suppliers ||--o{ supplier_payments : "supplier_id"
  purchase_orders ||--o{ supplier_payments : "purchase_order_id"
  users ||--o{ supplier_payments : "paid_by"
  work_sessions ||--o{ supplier_payments : "session_id"
  branches ||--o{ supplier_payments : "branch_id"
  shifts ||--o{ cash_out_requests : "shift_id"
  branches ||--o{ cash_out_requests : "branch_id"
  users ||--o{ cash_out_requests : "requested_by"
  work_sessions ||--o{ cash_out_requests : "session_id"
  users ||--o{ cash_out_requests : "decided_by"
  expenses ||--o{ cash_out_requests : "expense_id"
  sales ||--o{ sale_items : "sale_id"
  medicines ||--o{ sale_items : "medicine_id"
  medicine_batches ||--o{ sale_items : "batch_id"
  sales ||--o{ sale_returns : "sale_id"
  branches ||--o{ sale_returns : "branch_id"
  users ||--o{ sale_returns : "user_id"
  shifts ||--o{ shift_handovers : "shift_id"
  users ||--o{ shift_handovers : "from_user_id"
  users ||--o{ shift_handovers : "to_user_id"
  shifts ||--o{ shift_members : "shift_id"
  users ||--o{ shift_members : "user_id"
  medicines ||--o{ stock_movements : "medicine_id"
  medicine_batches ||--o{ stock_movements : "batch_id"
  branches ||--o{ stock_movements : "branch_id"
  users ||--o{ stock_movements : "user_id"
  work_sessions ||--o{ stock_movements : "session_id"
  branches ||--o{ stock_transfers : "from_branch_id"
  branches ||--o{ stock_transfers : "to_branch_id"
  medicines ||--o{ stock_transfers : "medicine_id"
  medicine_batches ||--o{ stock_transfers : "from_batch_id"
  users ||--o{ stock_transfers : "created_by"
  suppliers ||--o{ supplier_credit_notes : "supplier_id"
  medicine_batches ||--o{ supplier_credit_notes : "batch_id"
  purchase_orders ||--o{ supplier_credit_notes : "purchase_order_id"
  medicines ||--o{ supplier_credit_notes : "medicine_id"
  users ||--o{ supplier_credit_notes : "created_by"
  sale_returns ||--o{ sale_return_items : "return_id"
  sale_items ||--o{ sale_return_items : "sale_item_id"
  medicines ||--o{ sale_return_items : "medicine_id"
  medicine_batches ||--o{ sale_return_items : "batch_id"
```

## علاقات FK وسلوك الحذف

| Table | Column | References | ON DELETE |
| --- | --- | --- | --- |
| medicine_images | medicine_id | medicines.id | CASCADE |
| notifications | branch_id | branches.id | NO ACTION |
| users | branch_id | branches.id | NO ACTION |
| employee_advances | user_id | users.id | NO ACTION |
| employee_advances | created_by | users.id | NO ACTION |
| leaves | user_id | users.id | NO ACTION |
| leaves | branch_id | branches.id | NO ACTION |
| leaves | created_by | users.id | NO ACTION |
| payroll_bonuses | user_id | users.id | NO ACTION |
| payroll_bonuses | created_by | users.id | NO ACTION |
| payroll_month_locks | locked_by | users.id | NO ACTION |
| purchase_orders | supplier_id | suppliers.id | NO ACTION |
| purchase_orders | branch_id | branches.id | NO ACTION |
| purchase_orders | created_by | users.id | NO ACTION |
| rota_entries | user_id | users.id | NO ACTION |
| rota_entries | created_by | users.id | NO ACTION |
| salary_history | user_id | users.id | NO ACTION |
| salary_history | changed_by | users.id | NO ACTION |
| work_sessions | user_id | users.id | NO ACTION |
| work_sessions | branch_id | branches.id | NO ACTION |
| advance_installments | advance_id | employee_advances.id | NO ACTION |
| attendance | user_id | users.id | NO ACTION |
| attendance | branch_id | branches.id | NO ACTION |
| attendance | session_id | work_sessions.id | NO ACTION |
| audit_logs | user_id | users.id | NO ACTION |
| audit_logs | session_id | work_sessions.id | RESTRICT |
| audit_logs | branch_id | branches.id | RESTRICT |
| expenses | branch_id | branches.id | NO ACTION |
| expenses | recorded_by | users.id | NO ACTION |
| expenses | session_id | work_sessions.id | RESTRICT |
| medicine_batches | medicine_id | medicines.id | NO ACTION |
| medicine_batches | branch_id | branches.id | NO ACTION |
| medicine_batches | supplier_id | suppliers.id | NO ACTION |
| medicine_batches | purchase_order_id | purchase_orders.id | NO ACTION |
| purchase_order_items | purchase_order_id | purchase_orders.id | NO ACTION |
| purchase_order_items | medicine_id | medicines.id | NO ACTION |
| sales | branch_id | branches.id | NO ACTION |
| sales | customer_id | customers.id | NO ACTION |
| sales | cashier_id | users.id | NO ACTION |
| sales | session_id | work_sessions.id | RESTRICT |
| sales | driver_id | drivers.id | RESTRICT |
| shifts | branch_id | branches.id | NO ACTION |
| shifts | opened_by | users.id | NO ACTION |
| shifts | closed_by | users.id | NO ACTION |
| shifts | reopened_by | users.id | NO ACTION |
| shifts | opened_session_id | work_sessions.id | RESTRICT |
| shifts | closed_session_id | work_sessions.id | RESTRICT |
| supplier_payments | supplier_id | suppliers.id | NO ACTION |
| supplier_payments | purchase_order_id | purchase_orders.id | NO ACTION |
| supplier_payments | paid_by | users.id | NO ACTION |
| supplier_payments | session_id | work_sessions.id | RESTRICT |
| supplier_payments | branch_id | branches.id | NO ACTION |
| cash_out_requests | shift_id | shifts.id | NO ACTION |
| cash_out_requests | branch_id | branches.id | NO ACTION |
| cash_out_requests | requested_by | users.id | NO ACTION |
| cash_out_requests | session_id | work_sessions.id | RESTRICT |
| cash_out_requests | decided_by | users.id | NO ACTION |
| cash_out_requests | expense_id | expenses.id | SET NULL |
| sale_items | sale_id | sales.id | NO ACTION |
| sale_items | medicine_id | medicines.id | NO ACTION |
| sale_items | batch_id | medicine_batches.id | NO ACTION |
| sale_returns | sale_id | sales.id | NO ACTION |
| sale_returns | branch_id | branches.id | NO ACTION |
| sale_returns | user_id | users.id | NO ACTION |
| shift_handovers | shift_id | shifts.id | NO ACTION |
| shift_handovers | from_user_id | users.id | NO ACTION |
| shift_handovers | to_user_id | users.id | NO ACTION |
| shift_members | shift_id | shifts.id | NO ACTION |
| shift_members | user_id | users.id | NO ACTION |
| stock_movements | medicine_id | medicines.id | NO ACTION |
| stock_movements | batch_id | medicine_batches.id | NO ACTION |
| stock_movements | branch_id | branches.id | NO ACTION |
| stock_movements | user_id | users.id | NO ACTION |
| stock_movements | session_id | work_sessions.id | RESTRICT |
| stock_transfers | from_branch_id | branches.id | NO ACTION |
| stock_transfers | to_branch_id | branches.id | NO ACTION |
| stock_transfers | medicine_id | medicines.id | NO ACTION |
| stock_transfers | from_batch_id | medicine_batches.id | NO ACTION |
| stock_transfers | created_by | users.id | NO ACTION |
| supplier_credit_notes | supplier_id | suppliers.id | NO ACTION |
| supplier_credit_notes | batch_id | medicine_batches.id | NO ACTION |
| supplier_credit_notes | purchase_order_id | purchase_orders.id | NO ACTION |
| supplier_credit_notes | medicine_id | medicines.id | NO ACTION |
| supplier_credit_notes | created_by | users.id | NO ACTION |
| sale_return_items | return_id | sale_returns.id | NO ACTION |
| sale_return_items | sale_item_id | sale_items.id | NO ACTION |
| sale_return_items | medicine_id | medicines.id | NO ACTION |
| sale_return_items | batch_id | medicine_batches.id | NO ACTION |

## قيود unique

| Table | Columns |
| --- | --- |
| branches | code |
| stock_transfers | transfer_number |

## الفهارس الصريحة

| Table | Index | Columns | Kind |
| --- | --- | --- | --- |
| branches | ix_branches_id | id |  |
| customers | ix_customers_id | id |  |
| customers | ix_customers_phone | phone | unique |
| drivers | ix_drivers_id | id |  |
| idempotency_keys | ix_idempotency_keys_id | id |  |
| idempotency_keys | uq_idempotency_user_key | user_id, key | unique |
| idempotency_keys | ix_idempotency_keys_expires_at | expires_at |  |
| medicines | ix_medicines_name_ar | name_ar |  |
| medicines | ix_medicines_category | category |  |
| medicines | ix_medicines_active_ingredient | active_ingredient |  |
| medicines | ix_medicines_name_en | name_en |  |
| medicines | ix_medicines_id | id |  |
| medicines | ix_medicines_barcode | barcode | unique |
| revoked_tokens | ix_revoked_tokens_expires_at | expires_at |  |
| suppliers | ix_suppliers_id | id |  |
| notifications | ix_notifications_id | id |  |
| notifications | ix_notifications_created_at | created_at |  |
| users | ix_users_id | id |  |
| users | ix_users_username | username | unique |
| employee_advances | ix_employee_advances_id | id |  |
| employee_advances | ix_employee_advances_user_id | user_id |  |
| leaves | ix_leaves_id | id |  |
| leaves | ix_leaves_user_id | user_id |  |
| payroll_bonuses | ix_payroll_bonuses_month | month |  |
| payroll_bonuses | uq_payroll_bonus_user_month | user_id, month | unique |
| payroll_bonuses | ix_payroll_bonuses_id | id |  |
| payroll_bonuses | ix_payroll_bonuses_user_id | user_id |  |
| purchase_orders | ix_purchase_orders_po_number | po_number | unique |
| purchase_orders | ix_purchase_orders_id | id |  |
| rota_entries | ix_rota_entries_user_id | user_id |  |
| rota_entries | ix_rota_entries_id | id |  |
| salary_history | ix_salary_history_id | id |  |
| salary_history | ix_salary_history_user_id | user_id |  |
| work_sessions | ix_work_sessions_id | id |  |
| work_sessions | ix_work_sessions_status | status |  |
| work_sessions | ix_work_sessions_started_at | started_at |  |
| work_sessions | ix_work_sessions_user_id | user_id |  |
| work_sessions | ix_work_sessions_branch_id | branch_id |  |
| advance_installments | ix_advance_installments_id | id |  |
| advance_installments | ix_advance_installments_advance_id | advance_id |  |
| advance_installments | ix_advance_installments_period | period |  |
| attendance | ix_attendance_id | id |  |
| attendance | ix_attendance_session_id | session_id |  |
| attendance | ix_attendance_user_date | user_id, work_date |  |
| audit_logs | ix_audit_logs_id | id |  |
| audit_logs | ix_audit_logs_session_id | session_id |  |
| audit_logs | ix_audit_logs_action | action |  |
| audit_logs | ix_audit_logs_created_at | created_at |  |
| expenses | ix_expenses_session_id | session_id |  |
| expenses | ix_expenses_branch_id | branch_id |  |
| expenses | ix_expenses_id | id |  |
| expenses | ix_expenses_expense_date | expense_date |  |
| medicine_batches | ix_medicine_batches_medicine_id | medicine_id |  |
| medicine_batches | ix_medicine_batches_expiry_date | expiry_date |  |
| medicine_batches | ix_medicine_batches_batch_number | batch_number |  |
| medicine_batches | ix_medicine_batches_branch_id | branch_id |  |
| medicine_batches | ix_medicine_batches_id | id |  |
| purchase_order_items | ix_purchase_order_items_id | id |  |
| sales | ix_sales_idempotency_key | idempotency_key | unique |
| sales | ix_sales_session_id | session_id |  |
| sales | ix_sales_branch_id | branch_id |  |
| sales | ix_sales_created_at | created_at |  |
| sales | ix_sales_id | id |  |
| sales | ix_sales_invoice_number | invoice_number | unique |
| sales | ix_sales_cashier_id | cashier_id |  |
| sales | ix_sales_status | status |  |
| shifts | ix_shifts_id | id |  |
| shifts | ix_shifts_branch_id | branch_id |  |
| shifts | uq_shifts_one_open_per_branch | branch_id | unique |
| shifts | ix_shifts_status | status |  |
| shifts | ix_shifts_opened_at | opened_at |  |
| supplier_payments | ix_supplier_payments_session_id | session_id |  |
| supplier_payments | ix_supplier_payments_branch_id | branch_id |  |
| supplier_payments | ix_supplier_payments_id | id |  |
| cash_out_requests | ix_cash_out_requests_shift_id | shift_id |  |
| cash_out_requests | ix_cash_out_requests_id | id |  |
| cash_out_requests | ix_cash_out_requests_status | status |  |
| sale_items | ix_sale_items_medicine_id | medicine_id |  |
| sale_items | ix_sale_items_id | id |  |
| sale_items | ix_sale_items_sale_id | sale_id |  |
| sale_returns | ix_sale_returns_created_at | created_at |  |
| sale_returns | ix_sale_returns_sale_id | sale_id |  |
| sale_returns | ix_sale_returns_id | id |  |
| sale_returns | ix_sale_returns_branch_id | branch_id |  |
| shift_handovers | ix_shift_handovers_id | id |  |
| shift_handovers | ix_shift_handovers_shift_id | shift_id |  |
| shift_handovers | ix_shift_handovers_created_at | created_at |  |
| shift_members | ix_shift_members_shift_id | shift_id |  |
| shift_members | ix_shift_members_user_id | user_id |  |
| shift_members | ix_shift_members_id | id |  |
| stock_movements | ix_stock_movements_medicine_id | medicine_id |  |
| stock_movements | ix_stock_movements_branch_id | branch_id |  |
| stock_movements | ix_stock_movements_session_id | session_id |  |
| stock_movements | ix_stock_movements_created_at | created_at |  |
| stock_movements | ix_stock_movements_id | id |  |
| stock_transfers | ix_stock_transfers_id | id |  |
| supplier_credit_notes | ix_supplier_credit_notes_id | id |  |
| supplier_credit_notes | ix_supplier_credit_notes_credit_number | credit_number | unique |
| sale_return_items | ix_sale_return_items_id | id |  |
| sale_return_items | ix_sale_return_items_return_id | return_id |  |
| sale_return_items | ix_sale_return_items_sale_item_id | sale_item_id |  |

## أعمدة بتشاور على صفوف من غير FK

الأعمدة دي شكلها مفتاح أجنبي بس مش معرّفة `ForeignKey`، فقاعدة البيانات مش هتمنع صف يتيم فيها:

| Table | Column |
| --- | --- |
| idempotency_keys | user_id |
| suppliers | tax_id |
| work_sessions | device_id |
| audit_logs | entity_id |
| stock_movements | reference_id |

## العلاقات بالكلام

- **الفرع (branches) هو محور العزل**: المستخدم والشيفت والبيعة والمصروف وأمر الشراء وحركة المخزون كلهم بيشاوروا
  على فرع، والسيرفر بيفلتر بالفرع لكل دور غير المالك مش الواجهة بس.
- **المستخدم (users)** هو الموظف: فرع، دور، `weekly_off`. كل عملية بتتسجل بمين عملها (`sales.cashier_id`،
  `expenses.recorded_by`، `audit_logs.user_id`، و`created_by` في السلف والإجازات والبونص).
- **الحضور والشيفت**: `attendance` صف لكل موظف في اليوم، `work_sessions` الجلسة الفعلية وربطها بالشيفت،
  `shift_members` الموظفين على الشيفت، `shift_handovers` تسليم الدرج، و`cash_out_requests` مصروف من الدرج بموافقة.
- **الرواتب**: `salary_history` تاريخ المرتب، `employee_advances` + `advance_installments` السلف وأقساطها،
  `payroll_bonuses` البونص، `payroll_month_locks` قفل الشهر.
- **نقطة البيع**: `sales` الفاتورة و`sale_items` بنودها؛ كل بند بيشاور على الدوا والتشغيلة وبيخزّن نسخة من الاسم
  والسعر وقت البيع، فالفاتورة القديمة ما بتتأثرش بتغيير الدوا. `customers` العميل والولاء والدين، `drivers` التوصيل.
- **المخزون والمشتريات**: `medicines` الدوا (عام على الفروع)، `medicine_batches` التشغيلات والصلاحية والكميات،
  `stock_movements` كل حركة بمين وإمتى، `purchase_orders` + `purchase_order_items`، `supplier_payments`،
  `supplier_credit_notes`، و`stock_transfers` التحويل بين الفروع.
- **التدقيق**: `audit_logs` صف لكل حدث مهم (مين، إمتى، أي فرع، أي جلسة)، `notifications` التنبيهات،
  `sequence_counters` عدادات أرقام الفواتير وأوامر الشراء.

