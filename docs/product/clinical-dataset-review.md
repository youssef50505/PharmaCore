# Clinical dataset: pharmacist review

Dataset version: `2026.11-draft.1`. Status: **pending_pharmacist_review**.

This file is generated from `backend/app/modules/catalog/clinical_dataset.py` (see `render_review_markdown` in `clinical.py`). Do not edit it by hand: change the dataset and regenerate.

## What this is and is not

- The POS shows these alerts so the person at the counter stops and checks. They prompt a human decision.
- Matching is by active ingredient only. It does not know dose, route, age, weight, kidney function or timing.
- No alert means no rule matched. It does not mean the combination is safe.
- UI text must not claim that PharmaCore guarantees safety or replaces a pharmacist.
- The sources are mostly US FDA labels and guidelines. Check them against the Egyptian (EDA) leaflet of the product actually sold.
- All Arabic wording was written for this dataset and needs a native clinical reader.

## How to sign off

1. Read the severity model and the open questions.
2. For each rule, check the level, the drug groups, the message and the cited source. Mark it OK, CHANGE or REMOVE.
3. Send the marked list back. The dataset version changes and `review_status` is updated only after that.

## Severity model

| Level | POS color | Meaning |
| --- | --- | --- |
| contraindicated | critical (red) | Do not dispense together without the prescriber. |
| major | critical (red) | Serious harm is possible. Act before dispensing. |
| moderate | warning (amber) | Monitor, adjust the dose or separate the doses. |
| minor | info (blue) | Awareness only. |

## Sources

`text checked` means the source text was fetched and searched for the interacting drug names. `not text-checked` means the URL was found but the claim itself still needs a human to read it.

| ID | Title | Publisher | Check | URL |
| --- | --- | --- | --- | --- |
| `FDA_CYP_TABLE` | Drug Development and Drug Interactions: Table of Substrates, Inhibitors and Inducers | US FDA | not text-checked | https://www.fda.gov/drugs/drug-interactions-labeling/drug-development-and-drug-interactions-table-substrates-inhibitors-and-inducers |
| `FLOCKHART` | Drug Interaction Flockhart Table (CYP450) | Indiana University School of Medicine | not text-checked | https://drug-interactions.medicine.iu.edu/ |
| `CREDIBLEMEDS` | CredibleMeds QTdrugs list (known risk of torsades de pointes) | CredibleMeds / AZCERT | not text-checked | https://crediblemeds.org/ |
| `ISMP_TALLMAN` | FDA and ISMP Lists of Look-Alike Drug Names with Recommended Tall Man (Mixed Case) Letters, 2023 | ISMP | text checked | https://www.ismp.org/system/files/resources/2023-01/ISMP_Tallman_Letters_012523_MS5087%20%282%29.pdf |
| `FDA_NAME_DIFF` | FDA Name Differentiation Project | US FDA | not text-checked | https://www.fda.gov/drugs/medication-errors-related-cder-regulated-drug-products/fda-name-differentiation-project |
| `LBL_WARFARIN` | Coumadin (warfarin) prescribing information | US FDA | text checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2017/009218s118lbl.pdf |
| `LBL_SIMVASTATIN` | Zocor (simvastatin) prescribing information | US FDA | text checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2023/019766s104lbl.pdf |
| `LBL_ATORVASTATIN` | Lipitor (atorvastatin) prescribing information | US FDA | text checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/020702s081lbl.pdf |
| `LBL_COLCHICINE` | Colchicine prescribing information | US FDA | text checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2023/204820Orig1s004lbl.pdf |
| `LBL_LITHIUM` | Lithobid (lithium carbonate) prescribing information | US FDA | not text-checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2020/018027s067lbl.pdf |
| `LBL_SILDENAFIL` | Viagra (sildenafil) prescribing information | DailyMed (NLM) | not text-checked | https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=d905dc8d-917f-4ea3-a4ee-a1ecf6967d4e |
| `LBL_CLOPIDOGREL` | Clopidogrel tablets prescribing information | DailyMed (NLM) | not text-checked | https://www.dailymed.nlm.nih.gov/dailymed/fda/fdaDrugXsl.cfm?setid=1447a095-c663-4f05-91d4-f09bfc0c3d42&type=display |
| `FDA_CLOPIDOGREL_PPI` | Public Health Advisory: Clopidogrel and omeprazole interaction (archived) | US FDA | not text-checked | https://web.archive.org/web/20091229162205/https:/www.fda.gov/Drugs/DrugSafety/PublicHealthAdvisories/ucm190825.htm |
| `LBL_TIZANIDINE` | Zanaflex (tizanidine) prescribing information | US FDA | text checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/020397s028lbl.pdf |
| `LBL_LEVOTHYROXINE` | Synthroid (levothyroxine) prescribing information | US FDA | text checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/021402s038lbl.pdf |
| `LBL_DOXYCYCLINE` | Doxycycline prescribing information | US FDA | text checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2025/050795s037lbl.pdf |
| `LBL_CIPROFLOXACIN` | Cipro (ciprofloxacin) prescribing information | DailyMed (NLM) | text checked | https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=888dc7f9-ad9c-4c00-8d50-8ddfd9bd27c0 |
| `LBL_TEGRETOL` | Tegretol (carbamazepine) prescribing information | Novartis | not text-checked | https://www.novartis.com/us-en/sites/novartis_us/files/tegretol.pdf |
| `LBL_DEPAKOTE` | Depakote (divalproex) prescribing information | US FDA | not text-checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2026/018723s073lbl.pdf |
| `LBL_AZATHIOPRINE` | Imuran (azathioprine) prescribing information | US FDA | not text-checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/016324s040lbl.pdf |
| `LBL_ENALAPRIL` | Enalapril maleate prescribing information | DailyMed (NLM) | not text-checked | https://dailymed.nlm.nih.gov/dailymed/fda/fdaDrugXsl.cfm?setid=964d561a-2e04-4ad9-9762-932419ee19ae&type=display |
| `LBL_VERAPAMIL` | Calan SR (verapamil) prescribing information | Pfizer | not text-checked | https://labeling.pfizer.com/showlabeling.aspx?id=534 |
| `LBL_PIOGLITAZONE` | Actos (pioglitazone) prescribing information | US FDA | not text-checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2017/021073s049lbl.pdf |
| `LBL_MISOPROSTOL` | Cytotec (misoprostol) prescribing information | US FDA | not text-checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2018/019268s051lbl.pdf |
| `LBL_ISOTRETINOIN` | Isotretinoin prescribing information | US FDA | not text-checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2023/021951s024%2C211913s011lbl.pdf |
| `LBL_LEFLUNOMIDE` | Arava (leflunomide) prescribing information | US FDA | not text-checked | https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/020905s033lbl.pdf |
| `FDA_OPIOID_BENZO` | FDA requires strong warnings for opioids and benzodiazepines used together (2016, archived) | US FDA | not text-checked | https://web.archive.org/web/20190914132703/https:/www.fda.gov/news-events/press-announcements/fda-requires-strong-warnings-opioid-analgesics-prescription-opioid-cough-products-and-benzodiazepine |
| `FDA_GABAPENTINOID` | Gabapentin and pregabalin: serious breathing problems (Drug Safety Communication, 2019) | US FDA | not text-checked | https://www.fda.gov/safety/medical-product-safety-information/neurontin-gralise-horizant-gabapentin-and-lyrica-lyrica-cr-pregabalin-drug-safety-communication |
| `FDA_STATIN_PREGNANCY` | FDA requests removal of strongest warning against statins during pregnancy (2021) | US FDA | not text-checked | https://www.fda.gov/drugs/drug-safety-and-availability/fda-requests-removal-strongest-warning-against-using-cholesterol-lowering-statins-during-pregnancy |
| `FDA_NSAID_PREGNANCY` | NSAIDs: avoid use in pregnancy at 20 weeks or later (Drug Safety Communication) | US FDA | not text-checked | https://www.fda.gov/drugs/drug-safety-and-availability/fda-recommends-avoiding-use-nsaids-pregnancy-20-weeks-or-later-because-they-can-result-low-amniotic |
| `FDA_NSAID_CV` | FDA strengthens warning of heart attack and stroke risk for non-aspirin NSAIDs (2015, archived) | US FDA | not text-checked | https://web.archive.org/web/20150711004922/http:/www.fda.gov/ForConsumers/ConsumerUpdates/ucm453610.htm |
| `PMC_SSRI_TRIPTAN` | The FDA alert on serotonin syndrome with combined use of SSRIs or SNRIs and triptans: an analysis of the 29 case reports | Medscape General Medicine (PMC) | not text-checked | https://pmc.ncbi.nlm.nih.gov/articles/PMC2100123/ |
| `CDC_MEC` | US Medical Eligibility Criteria for Contraceptive Use: combined hormonal contraceptives | US CDC | not text-checked | https://www.cdc.gov/contraception/hcp/usmec/combined-hormonal-contraceptives.html |
| `CPIC_G6PD` | CPIC guideline for medication use in G6PD deficiency | CPIC | not text-checked | https://files.cpicpgx.org/data/guideline/publication/G6PD/2022/36049896.pdf |
| `JACI_DRUG_ALLERGY_2022` | Drug allergy: a 2022 practice parameter update | J Allergy Clin Immunol | not text-checked | https://www.jacionline.org/article/S0091-6749(22)01186-1/fulltext |
| `DAILYMED` | DailyMed: current US prescribing information (search by drug) | NLM | not text-checked | https://dailymed.nlm.nih.gov/dailymed/ |

## Drug-drug interactions (46 rules)

A rule fires when one cart item contains a drug from group A and another cart item contains a different drug from group B.

### `warfarin_bleeding`: major

- Group A: warfarin
- Group B: aceclofenac, aspirin, celecoxib, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, metronidazole, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, sulindac, tenoxicam
- Message (EN): High risk of severe bleeding and elevated INR. Avoid the combination or contact the prescriber.
- Message (AR): خطر مرتفع لحدوث نزيف حاد وارتفاع سيولة الدم (INR). يُمنع الجمع إلا بمراجعة الطبيب المعالج فوراً.
- Sources: `LBL_WARFARIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `warfarin_azole_antifungal`: major

- Group A: warfarin
- Group B: fluconazole, itraconazole, ketoconazole, miconazole, posaconazole, voriconazole
- Message (EN): CYP2C9/CYP3A4 inhibition raises warfarin levels and INR with a bleeding risk. Contact the prescriber for INR monitoring.
- Message (AR): تثبيط إنزيمات الكبد يرفع مستوى الوارفارين وسيولة الدم ويزيد خطر النزيف. يلزم الرجوع للطبيب لمتابعة INR.
- Sources: `LBL_WARFARIN`, `FDA_CYP_TABLE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `warfarin_amiodarone`: major

- Group A: warfarin
- Group B: amiodarone
- Message (EN): Amiodarone raises INR substantially and for weeks after stopping. The warfarin dose usually needs reduction under INR monitoring.
- Message (AR): الأميودارون يرفع INR بشكل كبير ولأسابيع بعد إيقافه. غالباً يلزم تقليل جرعة الوارفارين مع متابعة INR.
- Sources: `LBL_WARFARIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `warfarin_cotrimoxazole`: major

- Group A: warfarin
- Group B: sulfamethoxazole, trimethoprim
- Message (EN): Co-trimoxazole markedly increases the anticoagulant effect and bleeding risk. Avoid or monitor INR closely.
- Message (AR): الكوتريموكسازول يزيد تأثير الوارفارين وخطر النزيف بشكل واضح. يُفضل تجنب الجمع أو متابعة INR عن قرب.
- Sources: `LBL_WARFARIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `warfarin_antibiotic_inr`: moderate

- Group A: warfarin
- Group B: ciprofloxacin, clarithromycin, erythromycin, levofloxacin, moxifloxacin, norfloxacin, ofloxacin
- Message (EN): These antibiotics can raise INR. Check INR a few days after starting or stopping the antibiotic.
- Message (AR): هذه المضادات الحيوية قد ترفع INR. يُنصح بقياس INR بعد أيام من بدء أو إيقاف المضاد.
- Sources: `LBL_WARFARIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `warfarin_rifampicin`: major

- Group A: warfarin
- Group B: rifampicin
- Message (EN): Rifampicin induces warfarin metabolism and can make it ineffective (clot risk). The warfarin dose usually needs to rise under INR monitoring.
- Message (AR): الريفامبيسين يسرّع تكسير الوارفارين وقد يُفقده تأثيره (خطر جلطات). غالباً تلزم زيادة الجرعة مع متابعة INR.
- Sources: `LBL_WARFARIN`, `FDA_CYP_TABLE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `doac_lmwh_nsaid_bleeding`: major

- Group A: apixaban, dabigatran, edoxaban, enoxaparin, rivaroxaban
- Group B: aceclofenac, aspirin, celecoxib, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, sulindac, tenoxicam
- Message (EN): NSAIDs and aspirin increase the bleeding risk with rivaroxaban, apixaban, dabigatran, edoxaban and enoxaparin. Avoid unless the prescriber advises.
- Message (AR): المسكنات والأسبرين تزيد خطر النزيف مع مضادات التجلط الحديثة والإينوكسابارين. يُفضل تجنبها إلا بأمر الطبيب.
- Sources: `DAILYMED`, `FDA_NSAID_CV`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `antithrombotic_stacking`: major

- Group A: apixaban, dabigatran, edoxaban, enoxaparin, rivaroxaban, warfarin
- Group B: clopidogrel
- Message (EN): Combining an anticoagulant with an antiplatelet raises bleeding risk. Confirm the prescriber intends this combination.
- Message (AR): الجمع بين مضاد التجلط ومضاد الصفائح يزيد خطر النزيف. تأكد أن الطبيب قصد هذا الجمع.
- Sources: `LBL_CLOPIDOGREL`, `LBL_WARFARIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `clopidogrel_nsaid_gi_bleeding`: moderate

- Group A: clopidogrel
- Group B: aceclofenac, aspirin, celecoxib, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, sulindac, tenoxicam
- Message (EN): NSAIDs add to the gastrointestinal bleeding risk of clopidogrel. Prefer paracetamol for pain if possible.
- Message (AR): المسكنات المضادة للالتهاب تزيد خطر نزيف المعدة مع الكلوبيدوجريل. يُفضل الباراسيتامول للألم إن أمكن.
- Sources: `LBL_CLOPIDOGREL`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `clopidogrel_ppi`: moderate

- Group A: clopidogrel
- Group B: esomeprazole, omeprazole
- Message (EN): CYP2C19 inhibition reduces clopidogrel activation. FDA advises avoiding the combination; pantoprazole is a common alternative.
- Message (AR): يقلل تنشيط الكلوبيدوجريل المضاد للتجلط. توصي FDA بتجنب الجمع؛ بانتوبرازول بديل شائع.
- Sources: `FDA_CLOPIDOGREL_PPI`, `LBL_CLOPIDOGREL`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `pde5_nitrates`: contraindicated

- Group A: avanafil, sildenafil, tadalafil, vardenafil
- Group B: isosorbide, isosorbide dinitrate, isosorbide mononitrate, nitroglycerin
- Message (EN): Risk of life-threatening hypotension. Do not dispense together.
- Message (AR): يسبب هبوطاً حاداً ومهدداً للحياة في ضغط الدم. لا يُصرفان معاً.
- Sources: `LBL_SILDENAFIL`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `pde5_cyp3a4_inhibitors`: moderate

- Group A: avanafil, sildenafil, tadalafil, vardenafil
- Group B: clarithromycin, erythromycin, itraconazole, ketoconazole
- Message (EN): These drugs raise sildenafil/tadalafil exposure. A lower starting dose is advised; ask the prescriber.
- Message (AR): هذه الأدوية ترفع تركيز الدواء في الدم. يُنصح ببدء جرعة أقل بعد مراجعة الطبيب.
- Sources: `LBL_SILDENAFIL`, `FDA_CYP_TABLE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `raas_hyperkalemia`: moderate

- Group A: azilsartan, benazepril, candesartan, captopril, cilazapril, enalapril, eprosartan, fosinopril, imidapril, irbesartan, lisinopril, losartan, olmesartan, perindopril, quinapril, ramipril, telmisartan, valsartan
- Group B: amiloride, eplerenone, potassium, spironolactone, triamterene, trimethoprim
- Message (EN): Concurrent use may cause dangerous hyperkalemia; monitor serum potassium and renal function.
- Message (AR): الجمع بينهما قد يرفع نسبة البوتاسيوم بالدم؛ يُنصح بمتابعة البوتاسيوم ووظائف الكلى.
- Sources: `LBL_ENALAPRIL`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `ace_arb_dual_blockade`: moderate

- Group A: benazepril, captopril, cilazapril, enalapril, fosinopril, imidapril, lisinopril, perindopril, quinapril, ramipril
- Group B: azilsartan, candesartan, eprosartan, irbesartan, losartan, olmesartan, telmisartan, valsartan
- Message (EN): Dual blockade raises the risk of hypotension, hyperkalemia and renal impairment. Confirm the prescriber intends it.
- Message (AR): الجمع يزيد خطر هبوط الضغط وارتفاع البوتاسيوم وقصور الكلى. تأكد أن الطبيب قصد هذا الجمع.
- Sources: `LBL_ENALAPRIL`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `ace_arb_nsaid_renal`: moderate

- Group A: azilsartan, benazepril, candesartan, captopril, cilazapril, enalapril, eprosartan, fosinopril, imidapril, irbesartan, lisinopril, losartan, olmesartan, perindopril, quinapril, ramipril, telmisartan, valsartan
- Group B: aceclofenac, celecoxib, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, sulindac, tenoxicam
- Message (EN): NSAIDs can worsen kidney function and blunt the blood-pressure effect, especially with a diuretic or in the elderly.
- Message (AR): المسكنات قد تضعف وظائف الكلى وتقلل تأثير دواء الضغط، خاصة مع مدر للبول أو كبار السن.
- Sources: `LBL_ENALAPRIL`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `beta_blocker_non_dhp_ccb`: major

- Group A: atenolol, bisoprolol, carvedilol, labetalol, metoprolol, nadolol, nebivolol, propranolol, sotalol, timolol
- Group B: diltiazem, verapamil
- Message (EN): Risk of severe bradycardia, AV block and heart failure. Needs prescriber supervision.
- Message (AR): خطر بطء شديد في القلب وحصار الأذين البطيني وفشل القلب. يلزم إشراف الطبيب.
- Sources: `LBL_VERAPAMIL`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `digoxin_arrhythmia`: major

- Group A: digoxin
- Group B: amiodarone, clarithromycin, diltiazem, erythromycin, verapamil
- Message (EN): Raises digoxin levels (toxicity, bradycardia, arrhythmia). Digoxin dose and level usually need review.
- Message (AR): يرفع مستوى الديجوكسين في الدم مما قد يسبب تسمماً واضطراباً في نبضات القلب. غالباً تلزم مراجعة الجرعة.
- Sources: `FDA_CYP_TABLE`, `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `digoxin_diuretic_hypokalemia`: moderate

- Group A: digoxin
- Group B: bumetanide, chlorthalidone, furosemide, hydrochlorothiazide, indapamide, torasemide
- Message (EN): Low potassium or magnesium increases digoxin toxicity. Monitor electrolytes.
- Message (AR): نقص البوتاسيوم أو المغنيسيوم يزيد سمية الديجوكسين. يُنصح بمتابعة الأملاح.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `qt_prolongation_pair`: moderate

- Group A: amiodarone, azithromycin, chlorpromazine, ciprofloxacin, citalopram, clarithromycin, domperidone, erythromycin, escitalopram, fluconazole, haloperidol, hydroxychloroquine, levofloxacin, methadone, moxifloxacin, ofloxacin, ondansetron, sotalol, sulpiride, thioridazine
- Group B: amiodarone, azithromycin, chlorpromazine, ciprofloxacin, citalopram, clarithromycin, domperidone, erythromycin, escitalopram, fluconazole, haloperidol, hydroxychloroquine, levofloxacin, methadone, moxifloxacin, ofloxacin, ondansetron, sotalol, sulpiride, thioridazine
- Message (EN): Both drugs are on the CredibleMeds 'known risk of torsades de pointes' list. Combined use raises the risk of a dangerous arrhythmia. Ask the prescriber about an ECG and potassium/magnesium.
- Message (AR): كلا الدوائين ضمن قائمة CredibleMeds (خطر معروف لاضطراب نظم خطير). الجمع يزيد الخطر. اسأل الطبيب عن رسم القلب والبوتاسيوم والمغنيسيوم.
- Sources: `CREDIBLEMEDS`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `simvastatin_lovastatin_strong_inhibitors`: contraindicated

- Group A: lovastatin, simvastatin
- Group B: clarithromycin, cyclosporine, erythromycin, gemfibrozil, itraconazole, ketoconazole, posaconazole, voriconazole
- Message (EN): Greatly increases statin levels and the risk of myopathy and rhabdomyolysis. The label contraindicates the combination.
- Message (AR): يرفع مستوى الستاتين بشكل كبير ويزيد خطر تحلل العضلات. النشرة الرسمية تمنع الجمع.
- Sources: `LBL_SIMVASTATIN`, `FDA_CYP_TABLE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `statin_macrolide_dose_limit`: moderate

- Group A: clarithromycin, erythromycin
- Group B: atorvastatin
- Message (EN): CYP3A4 inhibition raises atorvastatin levels. The label caps the atorvastatin dose with clarithromycin; consider pausing the statin.
- Message (AR): يرفع تركيز الأتورفاستاتين. النشرة تحدد سقفاً للجرعة مع كلاريثروميسين؛ يمكن إيقاف الستاتين مؤقتاً.
- Sources: `LBL_ATORVASTATIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `statin_gemfibrozil`: major

- Group A: atorvastatin, fluvastatin, pitavastatin, pravastatin, rosuvastatin
- Group B: gemfibrozil
- Message (EN): Raises the risk of myopathy and rhabdomyolysis. Avoid the combination.
- Message (AR): يزيد خطر تحلل العضلات. يُنصح بتجنب الجمع.
- Sources: `LBL_ATORVASTATIN`, `LBL_SIMVASTATIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `simvastatin_dose_cap`: moderate

- Group A: simvastatin
- Group B: amiodarone, amlodipine, diltiazem, verapamil
- Message (EN): The label caps the simvastatin dose with these drugs because of myopathy risk. Check the dose.
- Message (AR): النشرة تحدد حداً أقصى لجرعة السيمفاستاتين مع هذه الأدوية بسبب خطر آلام العضلات. راجع الجرعة.
- Sources: `LBL_SIMVASTATIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `quinolone_cations`: moderate

- Group A: ciprofloxacin, levofloxacin, moxifloxacin, norfloxacin, ofloxacin
- Group B: aluminium, aluminum, antacid, calcium, iron, magnesium, sucralfate, zinc
- Message (EN): Iron, calcium, magnesium, zinc, aluminium or antacids markedly reduce antibiotic absorption. Separate doses by at least 2 hours before or 6 hours after, as the product label states.
- Message (AR): المعادن ومضادات الحموضة تقلل امتصاص المضاد الحيوي بشكل كبير. يجب الفصل بين الجرعتين حسب نشرة المنتج.
- Sources: `LBL_CIPROFLOXACIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `tetracycline_cations`: moderate

- Group A: doxycycline, minocycline, tetracycline
- Group B: aluminium, aluminum, antacid, bismuth, calcium, iron, magnesium, sucralfate, zinc
- Message (EN): Iron, calcium, magnesium, aluminium and antacids reduce tetracycline absorption. Separate the doses by several hours.
- Message (AR): الحديد والكالسيوم والمغنيسيوم ومضادات الحموضة تقلل امتصاص التتراسيكلين. افصل بين الجرعتين بعدة ساعات.
- Sources: `LBL_DOXYCYCLINE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `fluoroquinolone_corticosteroid_tendon`: major

- Group A: ciprofloxacin, levofloxacin, moxifloxacin, norfloxacin, ofloxacin
- Group B: betamethasone, dexamethasone, hydrocortisone, methylprednisolone, prednisolone, prednisone
- Message (EN): The fluoroquinolone boxed warning names concurrent corticosteroids as a risk factor for tendinitis and tendon rupture, especially over age 60.
- Message (AR): التحذير المشدد على الكينولونات يذكر الكورتيزون كعامل خطر لالتهاب وتمزق الأوتار، خاصة فوق 60 سنة.
- Sources: `LBL_CIPROFLOXACIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `fluoroquinolone_dysglycemia`: moderate

- Group A: ciprofloxacin, levofloxacin, moxifloxacin, norfloxacin, ofloxacin
- Group B: glibenclamide, gliclazide, glimepiride, glipizide, insulin, tolbutamide
- Message (EN): Fluoroquinolones can cause severe low or high blood sugar, mostly in diabetics on sulfonylureas or insulin. Advise glucose monitoring.
- Message (AR): الكينولونات قد تسبب هبوطاً أو ارتفاعاً شديداً في السكر، خاصة لمرضى السكر على سلفونيل يوريا أو إنسولين. انصح بقياس السكر.
- Sources: `LBL_CIPROFLOXACIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `theophylline_inhibitors`: major

- Group A: theophylline
- Group B: ciprofloxacin, clarithromycin, erythromycin, fluvoxamine
- Message (EN): Raises theophylline levels; toxicity can cause seizures and arrhythmia. Dose reduction and level monitoring are usually needed.
- Message (AR): يرفع مستوى الثيوفيلين وقد يسبب تشنجات واضطراب نبض. غالباً تلزم تقليل الجرعة ومتابعة مستواه.
- Sources: `LBL_CIPROFLOXACIN`, `FDA_CYP_TABLE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `tizanidine_cyp1a2_inhibitors`: contraindicated

- Group A: tizanidine
- Group B: ciprofloxacin, fluvoxamine
- Message (EN): Strong CYP1A2 inhibition multiplies tizanidine levels: severe hypotension and sedation. The label contraindicates it.
- Message (AR): تثبيط إنزيم CYP1A2 يضاعف مستوى التيزانيدين: هبوط حاد في الضغط ونعاس شديد. النشرة تمنع الجمع.
- Sources: `LBL_TIZANIDINE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `macrolide_colchicine`: major

- Group A: clarithromycin, erythromycin
- Group B: colchicine
- Message (EN): Raises colchicine levels; fatal toxicity has been reported, especially with kidney or liver disease. Dose reduction or an alternative antibiotic is needed.
- Message (AR): يرفع مستوى الكولشيسين وسُجلت حالات تسمم قاتلة، خاصة مع أمراض الكلى أو الكبد. يلزم تقليل الجرعة أو بديل للمضاد.
- Sources: `LBL_COLCHICINE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `methotrexate_toxicity`: major

- Group A: methotrexate
- Group B: aceclofenac, aspirin, celecoxib, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, sulfamethoxazole, sulindac, tenoxicam, trimethoprim
- Message (EN): Reduced renal clearance or added antifolate effect can cause severe bone marrow suppression. Avoid, or monitor closely.
- Message (AR): يقلل الطرح أو يزيد التأثير المضاد للفولات وقد يسبب هبوطاً حاداً في خلايا الدم. يُنصح بالتجنب أو المتابعة الدقيقة.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `methotrexate_penicillins`: moderate

- Group A: methotrexate
- Group B: amoxicillin, ampicillin, penicillin, piperacillin
- Message (EN): Penicillins can reduce renal clearance of methotrexate. Monitor for toxicity.
- Message (AR): البنسلينات قد تقلل طرح الميثوتريكسات بالكلى. تُراقب علامات السمية.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `opioid_benzodiazepine`: major

- Group A: buprenorphine, codeine, fentanyl, hydrocodone, methadone, morphine, oxycodone, pethidine, tapentadol, tramadol
- Group B: alprazolam, bromazepam, clobazam, clonazepam, diazepam, lorazepam, midazolam, oxazepam, phenobarbital, zolpidem, zopiclone
- Message (EN): Boxed warning: profound sedation, respiratory depression, coma and death. Reserve for patients with no alternative, at the lowest doses.
- Message (AR): تحذير مشدد: نعاس شديد وهبوط في التنفس وغيبوبة ووفاة. لا يُستخدم إلا عند عدم وجود بديل وبأقل جرعة.
- Sources: `FDA_OPIOID_BENZO`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `opioid_gabapentinoid`: moderate

- Group A: buprenorphine, codeine, fentanyl, hydrocodone, methadone, morphine, oxycodone, pethidine, tapentadol, tramadol
- Group B: gabapentin, pregabalin
- Message (EN): FDA warns of serious respiratory depression when gabapentinoids are combined with opioids or other CNS depressants, especially in the elderly or with lung disease.
- Message (AR): تحذر FDA من هبوط التنفس عند الجمع مع الأفيونات أو مثبطات الجهاز العصبي، خاصة لكبار السن أو مرضى الصدر.
- Sources: `FDA_GABAPENTINOID`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `ssri_maoi`: contraindicated

- Group A: amitriptyline, citalopram, clomipramine, desvenlafaxine, duloxetine, escitalopram, fluoxetine, fluvoxamine, imipramine, nortriptyline, paroxetine, sertraline, tramadol, venlafaxine
- Group B: isocarboxazid, linezolid, moclobemide, phenelzine, rasagiline, selegiline, tranylcypromine
- Message (EN): Risk of serotonin syndrome and hypertensive crisis. Labels contraindicate the combination.
- Message (AR): خطر متلازمة السيروتونين وأزمة ارتفاع الضغط. النشرات تمنع الجمع.
- Sources: `DAILYMED`, `FDA_CYP_TABLE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `ssri_tramadol`: major

- Group A: amitriptyline, citalopram, clomipramine, desvenlafaxine, duloxetine, escitalopram, fluoxetine, fluvoxamine, imipramine, nortriptyline, paroxetine, sertraline, trazodone, venlafaxine
- Group B: tramadol
- Message (EN): High risk of serotonin syndrome and lowered seizure threshold. Fluoxetine and paroxetine also reduce tramadol activation. Avoid co-administration.
- Message (AR): خطر مرتفع لمتلازمة السيروتونين والتشنجات. الفلوكسيتين والباروكسيتين يقللان أيضاً تنشيط الترامادول. يُنصح بتجنب الجمع.
- Sources: `DAILYMED`, `FDA_CYP_TABLE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `ssri_triptan`: moderate

- Group A: citalopram, desvenlafaxine, duloxetine, escitalopram, fluoxetine, fluvoxamine, paroxetine, sertraline, venlafaxine
- Group B: eletriptan, naratriptan, rizatriptan, sumatriptan, zolmitriptan
- Message (EN): Rare but serious. Advise the patient to report agitation, fever, tremor or fast heartbeat at once.
- Message (AR): نادر لكنه خطير. انصح المريض بالإبلاغ فوراً عن التهيج أو الحمى أو الرعشة أو سرعة النبض.
- Sources: `PMC_SSRI_TRIPTAN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `lithium_toxicity`: major

- Group A: lithium
- Group B: aceclofenac, azilsartan, benazepril, candesartan, captopril, celecoxib, chlorthalidone, cilazapril, dexibuprofen, dexketoprofen, diclofenac, enalapril, eprosartan, etoricoxib, flurbiprofen, fosinopril, hydrochlorothiazide, ibuprofen, imidapril, indapamide, indomethacin, irbesartan, ketoprofen, ketorolac, lisinopril, lornoxicam, losartan, mefenamic acid, meloxicam, nabumetone, naproxen, nimesulide, olmesartan, oxaprozin, perindopril, piroxicam, quinapril, ramipril, sulindac, telmisartan, tenoxicam, valsartan
- Message (EN): These drugs reduce lithium clearance and can cause lithium toxicity. Lithium levels must be monitored.
- Message (AR): هذه الأدوية تقلل طرح الليثيوم وقد تسبب تسمماً. يجب متابعة مستوى الليثيوم.
- Sources: `LBL_LITHIUM`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `carbamazepine_macrolide`: major

- Group A: carbamazepine
- Group B: clarithromycin, erythromycin
- Message (EN): CYP3A4 inhibition raises carbamazepine to toxic levels (dizziness, ataxia, arrhythmia). Avoid or monitor levels.
- Message (AR): يرفع الكاربامازيبين لمستويات سامة (دوخة واضطراب اتزان ونبض). يُنصح بالتجنب أو متابعة المستوى.
- Sources: `LBL_TEGRETOL`, `FDA_CYP_TABLE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `phenytoin_inhibitors`: moderate

- Group A: phenytoin
- Group B: fluconazole, isoniazid, miconazole
- Message (EN): These drugs can raise phenytoin to toxic levels. Monitor levels and signs of toxicity.
- Message (AR): قد ترفع هذه الأدوية الفينيتوين لمستويات سامة. تُتابع المستويات وعلامات السمية.
- Sources: `FDA_CYP_TABLE`, `FLOCKHART`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `valproate_carbapenem`: major

- Group A: valproic acid
- Group B: ertapenem, imipenem, meropenem
- Message (EN): Carbapenems sharply lower valproate levels and can trigger seizures. The label advises against the combination.
- Message (AR): الكاربابينيم يخفض مستوى الفالبروات بشدة وقد يسبب تشنجات. النشرة تنصح بتجنب الجمع.
- Sources: `LBL_DEPAKOTE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `metformin_glycemic_dehydration`: minor

- Group A: metformin
- Group B: betamethasone, bumetanide, dexamethasone, furosemide, hydrocortisone, iodixanol, iohexol, iopamidol, methylprednisolone, prednisolone, prednisone, torasemide
- Message (EN): Systemic steroids may raise blood glucose; loop diuretics or iodinated contrast increase dehydration and lactic acidosis risk.
- Message (AR): الكورتيزون قد يرفع سكر الدم، ومدرات البول أو الصبغات تستدعي الحذر من الجفاف ووظائف الكلى مع الميتفورمين.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `sulfonylurea_azole_hypoglycemia`: moderate

- Group A: glibenclamide, gliclazide, glimepiride, glipizide, tolbutamide
- Group B: fluconazole, miconazole, sulfamethoxazole, trimethoprim
- Message (EN): These drugs can raise sulfonylurea levels and cause severe hypoglycemia. Advise glucose monitoring.
- Message (AR): هذه الأدوية قد ترفع مستوى السلفونيل يوريا وتسبب هبوطاً شديداً في السكر. انصح بقياس السكر.
- Sources: `FDA_CYP_TABLE`, `FLOCKHART`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `levothyroxine_absorption`: moderate

- Group A: levothyroxine
- Group B: aluminium, aluminum, antacid, calcium, cholestyramine, esomeprazole, iron, magnesium, omeprazole, pantoprazole, sucralfate, zinc
- Message (EN): These products reduce levothyroxine absorption. Take levothyroxine on an empty stomach and separate by about 4 hours; recheck TSH if started or stopped.
- Message (AR): هذه المنتجات تقلل امتصاص الليفوثيروكسين. يؤخذ على معدة فارغة مع فاصل نحو 4 ساعات، وتُراجع TSH عند البدء أو الإيقاف.
- Sources: `LBL_LEVOTHYROXINE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `allopurinol_azathioprine`: major

- Group A: allopurinol
- Group B: azathioprine, mercaptopurine
- Message (EN): Allopurinol blocks their breakdown, raising toxicity (bone marrow suppression). The label advises a large dose reduction.
- Message (AR): الألوبيورينول يمنع تكسيرهما فيزيد السمية (هبوط نخاع العظم). النشرة تنصح بتقليل الجرعة بشدة.
- Sources: `LBL_AZATHIOPRINE`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `enzyme_inducer_contraceptive`: major

- Group A: carbamazepine, oxcarbazepine, phenobarbital, phenytoin, primidone, rifabutin, rifampicin
- Group B: cyproterone, desogestrel, dienogest, drospirenone, ethinylestradiol, etonogestrel, gestodene, levonorgestrel, norethisterone, norgestimate
- Message (EN): Rifampicin and several anticonvulsants lower hormone levels. CDC rates combined hormonal contraceptives as not recommended with these drugs. Advise a non-hormonal or additional method.
- Message (AR): الريفامبيسين وبعض أدوية الصرع تقلل الهرمونات. تصنفها CDC غير موصى بها مع الحبوب المركبة. انصح بوسيلة غير هرمونية أو إضافية.
- Sources: `CDC_MEC`
- Pharmacist: OK / CHANGE / REMOVE  ________

## Look-alike / sound-alike pairs (103 pairs)

Generic-name pairs copied from the FDA and ISMP Tall Man lists (`ISMP_TALLMAN`, `FDA_NAME_DIFF`). A pair alerts only when both drugs are in the same cart. Brand-name pairs for the Egyptian market are not covered: the public lists are US brands. Please add local brand pairs you know are confused at your counter.

| Pair (Tall Man spelling) |
| --- |
| buPROPion / busPIRone |
| CARBOplatin / CISplatin |
| chlorproMAZINE / chlorproPAMIDE |
| clomiPHENE / clomiPRAMINE |
| cycloSERINE / cycloSPORINE |
| DAUNOrubicin / DOXOrubicin |
| dimenhyDRINATE / diphenhydrAMINE |
| DOBUTamine / DOPamine |
| glipiZIDE / glyBURIDE |
| hydrALAZINE / HYDROmorphone |
| hydrALAZINE / hydrOXYzine |
| HYDROmorphone / hydrOXYzine |
| medroxyPROGESTERone / methylPREDNISolone |
| medroxyPROGESTERone / methylTESTOSTERone |
| methylPREDNISolone / methylTESTOSTERone |
| niCARdipine / NIFEdipine |
| prednisoLONE / predniSONE |
| risperiDONE / rOPINIRole |
| traMADol / traZODone |
| vinBLAStine / vinCRIStine |
| sulfADIAZINE / sulfaSALAzine |
| ALPRAZolam / clonazePAM |
| ALPRAZolam / LORazepam |
| clonazePAM / LORazepam |
| aMILoride / amLODIPine |
| ARIPiprazole / RABEprazole |
| azaCITIDine / azaTHIOprine |
| BUPivacaine / ROPivacaine |
| carBAMazepine / OXcarbazepine |
| ceFAZolin / cefoTEtan |
| ceFAZolin / cefOXitin |
| ceFAZolin / cefTAZidime |
| ceFAZolin / cefTRIAXone |
| cefoTEtan / cefOXitin |
| cefoTEtan / cefTAZidime |
| cefoTEtan / cefTRIAXone |
| cefOXitin / cefTAZidime |
| cefOXitin / cefTRIAXone |
| cefTAZidime / cefTRIAXone |
| chlordiazePOXIDE / chlorproMAZINE |
| cloBAZam / clonazePAM |
| clonazePAM / cloNIDine |
| clonazePAM / cloZAPine |
| cloNIDine / cloZAPine |
| cycloPHOSphamide / cycloSERINE |
| cycloPHOSphamide / cycloSPORINE |
| DACTINomycin / DAPTOmycin |
| dexAMETHasone / dexmedeTOMIDine |
| diazePAM / dilTIAZem |
| DOCEtaxel / PACLitaxel |
| DOXOrubicin / IDArubicin |
| droNABinol / droPERidol |
| DULoxetine / FLUoxetine |
| DULoxetine / PARoxetine |
| FLUoxetine / PARoxetine |
| ePHEDrine / EPINEPHrine |
| epiRUBicin / eriBULin |
| fentaNYL / SUFentanil |
| ALfentanil / fentaNYL |
| ALfentanil / SUFentanil |
| flavoxATE / fluvoxaMINE |
| fluPHENAZine / fluvoxaMINE |
| guaiFENesin / guanFACINE |
| hydrALAZINE / hydroCHLOROthiazide |
| hydroCHLOROthiazide / hydrOXYzine |
| HYDROcodone / oxyCODONE |
| HYDROmorphone / morphine |
| HYDROmorphone / oxyMORphone |
| HYDROXYprogesterone / medroxyPROGESTERone |
| IDArubicin / idaruCIZUmab |
| inFLIXimab / riTUXimab |
| ISOtretinoin / tretinoin |
| lamiVUDine / lamoTRIgine |
| levETIRAcetam / levOCARNitine |
| levETIRAcetam / levoFLOXacin |
| LEVOleucovorin / leucovorin |
| metFORMIN / metroNIDAZOLE |
| methazolAMIDE / methIMAzole |
| methazolAMIDE / metOLazone |
| methIMAzole / metOLazone |
| metyraPONE / metyroSINE |
| miFEPRIStone / miSOPROStol |
| mitoMYcin / mitoXANTRONE |
| niCARdipine / niMODipine |
| NIFEdipine / niMODipine |
| OLANZapine / QUEtiapine |
| oxyBUTYnin / oxyCODONE |
| oxyBUTYnin / oxyMORphone |
| oxyCODONE / oxyMORphone |
| PAZOPanib / PONATinib |
| PEMEtrexed / PRALAtrexate |
| penicillAMINE / penicillin |
| PENTobarbital / PHENobarbital |
| PHYSostigmine / pyRIDostigmine |
| quiNIDine / quiNINE |
| rifAMPin / rifAXIMin |
| romiDEPsin / romiPLOStim |
| sAXagliptin / SITagliptin |
| SITagliptin / SUMAtriptan |
| SUMAtriptan / ZOLMitriptan |
| SORAfenib / SUNItinib |
| tiaGABine / tiZANidine |
| valACYclovir / valGANciclovir |

## Allergy classes

- **Penicillin Allergy** (حساسية البنسلين). Drugs: amoxicillin, ampicillin, benzathine penicillin, clavulanic acid, flucloxacillin, oxacillin, penicillin, penicillin g, penicillin v, piperacillin. Sources: `JACI_DRUG_ALLERGY_2022`, `DAILYMED`
- **Cephalosporin Allergy** (حساسية السيفالوسبورين). Drugs: cefaclor, cefadroxil, cefazolin, cefdinir, cefepime, cefixime, cefotaxime, cefpodoxime, cefprozil, ceftazidime, ceftriaxone, cefuroxime, cephalexin. Sources: `JACI_DRUG_ALLERGY_2022`
- **Sulfa Allergy** (حساسية السلفا). Drugs: sulfadiazine, sulfamethoxazole, sulfasalazine, trimethoprim. Sources: `JACI_DRUG_ALLERGY_2022`, `DAILYMED`
- **Aspirin / NSAID Allergy** (حساسية الأسبرين / المسكنات). Drugs: aceclofenac, aspirin, celecoxib, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, sulindac, tenoxicam. Sources: `JACI_DRUG_ALLERGY_2022`, `DAILYMED`
- **Macrolide Allergy** (حساسية الماكروليد). Drugs: azithromycin, clarithromycin, erythromycin. Sources: `DAILYMED`
- **Fluoroquinolone Allergy** (حساسية الكينولون). Drugs: ciprofloxacin, levofloxacin, moxifloxacin, norfloxacin, ofloxacin. Sources: `LBL_CIPROFLOXACIN`
- **Tetracycline Allergy** (حساسية التتراسيكلين). Drugs: doxycycline, minocycline, tetracycline. Sources: `LBL_DOXYCYCLINE`
- **Opioid Allergy** (حساسية الأفيونات). Drugs: buprenorphine, codeine, fentanyl, hydrocodone, methadone, morphine, oxycodone, pethidine, tapentadol, tramadol. Sources: `DAILYMED`
- **ACE Inhibitor Angioedema / Allergy** (حساسية أو وذمة وعائية من مثبطات ACE). Drugs: benazepril, captopril, cilazapril, enalapril, fosinopril, imidapril, lisinopril, perindopril, quinapril, ramipril. Sources: `LBL_ENALAPRIL`
- **Statin Allergy** (حساسية الستاتين). Drugs: atorvastatin, fluvastatin, lovastatin, pitavastatin, pravastatin, rosuvastatin, simvastatin. Sources: `LBL_ATORVASTATIN`
- **Cross-Reactivity: Penicillin Allergy + Cephalosporin** (moderate). Drugs: cefaclor, cefadroxil, cefazolin, cefdinir, cefepime, cefixime, cefotaxime, cefpodoxime, cefprozil, ceftazidime, ceftriaxone, cefuroxime, cephalexin. Sources: `JACI_DRUG_ALLERGY_2022`

Allergy text such as "no known allergies", "NKDA", "no penicillin allergy" or "لا يوجد" is ignored by the matcher.

## Chronic conditions and pregnancy

### `ulcer`: moderate

- Keywords: ulcer, peptic, gastritis, قرحة, المعدة
- Drugs: aceclofenac, aspirin, betamethasone, celecoxib, dexamethasone, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, hydrocortisone, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, methylprednisolone, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, prednisolone, prednisone, sulindac, tenoxicam
- Message (EN): NSAIDs and systemic steroids can trigger GI irritation or bleeding in patients with ulcer history.
- Message (AR): المسكنات ومضادات الالتهاب أو الكورتيزون قد تسبب تهيجاً أو نزيفاً لمرضى قرحة المعدة.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `asthma`: moderate

- Keywords: asthma, ربو, حساسية صدر
- Drugs: aceclofenac, aspirin, carvedilol, celecoxib, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, nabumetone, nadolol, naproxen, nimesulide, oxaprozin, piroxicam, propranolol, sotalol, sulindac, tenoxicam, timolol
- Message (EN): NSAIDs/aspirin or non-selective beta-blockers may provoke bronchospasm in asthmatic patients.
- Message (AR): الأسبرين/المسكنات أو حاصرات بيتا غير الانتقائية قد تسبب ضيقاً في الشعب الهوائية لمرضى الربو.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `renal`: moderate

- Keywords: kidney, renal, ckd, كلى, كلوي, فشل كلوي
- Drugs: aceclofenac, amikacin, aspirin, celecoxib, colchicine, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, gentamicin, ibuprofen, indomethacin, ketoprofen, ketorolac, lithium, lornoxicam, mefenamic acid, meloxicam, metformin, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, sulindac, tenoxicam
- Message (EN): Verify renal dosing or avoid nephrotoxic NSAIDs / metformin / aminoglycosides in patients with kidney disease.
- Message (AR): يرجى مراجعة الجرعة الكلوية وتجنب المسكنات (NSAIDs) أو الميتفورمين أو الأمينوجليكوسيدات حسب كفاءة الكلى.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `diabetes`: moderate

- Keywords: diabetes, diabetic, سكر, السكري
- Drugs: betamethasone, ciprofloxacin, dexamethasone, hydrocortisone, levofloxacin, methylprednisolone, moxifloxacin, norfloxacin, ofloxacin, prednisolone, prednisone
- Message (EN): Systemic corticosteroids raise blood glucose, and fluoroquinolones can cause severe low or high blood sugar.
- Message (AR): الكورتيزون الجهازي يرفع سكر الدم، والكينولونات قد تسبب هبوطاً أو ارتفاعاً شديداً في السكر.
- Sources: `LBL_CIPROFLOXACIN`, `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `hypertension`: moderate

- Keywords: hypertension, htn, blood pressure, ضغط, الضغط
- Drugs: aceclofenac, betamethasone, celecoxib, dexamethasone, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, hydrocortisone, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, methylprednisolone, nabumetone, naproxen, nimesulide, oxaprozin, oxymetazoline, phenylephrine, piroxicam, prednisolone, prednisone, pseudoephedrine, sulindac, tenoxicam, xylometazoline
- Message (EN): Decongestants (e.g. pseudoephedrine) and NSAIDs can raise blood pressure and blunt antihypertensives.
- Message (AR): مضادات الاحتقان (مثل السودوإيفيدرين) والمسكنات قد ترفع ضغط الدم وتقلل فاعلية علاجه.
- Sources: `FDA_NSAID_CV`, `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `heart_failure`: major

- Keywords: heart failure, chf, cardiac failure, فشل القلب, قصور القلب, فشل قلب
- Drugs: aceclofenac, celecoxib, cilostazol, dexibuprofen, dexketoprofen, diclofenac, diltiazem, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, nabumetone, naproxen, nimesulide, oxaprozin, pioglitazone, piroxicam, sulindac, tenoxicam, verapamil
- Message (EN): NSAIDs cause fluid retention and can worsen heart failure. Pioglitazone carries a boxed warning for heart failure. Verapamil and diltiazem can worsen reduced pumping function.
- Message (AR): المسكنات تسبب احتباس سوائل وقد تزيد فشل القلب. البيوجليتازون عليه تحذير مشدد. الفيراباميل والديلتيازيم قد يضعفان عضلة القلب.
- Sources: `FDA_NSAID_CV`, `LBL_PIOGLITAZONE`, `LBL_VERAPAMIL`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `g6pd`: major

- Keywords: g6pd, favism, نقص انزيم, فول, انيميا الفول, أنيميا الفول
- Drugs: dapsone, methylene blue, nitrofurantoin, pegloticase, primaquine, rasburicase, sulfasalazine, tafenoquine
- Message (EN): Can trigger hemolytic anemia in G6PD deficiency (common in Egypt). Avoid or confirm with the prescriber.
- Message (AR): قد يسبب انحلالاً حاداً في الدم لمرضى نقص G6PD (شائع في مصر). يُنصح بالتجنب أو مراجعة الطبيب.
- Sources: `CPIC_G6PD`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `epilepsy`: moderate

- Keywords: epilepsy, seizure, صرع, تشنج
- Drugs: bupropion, ciprofloxacin, levofloxacin, moxifloxacin, norfloxacin, ofloxacin, tramadol
- Message (EN): These drugs can lower the seizure threshold. Check with the prescriber.
- Message (AR): هذه الأدوية قد تقلل عتبة التشنج. راجع الطبيب.
- Sources: `DAILYMED`, `LBL_CIPROFLOXACIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `liver`: moderate

- Keywords: liver, hepatic, cirrhosis, hepatitis, كبد, تليف, فيروس سي
- Drugs: amiodarone, isoniazid, ketoconazole, leflunomide, methotrexate, paracetamol, valproic acid
- Message (EN): These drugs are hepatotoxic or need dose adjustment in liver disease. Paracetamol needs a lower daily maximum. Confirm with the prescriber.
- Message (AR): هذه الأدوية سامة للكبد أو تحتاج تعديل الجرعة. الباراسيتامول يحتاج حداً يومياً أقل. راجع الطبيب.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `gout`: minor

- Keywords: gout, نقرس, حمض اليوريك
- Drugs: aspirin, bumetanide, chlorthalidone, furosemide, hydrochlorothiazide, indapamide, torasemide
- Message (EN): Diuretics and aspirin can raise uric acid and trigger gout attacks.
- Message (AR): مدرات البول والأسبرين قد ترفع حمض اليوريك وتسبب نوبات نقرس.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `glaucoma`: moderate

- Keywords: glaucoma, جلوكوما, مياه زرقاء, المياه الزرقاء
- Drugs: amitriptyline, atropine, chlorpheniramine, diphenhydramine, hyoscine, oxybutynin, scopolamine
- Message (EN): Anticholinergic drugs can precipitate an attack in angle-closure glaucoma.
- Message (AR): الأدوية المضادة للكولين قد تسبب نوبة في جلوكوما انغلاق الزاوية.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `bph`: moderate

- Keywords: bph, prostate, urinary retention, بروستاتا, احتباس بول, تضخم البروستاتا
- Drugs: amitriptyline, chlorpheniramine, diphenhydramine, hyoscine, oxybutynin, phenylephrine, pseudoephedrine
- Message (EN): Decongestants and anticholinergics can worsen urinary retention.
- Message (AR): مضادات الاحتقان والأدوية المضادة للكولين قد تزيد احتباس البول.
- Sources: `DAILYMED`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `pregnancy_contraindicated`: contraindicated

- Keywords: pregnancy, pregnant, حمل, حامل
- Drugs: azilsartan, benazepril, candesartan, captopril, cilazapril, enalapril, eprosartan, fosinopril, imidapril, irbesartan, isotretinoin, leflunomide, lisinopril, losartan, methotrexate, misoprostol, mycophenolate, olmesartan, perindopril, quinapril, ramipril, ribavirin, telmisartan, thalidomide, valproic acid, valsartan, warfarin
- Message (EN): Known fetal toxicity or teratogenicity (boxed warnings for ACEi/ARB, isotretinoin, misoprostol, leflunomide and methotrexate). Do not dispense without the prescriber.
- Message (AR): سمية معروفة للجنين أو تشوهات (تحذيرات مشددة لأدوية الضغط ACEi/ARB والأيزوتريتينوين والميزوبروستول وغيرها). لا يُصرف دون الطبيب.
- Sources: `LBL_ENALAPRIL`, `LBL_MISOPROSTOL`, `LBL_ISOTRETINOIN`, `LBL_LEFLUNOMIDE`, `LBL_WARFARIN`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `pregnancy_nsaid`: major

- Keywords: pregnancy, pregnant, حمل, حامل
- Drugs: aceclofenac, celecoxib, dexibuprofen, dexketoprofen, diclofenac, etoricoxib, flurbiprofen, ibuprofen, indomethacin, ketoprofen, ketorolac, lornoxicam, mefenamic acid, meloxicam, nabumetone, naproxen, nimesulide, oxaprozin, piroxicam, sulindac, tenoxicam
- Message (EN): FDA advises avoiding NSAIDs from 20 weeks of pregnancy (low amniotic fluid, fetal kidney problems). Earlier use only if clearly needed. Confirm the stage of pregnancy.
- Message (AR): توصي FDA بتجنب المسكنات بدءاً من الأسبوع 20 من الحمل (قلة السائل الأمنيوسي ومشاكل كلى الجنين). قبل ذلك عند الضرورة فقط. تأكد من مرحلة الحمل.
- Sources: `FDA_NSAID_PREGNANCY`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `pregnancy_statin`: moderate

- Keywords: pregnancy, pregnant, حمل, حامل
- Drugs: atorvastatin, fluvastatin, lovastatin, pitavastatin, pravastatin, rosuvastatin, simvastatin
- Message (EN): In 2021 FDA removed the contraindication but still advises most pregnant patients to stop statins. Check with the prescriber.
- Message (AR): في 2021 ألغت FDA المنع المطلق لكنها ما زالت تنصح أغلب الحوامل بإيقاف الستاتين. راجع الطبيب.
- Sources: `FDA_STATIN_PREGNANCY`
- Pharmacist: OK / CHANGE / REMOVE  ________

### `pregnancy_caution`: moderate

- Keywords: pregnancy, pregnant, حمل, حامل
- Drugs: carbamazepine, ciprofloxacin, doxycycline, fluconazole, levofloxacin, lithium, minocycline, moxifloxacin, norfloxacin, ofloxacin, phenytoin, tetracycline
- Message (EN): Tetracyclines, fluoroquinolones, some anticonvulsants, lithium and high-dose fluconazole carry fetal risk. Verify safety before dispensing.
- Message (AR): التتراسيكلين والكينولونات وبعض أدوية الصرع والليثيوم والفلوكونازول بجرعة عالية فيها خطر على الجنين. تحقق من الأمان قبل الصرف.
- Sources: `LBL_DOXYCYCLINE`, `LBL_CIPROFLOXACIN`, `LBL_TEGRETOL`, `LBL_LITHIUM`
- Pharmacist: OK / CHANGE / REMOVE  ________

## Changes from the first dataset

- Statins in pregnancy: was critical, now warning. In 2021 the FDA removed the contraindication but still advises most pregnant patients to stop.
- NSAIDs in pregnancy: now tied to the FDA advice to avoid them from 20 weeks. The alert text asks to confirm the stage of pregnancy.
- Simvastatin and lovastatin with clarithromycin or erythromycin: was warning, now contraindicated (label).
- Atorvastatin with a macrolide: stays warning (label dose cap).
- Interactions now need two different ingredients, so two products of the same drug never trigger a drug-drug rule.
- Aspirin is no longer treated as an NSAID in the ACEi/ARB, lithium and heart-failure rules (low-dose aspirin is common with those drugs).
- Salt words such as hyclate and hydrobromide are now stripped, so "Doxycycline Hyclate" matches doxycycline.
- Egyptian and British names map to the dataset name: rifampin, frusemide, glyburide, adrenaline, lignocaine, ciclosporin.

## Open questions for the pharmacist

1. Which interactions are too noisy for a busy counter and should be demoted or hidden?
2. Fluoroquinolone with a corticosteroid is `major` because of the boxed warning. Keep, or demote to moderate?
3. Should low-dose aspirin (75 to 100 mg) with warfarin or a DOAC alert as strongly as full-dose NSAIDs?
4. Is the QT list (CredibleMeds known-risk drugs) appropriate for a community pharmacy, or too broad?
5. Which local brand-name look-alike pairs should be added?
6. Which allergy and condition words do customers actually have written on their profiles (Arabic spellings, dialect)?

## Sign-off

| Reviewer (name, license number) | Date | Dataset version | Result |
| --- | --- | --- | --- |
| | | `2026.11-draft.1` | |

