"""Synthetic image-only HTTP/runtime verification for OCR Sandbox container.

Uses Python stdlib only for HTTP/HMAC checks against a running local container.
Does NOT contain or test real AAN financial PDFs; AAN OCR regression stays NOT_RUN (BLOCKED_FIXTURE).
"""
import argparse
import hashlib
import hmac
import base64
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path

VERSION = "ocr-sandbox-v0.1.2"
ENG_SHA256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
VIE_SHA256 = "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1"


def generate_synthetic_pdf(out_path: Path) -> None:
    """Create a 1-page image-only PDF with Pillow (no text objects, no AAN data)."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1200, 400), color="white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=32)
    draw.rectangle([20, 20, 1180, 380], outline="black", width=3)
    draw.text((60, 70), "SYNTHETIC IMAGE-ONLY FIXTURE PAGE 1", fill="black", font=font)
    draw.text((60, 140), "DATA ANALYST OCR SANDBOX CI TEST", fill="black", font=font)
    draw.text((60, 210), "NOT AAN FINANCIAL STATEMENT - NO VERIFIED DATA", fill="black", font=font)
    draw.text((60, 280), "SAMPLE CODE 999  VALUE 123456", fill="black", font=font)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PDF", resolution=300.0)


def sign_headers(
    secret_hex: str,
    boot_id: str,
    method: str,
    path: str,
    job_id: str,
    pages: str = "",
    digest: str = "",
    size: str = "0",
) -> dict:
    stamp = str(int(time.time()))
    nonce = secrets.token_hex(16)
    msg = "\n".join((VERSION, boot_id, method, path, job_id, pages, digest, size, stamp, nonce))
    sig = hmac.new(secret_hex.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()
    headers = {
        "x-ocr-boot-id": boot_id,
        "x-ocr-timestamp": stamp,
        "x-ocr-nonce": nonce,
        "x-ocr-signature": sig,
    }
    if method == "POST":
        headers["x-ocr-pages"] = pages
        headers["x-ocr-sha256"] = digest
        headers["content-type"] = "application/pdf"
        headers["content-length"] = size
    return headers


# The runner sends a framed request on stdin to a short-lived process inside
# the container. No published port, no bridge network, no secret in exec argv.
# HTTP is still real HTTP over the isolated container's loopback interface.
_EXEC_HTTP = r"""
import base64, http.client, json, sys
q = json.load(sys.stdin)
body = None if q['body'] is None else base64.b64decode(q['body'], validate=True)
conn = http.client.HTTPConnection('127.0.0.1', q['port'], timeout=60)
try:
    conn.request(q['method'], q['path'], body=body, headers=q['headers'])
    resp = conn.getresponse()
    print(json.dumps({'status': resp.status, 'body': base64.b64encode(resp.read()).decode('ascii')}))
finally:
    conn.close()
"""


def http_req(container_name: str, port: int, method: str, path: str, headers=None, body=None):
    request = json.dumps({"port": port, "method": method, "path": path,
                          "headers": headers or {},
                          "body": None if body is None else base64.b64encode(body).decode("ascii")}).encode("utf-8")
    proc = subprocess.run(["docker", "exec", "-i", container_name,
                           "/opt/venv/bin/python", "-c", _EXEC_HTTP],
                          input=request, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=70, check=True)
    reply = json.loads(proc.stdout)
    return int(reply["status"]), base64.b64decode(reply["body"], validate=True)


def wait_ready(container_name: str, port: int) -> dict:
    for _ in range(120):
        try:
            status, raw = http_req(container_name, port, "GET", "/healthz")
            if status == 200:
                data = json.loads(raw.decode("utf-8"))
                if data.get("status") == "ready":
                    return data
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError, KeyError):
            pass
        time.sleep(0.25)
    raise RuntimeError("Container /healthz readiness timeout")


def assert_no_verified(obj) -> None:
    if isinstance(obj, dict):
        if obj.get("status") == "VERIFIED" or obj.get("verification") == "VERIFIED":
            raise AssertionError(f"Unexpected VERIFIED state in {obj}")
        for v in obj.values():
            assert_no_verified(v)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_verified(item)


def run_http_tests(port: int, secret_hex: str, pdf_path: Path, container_name: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    pdf_bytes = pdf_path.read_bytes()
    pdf_sha = hashlib.sha256(pdf_bytes).hexdigest()
    pdf_size = str(len(pdf_bytes))
    job_id = secrets.token_hex(16)
    job_path = f"/v1/jobs/{job_id}"
    pages = "1"
    checks = 0

    def ck(cond: bool, label: str) -> None:
        nonlocal checks
        if not cond:
            raise AssertionError(f"FAILED: {label}")
        checks += 1
        print(f"PASS {label}", flush=True)

    health = wait_ready(container_name, port)
    boot_id = health["boot_id"]
    ck(health.get("version") == VERSION, "healthz ready and version matches")

    post_hdrs = sign_headers(secret_hex, boot_id, "POST", job_path, job_id, pages, pdf_sha, pdf_size)
    st, raw = http_req(container_name, port, "POST", job_path, headers=post_hdrs, body=pdf_bytes)
    ck(st == 202, "synthetic image-only PDF upload admitted (202)")

    final_state = None
    for _ in range(240):
        get_hdrs = sign_headers(secret_hex, boot_id, "GET", job_path, job_id)
        st, raw = http_req(container_name, port, "GET", job_path, headers=get_hdrs)
        ck(st == 200, "poll job status 200")
        state = json.loads(raw.decode("utf-8"))
        if state.get("status") != "RUNNING":
            final_state = state
            break
        time.sleep(0.25)

    ck(final_state is not None and final_state.get("status") == "COMPLETE", "synthetic OCR job COMPLETE")
    ck(final_state.get("completed") == [1], "completed page == [1]")
    print("CONTAINER_STATE", json.dumps(final_state, ensure_ascii=False), flush=True)

    page_path = f"{job_path}/pages/1"
    pg_hdrs = sign_headers(secret_hex, boot_id, "GET", page_path, job_id)
    st, raw = http_req(container_name, port, "GET", page_path, headers=pg_hdrs)
    ck(st == 200, "fetch synthetic page 1 evidence (200)")
    page_data = json.loads(raw.decode("utf-8"))

    ck(page_data.get("pdf_sha256") == pdf_sha, "page evidence pdf_sha256 matches")
    ck(page_data.get("page") == 1, "page number == 1")
    ck(page_data.get("verification") == "NOT_PERFORMED", "verification == NOT_PERFORMED")
    assert_no_verified(page_data)
    ck(True, "no VERIFIED status anywhere in synthetic output")
    ck(page_data.get("renderer") == "pdfium", "renderer == pdfium")
    ck(page_data.get("pypdfium2") == "5.15.2", "pypdfium2 == 5.15.2")
    ck(
        str(page_data.get("pdfium", "")).startswith("159.0.8149.0@sourcebuild-toolchained"),
        "pdfium native 159.0.8149.0@sourcebuild-toolchained",
    )
    ck(str(page_data.get("tesseract", "")).startswith("tesseract 5.5.5"), "tesseract 5.5.5 active in container")
    td = page_data.get("traineddata_sha256", {})
    ck(td.get("eng") == ENG_SHA256, "eng.traineddata sha256 matches")
    ck(td.get("vie") == VIE_SHA256, "vie.traineddata sha256 matches")
    ck(
        hashlib.sha256(page_data.get("tsv", "").encode("utf-8")).hexdigest() == page_data.get("tsv_sha256"),
        "tsv_sha256 readback matches",
    )

    import csv, io
    tokens = {r.get("text", "").strip().upper() for r in csv.DictReader(io.StringIO(page_data["tsv"]), delimiter="\t")}
    ck({"SYNTHETIC", "FIXTURE"} <= tokens, "OCR recognizes synthetic fixture markers")
    mem = final_state.get("cgroup") or {}
    ck(mem.get("limit_bytes") == 512 * 1024 * 1024, "cgroup memory limit matches 512 MiB container")
    ck(0 < mem.get("peak_bytes", 0) <= mem["limit_bytes"], "cgroup peak captured before restart")
    oom = subprocess.check_output(["docker", "inspect", "--format", "{{.State.OOMKilled}}", container_name], text=True).strip()
    ck(oom == "false", "container not OOMKilled before restart")
    (out_dir / "pre_restart_memory.json").write_text(json.dumps({"cgroup":mem,"OOMKilled":oom},indent=2), encoding="utf-8")

    ev_path = out_dir / "page1_synthetic_result.json"
    ev_path.write_text(json.dumps(page_data, ensure_ascii=False, indent=2), encoding="utf-8")
    ck(json.loads(ev_path.read_text(encoding="utf-8")) == page_data, "synthetic JSON evidence readback")

    old_get = sign_headers(secret_hex, boot_id, "GET", job_path, job_id)
    old_del = sign_headers(secret_hex, boot_id, "DELETE", job_path, job_id)
    ack_hdrs = sign_headers(secret_hex, boot_id, "DELETE", job_path, job_id)
    st, raw = http_req(container_name, port, "DELETE", job_path, headers=ack_hdrs)
    ck(st == 200 and json.loads(raw.decode("utf-8")).get("status") == "ACKNOWLEDGED", "ACK after readback")

    subprocess.run(["docker", "restart", container_name], check=True)
    health2 = wait_ready(container_name, port)
    boot_id2 = health2["boot_id"]
    ck(boot_id2 != boot_id, "container restart changed boot_id")

    st, _ = http_req(container_name, port, "GET", job_path, headers=old_get)
    ck(st == 401, "old GET rejected after container restart")
    st, _ = http_req(container_name, port, "DELETE", job_path, headers=old_del)
    ck(st == 401, "old DELETE rejected after container restart")
    st, _ = http_req(container_name, port, "POST", job_path, headers=post_hdrs, body=pdf_bytes)
    ck(st == 401, "old POST rejected after container restart")
    fresh_get = sign_headers(secret_hex, boot_id2, "GET", job_path, job_id)
    st, _ = http_req(container_name, port, "GET", job_path, headers=fresh_get)
    ck(st == 404, "fresh GET returns 404 UNKNOWN_JOB after restart")

    print("SYNTHETIC_FIXTURE_ONLY: DOES_NOT_PROVE_AAN_OCR_PASS", flush=True)
    print("AAN_OCR_REGRESSION: NOT_RUN (BLOCKED_FIXTURE)", flush=True)
    print(f"SUMMARY {checks} PASS", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--generate-synthetic-pdf", type=Path)
    ap.add_argument("--container-port", type=int, default=10000)
    ap.add_argument("--secret")
    ap.add_argument("--pdf", type=Path)
    ap.add_argument("--container-name")
    ap.add_argument("--out-dir", type=Path)
    args = ap.parse_args()

    if args.generate_synthetic_pdf:
        generate_synthetic_pdf(args.generate_synthetic_pdf)
        return 0

    if not all([args.secret, args.pdf, args.container_name, args.out_dir]):
        ap.error("HTTP test mode requires --secret, --pdf, --container-name, --out-dir")
    if not 1 <= args.container_port <= 65535:
        ap.error("invalid container port")

    run_http_tests(args.container_port, args.secret, args.pdf, args.container_name, args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
