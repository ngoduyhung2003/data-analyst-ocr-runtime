"""Command line: python -m agent_bridge <command>

validate-task FILE --author LOGIN  offline schema+policy check of a task JSON
scenario                            run AB1-PING-001 offline (mocks only)
approve TASK_ID --by NAME           Owner-local approval of an awaiting task
audit-verify                        verify audit hash chain
poll                                LIVE path; blocked unless every gate is met
"""
import argparse
import json
import os
import sys

from .audit import AuditLog
from .config import Config, ROOT, live_gate
from .approval import ApprovalStore
from .protocol import ProtocolError
from .redact import Redactor
from .state import StateStore
from .util import SystemClock
from .validator import validate_task

DEFAULT_CFG = ROOT / "config" / "bridge.config.example.json"


def _cfg(args):
    return Config.load(args.config, base_dir=ROOT)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="agent_bridge")
    ap.add_argument("--config", default=str(DEFAULT_CFG))
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-task"); v.add_argument("file"); v.add_argument("--author", required=True)
    sub.add_parser("scenario")
    a = sub.add_parser("approve"); a.add_argument("task_id"); a.add_argument("--by", required=True)
    sub.add_parser("audit-verify")
    sub.add_parser("poll")
    args = ap.parse_args(argv)

    if args.cmd == "scenario":
        from .scenario import run
        return 0 if run() else 1
    cfg = _cfg(args)
    clock = SystemClock()
    if args.cmd == "validate-task":
        with open(args.file, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        try:
            validate_task(raw, author_login=args.author, cfg=cfg, now=clock.now())
        except ProtocolError as e:
            print("REJECTED:", e.code)
            return 2
        print("ACCEPTED (schema+policy only)")
        return 0
    if args.cmd == "approve":
        st = StateStore(cfg.paths["state_dir"], clock)
        rec = st.get(args.task_id)
        if not rec or rec["status"] != "awaiting_approval":
            print("task not awaiting approval")
            return 2
        ApprovalStore(cfg.paths["approvals_file"], clock).approve(
            args.task_id, rec["nonce"], args.by)
        print("approved", args.task_id)
        return 0
    if args.cmd == "audit-verify":
        ok, bad = AuditLog(cfg.paths["audit_log"], Redactor(), clock).verify_chain()
        print("audit chain OK" if ok else "audit chain BROKEN at line %s" % bad)
        return 0 if ok else 2
    if args.cmd == "poll":
        unmet = live_gate(cfg, os.environ)
        if unmet:
            print("BLOCKED: live polling not permitted in AB1.1. Unmet gates:")
            for u in unmet:
                print(" -", u)
            return 3
        print("BLOCKED: live path is UNTESTED and reserved for AB1.2 after "
              "independent ChatGPT review.")
        return 3
    return 1


if __name__ == "__main__":
    sys.exit(main())
