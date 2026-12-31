"""Validate stored region OCR attempts and rebind without executing OCR."""
import copy
import hashlib
import io
import json
from zipfile import ZipFile

from deploy import coordinate_binder as binder
from deploy import region_ocr_recovery as region

REPLAY_PREFIX = "evidence/replay/"
RECIPE_SCALES = dict(up2=2, auto3=3, binary2=2)


def checked_member(archive, name, expected):
    data = archive.read(name)
    region.need(hashlib.sha256(data).hexdigest() == expected,
                f"REGION_MEMBER_HASH_MISMATCH:{name}")
    return data


def replay(path, expected_hash, pdf_hash, records, ocr_evidence, document, *,
           expected_receipt_binder_sha256=None):
    region.need(all(page.get("source_document_sha256") == pdf_hash for page in records),
                "REGION_SOURCE_ATTESTATION_MISSING")
    # Consume the same bytes whose digest was checked.
    with path.open("rb") as source:
        payload = source.read(20_000_001)
    region.need(len(payload) <= 20_000_000, "REGION_ARCHIVE_TOO_LARGE")
    region.need(hashlib.sha256(payload).hexdigest() == expected_hash,
                "REGION_ARCHIVE_HASH_MISMATCH")
    with ZipFile(io.BytesIO(payload)) as archive:
        names = archive.namelist()
        region.need(len(names) == len(set(names)), "REGION_DUPLICATE_MEMBERS")
        manifest = {}
        for line in archive.read("SHA256SUMS.txt").decode("utf-8").splitlines():
            hashed, name = line.split(maxsplit=1)
            region.need(name not in manifest, "REGION_DUPLICATE_MANIFEST_ENTRY")
            manifest[name] = hashed
        region.need(set(manifest) == set(names) - {"SHA256SUMS.txt"},
                    "REGION_MANIFEST_COVERAGE_MISMATCH")
        raw_receipt = checked_member(archive, REPLAY_PREFIX + "recovery_receipt.json",
                                     manifest[REPLAY_PREFIX + "recovery_receipt.json"])
        receipt = json.loads(raw_receipt)
        origin_binder_sha = receipt.get("binder_sha256")
        active_binder_sha = region.sha(binder.__file__)
        region.need(isinstance(origin_binder_sha, str) and len(origin_binder_sha) == 64
                    and all(ch in "0123456789abcdef" for ch in origin_binder_sha),
                    "REGION_RECEIPT_ORIGIN_BINDER_HASH_INVALID")
        if expected_receipt_binder_sha256 is not None:
            region.need(origin_binder_sha == expected_receipt_binder_sha256,
                        "REGION_RECEIPT_ORIGIN_BINDER_MISMATCH")
        region.need(receipt["schema"] == "b-region-ocr-recovery-r01" and
                    receipt["pdf_sha256"] == pdf_hash and receipt["verified"] == 0 and
                    receipt["min_conf"] == region.MIN_CONF and
                    receipt["recipe_set"] == list(region.RECIPES),
                    "REGION_RECEIPT_IDENTITY_MISMATCH")
        region_provenance = {
            "rule": "SEPARATED_REGION_PROVENANCE_V1",
            "archive_sha256": expected_hash,
            "region_receipt_origin_binder_sha256": origin_binder_sha,
            "active_binder_sha256": active_binder_sha,
            "active_binder_schema": binder.BINDER_SCHEMA_VERSION,
            "binder_sha256_exact_match": origin_binder_sha == active_binder_sha,
            "all_artifact_hashes_verified": True,
        }

        targets = receipt["targets"]
        keys = [target["indicator"] for target in targets]
        region.need(len(keys) <= region.MAX_CELLS and len(keys) == len(set(keys)),
                    "REGION_INVALID_TARGETS")
        evidence_by_page = {entry["page"]: entry for entry in ocr_evidence}
        working = copy.deepcopy(records)
        pages = {page["page"]: page for page in working}
        current = document
        applied = {}
        for index, target in enumerate(targets, 1):
            if target["status"] != "RECOVERED_PENDING":
                continue
            key = target["indicator"]
            fact = current["six_indicators"][key]
            page = pages[fact["page"]]
            evidence = evidence_by_page[page["page"]]
            original, crop = region.crop_for(fact, page)
            region.need(target["pdf_sha256"] == pdf_hash and target["page"] == page["page"]
                        and target["row_code"] == fact["row_code"]
                        and target["column_role"] == fact["column_role"]
                        and target["original_token"] == original and target["crop_bbox"] == crop
                        and target["input_page_words_sha256"] == region.words_sha(page["words"])
                        and target["input_page_tsv_sha256"] == evidence["tsv_sha256"]
                        and target["original_render_sha256"] == evidence["render_sha256"],
                        "REGION_SOURCE_EVIDENCE_MISMATCH")
            prefix = REPLAY_PREFIX + f"cell_{index:02d}/"
            checked_member(archive, prefix + "crop.png", target["crop_sha256"])
            attempts = []
            for attempt in target["attempts"]:
                recipe = attempt["recipe"]
                scale = RECIPE_SCALES[recipe]
                region.need(attempt["scale"] == scale and attempt["returncode"] == 0,
                            "REGION_INVALID_ATTEMPT")
                checked_member(archive, prefix + recipe + ".png", attempt["image_sha256"])
                raw = checked_member(archive, prefix + recipe + ".tsv", attempt["tsv_sha256"])
                region.need(len(raw) <= 65_536, "REGION_TSV_TOO_LARGE")
                recomputed = region.extract_attempt(raw.decode("utf-8"), scale, crop, original)
                region.need(all(attempt[k] == value for k, value in recomputed.items()),
                            "REGION_ATTEMPT_EVIDENCE_MISMATCH")
                attempts.append({**attempt, **recomputed})
            primary = region.check_consensus(attempts, original)
            replacement = dict(zip(("x", "y", "w", "h"), primary["bbox_original_page"]))
            replacement.update(id=max(word["id"] for word in page["words"]) + 1,
                               text=primary["text"], conf=primary["conf"])
            region.need(replacement == target["replacement_token"] and
                        not any(region.intersection(region.box(replacement), region.box(word))
                                for word in page["words"] if word["id"] != original["id"]),
                        "REGION_REPLACEMENT_MISMATCH")
            page["words"] = [replacement if word == original else word for word in page["words"]]
            region.need(region.words_sha(page["words"]) == target["output_page_words_sha256"],
                        "REGION_OUTPUT_WORDS_HASH_MISMATCH")
            rebound = binder.bind_document(working, document_sha256=pdf_hash)
            region.verify_rebind(current["six_indicators"], rebound["six_indicators"], key, primary)
            current = rebound
            applied[key] = {
                "page": page["page"],
                "crop_sha256": target["crop_sha256"],
                "original_token": original,
                "replacement_token": replacement,
                "attempts": attempts,
                "rule": "SINGLE_TOKEN_3_RECIPE_EXACT_CONSENSUS_V1",
            }
        for key, details in applied.items():
            details["region_provenance"] = region_provenance
            current["six_indicators"][key]["region_ocr_receipt"] = details
        return current, {"archive_sha256": expected_hash, "receipt": receipt,
                         "region_provenance": region_provenance,
                         "recovered_indicators": list(applied), "new_ocr_calls": 0}
