"""Run pinned R05 in isolation or import stored stdout, then invoke Unified R02."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import uuid

from ocr_evidence import (MAX_LINE, MAX_PAGES, MAX_PDF_BYTES, RUNTIME_DIR, RUNTIME_FILES,
                          check, policy, sha, unpack)
from pdf_text_layer_preflight import run_preflight_isolated
from unified_extract import run

DOCKER_SECONDS = 720


def inspect_image(image_id):
    inspected = subprocess.run(["docker", "image", "inspect", image_id], check=True,
                               capture_output=True, text=True, timeout=15)
    images = json.loads(inspected.stdout)
    check(len(images) == 1, "R05_IMAGE_IDENTITY_MISMATCH")
    image = images[0]
    check(image["Id"] == image_id and image["Os"] == "linux" and image["Architecture"] == "amd64"
          and image["Config"]["User"].split(":")[0] == "10001", "R05_IMAGE_IDENTITY_MISMATCH")


def docker_command(name, image_id, inputs, runtime):
    return ["docker", "run", "--rm", "--name", name, "--pull", "never",
            "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--user", "10001:10001",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=128m",
            "--memory", "512m", "--memory-swap", "512m", "--cpus", "1", "--pids-limit", "64",
            "--mount", f"type=bind,source={inputs},target=/input,readonly",
            "--mount", f"type=bind,source={runtime},target=/bridge,readonly",
            "--entrypoint", "/opt/venv/bin/python", image_id,
            "-I", "-B", "/bridge/collect_ocr.py", "/input/document.pdf", "/input/request.json"]


def execute_container(request, inputs, runtime, stdout, stderr):
    image_id = request["image_id"]
    inspect_image(image_id)
    name = "r05-bridge-" + uuid.uuid4().hex
    try:
        with stdout.open("xb") as out, stderr.open("xb") as err:
            subprocess.run(docker_command(name, image_id, inputs, runtime), check=True,
                           stdout=out, stderr=err, timeout=DOCKER_SECONDS)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], timeout=15, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        raise


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def copy_pinned_stdout(source, destination, expected):
    cap = (MAX_PAGES + 2) * MAX_LINE
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as stream, destination.open("xb") as out:
        while data := stream.read(65_536):
            size += len(data)
            check(size <= cap, "OCR_STDOUT_EXCEEDS_LIMIT")
            digest.update(data)
            out.write(data)
    check(size > 0 and digest.hexdigest() == expected, "OCR_STDOUT_HASH_MISMATCH")


def launch(args):
    output = args.output.resolve()
    check(not output.exists(), "OUTPUT_DIRECTORY_ALREADY_EXISTS")
    check(1 <= args.expected_bytes <= MAX_PDF_BYTES, "PDF_SIZE_OVER_BUDGET")
    check(1 <= len(args.pages) <= args.max_pages <= MAX_PAGES
          and args.pages == sorted(set(args.pages)) and args.pages[0] >= 1,
          "DUPLICATE_OR_INVALID_PAGE_SELECTION")
    with args.pdf.open("rb") as source:
        raw_pdf = source.read(MAX_PDF_BYTES + 1)
    check(len(raw_pdf) == args.expected_bytes and sha(raw_pdf) == args.sha256,
          "PDF_HASH_OR_SIZE_MISMATCH")
    runtime_policy = policy()
    with tempfile.TemporaryDirectory(prefix=".r05-bridge-", dir=output.parent) as temporary:
        root = Path(temporary)
        inputs, runtime, evidence = (root / name for name in ("input", "runtime", "evidence"))
        for folder in (inputs, runtime, evidence):
            folder.mkdir()
        pdf = inputs / "document.pdf"
        pdf.write_bytes(raw_pdf)
        del raw_pdf
        preflight = run_preflight_isolated(pdf)
        identity = preflight.get("file_info", {})
        check(preflight.get("status") == "OK" and identity.get("sha256") == args.sha256
              and identity.get("size_bytes") == args.expected_bytes, "PREFLIGHT_PDF_IDENTITY_MISMATCH")
        page_count = identity["page_count"]
        check(args.pages[-1] <= page_count <= 300, "PREFLIGHT_PAGE_COUNT_MISMATCH")
        by_number = {i["page_number"]: i for i in preflight["pages"]}
        check(all(by_number[n]["classification"] == "IMAGE_SCAN" and
                  type(by_number[n]["rotation"]) is int for n in args.pages),
              "SELECTED_PAGE_NOT_SCAN_ONLY_OR_ROTATION_UNRESOLVED")

        source_hashes = {}
        for name in RUNTIME_FILES:
            code = (RUNTIME_DIR / name).read_bytes()
            target = runtime / name
            target.write_bytes(code)
            source_hashes[name] = sha(code)
        check(json.loads((runtime / "r05_policy.json").read_text("utf-8")) == runtime_policy,
              "R05_POLICY_CHANGED")
        request = {"pdf_sha256": args.sha256, "pdf_bytes": args.expected_bytes,
                   "page_count": page_count, "pages": args.pages, "max_pages": args.max_pages,
                   "source_sha256": source_hashes, "image_id": runtime_policy["image_id"]}
        request_path = inputs / "request.json"
        write_json(request_path, request)

        stdout = evidence / "runtime_stdout.ndjson"
        if args.bundle is None:
            execute_container(request, inputs, runtime, stdout, evidence / "runtime_stderr.log")
            mode = "NEW_OCR_EXECUTION"
        else:
            copy_pinned_stdout(args.bundle, stdout, args.bundle_sha256)
            mode = "STORED_TSV_REPLAY"
        with stdout.open("rb") as stream:
            manifest, manifest_digest = unpack(stream, request, preflight, runtime_policy,
                                               evidence, mode=mode)
        result = run(pdf, args.issuer, args.period_end, args.scope, args.sha256, args.source_url,
                     replay=evidence / "manifest.json", replay_sha256=manifest_digest)
        check(result["ocr_mode"] == "STORED_TSV_REPLAY" and
              len(result["ocr_evidence"]) == len(args.pages), "UNIFIED_EVIDENCE_HANDOFF_FAILED")
        result["ocr_mode"] = mode
        result["new_ocr_calls"] = manifest["new_ocr_calls"]
        result["ocr_runtime_provenance"] = manifest["runtime"]
        with stdout.open("rb") as stream:
            result["runtime_stdout_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        write_json(evidence / "unified_result.json", result)
        (evidence / "manifest.sha256").write_text(manifest_digest + "  manifest.json\n",
                                                   encoding="ascii", newline="\n")
        # Publish only complete, validated outputs. The staged PDF is outside this directory.
        check(not output.exists(), "OUTPUT_DIRECTORY_ALREADY_EXISTS")
        evidence.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--expected-bytes", required=True, type=int)
    parser.add_argument("--pages", required=True, type=int, nargs="+")
    parser.add_argument("--max-pages", default=9, type=int)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--period-end", required=True)
    parser.add_argument("--scope", required=True, choices=("SEPARATE", "CONSOLIDATED"))
    parser.add_argument("--source-url")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--bundle", type=Path, help="Import previously captured bridge stdout")
    parser.add_argument("--bundle-sha256", help="Trusted hash of the previously captured stdout")
    args = parser.parse_args()
    if bool(args.bundle) != bool(args.bundle_sha256):
        parser.error("--bundle and --bundle-sha256 must be used together")
    args.sha256 = args.sha256.lower()
    if args.bundle_sha256:
        args.bundle_sha256 = args.bundle_sha256.lower()
    launch(args)


if __name__ == "__main__":
    main()
