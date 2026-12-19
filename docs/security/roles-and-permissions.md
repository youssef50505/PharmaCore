# الأدوار والصلاحيات (Roles & Permissions)

كل قواعد الأدوار متجمعة في ملف واحد: `backend/app/core/permissions.py`. السيرفر بيرجع الصفحات والحقوق المسموحة عند تسجيل الدخول، والواجهة بتبني القايمة منها.

## الأدوار — أربعة بس

| الدور (Role) | المعنى |
| --- | --- |
| `admin` | المالك (بيظهر في الواجهة "صاحب الصيدلية" / owner)، بيشوف كل حاجة |
| `pharmacist` | أي دكتور: بيبيع ويشتري ويدير المخزون ويقفل الشيفت |
| `assistant` | مساعد صيدلي (بيقوم كمان بشغل الكاشير القديم) |
| `delivery` | ديليفري |

### الأدوار القديمة اتدمجت

الأدوار `cashier` و`shift_manager` و`inventory_manager` اتلغت واتدمجت في الأربعة فوق
(`MERGED_ROLES`): الكاشير → مساعد، ومدير الشيفت ومسؤول المخزون → صيدلي.
عند إقلاع الباك إند أي حساب قديم بدور ملغي بينقل تلقائيا لدوره الجديد، ودوره القديم بيتخزن
في `users.previous_role` عشان الدمج يتراجع بأمان لو لزم:

```sql
UPDATE users SET role = previous_role, previous_role = NULL
WHERE previous_role IN ('cashier', 'shift_manager', 'inventory_manager');
```

### الألقاب (Role aliases)

عشان الكود القديم بيتحقق من الأدوار بالاسم، فيه aliases من غير تعديل كل endpoint:

- `pharmacist` بيعدي أي تحقق بيعديه `shift_manager` أو `inventory_manager` (ومنها حدود الخصم وأوامر الشراء).
- `assistant` بيعدي أي تحقق بيعديه `cashier`.

القواعد اللي بتختلف (الربح، المالية) مكتوبة بأدوار صريحة.

## مصفوفة الصفحات (Pages per role)

القايمة الجانبية في الواجهة بتتبني من `ROLE_PAGES`:

| الصفحة | admin | pharmacist | assistant | delivery |
| --- | :-: | :-: | :-: | :-: |
| dashboard | ✓ | ✓ | ✓ | ✓ |
| pos | ✓ | ✓ | ✓ | |
| medicines | ✓ | ✓ | ✓ | |
| inventory | ✓ | ✓ | | |
| expirations | ✓ | ✓ | | |
| suppliers | ✓ | ✓ | * | |
| customers | ✓ | ✓ | ✓ | |
| finance | ✓ | | | |
| employees | ✓ | ✓ | | |
| shifts | ✓ | ✓ | ✓ | |
| hours | ✓ | ✓ | ✓ | ✓ |
| advances | ✓ | | | |
| rota | ✓ | | | |
| reports | ✓ | ✓ | | |
| notifications | ✓ | ✓ | ✓ | |
| barcodes | ✓ | ✓ | ✓ | |
| branches | ✓ | | | |
| security | ✓ | | | |
| settings | ✓ | | | |
| digest | ✓ | | | |

\* الـ assistant بيشوف صفحة الموردين (suppliers) لو المالك شغل الإعداد `assistant_can_purchase` من صفحة الموظفين.

## مصفوفة الحقوق (Rights)

| الحق | مين |
| --- | --- |
| `see_profit` (الربح والتكلفة وقيمة المخزون) | `admin` بس |
| `finance` (صفحة المالية) | `admin` بس |
| `close_shift` (فتح/قفل الشيفت) | أي دور بيشتغل شيفت (قاعدة المالك)، والمالك يقدر يمنع موظف معين |
| `manage_drawer` (السحوبات من الدرج وحساسية تبديل المستخدم) | `admin`, `pharmacist` (زي مدير الشيفت القديم) |
| `see_shift_figures` (أرقام مبيعات الشيفت) | `admin`, `pharmacist` |
| `see_expected_cash` (المتوقع في الدرج قبل القفل) | `admin` بس، الباقي بيعد الدرج "على عمي" (blind) |
| `manage_staff` (إضافة/تعديل/إيقاف الموظفين) | `admin` بس |
| `view_staff` (عرض الموظفين) | `admin`, `pharmacist` |
| `purchases` (إنشاء/استلام أوامر الشراء) | `admin`, `pharmacist` + `assistant` لو `assistant_can_purchase` شغال |

## فين بيتطبق ده؟

- `require_roles([...])` على مستوى الـ endpoint (بيرجع 403 لو الدور مش مسموح).
- `require_purchase_access` على إنشاء واستلام أوامر الشراء، وبيحترم `can_purchase()` بما فيها إعداد الـ assistant.
- `branch_scope` بيقيد أي مستخدم مش admin على فرعه هو بس (query وbody)، و"كل الفروع" للـ admin بس.
- إخفاء الربح بيتم في الـ dashboard والتقارير وتصدير المالية: أي حد مش `admin` مبيلاقيش الأرقام دي أصلا في الرد.

## صلاحيات لكل موظف (Overrides)

فوق الدور، المالك يقدر يزود أو يمنع صلاحيات لموظف معين (`perm_allow` / `perm_deny`) من صفحة الموظفين.
- المفاتيح: الحقوق (`see_profit`, `close_shift`, `see_expected_cash`, `manage_staff`, `view_staff`, `purchases`, `finance`) والصفحات (`page:<اسم>`).
- المنع يغلب السماح، والسماح يغلب افتراضي الدور.
- بتتطبق في السيرفر عن طريق `require_capability`، مش في القايمة بس.
- الـ endpoint: `PUT /api/users/{id}/permissions`.

## الداشبورد حسب الدور

`role_view` في رد `/api/dashboard/summary`: مالك `owner`، صيدلي/مساعد `sales` (مبيعاته هو)، ديليفري `hours`. الربح والتكلفة للمالك بس.
