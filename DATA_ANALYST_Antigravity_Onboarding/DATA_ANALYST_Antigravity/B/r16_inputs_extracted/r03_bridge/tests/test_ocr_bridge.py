"""Offline checks. Generated transport frames represent saved fixture bytes only."""
import base64
from copy import deepcopy
from pathlib import Path
import io
import json
import os
import struct
import tempfile
import unittest
from argparse import Namespace
from unittest.mock import patch
from zipfile import ZipFile
import zlib

from ocr_evidence import RUNTIME_DIR, RUNTIME_FILES, TSV_COLUMNS, policy, sha, unpack, validate_page
from pdf_text_layer_preflight import run_preflight_isolated
from run_ocr_bridge import docker_command, launch
from unified_extract import replay_records


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def blank_png(width, height):
    return (b"\x89PNG\r\n\x1a\n"
            + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + png_chunk(b"IDAT", zlib.compress(bytes(height * (width + 1))))
            + png_chunk(b"IEND", b""))


def fixture():
    runtime_policy = policy()
    # 72 PDF points at 300 DPI give a 300 × 300 one-channel fixture image.
    render = blank_png(300, 300)
    tsv = ("\t".join(TSV_COLUMNS) + "\n1\t1\t0\t0\t0\t0\t0\t0\t300\t300\t-1\t\n"
           "5\t1\t1\t1\t1\t1\t10\t10\t50\t15\t93\tTEST\n").encode()
    request = {"pdf_sha256": "a" * 64, "pdf_bytes": 900, "page_count": 2,
               "pages": [1, 2], "max_pages": 2, "image_id": runtime_policy["image_id"],
               "source_sha256": {"page_ocr.py": "b" * 64}}
    pages = [{"page_number": n, "rotation": 0, "page_rect_pt": [0, 0, 72, 72]} for n in (1, 2)]
    meta = dict(runtime_policy["ocr"], page=1, pdf_sha256=request["pdf_sha256"], page_count=2,
                status="RAW_OCR_COMPLETE", verification="NOT_PERFORMED",
                binder_coordinate_rotation_deg=0, pixel_orientation_correction_ccw_deg=0,
                pdfium_applied_pdf_rotate=True, pdf_rotate_deg=0, page_rect_pt=[0, 0, 72, 72],
                render_dimensions=[300, 300], tsv_sha256=sha(tsv), render_sha256=sha(render))
    header = {"kind": "header", "schema": "b-r05-raw-ocr-v1", "request": request,
              "runtime": dict(platform="linux", python=[3, 13], uid=10001,
                              packages=runtime_policy["packages"],
                              source_sha256=request["source_sha256"])}
    page = {"kind": "page", "metadata": meta, "tsv_base64": base64.b64encode(tsv).decode(),
            "render_base64": base64.b64encode(render).decode()}
    second = deepcopy(page)
    second["metadata"]["page"] = 2
    footer = {"kind": "complete", "pages": [1, 2], "ocr_calls": 2, "elapsed_seconds": 0.3}
    return request, {"pages": pages}, runtime_policy, [header, page, second, footer]


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.request, self.preflight, self.policy, self.frames = fixture()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def receive(self):
        stream = io.BytesIO("".join(json.dumps(item) + "\n" for item in self.frames).encode())
        return unpack(stream, self.request, self.preflight, self.policy, self.directory,
                      mode="STORED_TSV_REPLAY")

    def test_stored_stdout_is_compatible_and_never_new(self):
        self.frames[0]["ocr_mode"] = "NEW_OCR_EXECUTION"
        manifest, digest = self.receive()
        records, _ = replay_records(self.directory / "manifest.json", "a" * 64, 2, digest)
        self.assertEqual([p["page"] for p in records], [1, 2])
        self.assertEqual(records[0]["words"][0]["text"], "TEST")
        self.assertEqual(manifest["ocr_mode"], "STORED_TSV_REPLAY")
        self.assertEqual(manifest["new_ocr_calls"], 0)
        self.assertEqual(manifest["recorded_ocr_calls"], 2)

    def test_rejects_wrong_tsv_hash(self):
        self.frames[1]["metadata"]["tsv_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "^TSV_HASH_MISMATCH$"):
            self.receive()

    def test_rejects_wrong_render_hash(self):
        self.frames[1]["metadata"]["render_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "^RENDER_HASH_MISMATCH$"):
            self.receive()

    def test_rejects_duplicate_page(self):
        self.frames[2]["metadata"]["page"] = 1
        with self.assertRaisesRegex(ValueError, "^DUPLICATE_OCR_PAGE$"):
            self.receive()

    def test_rejects_wrong_pdf_identity(self):
        self.frames[1]["metadata"]["pdf_sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "^OCR_PDF_IDENTITY_MISMATCH$"):
            self.receive()

    def test_rejects_wrong_pdf_rotation(self):
        self.frames[1]["metadata"]["pdf_rotate_deg"] = 90
        with self.assertRaisesRegex(ValueError, "^OCR_ROTATION_MISMATCH$"):
            self.receive()

    def test_rejects_double_rotation(self):
        self.frames[1]["metadata"]["binder_coordinate_rotation_deg"] = 90
        with self.assertRaisesRegex(ValueError, "^OCR_ROTATION_MISMATCH$"):
            self.receive()

    def test_rejects_missing_metadata(self):
        del self.frames[1]["metadata"]["page_rect_pt"]
        with self.assertRaisesRegex(ValueError, "^MISSING_OR_INVALID_PAGE_RECT$"):
            self.receive()

    def test_rejects_wrong_r05_runtime(self):
        self.frames[0]["runtime"]["packages"] = {"pypdf": "7.4.2"}
        with self.assertRaisesRegex(ValueError, "^R05_RUNTIME_PROVENANCE_MISMATCH$"):
            self.receive()

    def test_rejects_png_dimension_mismatch_even_with_matching_hash(self):
        data = base64.b64decode(self.frames[1]["render_base64"])
        data = data[:8] + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 299, 300, 8, 0, 0, 0, 0)) + data[33:]
        self.frames[1]["render_base64"] = base64.b64encode(data).decode()
        self.frames[1]["metadata"]["render_sha256"] = sha(data)
        with self.assertRaisesRegex(ValueError, "^PNG_RENDER_DIMENSIONS_MISMATCH$"):
            self.receive()

    def test_rejects_incomplete_stdout(self):
        self.frames.pop()
        with self.assertRaisesRegex(ValueError, "^MISSING_OR_OVERSIZE_OCR_FRAME$"):
            self.receive()
        self.assertFalse((self.directory / "manifest.json").exists())

    def test_docker_command_preserves_hardening_and_no_pull(self):
        command = docker_command("test", self.policy["image_id"], "/tmp/input", "/tmp/runtime")
        for flag, expected in {"--pull": "never", "--network": "none",
                               "--cap-drop": "ALL", "--user": "10001:10001"}.items():
            self.assertEqual(command[command.index(flag) + 1], expected)
        self.assertIn("--read-only", command)
        self.assertEqual(sum(value.endswith(",readonly") for value in command), 2)


class HistoricalEvidence(unittest.TestCase):
    def test_import_saved_fixture_invokes_unified_without_docker(self):
        pdf = Path(os.environ["DA_PDF"])
        pdf_hash = "d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601"
        runtime_policy = policy()
        source_hashes = {n: sha((RUNTIME_DIR / n).read_bytes()) for n in RUNTIME_FILES}
        request = {"pdf_sha256": pdf_hash, "pdf_bytes": 7_868_701, "page_count": 30,
                   "pages": [1], "max_pages": 1, "source_sha256": source_hashes,
                   "image_id": runtime_policy["image_id"]}
        with ZipFile(os.environ["DA_EVIDENCE"]) as archive:
            prefix = "ci_evidence/real_doc_sandbox_r01/page_01_"
            tsv = archive.read(prefix + "raw.tsv")
            meta = json.loads(archive.read(prefix + "meta.json"))
        # The archived run has no render bytes. Use a clearly synthetic image only
        # to exercise the transport reader. This fixture cannot be a live receipt.
        png = blank_png(*meta["render_dimensions"])
        meta.update(runtime_policy["ocr"], page_count=30, pdf_sha256=pdf_hash,
                    status="RAW_OCR_COMPLETE", verification="NOT_PERFORMED",
                    render_sha256=sha(png))
        frames = [
            {"kind": "header", "schema": "b-r05-raw-ocr-v1", "request": request,
             "runtime": dict(platform="linux", python=[3, 13], uid=10001,
                             packages=runtime_policy["packages"], source_sha256=source_hashes)},
            {"kind": "page", "metadata": meta, "tsv_base64": base64.b64encode(tsv).decode(),
             "render_base64": base64.b64encode(png).decode()},
            {"kind": "complete", "pages": [1], "ocr_calls": 1, "elapsed_seconds": 0},
        ]
        payload = "".join(json.dumps(item) + "\n" for item in frames).encode()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            bundle = directory / "fixture.ndjson"
            bundle.write_bytes(payload)
            output = directory / "out"
            options = Namespace(pdf=pdf, sha256=pdf_hash, expected_bytes=7_868_701,
                                pages=[1], max_pages=1, issuer="FIXTURE", period_end="2026-09-30",
                                scope="SEPARATE", source_url=None, output=output,
                                bundle=bundle, bundle_sha256=sha(payload))
            with patch("run_ocr_bridge.execute_container") as execution:
                launch(options)
                execution.assert_not_called()
            result = json.loads((output / "unified_result.json").read_text("utf-8"))
            self.assertEqual(result["ocr_mode"], "STORED_TSV_REPLAY")
            self.assertEqual(result["new_ocr_calls"], 0)
            self.assertEqual(result["runtime_stdout_sha256"], sha(payload))
            self.assertEqual(len(result["ocr_evidence"]), 1)
            self.assertFalse(any(p.suffix == ".pdf" for p in output.iterdir()))

    def test_validate_nine_attested_pages_without_render_bytes(self):
        pdf = Path(os.environ["DA_PDF"])
        expected_pdf = "d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601"
        preflight = run_preflight_isolated(pdf)
        self.assertEqual(preflight["file_info"]["sha256"], expected_pdf)
        archive = Path(os.environ["DA_EVIDENCE"])
        self.assertEqual(sha(archive.read_bytes()),
                         "893e34c11664415fdf50beef6d68cc947265a847e7de2858ecf45a3cb8678e93")
        prefix = "ci_evidence/real_doc_sandbox_r01/"
        with ZipFile(archive) as evidence:
            metrics = json.loads(evidence.read(prefix + "sandbox_metrics_summary.json"))
            self.assertEqual(metrics["1_DOCUMENT_ACCESS"]["sha256"], expected_pdf)
            for page in range(1, 10):
                with self.subTest(page=page):
                    raw = evidence.read(prefix + f"page_{page:02d}_raw.tsv")
                    meta = json.loads(evidence.read(prefix + f"page_{page:02d}_meta.json"))
                    validate_page(meta, raw, None, preflight["pages"][page - 1], expected_pdf,
                                  30, policy(), historical=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
