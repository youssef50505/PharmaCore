"""The clinical dataset review document: what a pharmacist reads before signing the rules off."""

from typing import Iterable

from app.modules.catalog import clinical_dataset as ds


def _review_names(group: frozenset[str]) -> str:
    """A drug group as the review document writes it: sorted, comma separated."""
    return ", ".join(sorted(group))


def _review_cites(ids: Iterable[str]) -> str:
    """Source ids as inline code, comma separated."""
    return ", ".join(f"`{i}`" for i in ids)


def _review_intro(w) -> None:
    w("# Clinical dataset: pharmacist review")
    w("")
    w(f"Dataset version: `{ds.DATASET_VERSION}`. Status: **{ds.REVIEW_STATUS}**.")
    w("")
    w("This file is generated from `backend/app/modules/catalog/clinical_dataset.py` "
      "(see `render_review_markdown` in `clinical.py`). Do not edit it by hand: change the dataset and regenerate.")
    w("")
    w("## What this is and is not")
    w("")
    w("- The POS shows these alerts so the person at the counter stops and checks. They prompt a human decision.")
    w("- Matching is by active ingredient only. It does not know dose, route, age, weight, kidney function or timing.")
    w("- No alert means no rule matched. It does not mean the combination is safe.")
    w("- UI text must not claim that PharmaCore guarantees safety or replaces a pharmacist.")
    w("- The sources are mostly US FDA labels and guidelines. Check them against the Egyptian (EDA) leaflet of the product actually sold.")
    w("- All Arabic wording was written for this dataset and needs a native clinical reader.")
    w("")
    w("## How to sign off")
    w("")
    w("1. Read the severity model and the open questions.")
    w("2. For each rule, check the level, the drug groups, the message and the cited source. Mark it OK, CHANGE or REMOVE.")
    w("3. Send the marked list back. The dataset version changes and `review_status` is updated only after that.")
    w("")
    w("## Severity model")
    w("")
    w("| Level | POS color | Meaning |")
    w("| --- | --- | --- |")
    w("| contraindicated | critical (red) | Do not dispense together without the prescriber. |")
    w("| major | critical (red) | Serious harm is possible. Act before dispensing. |")
    w("| moderate | warning (amber) | Monitor, adjust the dose or separate the doses. |")
    w("| minor | info (blue) | Awareness only. |")
    w("")


def _review_sources(w) -> None:
    w("## Sources")
    w("")
    w("`text checked` means the source text was fetched and searched for the interacting drug names. "
      "`not text-checked` means the URL was found but the claim itself still needs a human to read it.")
    w("")
    w("| ID | Title | Publisher | Check | URL |")
    w("| --- | --- | --- | --- | --- |")
    for src in ds.SOURCES.values():
        status = "text checked" if src.source_id in ds.TEXT_CHECKED_SOURCE_IDS else "not text-checked"
        w(f"| `{src.source_id}` | {src.title} | {src.publisher} | {status} | {src.url} |")
    w("")


def _review_ddi(w) -> None:
    w(f"## Drug-drug interactions ({len(ds.DDI_RULES)} rules)")
    w("")
    w("A rule fires when one cart item contains a drug from group A and another cart item contains a different drug from group B.")
    w("")
    for r in ds.DDI_RULES:
        w(f"### `{r.rule_id}`: {r.level}")
        w("")
        w(f"- Group A: {_review_names(r.group_a)}")
        w(f"- Group B: {_review_names(r.group_b)}")
        w(f"- Message (EN): {r.detail_en}")
        w(f"- Message (AR): {r.detail_ar}")
        w(f"- Sources: {_review_cites(r.source_ids)}")
        w("- Pharmacist: OK / CHANGE / REMOVE  ________")
        w("")


def _review_lasa(w) -> None:
    w(f"## Look-alike / sound-alike pairs ({len(ds.LASA_PAIRS)} pairs)")
    w("")
    w("Generic-name pairs copied from the FDA and ISMP Tall Man lists "
      f"({_review_cites(ds.LASA_SOURCE_IDS)}). A pair alerts only when both drugs are in the same cart. "
      "Brand-name pairs for the Egyptian market are not covered: the public lists are US brands. "
      "Please add local brand pairs you know are confused at your counter.")
    w("")
    w("| Pair (Tall Man spelling) |")
    w("| --- |")
    for a, b in ds.LASA_PAIRS:
        w(f"| {a} / {b} |")
    w("")


def _review_allergy(w) -> None:
    w("## Allergy classes")
    w("")
    for c in ds.ALLERGY_CLASSES:
        w(f"- **{c.label_en}** ({c.label_ar}). Drugs: {_review_names(c.drugs)}. Sources: {_review_cites(c.source_ids)}")
    for x in ds.ALLERGY_CROSS_RULES:
        w(f"- **{x.title_en}** ({x.level}). Drugs: {_review_names(x.drugs)}. Sources: {_review_cites(x.source_ids)}")
    w("")
    w("Allergy text such as \"no known allergies\", \"NKDA\", \"no penicillin allergy\" or \"لا يوجد\" is ignored by the matcher.")
    w("")


def _review_chronic(w) -> None:
    w("## Chronic conditions and pregnancy")
    w("")
    for r in ds.CHRONIC_RULES:
        w(f"### `{r.rule_id}`: {r.level}")
        w("")
        w(f"- Keywords: {', '.join(r.keywords)}")
        w(f"- Drugs: {_review_names(r.drugs)}")
        w(f"- Message (EN): {r.detail_en}")
        w(f"- Message (AR): {r.detail_ar}")
        w(f"- Sources: {_review_cites(r.source_ids)}")
        w("- Pharmacist: OK / CHANGE / REMOVE  ________")
        w("")


def _review_changes(w) -> None:
    w("## Changes from the first dataset")
    w("")
    w("- Statins in pregnancy: was critical, now warning. In 2021 the FDA removed the contraindication but still advises most pregnant patients to stop.")
    w("- NSAIDs in pregnancy: now tied to the FDA advice to avoid them from 20 weeks. The alert text asks to confirm the stage of pregnancy.")
    w("- Simvastatin and lovastatin with clarithromycin or erythromycin: was warning, now contraindicated (label).")
    w("- Atorvastatin with a macrolide: stays warning (label dose cap).")
    w("- Interactions now need two different ingredients, so two products of the same drug never trigger a drug-drug rule.")
    w("- Aspirin is no longer treated as an NSAID in the ACEi/ARB, lithium and heart-failure rules (low-dose aspirin is common with those drugs).")
    w("- Salt words such as hyclate and hydrobromide are now stripped, so \"Doxycycline Hyclate\" matches doxycycline.")
    w("- Egyptian and British names map to the dataset name: rifampin, frusemide, glyburide, adrenaline, lignocaine, ciclosporin.")
    w("")


def _review_open_questions(w) -> None:
    w("## Open questions for the pharmacist")
    w("")
    w("1. Which interactions are too noisy for a busy counter and should be demoted or hidden?")
    w("2. Fluoroquinolone with a corticosteroid is `major` because of the boxed warning. Keep, or demote to moderate?")
    w("3. Should low-dose aspirin (75 to 100 mg) with warfarin or a DOAC alert as strongly as full-dose NSAIDs?")
    w("4. Is the QT list (CredibleMeds known-risk drugs) appropriate for a community pharmacy, or too broad?")
    w("5. Which local brand-name look-alike pairs should be added?")
    w("6. Which allergy and condition words do customers actually have written on their profiles (Arabic spellings, dialect)?")
    w("")


def _review_signoff(w) -> None:
    w("## Sign-off")
    w("")
    w("| Reviewer (name, license number) | Date | Dataset version | Result |")
    w("| --- | --- | --- | --- |")
    w(f"| | | `{ds.DATASET_VERSION}` | |")
    w("")


def render_review_markdown() -> str:
    """The pharmacist review document, generated from the dataset so it cannot drift from it.

    Regenerate with:  python -c "from app.modules.catalog.clinical import render_review_markdown as r; print(r())"
    """
    out: list[str] = []
    w = out.append
    _review_intro(w)
    _review_sources(w)
    _review_ddi(w)
    _review_lasa(w)
    _review_allergy(w)
    _review_chronic(w)
    _review_changes(w)
    _review_open_questions(w)
    _review_signoff(w)
    return "\n".join(out)
