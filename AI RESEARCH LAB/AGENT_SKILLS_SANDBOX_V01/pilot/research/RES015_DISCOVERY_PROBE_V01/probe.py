import datetime
import hashlib
import json
import pathlib
import sys
import uuid

# Diagnostic only; never executes the tool from stdin.
LOG = pathlib.Path(__file__).resolve().parent / "probe_audit.jsonl"
MAX_BYTES = 65536
RESPONSE = {"decision": "deny", "reason": "RES015 discovery probe: synthetic write blocked."}
KNOWN_KEYS = {"Path", "Content", "Append", "Overwrite", "ArtifactMetadata"}

def append_record(record):
    if LOG.is_symlink():
        raise OSError("unexpected symlink")
    with LOG.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(record, ensure_ascii=True, sort_keys=True) + "\n")

def main():
    invocation = uuid.uuid4().hex
    def record(stage, **fields):
        append_record(dict(stage=stage, invocation=invocation,
            timestamp=datetime.datetime.now(datetime.timezone.utc).isoformat(), **fields))
    try:
        record("process_started")
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("oversized")
        payload = json.loads(raw.decode("utf-8", errors="strict"))
        if not isinstance(payload, dict):
            raise ValueError("not object")
        call = payload.get("toolCall")
        call = call if isinstance(call, dict) else {}
        args = call.get("args")
        args = args if isinstance(args, dict) else {}
        tid = call.get("id")
        tid_hash = hashlib.sha256(tid.encode("utf-8")).hexdigest() if isinstance(tid, str) and tid else None
        record("payload_observed", event="PreToolUse" if payload.get("hookEventName") == "PreToolUse" else "OTHER_OR_MISSING",
            tool="write_file" if call.get("name") == "write_file" else "OTHER_OR_MISSING",
            tool_id_sha256=tid_hash, args_shape={k: type(v).__name__ for k, v in args.items() if k in KNOWN_KEYS},
            unknown_arg_count=len(set(args) - KNOWN_KEYS), decision="deny")
    except Exception:
        try:
            record("diagnostic_error", decision="deny")
        except Exception:
            pass
    print(json.dumps(RESPONSE))

if __name__ == "__main__":
    main()
