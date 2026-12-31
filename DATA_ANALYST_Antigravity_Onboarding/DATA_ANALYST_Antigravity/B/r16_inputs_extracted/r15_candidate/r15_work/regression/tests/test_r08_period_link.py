"""Frozen real-document replay + derived negative fixtures; not independent real-document validation."""
import copy
import os
import unittest
import real_fixture as f
b = f.binder

class PeriodLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = f.load_verified_pages(os.environ["DA_R08_EVIDENCE_ZIP"], os.environ["DA_R08_SOURCE_PDF"])

    def setUp(self):
        self.p = copy.deepcopy(self.pages)

    def edit(self, page, old, new=None, conf=None):
        for t in self.p[page-1]["words"]:
            if t["text"] == old:
                if new is not None:
                    t["text"] = new
                if conf is not None:
                    t["conf"] = conf
                return
        self.fail(f"test token absent: {page}, {old}")

    def run_bound(self, **kwargs):
        return b.bind_document(self.p, document_sha256=f.PDF_SHA, **kwargs)

    def denied(self):
        out = self.run_bound()
        self.assertEqual(out["period_link_receipt"]["status"], "NOT_LINKED")
        self.assertNotEqual(out["six_indicators"]["NET_REVENUE"]["status"], "PENDING")
        return out

    def test_01_actual_replay_link_and_immutability(self):
        before = copy.deepcopy(self.p)
        out = self.run_bound()
        self.assertEqual(self.p, before)
        r = out["period_link_receipt"]
        self.assertEqual(r["status"], "LINKED")
        self.assertEqual((r["balance_anchor_page"],r["recipient_page"],r["donor_page"]), (2,6,7))
        self.assertEqual((r["start"],r["end"]), ("2026-01-01","2026-09-30"))
        src = out["pages"][5]["effective_context"]["source_period"]
        self.assertIsNone(src["start"]); self.assertIsNone(src["end"])
        facts = out["six_indicators"]
        self.assertEqual({k for k,v in facts.items() if v["status"]=="PENDING"}, {"TOTAL_ASSETS","TOTAL_LIABILITIES","NET_REVENUE"})
        self.assertTrue(all(v["verification_status"]=="NOT_PERFORMED" for v in facts.values()))
        self.assertEqual(facts["NET_REVENUE"]["provenance_tier"],"REPORTED")
        self.assertEqual(facts["NET_REVENUE"]["period_start"],r["start"])
        self.assertEqual(facts["NET_REVENUE"]["period_date"],r["end"])
        self.assertTrue(any(e.get("kind")=="CROSS_STATEMENT_EXPLICIT_RANGE" for e in facts["NET_REVENUE"]["period_evidence"]))
        self.assertIsNone(facts["NET_PROFIT_AFTER_TAX"]["normalized_value_vnd"])
        self.assertIn("SEMANTIC_LABEL_REVIEW_REQUIRED",facts["OPERATING_CASH_FLOW"]["reasons"])

    def test_02_default_api_no_attestation(self):
        out = b.bind_document(self.p)
        self.assertEqual(out["period_link_receipt"]["reason"],"DOCUMENT_PROVENANCE_NOT_ATTESTED")
        self.assertEqual(out["six_indicators"]["NET_REVENUE"]["status"],"NEEDS_REVIEW")

    def test_03_mismatched_document_hash(self):
        self.p[6]["source_document_sha256"]="0"*64
        self.denied()

    def test_04_missing_page_attestation(self):
        del self.p[5]["source_document_sha256"]
        self.denied()

    def test_05_duplicate_page(self):
        self.p.append(copy.deepcopy(self.p[6]))
        self.denied()

    def test_06_missing_page_in_bundle(self):
        del self.p[2]
        self.denied()

    def test_07_other_issuer(self):
        self.edit(7,"C.E.O","OTHER")
        self.denied()

    def test_08_scope_page_other_issuer(self):
        self.edit(1,"C.E.O","OTHER")
        self.denied()

    def test_09_primary_issuer_low_confidence(self):
        self.edit(7,"C.E.O",conf=25.0)
        self.denied()

    def test_10_scope_low_confidence(self):
        self.edit(1,"RIÊNG",conf=20.0)
        self.denied()

    def test_11_conflicting_report_date(self):
        self.edit(7,"30/09/2026","31/12/2026")
        self.denied()

    def test_12_noncalendar_fiscal_start(self):
        self.edit(7,"01/01/2026","01/04/2026")
        self.denied()

    def test_13_low_confidence_donor_date(self):
        self.edit(7,"01/01/2026",conf=20.0)
        self.denied()

    def test_14_missing_donor_range(self):
        self.edit(7,"01/01/2026","unknown")
        self.denied()

    def test_15_conflicting_year(self):
        self.edit(6,"2026","2025")
        self.denied()

    def test_16_form_conflict(self):
        self.edit(7,"03a","02a")
        self.denied()

    def test_17_regime_conflict(self):
        self.edit(7,"99/2025/TT-BTC","200/2014/TT-BTC")
        self.denied()

    def test_18_no_cash_flow_page(self):
        del self.p[6]
        self.denied()

    def test_19_ytd_parent_low_confidence(self):
        self.edit(6,"Lay",conf=20.0)
        out=self.run_bound()
        self.assertNotEqual(out["six_indicators"]["NET_REVENUE"]["status"],"PENDING")

    def test_20_threshold_floor(self):
        out=self.run_bound(min_conf=60)
        self.assertEqual(out["period_link_receipt"]["reason"],"PERIOD_LINK_CONFIDENCE_FLOOR")

    def test_21_range_not_applied_to_quarter_column(self):
        # Direct resolver test on high-confidence synthetic parent and leaf evidence.
        ec={"source_period":{"status":"DECLARED","quarter":(3,2026)},
            "statement_type":"INCOME_STATEMENT","linked_ytd_period":{"status":"LINKED","recipient_page":6,"start":"2026-01-01","end":"2026-09-30"}}
        tokens=[{"text":"nay","conf":95}]
        cell={"period_core_header_tokens":tokens,"period_header_tokens":tokens,"period_parent_tokens":tokens,
              "period_header_page":6,"min_conf":70,"parent_tier":"QUARTER"}
        _, reason=b._resolve_indicator_period("QUARTER_CURRENT",cell,ec)
        self.assertEqual(reason,"PERIOD_RANGE_MISSING")

    def test_22_other_page_cannot_consume_receipt(self):
        ec={"source_period":{"status":"DECLARED","quarter":(3,2026)},
            "statement_type":"INCOME_STATEMENT","linked_ytd_period":{"status":"LINKED","recipient_page":6,"start":"2026-01-01","end":"2026-09-30"}}
        tokens=[{"text":"nay","conf":95}]
        cell={"period_core_header_tokens":tokens,"period_header_tokens":tokens,"period_parent_tokens":tokens,
              "period_header_page":5,"min_conf":70,"parent_tier":"YTD"}
        _, reason=b._resolve_indicator_period("YTD_CURRENT",cell,ec)
        self.assertEqual(reason,"PERIOD_RANGE_MISSING")

    def test_23_unit_conflict(self):
        self.edit(7,"VND","USD")
        self.denied()

    def test_24_synthetic_renamed_issuer_and_new_year(self):
        # Derived synthetic fixture: no assertion of a second real document.
        # Use newly attested fixture IDs; dates are explicitly present in tokens.
        fixture_sha="a"*64
        for page in self.p:
            page["source_document_sha256"]=fixture_sha
            for token in page["words"]:
                if token["text"] == "C.E.O":
                    token["text"]="SYNTHETIC"
                elif token["text"] == "2026":
                    token["text"]="2027"
                elif token["text"] in ("01/01/2026","30/09/2026"):
                    token["text"]=token["text"].replace("2026","2027")
        out=b.bind_document(self.p,document_sha256=fixture_sha)
        receipt=out["period_link_receipt"]
        self.assertEqual(receipt["status"],"LINKED")
        self.assertEqual((receipt["start"],receipt["end"]),("2027-01-01","2027-09-30"))
        self.assertTrue(all("synthetic" in e["name"] for e in receipt["issuer_evidence"]))

if __name__=="__main__":
    unittest.main(verbosity=2)
