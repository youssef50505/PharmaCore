# مراجعة الـfixtures: طريقة واحدة تشتغل

**السؤال:** إزاي تعرف إن تست فرونت بيجرّب شكل رد **مش موجود في الإنتاج**؟
**الإجابة:** تمسك الرد اللي التست نفسه قدّمه، وتربطه بالـendpoint اللي التست نادى عليه، وتقارنه برد السيرفر الحقيقي.

---

## اللي فشل (ومتحاولش تكرره)

| المحاولة | ليه فشلت |
|---|---|
| **١. ربط ساكن بالنص** — أول `{` بعد أول `/api/...` في الملف | الملف فيه عشر شاشات؛ الـfixture بيقع تحت الـroute الغلط. طلّع ٣٧٢ "عيب" معظمهم كدب. |
| **٢. تقاطع الأسماء** — "الحقل ده مش موجود في سورس الباكند خالص" | الباكند بيسمّي الحقول في dicts متفرقة؛ الحقل بيبان "مش موجود" وهو موجود. طلّع ٤ نتايج كلها artifacts. |
| **٣. component → routes من السورس** — تقرا `apiRequest('/api/...')` من الشاشة | الشاشات بتبني الـURL من template strings (`/api/customers/${id}/account`)، والـ`/api/reports/${tab}` مش سترينج ثابت. مجموعة الـroutes تبقى ناقصة، وكل حقل في الـfixture يبان ghost. |

**القاعدة اللي طلعت من التلاتة:** الربط بين الـfixture والـendpoint **مش بيتعمل من النص**. لازم يتمسك وقت التشغيل.

---

## اللي بيشتغل

**١) اعترض `Response` مش `fetch`.**
كل تست بيعمل `vi.stubGlobal('fetch', ...)` وبيغطي على أي wrapper لـ`fetch`. لكن كل تست كمان بيبني ردّه بـ`new Response(...)`. اعتراض الـconstructor بيمسك كل body من غير ما يتأثر بالـstub.

`tools/qc/qc-capture.ts` (بيتحمّل كـsetup file إضافي، جنب باقي أدوات QC — مش جوه شجرة الفرونت):

```ts
const Orig = globalThis.Response;
class QcResponse extends Orig {
  constructor(body, init) {
    super(body, init);
    if (typeof body === 'string' && /^[\[{]/.test(body.trim())) {
      fs.appendFileSync(LOG, JSON.stringify({ body, stack: new Error().stack }) + '\n');
    }
  }
}
globalThis.Response = QcResponse;
```

**٢) خد إطار الاستاك الأخير اللي في ملف التست، مش الأول.**
الإطار الأول هو سطر الـ`json()` helper (سطر واحد في كل الملف)، فكل الـbodies بتتجمّع في نقطة واحدة وتختلط. **الإطار الأخير** هو سطر الاستدعاء الحقيقي — يعني `VatReturnPanel.test.tsx:34` مش `:27`. أول مرة عملتها بالعكس وضاعت الحالة الحقيقية الوحيدة وسط الخلط.

**٣) خد شكل الرد الحقيقي من سيرفر شغّال، وشكل متداخل.**
شغّل الباكند على قاعدة مزروعة، وضرب نفس الـendpoint بالتوكن. الشكل = مفاتيح المستوى الأول **زائد** مفاتيح أي dict جوّه قايمة أو dict (مستويين لتحت). من غير التداخل، `/api/einvoice/status` بيبان ناقص حقول صفوفه، و`/api/catalog/vat-treatment` كمان.

**٤) الـseed لازم يرجّع صفوف.**
لو الـendpoint رجّع `[]` (مفيش شركات تأمين، مفيش فترة مقفولة)، كل حقول الـfixture بتبان ghosts وهو مش عيب. اعتبر الـroute "مش متقاس" واقلبها في السورس: `period_close.py:72` فيه `closed_at` فعلًا، و`insurance_service.py:26` فيه `_COMPANY_EDITABLE`.

**٥) اقارن كل method بنفسه.**
`PATCH /api/catalog/vat-treatment/7` بيرجّع `{id, tax_treatment}`؛ `GET` بيرجّع `{candidates, classified, ...}`. لو نسبت رد الـPATCH للـGET هتطلع عيب وهمي.

---

## معيار الحكم

الحقل يبقى **عيب** لما التلاتة يتحققوا:
1. موجود في الـfixture، **و**
2. مش موجود في رد السيرفر الحقيقي (مستوى أول + متداخل)، **و**
3. **الشاشة بتقراه** (`\.field` أو `['field']` في سورس الـcomponent).

لو (٣) مش متحقق، الحقل زيادة مش مؤثرة، مش عيب. لو (١) و(٣) بس، دي مشكلة تانية: الشاشة بتقرا حقل السيرفر مش بيبعته — وده عيب منتج مش عيب تست، ولازم يتقاس على الشاشة الحقيقية.

---

## التشغيل

```bash
# ١) سجّل الردود اللي التستات بتقدّمها
cd frontend
rm -f /tmp/qc/capture.jsonl
QC_LOG=/tmp/qc/capture.jsonl npx vitest run --config qc.vitest.config.ts

# ٢) شغّل الباكند على قاعدة مزروعة، وبعدين
python3 /tmp/qc/site_audit.py     # بيطبع: sites judged / endpoints sampled / rows where the component reads one
```

`qc.vitest.config.ts` بيوسّع `include` للمسار المطلوب؛ `qc-capture.ts` هو الـsetup الإضافي.

---

## الحدود

- الـseed لازم يغطي الـendpoint، وإلا النتيجة "مش متقاس" مش "سليم".
- الـroutes اللي بتبني الـURL بشكل غير مباشر (query builder، aliases) لسه محتاجة مراجعة يدوية لو ظهرت في القايمة.
- الطريقة بتثبت **إن الحقل مش موجود في الرد**؛ مش بتثبت إن الشاشة هتتصرف غلط — ده بيتقاس على الشاشة بـpixels.

**النتيجة على مسار التقارير/المالية (١٣٩ نقطة fixture، ٢٥ endpoint متقاس):** حالة واحدة مؤكدة — `VatReturnPanel.test.tsx:34` → `/api/reports/vat` → `tax_rate` و`refund_gap` (مسجلة في #2005). الباقي اتفحص وطلع كدب من الأربع أسباب فوق.

---

## التوسّع الأول: POS والشفتات والعملاء

**٢٨٠ نقطة fixture، ١٦٨٠ رد اتسجلوا من التستات.** النتيجة: **صفر حالات مؤكدة** زيادة على حالة #2005.

كل مرشح اتفحص وطلع كدب، والسبب دايمًا واحد من التلاتة:

| المرشح | ليه كدب |
|---|---|
| `POSPage.held*.test.tsx` → `held_invoice, sale_payload, price_changes, stock, notices` | دي رد **`POST /api/held-invoices/{id}/resume`** (`held_service.py:608`)، والقياس اتضرب على **`GET /api/held-invoices`** (قايمة). method مختلف. |
| `ShiftsPage.close-reason` → `sessions_ended, slip` | رد **إقفال** الشفت (`shift_lifecycle.py:205`)، مش رد `GET /api/shifts/current`. |
| `ShiftsPage.float` → `float_notice` | رد **`POST /api/shifts/open`** (`shift_lifecycle.py:282`). |
| `POSPage.recent` → `code, phone, address` | السيرفر بيرجّعهم فعلًا (`customers_service.py:52`)، بس القاعدة المزروعة ماعندهاش عميل ببيعة مكتملة، فالرد رجع `[]`. |
| `ShiftsPage.reason:20` → `code` | ده **جسم خطأ** (`{detail, code}`) والشاشة بتقرا `e?.code`، مش حقل مستخدم. |
| `VatTreatmentPanel:44` → `tax_treatment` | رد **`PATCH`** مش `GET`. |

**الفجوة اللي لسه مفتوحة:** كل الـfixtures اللي بتخدم **POST/PATCH/PUT** لسه **مش متقاسة** — أداة القياس بتضرب GET بس. دي أكبر فجوة متبقية، والحل: لكل route غير GET، تاخد الـbody من التست نفسه (متسجل عندي) وتضرب بيه الـendpoint الحقيقي، وتقارن بنفس القاعدة.

---

## فجوة الـPOST: اتقفلت جزئيًا، والنتيجة صفر حالات جديدة

**اللي اتعمل:** كل non-GET endpoint اتضرب بجسم صحيح على قاعدة فيها مخزون (شراء → استلام → بيع)، واتسجل شكل ردّه:

| الـendpoint | الحالة | عدد المفاتيح |
|---|---|---|
| `POST /api/sales` | 200 | ٦٢ |
| `POST /api/shifts/open` | 200 | ٥٣ |
| `POST /api/shifts/{id}/close` | 200 | ٦٩ |
| `POST /api/held-invoices` | 200 | ٤٥ |
| `POST /api/returns` | 200 | ٢٦ |
| `GET /api/sales/line-price` | 200 | ٧ |

**النتيجة:** كل المرشحات اللي كانت بتبان "عيب" في مسار البيع والمرتجعات طلعت كدب، والسبب اتحدد بالسطر:

- `refund_amount, company_part, net_to_customer` → حقيقية في `returns_service.py:216-220` (رد معاينة المرتجع)، والربط رماها على `/api/auth/me`.
- `pending, total` → حقيقية في `returns_service.py:607,1155` (مرتجع محتاج موافقة).
- `sessions_ended, slip` → حقيقية في `shift_lifecycle.py:205` (رد الإقفال).
- `float_notice` → حقيقية في `shift_lifecycle.py:282`، وبتظهر بس لما يكون فيه شفت مقفول قبلها — الـseed ماعملش الحالة دي.

**القاعدة الجديدة (مكتوبة ومهمة):** **أي رد فاضي = «مش متقاس»، مش «سليم».** نفس التصنيف لـ`/api/ledger/periods` و`/api/customers/recent` و`/api/insurance/companies` قبل ما الـseed يغطيها.

**اللي لسه مش متقاس فعليًا:** ردود المعاينة (`preview_return`) وطلبات الموافقة (`/api/return-approval-requests`) — اتأكدت من حقولها في السورس بس، مش بنداء حقيقي. دي الفجوة المتبقية الوحيدة في مساري.

**الحصيلة:** ٤١٩ نقطة fixture، ٢٥+ endpoint حقيقي (منهم ٦ غير GET)، **حالة واحدة مؤكدة** (#2005). المشكلة مش وباء — هي في مكان واحد، والأداة بقت جاهزة تثبت غيابها في أي مكان تاني.
