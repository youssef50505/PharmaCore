# الأدوار والصلاحيات (Roles & Permissions)

كل قواعد الأدوار متجمعة في ملف واحد: `backend/app/permissions.py`. السيرفر بيرجع الصفحات والحقوق المسموحة عند تسجيل الدخول، والواجهة بتبني القايمة منها.

## الأدوار

| الدور (Role) | المعنى |
| --- | --- |
| `admin` | المالك / المدير العام، بيشوف كل حاجة |
| `shift_manager` | دكتور مسؤول عن شيفت |
| `pharmacist` | دكتور صيدلي عادي في الشيفت |
| `assistant` | مساعد صيدلي وبيشتغل كاشير كمان (دور الكاشير اتدمج فيه في #231) |
| `delivery` | ديليفري |
| `inventory_manager` | مسؤول مخزون (متبقي من v1.0) |

### الألقاب (Role aliases)

عشان الكود القديم بيتحقق من الأدوار بالاسم، فيه aliases من غير تعديل كل endpoint:

- `shift_manager` بيعدي أي تحقق بيعديه `pharmacist` (ومنها حدود الخصم).
- `assistant` بيعدي أي تحقق بيعديه `cashier` (الاسم القديم بس، مفيش دور كاشير منفصل، والحسابات القديمة بتتنقل لـ assistant عند التشغيل).

القواعد اللي بتختلف (الربح، المالية، قفل الشيفت) مكتوبة بأدوار صريحة.

## مصفوفة الصفحات (Pages per role)

القايمة الجانبية في الواجهة بتتبني من `ROLE_PAGES`:

| الصفحة | admin | shift_manager | pharmacist | assistant | inventory_manager | delivery |
| --- | :-: | :-: | :-: | :-: | :-: | :-: |
| dashboard | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| pos | ✓ | ✓ | ✓ | ✓ | | |
| medicines | ✓ | ✓ | ✓ | ✓ | ✓ | |
| inventory | ✓ | ✓ | ✓ | | ✓ | |
| expirations | ✓ | ✓ | ✓ | | ✓ | |
| suppliers | ✓ | ✓ | ✓ | * | ✓ | |
| customers | ✓ | ✓ | ✓ | ✓ | ✓ | |
| finance | ✓ | | | | | |
| employees | ✓ | ✓ | | | | |
| shifts | ✓ | ✓ | ✓ | ✓ | | |
| hours | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| advances (السلف) | ✓ | | | | | |
| rota (جدول المناوبات) | ✓ | | | | | |
| reports | ✓ | ✓ | ✓ | | ✓ | |
| notifications | ✓ | ✓ | ✓ | ✓ | ✓ | |
| barcodes | ✓ | ✓ | ✓ | ✓ | ✓ | |
| branches | ✓ | | | | | |
| security | ✓ | | | | | |
| settings | ✓ | | | | | |

(المصدر: `ROLE_PAGES` في `permissions.py`، والمالك يشوفها حية في الإعدادات.)

\* الـ assistant بيشوف صفحة الموردين (suppliers) لو المالك شغل الإعداد `assistant_can_purchase` من صفحة الموظفين.

## مصفوفة الحقوق (Rights)

| الحق | مين |
| --- | --- |
| `see_profit` (الربح والتكلفة وقيمة المخزون) | `admin` بس |
| `finance` (صفحة المالية) | `admin` بس |
| `close_shift` (فتح/قفل الشيفت) | أي دور بيشتغل شيفت (افتراضي للكل)، والمالك يقدر يمنعه عن موظف معين بـ deny. الأرقام والمتوقع لسه مقصورة حسب الدور |
| `see_expected_cash` (المتوقع في الدرج قبل القفل) | `admin` بس، الباقي بيعد الدرج "على عمي" (blind) |
| `manage_staff` (إضافة/تعديل/إيقاف الموظفين) | `admin` بس |
| `view_staff` (عرض الموظفين) | `admin`, `shift_manager` |
| `purchases` (إنشاء/استلام أوامر الشراء) | `admin`, `shift_manager`, `pharmacist`, `inventory_manager` + `assistant` لو `assistant_can_purchase` شغال |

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

`role_view` في رد `/api/dashboard/summary`: مالك `owner`، مدير شيفت `shift`، صيدلي/مساعد/كاشير `sales`، ديليفري `hours`، مسؤول مخزون `stock`. الربح والتكلفة للمالك بس.
