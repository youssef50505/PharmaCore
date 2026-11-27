"""Tests for the sourced clinical dataset: structure, severity model, LASA, allergy and chronic rules.

Pure unit tests over ``check_cart_safety`` with lightweight stand-in objects (no database rows),
plus two API checks for the dataset and LASA endpoints.
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_clinical_ds_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'clinical_ds.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import branch_scope, create_access_token  # noqa: E402
from app.models import Medicine, User  # noqa: E402
from app.modules.catalog import clinical_dataset as ds  # noqa: E402
from app.modules.catalog.api import clinical_api  # noqa: E402
from app.modules.catalog.clinical import (  # noqa: E402
    check_cart_safety,
    render_review_markdown,
    find_lasa_matches,
    lasa_partner_ingredients,
    split_ingredients,
    tall_man_name,
)
from app.modules.platform.seed import seed_database  # noqa: E402

_ARABIC = re.compile(r"[\u0600-\u06FF]")
_ID = iter(range(1, 10_000))


def med(ingredient: str, *, rx: bool = False, name: str | None = None):
    mid = next(_ID)
    label = name or ingredient.title()
    return SimpleNamespace(
        id=mid, name_en=label, name_ar=f"دواء {mid}", brand_name=None,
        active_ingredient=ingredient, requires_prescription=rx,
    )


def customer(allergies: str = "", chronic: str = ""):
    return SimpleNamespace(allergies=allergies, chronic_conditions=chronic)


def codes(alerts, code):
    return [a for a in alerts if a["code"] == code]


def rule_ids(alerts):
    return {a["rule_id"] for a in alerts}


class DatasetStructureTests(unittest.TestCase):
    def test_every_rule_has_unique_id_known_level_and_bilingual_text(self):
        seen = set()
        for r in ds.DDI_RULES:
            self.assertNotIn(r.rule_id, seen, r.rule_id)
            seen.add(r.rule_id)
            self.assertIn(r.level, ds.LEVELS, r.rule_id)
            self.assertTrue(r.group_a and r.group_b, r.rule_id)
            for text in (r.title_en, r.detail_en):
                self.assertTrue(text.strip(), r.rule_id)
            for text in (r.title_ar, r.detail_ar):
                self.assertRegex(text, _ARABIC, r.rule_id)

    def test_every_clinical_entry_cites_known_sources(self):
        entries = (
            [(r.rule_id, r.source_ids) for r in ds.DDI_RULES]
            + [(c.class_id, c.source_ids) for c in ds.ALLERGY_CLASSES]
            + [(r.rule_id, r.source_ids) for r in ds.ALLERGY_CROSS_RULES]
            + [(r.rule_id, r.source_ids) for r in ds.CHRONIC_RULES]
            + [("lasa", ds.LASA_SOURCE_IDS)]
        )
        for name, source_ids in entries:
            self.assertTrue(source_ids, f"{name} has no source")
            for sid in source_ids:
                self.assertIn(sid, ds.SOURCES, f"{name} cites unknown source {sid}")

    def test_sources_have_https_urls(self):
        for s in ds.SOURCES.values():
            self.assertTrue(s.url.startswith("https://"), s.source_id)
            self.assertTrue(s.title and s.publisher, s.source_id)

    def test_every_group_member_survives_ingredient_normalization(self):
        """A name the normalizer rewrites could never match, so the rule would be silently dead."""
        names: set[str] = set()
        for r in ds.DDI_RULES:
            names |= r.group_a | r.group_b
        for c in ds.ALLERGY_CLASSES:
            names |= c.drugs
        for r in (*ds.CHRONIC_RULES, *ds.ALLERGY_CROSS_RULES):
            names |= r.drugs
        dead = sorted(n for n in names if split_ingredients(n) != [n])
        self.assertEqual(dead, [])

    def test_arabic_allergy_and_chronic_text(self):
        for c in ds.ALLERGY_CLASSES:
            self.assertRegex(c.label_ar, _ARABIC, c.class_id)
        for r in (*ds.CHRONIC_RULES, *ds.ALLERGY_CROSS_RULES):
            self.assertRegex(r.title_ar, _ARABIC, r.rule_id)
            self.assertRegex(r.detail_ar, _ARABIC, r.rule_id)

    def test_severity_model_maps_to_three_ui_levels(self):
        self.assertEqual(ds.LEVEL_TO_UI_SEVERITY, {
            "contraindicated": "critical", "major": "critical", "moderate": "warning", "minor": "info",
        })

    def test_review_document_is_in_sync_with_dataset(self):
        doc = Path(__file__).resolve().parents[2] / "docs" / "product" / "clinical-dataset-review.md"
        self.assertEqual(
            doc.read_text(encoding="utf-8").rstrip("\n"),
            render_review_markdown().rstrip("\n"),
            "Regenerate: cd backend && python -c \"from app.modules.catalog.clinical import "
            "render_review_markdown as r; print(r())\" > ../docs/product/clinical-dataset-review.md",
        )

    def test_dataset_is_marked_unreviewed(self):
        self.assertEqual(ds.REVIEW_STATUS, "pending_pharmacist_review")


class InteractionBehaviourTests(unittest.TestCase):
    def assertPair(self, a, b, rule_id, severity):
        alerts = check_cart_safety([med(a), med(b)])
        hits = [x for x in codes(alerts, "drug_interaction") if x["rule_id"] == rule_id]
        self.assertEqual(len(hits), 1, f"{a}+{b}: {rule_ids(alerts)}")
        self.assertEqual(hits[0]["severity"], severity)
        self.assertTrue(hits[0]["source_ids"])
        self.assertEqual(hits[0]["dataset_version"], ds.DATASET_VERSION)
        return hits[0]

    def test_contraindicated_pairs_are_critical(self):
        self.assertPair("Simvastatin", "Clarithromycin", "simvastatin_lovastatin_strong_inhibitors", "critical")
        self.assertPair("Simvastatin", "Gemfibrozil", "simvastatin_lovastatin_strong_inhibitors", "critical")
        self.assertPair("Tizanidine", "Ciprofloxacin", "tizanidine_cyp1a2_inhibitors", "critical")
        self.assertPair("Fluoxetine", "Phenelzine", "ssri_maoi", "critical")
        hit = self.assertPair("Sildenafil", "Isosorbide Mononitrate", "pde5_nitrates", "critical")
        self.assertEqual(hit["level"], "contraindicated")

    def test_atorvastatin_with_clarithromycin_is_warning_not_contraindicated(self):
        alerts = check_cart_safety([med("Atorvastatin Calcium"), med("Clarithromycin")])
        self.assertEqual(rule_ids(alerts), {"statin_macrolide_dose_limit"})
        self.assertEqual(alerts[0]["severity"], "warning")

    def test_statin_gemfibrozil_does_not_double_fire_for_simvastatin(self):
        alerts = check_cart_safety([med("Simvastatin"), med("Gemfibrozil")])
        self.assertEqual(rule_ids(alerts), {"simvastatin_lovastatin_strong_inhibitors"})
        alerts = check_cart_safety([med("Rosuvastatin"), med("Gemfibrozil")])
        self.assertEqual(rule_ids(alerts), {"statin_gemfibrozil"})

    def test_new_warfarin_rules(self):
        self.assertPair("Warfarin Sodium", "Fluconazole", "warfarin_azole_antifungal", "critical")
        self.assertPair("Warfarin", "Amiodarone", "warfarin_amiodarone", "critical")
        self.assertPair("Warfarin", "Rifampin", "warfarin_rifampicin", "critical")
        self.assertPair("Warfarin", "Ciprofloxacin", "warfarin_antibiotic_inr", "warning")

    def test_cotrimoxazole_synonym_expands_for_warfarin(self):
        alerts = check_cart_safety([med("Warfarin"), med("Co-trimoxazole")])
        self.assertIn("warfarin_cotrimoxazole", rule_ids(alerts))

    def test_aspirin_with_ace_inhibitor_does_not_fire_nsaid_renal_rule(self):
        alerts = check_cart_safety([med("Aspirin"), med("Enalapril Maleate")])
        self.assertNotIn("ace_arb_nsaid_renal", rule_ids(alerts))
        alerts = check_cart_safety([med("Ibuprofen"), med("Enalapril Maleate")])
        self.assertIn("ace_arb_nsaid_renal", rule_ids(alerts))

    def test_opioid_benzodiazepine_and_gabapentinoid(self):
        self.assertPair("Tramadol", "Diazepam", "opioid_benzodiazepine", "critical")
        self.assertPair("Codeine", "Pregabalin", "opioid_gabapentinoid", "warning")

    def test_tramadol_with_ssri_snri_tca(self):
        for drug in ("Sertraline", "Venlafaxine", "Amitriptyline"):
            self.assertPair("Tramadol", drug, "ssri_tramadol", "critical")

    def test_lithium_and_nsaid_but_not_aspirin(self):
        self.assertPair("Lithium Carbonate", "Diclofenac Potassium", "lithium_toxicity", "critical")
        alerts = check_cart_safety([med("Lithium Carbonate"), med("Aspirin")])
        self.assertNotIn("lithium_toxicity", rule_ids(alerts))

    def test_qt_rule_needs_two_different_drugs(self):
        alerts = check_cart_safety([med("Azithromycin"), med("Ondansetron")])
        self.assertIn("qt_prolongation_pair", rule_ids(alerts))
        # Same drug twice is a duplicate-ingredient case, never a QT interaction.
        alerts = check_cart_safety([med("Azithromycin", name="A"), med("Azithromycin", name="B")])
        self.assertNotIn("qt_prolongation_pair", rule_ids(alerts))
        self.assertTrue(codes(alerts, "duplicate_ingredient"))

    def test_enzyme_inducer_and_contraceptive_uses_ethinyl_estradiol_synonym(self):
        self.assertPair("Rifampicin", "Levonorgestrel + Ethinyl Estradiol", "enzyme_inducer_contraceptive", "critical")

    def test_cation_rules_for_quinolones_tetracyclines_and_levothyroxine(self):
        self.assertPair("Levofloxacin", "Magnesium Hydroxide", "quinolone_cations", "warning")
        self.assertPair("Doxycycline Hyclate", "Calcium Carbonate", "tetracycline_cations", "warning")
        self.assertPair("Levothyroxine Sodium", "Ferrous Sulfate", "levothyroxine_absorption", "warning")

    def test_unrelated_pair_gives_no_alert(self):
        self.assertEqual(check_cart_safety([med("Paracetamol"), med("Loratadine")]), [])

    def test_alerts_sorted_most_severe_first(self):
        alerts = check_cart_safety([
            med("Warfarin", rx=True), med("Ibuprofen"), med("Metformin"), med("Prednisolone"),
        ])
        order = {"critical": 0, "warning": 1, "info": 2}
        sev = [order[a["severity"]] for a in alerts]
        self.assertEqual(sev, sorted(sev))
        self.assertEqual(alerts[0]["severity"], "critical")


class LasaTests(unittest.TestCase):
    def test_pairs_come_from_the_published_list(self):
        self.assertEqual(tall_man_name("Tramadol"), "traMADol")
        self.assertEqual(tall_man_name("Prednisolone"), "prednisoLONE")
        self.assertEqual(tall_man_name("Glibenclamide"), "glyBURIDE")
        self.assertIsNone(tall_man_name("Paracetamol"))
        self.assertIn("trazodone", lasa_partner_ingredients("Tramadol HCl"))
        self.assertIn("rifaximin", lasa_partner_ingredients("Rifampin"))

    def test_pairs_are_symmetric_and_distinct(self):
        for a, b in ds.LASA_PAIRS:
            self.assertNotEqual(a.lower(), b.lower())
            self.assertIn(b.lower(), {x.lower() for x in _all_partner_names(a)}, (a, b))

    def test_cart_alert_when_both_look_alikes_are_present(self):
        a, b = med("Tramadol"), med("Trazodone")
        alerts = check_cart_safety([a, b])
        lasa = codes(alerts, "lasa_pair")
        self.assertEqual(len(lasa), 1)
        self.assertEqual(lasa[0]["severity"], "info")
        self.assertCountEqual(lasa[0]["medicine_ids"], [a.id, b.id])
        self.assertIn("traMADol", lasa[0]["title_en"])
        self.assertEqual(lasa[0]["source_ids"], list(ds.LASA_SOURCE_IDS))

    def test_no_lasa_alert_for_one_member_alone(self):
        self.assertEqual(codes(check_cart_safety([med("Tramadol")]), "lasa_pair"), [])

    def test_find_lasa_matches_in_catalog(self):
        src = med("Metformin Hydrochloride")
        cands = [med("Metronidazole"), med("Paracetamol"), src]
        self.assertEqual([m.active_ingredient for m in find_lasa_matches(src, cands)], ["Metronidazole"])


def _all_partner_names(tall_man: str) -> list[str]:
    out = []
    for a, b in ds.LASA_PAIRS:
        if a == tall_man:
            out.append(b)
        elif b == tall_man:
            out.append(a)
    return out


class AllergyTests(unittest.TestCase):
    def test_negated_allergy_text_never_matches(self):
        for text in ("No known drug allergies", "NKDA", "none", "no penicillin allergy", "لا يوجد", "لا حساسية للبنسلين"):
            alerts = check_cart_safety([med("Amoxicillin")], customer(text))
            self.assertEqual(codes(alerts, "allergy_conflict"), [], text)

    def test_mixed_negated_and_real_tokens(self):
        alerts = check_cart_safety([med("Amoxicillin"), med("Ibuprofen")], customer("no sulfa allergy, aspirin"))
        conflicts = codes(alerts, "allergy_conflict")
        self.assertTrue(conflicts)
        self.assertTrue(all("sulfa" not in a["title_en"].lower() for a in conflicts))
        self.assertIn("allergy_nsaid", rule_ids(alerts))

    def test_nystatin_is_not_a_statin_allergy(self):
        alerts = check_cart_safety([med("Atorvastatin")], customer("nystatin"))
        self.assertNotIn("allergy_statin", rule_ids(alerts))
        alerts = check_cart_safety([med("Atorvastatin")], customer("statins"))
        self.assertIn("allergy_statin", rule_ids(alerts))

    def test_penicillin_allergy_cross_reactivity_with_cephalosporin(self):
        alerts = check_cart_safety([med("Cefaclor")], customer("penicillin"))
        cross = codes(alerts, "allergy_cross_reactivity")
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0]["severity"], "warning")
        self.assertEqual(codes(alerts, "allergy_conflict"), [])

    def test_new_allergy_classes(self):
        self.assertIn("allergy_tetracycline", rule_ids(check_cart_safety([med("Doxycycline")], customer("tetracycline"))))
        self.assertIn("allergy_opioid", rule_ids(check_cart_safety([med("Tramadol")], customer("codeine"))))
        self.assertIn("allergy_ace_inhibitor", rule_ids(check_cart_safety([med("Ramipril")], customer("ACE inhibitor angioedema"))))

    def test_direct_ingredient_match_still_works(self):
        alerts = check_cart_safety([med("Loratadine")], customer("loratadine"))
        self.assertEqual(len(codes(alerts, "allergy_conflict")), 1)


class ChronicAndPregnancyTests(unittest.TestCase):
    def test_heart_failure_nsaid_and_pioglitazone(self):
        alerts = check_cart_safety([med("Ibuprofen"), med("Pioglitazone")], customer(chronic="Heart failure"))
        hit = codes(alerts, "chronic_conflict")[0]
        self.assertEqual(hit["rule_id"], "chronic_heart_failure")
        self.assertEqual(hit["severity"], "critical")
        self.assertEqual(len(hit["medicine_ids"]), 2)

    def test_g6pd_arabic_and_english(self):
        for text in ("G6PD deficiency", "أنيميا الفول"):
            alerts = check_cart_safety([med("Nitrofurantoin")], customer(chronic=text))
            self.assertIn("chronic_g6pd", rule_ids(alerts), text)

    def test_pregnancy_is_graded(self):
        preg = customer(chronic="pregnant")
        self.assertEqual(self._sev([med("Enalapril")], preg, "chronic_pregnancy_contraindicated"), "critical")
        self.assertEqual(self._sev([med("Ibuprofen")], preg, "chronic_pregnancy_nsaid"), "critical")
        self.assertEqual(self._sev([med("Atorvastatin")], preg, "chronic_pregnancy_statin"), "warning")
        self.assertEqual(self._sev([med("Doxycycline")], preg, "chronic_pregnancy_caution"), "warning")

    def test_statin_no_longer_contraindicated_in_pregnancy(self):
        alerts = check_cart_safety([med("Atorvastatin")], customer(chronic="حامل"))
        self.assertNotIn("critical", {a["severity"] for a in alerts})

    def test_condition_keywords_need_word_start(self):
        # "ragout" is not "gout"
        alerts = check_cart_safety([med("Hydrochlorothiazide")], customer(chronic="ragout"))
        self.assertEqual(codes(alerts, "chronic_conflict"), [])

    @staticmethod
    def _sev(meds, cust, rule_id):
        alerts = check_cart_safety(meds, cust)
        hit = [a for a in alerts if a["rule_id"] == rule_id]
        assert hit, (rule_id, rule_ids(alerts))
        return hit[0]["severity"]


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            tramadol = Medicine(name_en="Tramal 50", name_ar="ترامال", active_ingredient="Tramadol",
                                barcode="6220000000001", category="Analgesics", dosage_form="Capsule",
                                selling_price=10.0, purchase_price=7.0, is_active=True)
            trazodone = Medicine(name_en="Trittico", name_ar="تريتيكو", active_ingredient="Trazodone",
                                 barcode="6220000000002", category="Antidepressants", dosage_form="Tablet",
                                 selling_price=20.0, purchase_price=14.0, is_active=True)
            db.add_all([tramadol, trazodone])
            db.commit()
            cls.tramadol_id, cls.trazodone_id = tramadol.id, trazodone.id
            user = db.query(User).filter(User.role == "pharmacist").first() or db.query(User).first()
            cls.headers = {"Authorization": f"Bearer {create_access_token(user)}"}
            cls.role = user.role
        finally:
            db.close()
        app = FastAPI()
        app.include_router(clinical_api.router, dependencies=[Depends(branch_scope)])
        cls.client = TestClient(app)

    def test_dataset_endpoint_lists_sources_and_status(self):
        r = self.client.get("/api/clinical/dataset", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["review_status"], "pending_pharmacist_review")
        self.assertIn("not yet been reviewed", body["notice_en"])
        self.assertRegex(body["notice_ar"], _ARABIC)
        self.assertNotRegex(body["notice_en"].lower(), r"guarantee|safe\b")
        self.assertEqual(body["counts"]["interaction_rules"], len(ds.DDI_RULES))
        self.assertEqual({s["id"] for s in body["sources"]}, set(ds.SOURCES))

    def test_dataset_endpoint_requires_auth(self):
        self.assertEqual(self.client.get("/api/clinical/dataset").status_code, 401)
        self.assertEqual(self.client.get(f"/api/clinical/lasa/{self.tramadol_id}").status_code, 401)

    def test_lasa_endpoint_returns_partner_medicines(self):
        r = self.client.get(f"/api/clinical/lasa/{self.tramadol_id}", headers=self.headers)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["tall_man_name"], "traMADol")
        self.assertEqual([m["id"] for m in body["matches"]], [self.trazodone_id])
        self.assertEqual(body["matches"][0]["tall_man_name"], "traZODone")
        self.assertEqual(self.client.get("/api/clinical/lasa/999999", headers=self.headers).status_code, 404)


if __name__ == "__main__":
    unittest.main()
