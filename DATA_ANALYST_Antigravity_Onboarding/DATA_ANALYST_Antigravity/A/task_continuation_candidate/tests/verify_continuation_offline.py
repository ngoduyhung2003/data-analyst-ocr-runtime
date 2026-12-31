#!/usr/bin/env python3
"""Offline verification & fault-injection suite for Luong A Task Continuation (V3.2c).
Executes locally on Python 3 stdlib without network or Google services.
Explicitly checks Node.js availability and reports .cjs execution status honestly.
"""
import copy
import datetime as dt
import hashlib
import json
import math
import shutil
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

TESTS_DIR = Path(__file__).resolve().parent
CAND_DIR = TESTS_DIR.parent
SANDBOX_DIR = CAND_DIR / "sandbox"
FIXTURES_DIR = TESTS_DIR / "fixtures"

EXPECTED_CORE_SHA = "538e1b1931b04f12c7d5bcaf88053b3308464d73c8ca68c5e9ff71034d091c9c"
OA_MAX_ATTEMPTS_PER_ROW = 3
OA_MAX_PAGES_PER_ATTEMPT = 4
BUDGET_KEYS = ["auth", "directory", "executions", "ohlc"]


def sha256_str(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# --- Faithful Port of Unchanged OhlcRecoveryCore.v32.gs ---
def oaCanonical_(value):
    if value is None or isinstance(value, (str, bool)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, (int, float)) and math.isfinite(value):
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return json.dumps(value, separators=(",", ":"))
    if isinstance(value, list):
        return "[" + ",".join(oaCanonical_(x) for x in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(
            json.dumps(k, ensure_ascii=False) + ":" + oaCanonical_(value[k])
            for k in sorted(value.keys())
        ) + "}"
    raise RuntimeError("NON_CANONICAL_VALUE")


def oaDay_(d) -> bool:
    if not isinstance(d, str) or len(d) != 10 or d[4] != "-" or d[7] != "-":
        return False
    try:
        parsed = dt.date.fromisoformat(d)
        return parsed.isoformat() == d
    except ValueError:
        return False


def oaUInt_(n) -> bool:
    return isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= 9007199254740991


def oaCheckBaseline_(item, quotes, digest):
    mp = {}
    for q in quotes:
        if not oaDay_(q.get("day")) or q["day"] > item["to"] or q["day"] in mp:
            raise RuntimeError("STAGING_INTEGRITY")
        mp[q["day"]] = q
    if not all(d in mp for d in item["baselineDays"]):
        return False
    return digest(oaCanonical_([mp[d] for d in item["baselineDays"]])) == item["baselineHash"]


def oaPlanHash_(plan, digest):
    items = []
    for i, row in enumerate(plan):
        x = row.get("item") if isinstance(row, dict) else None
        if not x or x.get("seq") != i or not oaDay_(x.get("from")) or not oaDay_(x.get("to")) or x["from"] > x["to"]:
            raise RuntimeError("PLAN_ROW_INVALID")
        items.append(x)
    if len({x["symbol"] for x in items}) != len(items):
        raise RuntimeError("PLAN_DUPLICATE_SYMBOL")
    return digest(oaCanonical_(items))


def oaValidateControl_(s):
    if (
        not isinstance(s, dict)
        or s.get("schema") != 2
        or not isinstance(s.get("taskId"), str)
        or not s["taskId"]
        or not oaDay_(s.get("targetSession"))
        or not oaDay_(s.get("previousSession"))
        or s["previousSession"] >= s["targetSession"]
    ):
        raise RuntimeError("CONTROL_SCHEMA")
    if s.get("status") not in ["PLAN_WRITING", "READY", "RUNNING", "PAUSED_SAFE", "INTERRUPTED", "COMPLETE", "ABORTED"]:
        raise RuntimeError("CONTROL_STATUS")
    if not isinstance(s.get("limits"), dict) or not isinstance(s.get("used"), dict):
        raise RuntimeError("CONTROL_BUDGET")
    for k in ["executions", "auth", "ohlc", "directory"]:
        if not oaUInt_(s["limits"].get(k)) or not oaUInt_(s["used"].get(k)) or s["used"][k] > s["limits"][k]:
            raise RuntimeError("CONTROL_BUDGET:" + k)
    inf = s.get("inflight")
    if inf is not None:
        if (
            not isinstance(inf, dict)
            or not oaUInt_(inf.get("seq"))
            or not isinstance(inf.get("symbol"), str)
            or not oaUInt_(inf.get("attempt"))
            or inf["attempt"] < 1
            or inf["attempt"] > OA_MAX_ATTEMPTS_PER_ROW
            or not oaUInt_(inf.get("page"))
            or inf["page"] < 1
            or inf["page"] > OA_MAX_PAGES_PER_ATTEMPT
        ):
            raise RuntimeError("CONTROL_INFLIGHT")
    if s["status"] == "READY" and inf is not None:
        raise RuntimeError("READY_INFLIGHT")
    return s


def oaStagingEvidence_(item, read_staging, digest, hash_row=False):
    if not callable(read_staging):
        raise RuntimeError("STAGING_READER_REQUIRED")
    row = read_staging(item["symbol"])
    if row is None:
        if item["lane"] == "INHERITED" or len(item["baselineDays"]) > 0:
            raise RuntimeError("STAGING_ROW_MISSING")
        return {"row": None, "hash": None}
    if not isinstance(row, list) or len(row) != 10 or row[0] != item["symbol"] or row[1] != item["board"] or not isinstance(row[5], str):
        raise RuntimeError("STAGING_ROW_SCHEMA")
    try:
        quotes = json.loads(row[5])
    except Exception:
        raise RuntimeError("STAGING_QUOTES_SCHEMA")
    if not isinstance(quotes, list):
        raise RuntimeError("STAGING_QUOTES_SCHEMA")
    if not oaCheckBaseline_(item, quotes, digest):
        raise RuntimeError("BASELINE_MISMATCH:" + item["symbol"])
    if not hash_row:
        return {"row": row, "hash": None, "quotes": quotes}
    canonical_row = list(row)
    ts = canonical_row[3]
    if not isinstance(ts, str) or not ts.endswith("Z"):
        raise RuntimeError("STAGING_TIMESTAMP_INVALID")
    try:
        dt.datetime.fromisoformat(ts[:-1] + "+00:00")
    except ValueError:
        raise RuntimeError("STAGING_TIMESTAMP_INVALID")
    med = canonical_row[9]
    if med != "" and (isinstance(med, bool) or not isinstance(med, (int, float)) or not math.isfinite(med) or med < 0):
        raise RuntimeError("STAGING_MEDIAN_INVALID")
    return {"row": row, "hash": digest(oaCanonical_(canonical_row)), "quotes": quotes}


def oaCommitEvidence_(s, r, read_staging, digest):
    e = oaStagingEvidence_(r["item"], read_staging, digest, True)
    if (
        not e["row"]
        or e["row"][6] != "D:" + s["targetSession"]
        or e["row"][2] != "D:" + s["targetSession"]
        or e["row"][4] not in ["FRESH", "STALE", "MISSING", "NEEDS_REVIEW"]
    ):
        raise RuntimeError("COMMIT_STAGING_SCOPE")
    fresh = any(q["day"] == s["targetSession"] for q in e["quotes"])
    if (
        (e["row"][4] == "FRESH" and not fresh)
        or (e["row"][4] == "STALE" and (not e["quotes"] or fresh))
        or (e["row"][4] == "MISSING" and len(e["quotes"]) > 0)
    ):
        raise RuntimeError("COMMIT_STAGING_QUALITY")
    return {"seq": r["item"]["seq"], "symbol": r["item"]["symbol"], "targetSession": s["targetSession"], "rowHash": e["hash"]}


def oaLedgerFloor_(s, rows):
    floor = sum(1 for x in rows if x["status"] == "COMMITTED")
    if s["inflight"] is not None:
        idx = s["inflight"]["seq"]
        r = rows[idx] if 0 <= idx < len(rows) else None
        if not r or r["item"]["symbol"] != s["inflight"]["symbol"]:
            raise RuntimeError("INFLIGHT_MISMATCH")
        floor += s["inflight"]["attempt"] - 1 + s["inflight"]["page"] - (1 if r["status"] == "COMMITTED" else 0)
    if s["used"]["ohlc"] < floor:
        raise RuntimeError("LEDGER_BELOW_COMMITS")


def oaValidatePlan_(s, rows, digest, read_staging):
    oaValidateControl_(s)
    if (
        not isinstance(rows, list)
        or not oaUInt_(s.get("planCount"))
        or len(rows) != s["planCount"]
        or not all(isinstance(r, dict) and isinstance(r.get("item"), dict) and r.get("taskId") == s["taskId"] and r["item"].get("to") == s["targetSession"] for r in rows)
        or oaPlanHash_(rows, digest) != s.get("planHash")
    ):
        raise RuntimeError("PLAN_INTEGRITY")
    saw_pending = False
    saw_new = False
    target_dt = dt.date.fromisoformat(s["targetSession"])
    for r in rows:
        if r["status"] not in ["PENDING", "RETRYABLE", "COMMITTED"]:
            raise RuntimeError("PLAN_STATUS")
        days = r["item"].get("baselineDays")
        bh = r["item"].get("baselineHash", "")
        if (
            not isinstance(days, list)
            or any(not oaDay_(d) or d > s["previousSession"] or (i > 0 and days[i - 1] >= d) for i, d in enumerate(days))
            or len(bh) != 64
        ):
            raise RuntimeError("BASELINE_SCHEMA")
        last = days[-1] if days else None
        exp_from = last or (target_dt - dt.timedelta(days=45)).isoformat()
        exp_mode = "BACKFILL" if not last else ("CATCHUP" if last < s["previousSession"] else "INCREMENTAL")
        if r["item"].get("lastCandleDate") != last or r["item"].get("from") != exp_from or r["item"].get("mode") != exp_mode:
            raise RuntimeError("PLAN_ITEM_INCONSISTENT")
        if r["item"].get("lane") == "NEW":
            saw_new = True
        elif r["item"].get("lane") != "INHERITED" or saw_new:
            raise RuntimeError("PLAN_ORDER")
        if r["status"] == "COMMITTED":
            if s["status"] == "READY" or saw_pending or not r.get("commit") or len(r["commit"].get("rowHash", "")) != 64:
                raise RuntimeError("COMMIT_INTEGRITY")
            actual = oaCommitEvidence_(s, r, read_staging, digest)
            if oaCanonical_(r["commit"]) != oaCanonical_(actual):
                raise RuntimeError("COMMIT_INTEGRITY")
        else:
            saw_pending = True
            oaStagingEvidence_(r["item"], read_staging, digest)
    first = next((idx for idx, x in enumerate(rows) if x["status"] != "COMMITTED"), -1)
    if s["inflight"] is not None:
        idx = s["inflight"]["seq"]
        r = rows[idx] if 0 <= idx < len(rows) else None
        if not r or r["item"]["symbol"] != s["inflight"]["symbol"]:
            raise RuntimeError("INFLIGHT_MISMATCH")
        nxt = len(rows) if first == -1 else first
        if (idx != nxt - 1) if r["status"] == "COMMITTED" else (idx != nxt):
            raise RuntimeError("INFLIGHT_ORDER")
        if s["status"] == "PAUSED_SAFE" and r["status"] != "COMMITTED":
            raise RuntimeError("PAUSED_WITH_INFLIGHT")
    oaLedgerFloor_(s, rows)
    return True


def oaReserve_(s, kind, inflight, rows, digest=None, read_staging=None):
    oaValidateControl_(s)
    if s["status"] != "RUNNING" or s["used"]["executions"] < 1:
        raise RuntimeError("RESERVE_NOT_RUNNING")
    if kind not in ["auth", "ohlc", "directory"]:
        raise RuntimeError("BUDGET_KIND")
    if s["used"][kind] >= s["limits"][kind]:
        raise RuntimeError("BUDGET_" + kind)
    nxt = {**s, "used": {**s["used"], kind: s["used"][kind] + 1}}
    if kind == "ohlc":
        if not isinstance(rows, list) or len(rows) != s["planCount"]:
            raise RuntimeError("RESERVE_PLAN_REQUIRED")
        i = next((idx for idx, r in enumerate(rows) if r["status"] != "COMMITTED"), -1)
        row = rows[i] if i >= 0 else None
        if not inflight or not row or inflight.get("seq") != i or row["item"]["seq"] != i or inflight.get("symbol") != row["item"]["symbol"]:
            raise RuntimeError("INFLIGHT_ORDER")
        for j in range(i):
            p = rows[j]
            if not p or p["status"] != "COMMITTED" or p["taskId"] != s["taskId"] or p["item"]["seq"] != j or not p.get("commit") or p["commit"]["seq"] != j or p["commit"]["symbol"] != p["item"]["symbol"] or len(p["commit"].get("rowHash", "")) != 64:
                raise RuntimeError("RESERVE_PREFIX_EVIDENCE")
        page = 1 if inflight.get("page") is None else inflight["page"]
        if not oaUInt_(page) or page < 1 or page > OA_MAX_PAGES_PER_ATTEMPT:
            raise RuntimeError("PAGE_LIMIT")
        retry = s["inflight"] is not None and s["inflight"]["seq"] == i and s["inflight"]["symbol"] == inflight["symbol"]
        if page > 1 and (not retry or page != s["inflight"]["page"] + 1):
            raise RuntimeError("PAGE_ORDER")
        attempt = s["inflight"]["attempt"] + (1 if page == 1 else 0) if retry else 1
        if attempt > OA_MAX_ATTEMPTS_PER_ROW:
            raise RuntimeError("ATTEMPTS_ROW:" + row["item"]["symbol"])
        if s["inflight"] is not None and (s["inflight"]["seq"] != i or s["inflight"]["symbol"] != inflight["symbol"]):
            prev = rows[i - 1] if i >= 1 else None
            if i < 1 or s["inflight"]["seq"] != i - 1 or not prev or prev["status"] != "COMMITTED" or prev["taskId"] != s["taskId"] or prev["item"]["symbol"] != s["inflight"]["symbol"] or not prev.get("commit") or not callable(digest) or not callable(read_staging):
                raise RuntimeError("INFLIGHT_NOT_RECONCILED")
            actual = oaCommitEvidence_(s, prev, read_staging, digest)
            if oaCanonical_(prev["commit"]) != oaCanonical_(actual):
                raise RuntimeError("COMMIT_INTEGRITY")
        oaLedgerFloor_(s, rows)
        nxt["inflight"] = {"seq": i, "symbol": row["item"]["symbol"], "attempt": attempt, "page": page}
    return oaValidateControl_(nxt)


def oaAdmit_(s, rows, task, digest, lock_held, read_staging):
    if lock_held is not True:
        raise RuntimeError("LOCK_REQUIRED")
    oaValidateControl_(s)
    if (
        not isinstance(task, dict)
        or s["taskId"] != task.get("taskId")
        or s["targetSession"] != task.get("targetSession")
        or s["previousSession"] != task.get("previousSession")
        or oaCanonical_(s["limits"]) != oaCanonical_(task.get("limits"))
    ):
        raise RuntimeError("TASK_MISMATCH")
    if s["status"] not in ["READY", "RUNNING", "PAUSED_SAFE", "INTERRUPTED"]:
        raise RuntimeError("CHECKPOINT_STATE")
    oaValidatePlan_(s, rows, digest, read_staging)
    first = next((r for r in rows if r["status"] != "COMMITTED"), None)
    if s["used"]["executions"] >= s["limits"]["executions"]:
        raise RuntimeError("BUDGET_executions")
    if first and s["used"]["ohlc"] >= s["limits"]["ohlc"]:
        raise RuntimeError("BUDGET_ohlc")
    action = (
        "FINALIZE_NO_NETWORK"
        if not first
        else ("RESUME_AFTER_INTERRUPT" if s["status"] in ["RUNNING", "INTERRUPTED"] else ("RESUME_CLEAN" if s["status"] == "PAUSED_SAFE" else "START"))
    )
    inflight = None if (s["inflight"] is not None and rows[s["inflight"]["seq"]]["status"] == "COMMITTED") else s["inflight"]
    ctl = oaValidateControl_({**s, "status": "RUNNING", "used": {**s["used"], "executions": s["used"]["executions"] + 1}, "inflight": inflight})
    return {"action": action, "next": first["item"]["seq"] if first else None, "control": ctl}


# --- Fault-Injectable Sandbox World Matching V3.2c OhlcBatchSandbox.gs ---
class FaultCrash(Exception):
    def __init__(self, step, mode, detail):
        super().__init__(f"FAULT_CRASH:{mode}#{step}:{detail}")
        self.step = step
        self.mode = mode
        self.detail = detail


class MockSheet:
    def __init__(self, name, data, gate_fn):
        self.name = name
        self.data = copy.deepcopy(data)
        self.max_rows = max(1000, len(data) + 50)
        self.gate_fn = gate_fn

    def get_values_all(self):
        return copy.deepcopy(self.data)

    def get_last_row(self):
        last = 0
        for i, r in enumerate(self.data):
            if r and not all(x == "" for x in r):
                last = i + 1
        return last

    def insert_rows_after(self, _, n):
        self.max_rows += n

    def set_range(self, row, col, n, m, values):
        def apply_write(partial_n):
            lim = min(partial_n, n) if partial_n is not None else n
            for i in range(lim):
                while len(self.data) < row + i:
                    self.data.append([""] * m)
                dest = self.data[row + i - 1]
                while len(dest) < col + m - 1:
                    dest.append("")
                for j in range(m):
                    dest[col + j - 1] = copy.deepcopy(values[i][j])
        self.gate_fn(f"sheet:{self.name}:setValues:r{row}x{n}", apply_write)

    def get_range(self, row, col, n, m):
        out = []
        for i in range(n):
            src = self.data[row + i - 1] if row + i - 1 < len(self.data) else []
            out.append([copy.deepcopy(src[col + j - 1]) if col + j - 1 < len(src) else "" for j in range(m)])
        return out


class SandboxWorld:
    def __init__(self, fixture_ctl, fixture_plan, fixture_staging, now_ms=None, multipage=None, http_responder=None):
        self.now_ms = now_ms if now_ms is not None else int(dt.datetime(2026, 11, 30, 10, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
        self.crash_step = -1
        self.crash_mode = None
        self.partial_plan_rows = None
        self.on_after_write = None
        self.write_step = 0
        self.write_log = []
        self.sheets = {
            "OHLC_BATCH_STAGING": MockSheet("OHLC_BATCH_STAGING", fixture_staging, self._gate),
            "OHLC_PLAN": MockSheet("OHLC_PLAN", fixture_plan, self._gate),
        }
        self.props = {"SSI_API_KEY": "fixture", "SSI_API_SECRET": "fixture"}
        if fixture_ctl is not None:
            self.props["OHLC_V32_ACTIVE"] = json.dumps(fixture_ctl)
        self.cached_token = None
        self.requests = []
        self.logs = []
        self.multipage = multipage or {}
        self.http_responder = http_responder
        self.board_by_symbol = {}
        for r in fixture_plan[1:]:
            it = json.loads(r[2])
            self.board_by_symbol[it["symbol"]] = it["board"]

    def _gate(self, detail, fn):
        idx = self.write_step
        self.write_step += 1
        self.write_log.append((idx, detail))
        if self.crash_step == idx and self.crash_mode == "before":
            raise FaultCrash(idx, "before", detail)
        if self.partial_plan_rows is not None and detail.startswith("sheet:OHLC_PLAN:setValues:") and self.crash_step == idx and self.crash_mode == "partial":
            fn(self.partial_plan_rows)
            raise FaultCrash(idx, "partial", detail)
        res = fn(None)
        if self.on_after_write:
            self.on_after_write(idx, detail)
        if self.crash_step == idx and self.crash_mode == "after":
            raise FaultCrash(idx, "after", detail)
        return res

    def set_prop(self, k, v):
        self._gate("prop:set:" + k, lambda _: self.props.__setitem__(k, v))

    def get_prop_json(self, k):
        raw = self.props.get(k)
        return None if raw is None else json.loads(raw)

    def vn_day(self):
        return dt.datetime.fromtimestamp((self.now_ms + 25200000) / 1000.0, tz=dt.timezone.utc).strftime("%Y-%m-%d")

    def run_task(self, task):
        # Faithful execution of OhlcBatchSandbox.gs V3.2c
        digest = sha256_str
        valid_limits = lambda b: isinstance(b, dict) and sorted(b.keys()) == BUDGET_KEYS and all(oaUInt_(b[k]) for k in BUDGET_KEYS) and b["executions"] >= 1
        target = task.get("targetSession") if isinstance(task, dict) else None
        prev = task.get("previousSession") if isinstance(task, dict) else None
        cont = task.get("continuation") if isinstance(task, dict) else None
        valid_cont = cont is None or (
            isinstance(cont, dict)
            and isinstance(cont.get("parentTaskId"), str)
            and cont["parentTaskId"] != task.get("taskId")
            and len(cont.get("parentTaskHash", "")) == 64
            and len(cont.get("parentPlanHash", "")) == 64
            and oaUInt_(cont.get("expectedParentCommitted"))
            and cont["expectedParentCommitted"] >= 1
            and oaUInt_(cont.get("expectedProtectedCandles"))
            and oaUInt_(cont.get("expectedBaselineCandles"))
            and ("expectedProtectedSymbols" not in cont or (oaUInt_(cont["expectedProtectedSymbols"]) and cont["expectedProtectedSymbols"] >= cont["expectedParentCommitted"]))
        )
        has_scoped = cont is not None or ("sessionLimits" in (task or {})) or ("executionDayLimits" in (task or {}))
        if (
            not isinstance(task, dict)
            or not oaDay_(target)
            or not oaDay_(prev)
            or prev >= target
            or task.get("eodConfirmed") is not True
            or not oaUInt_(task.get("maxSymbols"))
            or not (1 <= task["maxSymbols"] <= 192)
            or not oaUInt_(task.get("expectedSymbols"))
            or not oaUInt_(task.get("expectedCandles"))
            or task["expectedSymbols"] > task["maxSymbols"]
            or not valid_limits(task.get("limits"))
            or not valid_cont
            or (cont is not None and (task["limits"]["directory"] != 0 or not valid_limits(task.get("sessionLimits")) or not valid_limits(task.get("executionDayLimits")) or any(task["limits"][k] > task["sessionLimits"][k] for k in BUDGET_KEYS)))
        ):
            raise RuntimeError("TASK_CONFIG")

        task_hash = digest(oaCanonical_(task))
        session_key = "OHLC_V32_SESSION_" + target
        columns = ["symbol", "board", "attempt_day", "saved_at", "status", "quotes_json", "target", "mode", "filter", "median20"]
        pcols = ["taskId", "seq", "item_json", "status", "commit_json"]
        lcols = ["parentTaskId", "childTaskId", "targetSession", "parentControl_json", "seal_json"]
        sh = self.sheets["OHLC_BATCH_STAGING"]
        ps = self.sheets.get("OHLC_PLAN")
        s = None
        plan = []
        plan_indices = {}
        protected_set = set()
        day_ledger = None
        session_ledger = None

        def validate_scoped(led, scope, exp_day):
            if not isinstance(led, dict) or led.get("schema") != 1 or led.get("scope") != scope or led.get("dailyQuota") != "DAILY_QUOTA_UNVERIFIED" or not valid_limits(led.get("limits")) or not isinstance(led.get("used"), dict):
                raise RuntimeError(scope + "_LEDGER_SCHEMA")
            for k in BUDGET_KEYS:
                if not oaUInt_(led["used"].get(k)) or led["used"][k] > led["limits"][k]:
                    raise RuntimeError(scope + "_LEDGER_BUDGET:" + k)
            if scope == "EXECUTION_DAY" and led.get("calendarDay") != exp_day:
                raise RuntimeError("EXECUTION_DAY_LEDGER_MISMATCH")
            if scope == "TARGET_SESSION" and (led.get("targetSession") != target or led.get("previousSession") != prev or not isinstance(led.get("seededTasks"), list) or not isinstance(led.get("handoffs"), dict)):
                raise RuntimeError("TARGET_SESSION_LEDGER_MISMATCH")
            return led

        def write_scoped(pkey, exp_prev, next_led, scope, exp_day):
            validate_scoped(next_led, scope, exp_day)
            fresh = self.get_prop_json(pkey)
            if oaCanonical_(fresh) != oaCanonical_(exp_prev):
                raise RuntimeError(scope + "_LEDGER_CHANGED")
            if fresh:
                for k in BUDGET_KEYS:
                    if next_led["used"][k] < fresh["used"][k]:
                        raise RuntimeError("LEDGER_ROLLBACK")
            raw = json.dumps(next_led)
            self.set_prop(pkey, raw)
            actual = self.get_prop_json(pkey)
            if oaCanonical_(actual) != oaCanonical_(next_led):
                raise RuntimeError(scope + "_LEDGER_READBACK")
            return actual

        def save(nxt, prefetched_fresh=Ellipsis):
            nonlocal s
            oaValidateControl_(nxt)
            fresh = self.get_prop_json("OHLC_V32_ACTIVE") if prefetched_fresh is Ellipsis else prefetched_fresh
            if oaCanonical_(fresh) != oaCanonical_(s):
                raise RuntimeError("CONTROL_CHANGED")
            if fresh:
                if nxt["taskId"] != fresh["taskId"]:
                    raise RuntimeError("TASK_SWITCH_REQUIRES_SEAL")
                for k in fresh["used"]:
                    if nxt["used"][k] < fresh["used"][k]:
                        raise RuntimeError("LEDGER_ROLLBACK")
            self.set_prop("OHLC_V32_ACTIVE", json.dumps(nxt))
            actual = self.get_prop_json("OHLC_V32_ACTIVE")
            if oaCanonical_(actual) != oaCanonical_(nxt):
                raise RuntimeError("CONTROL_READBACK")
            s = actual

        def read_seal_ledger():
            ls = self.sheets.get("OHLC_TASK_LEDGER")
            by_parent = {}
            if not ls:
                return {"byParent": by_parent, "nextRow": 2, "hasHeader": False}
            all_rows = ls.get_values_all()
            if not all_rows or (len(all_rows) == 1 and all(x == "" for x in all_rows[0])):
                return {"byParent": by_parent, "nextRow": 2, "hasHeader": False}
            if oaCanonical_(all_rows[0]) != oaCanonical_(lcols):
                raise RuntimeError("SEAL_LEDGER_SCHEMA")
            next_row = 2
            for i in range(1, len(all_rows)):
                r = all_rows[i]
                if all(x == "" for x in r):
                    continue
                pctl = json.loads(r[3])
                seal = json.loads(r[4])
                oaValidateControl_(pctl)
                if r[0] != pctl["taskId"] or r[0] != seal.get("parentTaskId") or r[1] != seal.get("childTaskId") or r[2] != pctl["targetSession"] or r[0] in by_parent:
                    raise RuntimeError("SEAL_LEDGER_INTEGRITY")
                seal_body = {k: v for k, v in seal.items() if k != "sealHash"}
                if digest(oaCanonical_(seal_body)) != seal.get("sealHash"):
                    raise RuntimeError("SEAL_HASH_MISMATCH")
                by_parent[r[0]] = {"rowNum": i + 1, "parentTaskId": r[0], "childTaskId": r[1], "targetSession": r[2], "parentControl": pctl, "seal": seal}
                next_row = i + 2
            return {"byParent": by_parent, "nextRow": next_row, "hasHeader": True}

        def write_seal_row(pctl, seal):
            st = read_seal_ledger()
            if pctl["taskId"] in st["byParent"]:
                cur = st["byParent"][pctl["taskId"]]
                if cur["childTaskId"] != seal["childTaskId"]:
                    raise RuntimeError("PARENT_ALREADY_SUPERSEDED")
                if oaCanonical_(cur["parentControl"]) != oaCanonical_(pctl) or oaCanonical_(cur["seal"]) != oaCanonical_(seal):
                    raise RuntimeError("SEAL_LEDGER_MISMATCH")
                return cur
            ls = self.sheets.get("OHLC_TASK_LEDGER")
            if not ls:
                def mk_ls(_):
                    new_sh = MockSheet("OHLC_TASK_LEDGER", [], self._gate)
                    self.sheets["OHLC_TASK_LEDGER"] = new_sh
                    return new_sh
                ls = self._gate("sheet:insert:OHLC_TASK_LEDGER", mk_ls)
            if not st["hasHeader"]:
                ls.set_range(1, 1, 1, 5, [lcols])
                if oaCanonical_(ls.get_range(1, 1, 1, 5)[0]) != oaCanonical_(lcols):
                    raise RuntimeError("SEAL_LEDGER_HEADER_READBACK")
                st = read_seal_ledger()
            expected = [pctl["taskId"], seal["childTaskId"], pctl["targetSession"], json.dumps(pctl), json.dumps(seal)]
            ls.set_range(st["nextRow"], 1, 1, 5, [expected])
            if oaCanonical_(ls.get_range(st["nextRow"], 1, 1, 5)[0]) != oaCanonical_(expected):
                raise RuntimeError("SEAL_LEDGER_READBACK")
            return read_seal_ledger()["byParent"][pctl["taskId"]]

        def activate_child_control(child_ctl, exp_parent_ctl, exec_day):
            nonlocal s
            oaValidateControl_(child_ctl)
            fresh = self.get_prop_json("OHLC_V32_ACTIVE")
            if not fresh or oaCanonical_(fresh) != oaCanonical_(exp_parent_ctl):
                raise RuntimeError("CONTROL_CHANGED")
            by_parent = read_seal_ledger()["byParent"]
            entry = by_parent.get(fresh["taskId"])
            if not entry or oaCanonical_(entry["parentControl"]) != oaCanonical_(fresh) or entry["childTaskId"] != child_ctl["taskId"] or entry["seal"]["sealHash"] != child_ctl["sealHash"]:
                raise RuntimeError("SEAL_PROOF_MISSING_OR_MISMATCH")
            fresh_sess = validate_scoped(self.get_prop_json(session_key), "TARGET_SESSION", None)
            fresh_day = validate_scoped(self.get_prop_json("OHLC_V32_DAY_" + exec_day), "EXECUTION_DAY", exec_day)
            if fresh_sess["handoffs"].get(fresh["taskId"], {}).get("sealHash") != child_ctl["sealHash"]:
                raise RuntimeError("SESSION_SEAL_MISMATCH")
            sealed_floor = {k: 0 for k in BUDGET_KEYS}
            cid = fresh["taskId"]
            while cid:
                ae = by_parent.get(cid)
                if not ae:
                    raise RuntimeError("SEAL_LEDGER_MISSING:" + cid)
                for k in BUDGET_KEYS:
                    sealed_floor[k] += ae["parentControl"]["used"][k]
                cid = ae["parentControl"].get("parentTaskId")
            if fresh_day["used"]["executions"] < 1:
                raise RuntimeError("LEDGER_ROLLBACK")
            for k in BUDGET_KEYS:
                if fresh_sess["used"][k] < sealed_floor[k] + child_ctl["used"][k]:
                    raise RuntimeError("LEDGER_ROLLBACK")
            self.set_prop("OHLC_V32_ACTIVE", json.dumps(child_ctl))
            actual = self.get_prop_json("OHLC_V32_ACTIVE")
            if oaCanonical_(actual) != oaCanonical_(child_ctl):
                raise RuntimeError("CONTROL_READBACK")
            s = actual

        next_staging_row = 2

        def staging():
            nonlocal next_staging_row
            data = sh.get_values_all()
            if oaCanonical_(data[0]) != oaCanonical_(columns):
                raise RuntimeError("STAGING_SCHEMA")
            out = {}
            nxt = 2
            for i in range(1, len(data)):
                r = data[i]
                if all(x == "" for x in r):
                    continue
                if r[0] in out or r[1] not in ["HOSE", "HNX", "UPCOM"]:
                    raise RuntimeError("STAGING_SCHEMA")
                qs = json.loads(r[5])
                candles = {}
                for q in qs:
                    if not oaDay_(q["day"]) or q["day"] > target or q["day"] in candles or q["id"] != f"SSI-V3:{q['day']}:{r[0]}:1D":
                        raise RuntimeError("STAGING_INTEGRITY")
                    candles[q["day"]] = q
                out[r[0]] = {"index": i + 1, "row": r, "candles": candles}
                nxt = i + 2
            next_staging_row = nxt
            return out

        rows = staging()
        read_staging = lambda sym: rows[sym]["row"] if sym in rows else None

        def read_plan_rows(tid):
            if not ps:
                raise RuntimeError("PLAN_MISSING")
            all_p = ps.get_values_all()
            if oaCanonical_(all_p[0]) != oaCanonical_(pcols):
                raise RuntimeError("PLAN_SCHEMA")
            out, indices = [], {}
            for i in range(1, len(all_p)):
                a = all_p[i]
                if all(x == "" for x in a) or a[0] != tid:
                    continue
                item = json.loads(a[2])
                if a[1] != item["seq"] or item["seq"] in indices:
                    raise RuntimeError("PLAN_SEQ")
                out.append({"taskId": a[0], "item": item, "status": a[3], "commit": None if a[4] == "" else json.loads(a[4])})
                indices[item["seq"]] = i + 1
            out.sort(key=lambda x: x["item"]["seq"])
            return out, indices

        def load_plan():
            nonlocal plan_indices
            r, idx = read_plan_rows(task["taskId"])
            plan_indices = idx
            return r

        plan_cells = lambda r: [r["taskId"], r["item"]["seq"], json.dumps(r["item"], separators=(",", ":")), r["status"], json.dumps(r["commit"], separators=(",", ":")) if r["commit"] else ""]

        def inspect_child_slot(exp_len):
            all_p = ps.get_values_all()
            last_non_empty, last_other, c_first, c_last, c_count = 1, 1, None, None, 0
            for i in range(1, len(all_p)):
                a = all_p[i]
                if all(x == "" for x in a):
                    continue
                rn = i + 1
                last_non_empty = rn
                if a[0] == task["taskId"]:
                    if a[3] != "PENDING" or a[4] != "":
                        raise RuntimeError("CHILD_PLAN_UNEXPECTED_STATE")
                    if c_first is None:
                        c_first = rn
                    elif rn != c_last + 1:
                        raise RuntimeError("CHILD_PLAN_NON_CONTIGUOUS")
                    c_last = rn
                    c_count += 1
                else:
                    if c_first is not None:
                        raise RuntimeError("CHILD_PLAN_INTERLEAVED")
                    last_other = rn
            if c_count > exp_len:
                raise RuntimeError("CHILD_PLAN_OVERFLOW")
            first = c_first if c_first is not None else last_non_empty + 1
            if first <= last_other:
                raise RuntimeError("CHILD_PLAN_OVERWRITE_GUARD")
            return first, c_count

        def write_child_plan_idempotent(c_plan):
            first, cnt = inspect_child_slot(len(c_plan))
            if cnt == len(c_plan):
                loaded = load_plan()
                if oaCanonical_(loaded) == oaCanonical_(c_plan):
                    return
            expected = [plan_cells(r) for r in c_plan]
            ps.set_range(first, 1, len(c_plan), 5, expected)
            if oaCanonical_(ps.get_range(first, 1, len(c_plan), 5)) != oaCanonical_(expected):
                raise RuntimeError("CHILD_PLAN_READBACK")

        def verify_protected_chain(pending_entry):
            by_parent = dict(read_seal_ledger()["byParent"])
            if pending_entry:
                pid = pending_entry["parentTaskId"]
                if pid in by_parent:
                    cur = by_parent[pid]
                    if cur["childTaskId"] != pending_entry["childTaskId"]:
                        raise RuntimeError("PARENT_ALREADY_SUPERSEDED")
                    if oaCanonical_(cur["parentControl"]) != oaCanonical_(pending_entry["parentControl"]) or oaCanonical_(cur["seal"]) != oaCanonical_(pending_entry["seal"]):
                        raise RuntimeError("SEAL_LEDGER_MISMATCH")
                else:
                    by_parent[pid] = pending_entry
            chain, visited = [], set()
            cid = cont["parentTaskId"]
            while cid:
                if cid in visited:
                    raise RuntimeError("SEAL_CHAIN_CYCLE")
                visited.add(cid)
                entry = by_parent.get(cid)
                if not entry:
                    raise RuntimeError("SEAL_LEDGER_MISSING:" + cid)
                if cid == cont["parentTaskId"] and (entry["childTaskId"] != task["taskId"] or entry["seal"]["childTaskHash"] != task_hash or entry["parentControl"]["taskHash"] != cont["parentTaskHash"] or entry["parentControl"]["planHash"] != cont["parentPlanHash"]):
                    raise RuntimeError("SEAL_LINK_MISMATCH")
                chain.append(entry)
                cid = entry["parentControl"].get("parentTaskId")
            chain.reverse()
            sym_set, evidences = set(), []
            prot_candles, base_candles = 0, 0
            for entry in chain:
                anc_plan, _ = read_plan_rows(entry["parentTaskId"])
                if len(anc_plan) != entry["parentControl"]["planCount"] or oaPlanHash_(anc_plan, digest) != entry["parentControl"]["planHash"]:
                    raise RuntimeError("PARENT_PLAN_INTEGRITY")
                k = entry["seal"]["committedCount"]
                for i in range(k):
                    pr = anc_plan[i]
                    if pr["status"] != "COMMITTED" or not pr["commit"]:
                        raise RuntimeError("COMMIT_INTEGRITY")
                    actual = oaCommitEvidence_(entry["parentControl"], pr, read_staging, digest)
                    if oaCanonical_(actual) != oaCanonical_(pr["commit"]):
                        raise RuntimeError("COMMIT_INTEGRITY")
                    if pr["item"]["symbol"] in sym_set:
                        raise RuntimeError("PROTECTED_DUPLICATE_SYMBOL")
                    sym_set.add(pr["item"]["symbol"])
                    evidences.append({"taskId": entry["parentTaskId"], **actual})
                    prot_candles += len(rows[pr["item"]["symbol"]]["candles"])
                    base_candles += len(pr["item"]["baselineDays"])
                for i in range(k, len(anc_plan)):
                    tr = anc_plan[i]
                    if tr["status"] != "PENDING" or tr["commit"] is not None:
                        raise RuntimeError("PARENT_TAIL_MUTATED")
            imm = chain[-1]
            exp_prot_syms = cont.get("expectedProtectedSymbols", cont["expectedParentCommitted"])
            actual_digest = digest(oaCanonical_(evidences))
            if imm["seal"]["committedCount"] != cont["expectedParentCommitted"] or len(sym_set) != exp_prot_syms or prot_candles != cont["expectedProtectedCandles"] or base_candles != cont["expectedBaselineCandles"] or actual_digest != imm["seal"]["protectedDigest"]:
                raise RuntimeError("PROTECTED_DIGEST_OR_COUNT_MISMATCH")
            if s and s["taskId"] == task["taskId"] and s.get("protectedDigest") != actual_digest:
                raise RuntimeError("PROTECTED_DIGEST_OR_COUNT_MISMATCH")
            return sym_set, actual_digest

        def validate_plan_scope():
            nonlocal protected_set
            len_ok = (len(plan) == task["maxSymbols"]) if cont else (len(plan) <= task["maxSymbols"])
            if not len_ok or sum(1 for r in plan if r["item"]["lane"] == "INHERITED") != task["expectedSymbols"] or sum(len(r["item"]["baselineDays"]) for r in plan) != task["expectedCandles"]:
                raise RuntimeError("PLAN_SCOPE")
            symbols = {r["item"]["symbol"] for r in plan}
            if cont:
                sym_set, _ = verify_protected_chain(None)
                protected_set = sym_set
                if any(sym in symbols for sym in protected_set):
                    raise RuntimeError("PROTECTED_SYMBOL_OVERLAP")
                for sym in rows:
                    if sym not in symbols and sym not in protected_set:
                        raise RuntimeError("STAGING_UNPLANNED_SYMBOL")
            else:
                protected_set = set()
                for sym in rows:
                    if sym not in symbols:
                        raise RuntimeError("STAGING_UNPLANNED_SYMBOL")
            oaValidatePlan_(s, plan, digest, read_staging)

        def reserve_scoped_execution(require_pending_ohlc):
            nonlocal day_ledger, session_ledger
            exec_day = self.vn_day()
            day_key = "OHLC_V32_DAY_" + exec_day
            prev_day = self.get_prop_json(day_key)
            if prev_day is not None:
                validate_scoped(prev_day, "EXECUTION_DAY", exec_day)
                if oaCanonical_(prev_day["limits"]) != oaCanonical_(task["executionDayLimits"]):
                    raise RuntimeError("EXECUTION_DAY_LIMITS_MISMATCH")
            base_day = prev_day or {"schema": 1, "scope": "EXECUTION_DAY", "calendarDay": exec_day, "dailyQuota": "DAILY_QUOTA_UNVERIFIED", "limits": task["executionDayLimits"], "used": {k: 0 for k in BUDGET_KEYS}}
            prev_sess = validate_scoped(self.get_prop_json(session_key), "TARGET_SESSION", None)
            if oaCanonical_(prev_sess["limits"]) != oaCanonical_(task["sessionLimits"]):
                raise RuntimeError("SESSION_LIMITS_MISMATCH")
            if base_day["used"]["executions"] >= base_day["limits"]["executions"]:
                raise RuntimeError("BUDGET_EXECUTION_DAY_executions")
            if prev_sess["used"]["executions"] >= prev_sess["limits"]["executions"]:
                raise RuntimeError("BUDGET_SESSION_executions")
            if require_pending_ohlc:
                if base_day["used"]["ohlc"] >= base_day["limits"]["ohlc"]:
                    raise RuntimeError("BUDGET_EXECUTION_DAY_ohlc")
                if prev_sess["used"]["ohlc"] >= prev_sess["limits"]["ohlc"]:
                    raise RuntimeError("BUDGET_SESSION_ohlc")
            day_ledger = write_scoped(day_key, prev_day, {**base_day, "used": {**base_day["used"], "executions": base_day["used"]["executions"] + 1}}, "EXECUTION_DAY", exec_day)
            session_ledger = write_scoped(session_key, prev_sess, {**prev_sess, "used": {**prev_sess["used"], "executions": prev_sess["used"]["executions"] + 1}}, "TARGET_SESSION", None)
            return exec_day

        # --- Admission / Handoff ---
        s = self.get_prop_json("OHLC_V32_ACTIVE")
        if s is None:
            raise RuntimeError("HANDOFF_PARENT_NOT_ACTIVE")
        elif s["taskId"] == cont["parentTaskId"]:
            oaValidateControl_(s)
            if s["taskHash"] != cont["parentTaskHash"] or s["planHash"] != cont["parentPlanHash"] or s["targetSession"] != target or s["previousSession"] != prev or s.get("phase") != "ACTIVE" or s["status"] not in ["RUNNING", "PAUSED_SAFE", "INTERRUPTED"]:
                raise RuntimeError("HANDOFF_PARENT_MISMATCH")
            parent_plan, _ = read_plan_rows(cont["parentTaskId"])
            if len(parent_plan) != s["planCount"] or oaPlanHash_(parent_plan, digest) != s["planHash"]:
                raise RuntimeError("PARENT_PLAN_INTEGRITY")
            first_pending = next((idx for idx, r in enumerate(parent_plan) if r["status"] != "COMMITTED"), -1)
            if first_pending != cont["expectedParentCommitted"] or len(parent_plan) - first_pending != task["maxSymbols"]:
                raise RuntimeError("HANDOFF_SCOPE_MISMATCH")
            if not (s["used"]["executions"] >= s["limits"]["executions"] or s["used"]["ohlc"] >= s["limits"]["ohlc"]):
                raise RuntimeError("HANDOFF_PARENT_NOT_EXHAUSTED")
            if s["inflight"] is not None and (s["inflight"]["seq"] != first_pending - 1 or parent_plan[s["inflight"]["seq"]]["status"] != "COMMITTED" or parent_plan[s["inflight"]["seq"]]["item"]["symbol"] != s["inflight"]["symbol"]):
                raise RuntimeError("HANDOFF_UNSAFE_INFLIGHT")
            oaValidatePlan_(s, parent_plan, digest, read_staging)
            tail = parent_plan[first_pending:]
            for tr in tail:
                if tr["status"] != "PENDING" or tr["commit"] is not None:
                    raise RuntimeError("HANDOFF_UNSAFE_TAIL_STATUS")
                rec = rows.get(tr["item"]["symbol"])
                if (rec is not None) if tr["item"]["lane"] == "NEW" else (not rec or rec["row"][2] != "D:" + prev or rec["row"][6] != "D:" + prev):
                    raise RuntimeError("HANDOFF_UNSAFE_PARTIAL_STAGING")
            child_plan = [{"taskId": task["taskId"], "item": {**tr["item"], "seq": idx}, "status": "PENDING", "commit": None} for idx, tr in enumerate(tail)]
            child_plan_hash = oaPlanHash_(child_plan, digest)
            inspect_child_slot(len(child_plan))
            exp_prot_syms = cont.get("expectedProtectedSymbols", cont["expectedParentCommitted"])
            existing_seals = read_seal_ledger()["byParent"]
            if s["taskId"] in existing_seals and existing_seals[s["taskId"]]["childTaskId"] != task["taskId"]:
                raise RuntimeError("PARENT_ALREADY_SUPERSEDED")
            anc_chain = []
            anc_id = s.get("parentTaskId")
            while anc_id:
                ae = existing_seals[anc_id]
                anc_chain.append(ae)
                anc_id = ae["parentControl"].get("parentTaskId")
            anc_chain.reverse()
            pre_ev = []
            for ae in anc_chain:
                ap, _ = read_plan_rows(ae["parentTaskId"])
                for i in range(ae["seal"]["committedCount"]):
                    pre_ev.append({"taskId": ae["parentTaskId"], **oaCommitEvidence_(ae["parentControl"], ap[i], read_staging, digest)})
            for i in range(first_pending):
                pre_ev.append({"taskId": s["taskId"], **oaCommitEvidence_(s, parent_plan[i], read_staging, digest)})
            prot_digest = digest(oaCanonical_(pre_ev))
            seal_body = {
                "schema": 1, "parentTaskId": s["taskId"], "parentTaskHash": s["taskHash"], "parentPlanHash": s["planHash"],
                "childTaskId": task["taskId"], "childTaskHash": task_hash, "childPlanHash": child_plan_hash,
                "targetSession": target, "previousSession": prev, "committedCount": first_pending,
                "uncommittedStartSeq": first_pending, "uncommittedCount": len(child_plan),
                "protectedSymbolsCount": exp_prot_syms, "protectedCandles": cont["expectedProtectedCandles"],
                "baselineCandles": cont["expectedBaselineCandles"], "protectedDigest": prot_digest,
                "reconciledInflight": None, "dailyQuota": "DAILY_QUOTA_UNVERIFIED",
            }
            seal = {**seal_body, "sealHash": digest(oaCanonical_(seal_body))}
            verify_protected_chain({"parentTaskId": s["taskId"], "childTaskId": task["taskId"], "targetSession": target, "parentControl": s, "seal": seal})
            exec_day = self.vn_day()
            day_key = "OHLC_V32_DAY_" + exec_day
            prev_day = self.get_prop_json(day_key)
            if prev_day is not None:
                validate_scoped(prev_day, "EXECUTION_DAY", exec_day)
            base_day = prev_day or {"schema": 1, "scope": "EXECUTION_DAY", "calendarDay": exec_day, "dailyQuota": "DAILY_QUOTA_UNVERIFIED", "limits": task["executionDayLimits"], "used": {k: 0 for k in BUDGET_KEYS}}
            prev_sess = self.get_prop_json(session_key)
            if prev_sess is not None:
                validate_scoped(prev_sess, "TARGET_SESSION", None)
                ph = prev_sess["handoffs"].get(s["taskId"])
                if ph:
                    if ph["childTaskId"] != task["taskId"]:
                        raise RuntimeError("PARENT_ALREADY_SUPERSEDED")
                    if ph["sealHash"] != seal["sealHash"]:
                        raise RuntimeError("HANDOFF_MANIFEST_MISMATCH")
            base_sess = {**prev_sess, "limits": task["sessionLimits"]} if prev_sess else {"schema": 1, "scope": "TARGET_SESSION", "targetSession": target, "previousSession": prev, "dailyQuota": "DAILY_QUOTA_UNVERIFIED", "limits": task["sessionLimits"], "used": {k: 0 for k in BUDGET_KEYS}, "seededTasks": [], "handoffs": {}}
            seeded_used = dict(base_sess["used"])
            seeded_tasks = list(base_sess["seededTasks"])
            if s["taskId"] not in seeded_tasks:
                for k in BUDGET_KEYS:
                    seeded_used[k] += s["used"][k]
                seeded_tasks.append(s["taskId"])
            if task["taskId"] not in seeded_tasks:
                seeded_tasks.append(task["taskId"])
            for k in BUDGET_KEYS:
                if seeded_used[k] > task["sessionLimits"][k]:
                    raise RuntimeError("BUDGET_SESSION_" + k)
            next_init_execs = base_sess["handoffs"].get(s["taskId"], {}).get("initExecutions", 0) + 1
            if next_init_execs > task["limits"]["executions"]:
                raise RuntimeError("BUDGET_executions")
            if base_day["used"]["executions"] >= base_day["limits"]["executions"]:
                raise RuntimeError("BUDGET_EXECUTION_DAY_executions")
            if base_day["used"]["ohlc"] >= base_day["limits"]["ohlc"]:
                raise RuntimeError("BUDGET_EXECUTION_DAY_ohlc")
            if seeded_used["executions"] >= task["sessionLimits"]["executions"]:
                raise RuntimeError("BUDGET_SESSION_executions")
            if seeded_used["ohlc"] >= task["sessionLimits"]["ohlc"]:
                raise RuntimeError("BUDGET_SESSION_ohlc")

            day_ledger = write_scoped(day_key, prev_day, {**base_day, "used": {**base_day["used"], "executions": base_day["used"]["executions"] + 1}}, "EXECUTION_DAY", exec_day)
            handoff_entry = {
                "childTaskId": task["taskId"], "childTaskHash": task_hash, "parentTaskHash": s["taskHash"],
                "parentPlanHash": s["planHash"], "childPlanHash": child_plan_hash, "sealHash": seal["sealHash"],
                "protectedDigest": prot_digest, "committedCount": first_pending, "uncommittedCount": len(child_plan),
                "protectedCandles": cont["expectedProtectedCandles"], "initExecutions": next_init_execs,
            }
            session_ledger = write_scoped(session_key, prev_sess, {**base_sess, "used": {**seeded_used, "executions": seeded_used["executions"] + 1}, "seededTasks": seeded_tasks, "handoffs": {**base_sess["handoffs"], s["taskId"]: handoff_entry}}, "TARGET_SESSION", None)
            write_seal_row(s, seal)
            write_child_plan_idempotent(child_plan)
            plan = load_plan()
            child_ctl = {
                "schema": 2, "taskId": task["taskId"], "taskHash": task_hash, "targetSession": target, "previousSession": prev,
                "limits": task["limits"], "used": {"executions": next_init_execs, "auth": 0, "ohlc": 0, "directory": 0},
                "status": "RUNNING", "phase": "ACTIVE", "inflight": None, "planCount": len(plan), "planHash": child_plan_hash,
                "coverage": s.get("coverage"), "dailyQuota": "DAILY_QUOTA_UNVERIFIED", "parentTaskId": s["taskId"],
                "parentTaskHash": s["taskHash"], "parentPlanHash": s["planHash"], "protectedCount": exp_prot_syms,
                "protectedCandles": cont["expectedProtectedCandles"], "baselineCandles": cont["expectedBaselineCandles"],
                "protectedDigest": prot_digest, "sealHash": seal["sealHash"],
            }
            activate_child_control(child_ctl, s, exec_day)
            validate_plan_scope()
        elif s["taskId"] == task["taskId"]:
            if s.get("taskHash") != task_hash or s.get("phase") != "ACTIVE" or s.get("parentTaskId") != cont["parentTaskId"]:
                raise RuntimeError("ACTIVE_TASK_OR_PLAN_NOT_RECOVERABLE")
            plan = load_plan()
            validate_plan_scope()
            admitted = oaAdmit_(s, plan, task, digest, True, read_staging)
            reserve_scoped_execution(admitted["next"] is not None)
            save(admitted["control"])
        else:
            ex_seal = read_seal_ledger()["byParent"].get(cont["parentTaskId"])
            sess_ho = (self.get_prop_json(session_key) or {}).get("handoffs", {}).get(cont["parentTaskId"])
            if (ex_seal and ex_seal["childTaskId"] != task["taskId"]) or (sess_ho and sess_ho["childTaskId"] != task["taskId"]):
                raise RuntimeError("PARENT_ALREADY_SUPERSEDED")
            raise RuntimeError("ACTIVE_TASK_OR_PLAN_NOT_RECOVERABLE")

        # --- Request & Execution Loop ---
        def do_request(kind, active_item=None, page=1):
            nonlocal day_ledger, session_ledger
            fresh = self.get_prop_json("OHLC_V32_ACTIVE")
            if oaCanonical_(fresh) != oaCanonical_(s):
                raise RuntimeError("CONTROL_CHANGED")
            inflight = {"seq": active_item["seq"], "symbol": active_item["symbol"], "page": page} if kind == "ohlc" else None
            next_ctl = oaReserve_(fresh, kind, inflight, plan, digest, read_staging)
            exec_day = self.vn_day()
            day_key = "OHLC_V32_DAY_" + exec_day
            prev_day = self.get_prop_json(day_key)
            if prev_day is not None:
                validate_scoped(prev_day, "EXECUTION_DAY", exec_day)
            base_day = prev_day or {"schema": 1, "scope": "EXECUTION_DAY", "calendarDay": exec_day, "dailyQuota": "DAILY_QUOTA_UNVERIFIED", "limits": task["executionDayLimits"], "used": {k: 0 for k in BUDGET_KEYS}}
            prev_sess = validate_scoped(self.get_prop_json(session_key), "TARGET_SESSION", None)
            if base_day["used"][kind] >= base_day["limits"][kind]:
                raise RuntimeError("BUDGET_EXECUTION_DAY_" + kind)
            if prev_sess["used"][kind] >= prev_sess["limits"][kind]:
                raise RuntimeError("BUDGET_SESSION_" + kind)
            day_ledger = write_scoped(day_key, prev_day, {**base_day, "used": {**base_day["used"], kind: base_day["used"][kind] + 1}}, "EXECUTION_DAY", exec_day)
            session_ledger = write_scoped(session_key, prev_sess, {**prev_sess, "used": {**prev_sess["used"], kind: prev_sess["used"][kind] + 1}}, "TARGET_SESSION", None)
            save(next_ctl, fresh)
            self.requests.append({"kind": kind, "symbol": active_item["symbol"] if active_item else None, "page": page})
            if self.http_responder:
                code, payload = self.http_responder(kind, active_item, page)
                if code != 200:
                    raise RuntimeError(f"HTTP_OR_QUOTA_{code}")
                return payload
            if kind == "auth":
                return {"accessToken": "tok_py"}
            sym = active_item["symbol"]
            board = active_item["board"]
            pages = self.multipage.get(sym, 1)
            if pages > 1:
                cnt = 100 if page < pages else 5
                return {"code": 200, "data": [{"symbol": sym, "market": board, "tradingDate": "2026/11/27" if (page == pages and b == cnt - 1) else "2026/10/20", "open": 12.5, "high": 13.0, "low": 12.0, "close": 12.8, "volume": 75000, "value": 960000000} for b in range(cnt)]}
            return {"code": 200, "data": [{"symbol": sym, "market": board, "tradingDate": "2026/11/27", "open": 12.5, "high": 13.0, "low": 12.0, "close": 12.8, "volume": 75000, "value": 960000000}]}

        if any(r["status"] != "COMMITTED" for r in plan) and not self.cached_token:
            tok_resp = do_request("auth")
            self.cached_token = tok_resp["accessToken"]

        for r in list(plan):
            if r["status"] == "COMMITTED":
                continue
            item = r["item"]
            sym = item["symbol"]
            if sym in protected_set:
                raise RuntimeError("PROTECTED_STAGING_WRITE:" + sym)
            all_bars = []
            for p_idx in range(1, OA_MAX_PAGES_PER_ATTEMPT + 1):
                resp = do_request("ohlc", item, p_idx)
                bars = resp["data"]
                all_bars.extend(bars)
                if len(bars) < 100:
                    break
            stamp = "2026-11-30T10:30:00.000Z"
            quotes = [{"id": f"SSI-V3:{target}:{sym}:1D", "day": target, "open": 12500, "high": 13000, "low": 12000, "close": 12800, "volume": 75000, "turnover": 960000000, "url": "https://developers.ssi.com.vn/docs/api-reference/data-ohlc", "status": "PENDING"}]
            values = [sym, item["board"], "D:" + target, stamp, "FRESH", json.dumps(quotes, separators=(",", ":")), "D:" + target, item["mode"], "INSUFFICIENT_DATA", ""]
            rec = rows.get(sym)
            is_new = rec is None
            idx_row = rec["index"] if rec else next_staging_row
            sh.set_range(idx_row, 1, 1, 10, [values])
            actual = sh.get_range(idx_row, 1, 1, 10)[0]
            if oaCanonical_(actual) != oaCanonical_(values):
                raise RuntimeError("READBACK " + sym)
            rows[sym] = {"index": idx_row, "row": actual, "candles": {q["day"]: q for q in quotes}}
            if is_new:
                next_staging_row = idx_row + 1
            if s["used"]["executions"] == 1 and task.get("interruptSeq") == item["seq"]:
                raise RuntimeError("TEST_P4_AFTER_STAGING_READBACK")
            ev = oaCommitEvidence_(s, plan[item["seq"]], read_staging, digest)
            committed = {**plan[item["seq"]], "status": "COMMITTED", "commit": ev}
            expected_p = plan_cells(committed)
            ps.set_range(plan_indices[item["seq"]], 1, 1, 5, [expected_p])
            if oaCanonical_(ps.get_range(plan_indices[item["seq"]], 1, 1, 5)[0]) != oaCanonical_(expected_p):
                raise RuntimeError("PLAN_COMMIT_READBACK")
            plan[item["seq"]] = committed

        rows = staging()
        plan = load_plan()
        validate_plan_scope()
        if any(r["status"] != "COMMITTED" for r in plan):
            raise RuntimeError("INCOMPLETE_PLAN")
        total_candles = sum(len(rec["candles"]) for rec in rows.values())
        result = {
            "processed": len(plan),
            "sessionProcessed": len(protected_set) + len(plan),
            "protectedSymbolsPreserved": len(protected_set),
            "protectedCandlesPreserved": cont["expectedProtectedCandles"],
            "parentTaskId": cont["parentTaskId"],
            "dailyQuota": "DAILY_QUOTA_UNVERIFIED",
            "sessionUsed": session_ledger["used"] if session_ledger else None,
            "executionDayUsed": day_ledger["used"] if day_ledger else None,
            "uniqueCandles": total_candles,
            "historyPreserved": cont["expectedBaselineCandles"] + task["expectedCandles"],
            "duplicateKeys": 0,
            "used": s["used"],
            "verdict": "PARTIAL",
            "acceptance": "COLLECTOR_COMPLETE_AWAITING_ACCEPTANCE",
        }
        save({**s, "status": "COMPLETE", "inflight": None, "result": result})
        return result


# --- Static JS Delimiter & Hygiene Validator ---
def check_js_syntax_hygiene(js_path: Path):
    raw_bytes = js_path.read_bytes()
    assert b"\r\n" not in raw_bytes, f"CRLF found in {js_path.name}"
    src = raw_bytes.decode("utf-8")
    stack = []
    pairs = {"(": ")", "[": "]", "{": "}"}
    closing = {")": "(", "]": "[", "}": "{"}

    def scan_template(pos: int) -> int:
        # pos points right after opening `
        while pos < len(src):
            c = src[pos]
            if c == "\\":
                pos += 2
                continue
            if c == "`":
                return pos + 1
            if c == "$" and pos + 1 < len(src) and src[pos + 1] == "{":
                stack.append("${")
                pos = scan_code(pos + 2, stop_on_template_brace=True)
                continue
            pos += 1
        raise AssertionError(f"Unterminated template literal in {js_path.name}")

    def scan_code(i: int, stop_on_template_brace: bool = False) -> int:
        n = len(src)
        while i < n:
            ch = src[i]
            if ch == "/" and i + 1 < n and src[i + 1] == "/":
                while i < n and src[i] != "\n":
                    i += 1
                continue
            if ch == "/" and i + 1 < n and src[i + 1] == "*":
                i += 2
                while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                    i += 1
                i += 2
                continue
            if ch in ("'", '"'):
                quote = ch
                i += 1
                while i < n and src[i] != quote:
                    if src[i] == "\\":
                        i += 2
                        continue
                    assert src[i] != "\n", f"Unterminated string literal in {js_path.name} near {i}"
                    i += 1
                assert i < n, f"Unterminated string literal in {js_path.name}"
                i += 1
                continue
            if ch == "`":
                i = scan_template(i + 1)
                continue
            if ch == "/" and i > 0:
                prev_trimmed = src[:i].rstrip()
                prev_tok = prev_trimmed[-6:] if prev_trimmed else ""
                prev_ch = prev_trimmed[-1:] if prev_trimmed else ""
                if prev_ch in ("(", ",", "=", ":", "!", "&", "|", "?", "[", "{", ";") or prev_tok.endswith("return"):
                    i += 1
                    in_cls = False
                    while i < n:
                        if src[i] == "\\":
                            i += 2
                            continue
                        if src[i] == "[":
                            in_cls = True
                        elif src[i] == "]":
                            in_cls = False
                        elif src[i] == "/" and not in_cls:
                            i += 1
                            while i < n and src[i].isalpha():
                                i += 1
                            break
                        i += 1
                    continue
            if stop_on_template_brace and ch == "}" and stack and stack[-1] == "${":
                stack.pop()
                return i + 1
            if ch in pairs:
                stack.append(ch)
            elif ch in closing:
                assert stack and stack[-1] == closing[ch], f"Unbalanced '{ch}' in {js_path.name} near offset {i}"
                stack.pop()
            i += 1
        return i

    scan_code(0, False)
    assert not stack, f"Unclosed delimiters {stack} in {js_path.name}"


def load_checkpoint_163():
    ctl = json.loads((FIXTURES_DIR / "control.json").read_text("utf-8"))
    plan_lines = (FIXTURES_DIR / "OHLC_PLAN.tsv").read_text("utf-8").splitlines()
    plan_data = [plan_lines[0].split("\t")]
    for ln in plan_lines[1:]:
        c = ln.split("\t")
        plan_data.append([c[0], int(c[1]), c[2], c[3], c[4] if len(c) > 4 else ""])
    stage_lines = (FIXTURES_DIR / "OHLC_BATCH_STAGING.tsv").read_text("utf-8").splitlines()
    stage_data = [stage_lines[0].split("\t")]
    for ln in stage_lines[1:]:
        c = ln.split("\t")
        med = "" if (len(c) <= 9 or c[9] == "") else (int(c[9]) if c[9].isdigit() else float(c[9]))
        stage_data.append([c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7], c[8], med])
    raw_task = json.loads((FIXTURES_DIR / "continuation_task_fixture.json").read_text("utf-8"))
    cont_task = {k: v for k, v in raw_task.items() if k != "_comment"}
    return ctl, plan_data, stage_data, cont_task


def main():
    node_bin = shutil.which("node")
    print(f"ENV_CHECK: python={sys.version.split()[0]} | node={'FOUND:' + node_bin if node_bin else 'NOT_FOUND (Node .cjs suites NOT_RUN locally)'}")

    ctl, plan_data, stage_data, cont_task = load_checkpoint_163()
    passed = 0
    total = 0

    def run_case(name, fn):
        nonlocal passed, total
        total += 1
        fn()
        passed += 1
        print(f"PASS [{passed:02d}] {name}")

    # 1. Core byte-identity & JS static syntax/no-hardcode audit
    def case_static():
        assert sha256_bytes((SANDBOX_DIR / "OhlcRecoveryCore.v32.gs").read_bytes()) == EXPECTED_CORE_SHA
        assert sha256_bytes((TESTS_DIR / "OhlcRecoveryCore.v32.gs").read_bytes()) == EXPECTED_CORE_SHA
        adapter_txt = (SANDBOX_DIR / "OhlcBatchSandbox.gs").read_text("utf-8")
        for forbidden in ["APG", "SMN", "2026-11-27", "2026-11-26", "2026-11-30", "3538", "952", "OHLC_V32_20261127", "setProperties(", "sh.getLastRow("]:
            assert forbidden not in adapter_txt, f"Forbidden pattern in OhlcBatchSandbox.gs: {forbidden}"
        for f in sorted(SANDBOX_DIR.glob("*.gs")) + sorted(TESTS_DIR.glob("*.gs")) + sorted(TESTS_DIR.glob("*.cjs")):
            check_js_syntax_hygiene(f)
    run_case("Core V3.2b byte-identical (538e1b19...) + zero hardcoding + all .gs/.cjs delimiter/LF hygiene", case_static)

    # 1b. Multipage Core 128/128 single-crash sweep (faithful port of sim_multipage.cjs)
    def case_multipage_128():
        target_d, prev_d = "2026-11-27", "2026-11-26"
        def biz_days(f, t):
            cur, end, out = dt.date.fromisoformat(f), dt.date.fromisoformat(t), []
            while cur <= end:
                if cur.weekday() < 5:
                    out.append(cur.isoformat())
                cur += dt.timedelta(days=1)
            return out
        mk_candle = lambda sym, d: {"id": f"SSI-V3:{d}:{sym}:1D", "day": d, "close": 1000, "volume": 100, "status": "PENDING"}
        spec = [
            {"symbol": "AAA", "board": "HOSE", "lane": "INHERITED", "history": biz_days("2026-10-26", prev_d)},
            {"symbol": "BBB", "board": "HNX", "lane": "INHERITED", "history": biz_days("2026-10-20", "2026-11-20")},
            {"symbol": "CCC", "board": "UPCOM", "lane": "INHERITED", "history": [], "empty": True},
            {"symbol": "DDD", "board": "HOSE", "lane": "INHERITED", "history": biz_days("2026-10-26", prev_d), "noTarget": True},
            {"symbol": "EEE", "board": "HOSE", "lane": "NEW"},
            {"symbol": "FFF", "board": "HNX", "lane": "NEW", "noTarget": True},
        ]
        limits_mp = {"executions": 2, "auth": 2, "ohlc": 200, "directory": 3}
        task_mp = {"taskId": "T", "targetSession": target_d, "previousSession": prev_d, "limits": limits_mp}

        def make_mp_world():
            stg = {}
            items = []
            for seq, sp in enumerate(spec):
                qs = [mk_candle(sp["symbol"], d) for d in sp.get("history", [])] if sp["lane"] == "INHERITED" else []
                if sp["lane"] == "INHERITED":
                    stg[sp["symbol"]] = [sp["symbol"], sp["board"], "D:" + prev_d, "2026-11-27T00:00:00.000Z", "FRESH" if qs else "MISSING", json.dumps(qs), "D:" + prev_d, "INCREMENTAL", "INSUFFICIENT_DATA", ""]
                last = qs[-1]["day"] if qs else None
                exp_from = last or (dt.date.fromisoformat(target_d) - dt.timedelta(days=45)).isoformat()
                exp_mode = "BACKFILL" if not last else ("CATCHUP" if last < prev_d else "INCREMENTAL")
                items.append({"seq": seq, "symbol": sp["symbol"], "board": sp["board"], "lane": sp["lane"], "from": exp_from, "to": target_d, "mode": exp_mode, "lastCandleDate": last, "baselineDays": [q["day"] for q in qs], "baselineHash": sha256_str(oaCanonical_(qs))})
            p_rows = [{"taskId": "T", "item": it, "status": "PENDING", "commit": None} for it in items]
            c0 = {"schema": 2, "taskId": "T", "targetSession": target_d, "previousSession": prev_d, "status": "READY", "limits": limits_mp, "used": {"executions": 0, "auth": 0, "ohlc": 0, "directory": 0}, "inflight": None, "planCount": len(p_rows), "planHash": oaPlanHash_(p_rows, sha256_str)}
            return {"staging": stg, "control": c0, "plan": p_rows, "http": 0, "writes": 0, "crashAt": -1, "crashMode": "before"}

        def run_mp(w):
            def dur(fn):
                k = w["writes"]
                w["writes"] += 1
                if w["crashAt"] == k and w["crashMode"] == "before":
                    raise FaultCrash(k, "before", "mp")
                r = fn()
                if w["crashAt"] == k and w["crashMode"] == "after":
                    raise FaultCrash(k, "after", "mp")
                return r
            rs = lambda sym: copy.deepcopy(w["staging"][sym]) if sym in w["staging"] else None
            c_cur, r_cur = copy.deepcopy(w["control"]), copy.deepcopy(w["plan"])
            adm = oaAdmit_(c_cur, r_cur, task_mp, sha256_str, True, rs)
            c_cur = adm["control"]
            dur(lambda: w.__setitem__("control", copy.deepcopy(c_cur)))
            if adm["next"] is None:
                c_cur = {**c_cur, "status": "COMPLETE"}
                dur(lambda: w.__setitem__("control", copy.deepcopy(c_cur)))
                return
            for i in range(adm["next"], len(r_cur)):
                row0 = r_cur[i]
                sym = row0["item"]["symbol"]
                sp = next(x for x in spec if x["symbol"] == sym)
                pages = 4 if sym == "AAA" else (2 if sym == "BBB" else 1)
                all_c = [] if sp.get("empty") else [mk_candle(sym, d) for d in biz_days(row0["item"]["from"], row0["item"]["to"]) if not (sp.get("noTarget") and d == target_d)]
                fetched = []
                for pg in range(1, pages + 1):
                    c_cur = copy.deepcopy(w["control"])
                    c_cur = oaReserve_(c_cur, "ohlc", {"seq": i, "symbol": sym, "page": pg}, r_cur, sha256_str, rs)
                    dur(lambda: w.__setitem__("control", copy.deepcopy(c_cur)))
                    if w["crashAt"] == w["writes"] and w["crashMode"] == "httpbefore":
                        raise FaultCrash(w["writes"], "httpbefore", "mp")
                    w["http"] += 1
                    fetched.extend(all_c[(pg - 1) * len(all_c) // pages : pg * len(all_c) // pages])
                    if w["crashAt"] == w["writes"] and w["crashMode"] == "httpafter":
                        raise FaultCrash(w["writes"], "httpafter", "mp")
                cur_r = copy.deepcopy(w["staging"].get(sym)) or [sym, row0["item"]["board"], "D:" + prev_d, "2026-11-27T00:00:00.000Z", "MISSING", "[]", "D:" + prev_d, "INCREMENTAL", "INSUFFICIENT_DATA", ""]
                have = {q["day"]: q for q in json.loads(cur_r[5])}
                for q in fetched:
                    have.setdefault(q["day"], q)
                qs_out = [have[d] for d in sorted(have)]
                st_out = "FRESH" if any(q["day"] == target_d for q in qs_out) else ("STALE" if qs_out else "MISSING")
                dur(lambda: w["staging"].__setitem__(sym, [cur_r[0], cur_r[1], cur_r[2], cur_r[3], cur_r[4], json.dumps(qs_out), cur_r[6], cur_r[7], cur_r[8], cur_r[9]]))
                dur(lambda: w["staging"].__setitem__(sym, [cur_r[0], cur_r[1], "D:" + target_d, cur_r[3], st_out, json.dumps(qs_out), "D:" + target_d, cur_r[7], cur_r[8], cur_r[9]]))
                rb = rs(sym)
                ev = oaCommitEvidence_(c_cur, row0, lambda s_name: rb if s_name == sym else rs(s_name), sha256_str)
                dur(lambda: w["plan"].__setitem__(i, {**w["plan"][i], "status": "COMMITTED", "commit": ev}))
                r_cur[i] = {**r_cur[i], "status": "COMMITTED", "commit": ev}
            c_cur = {**c_cur, "status": "COMPLETE"}
            dur(lambda: w.__setitem__("control", copy.deepcopy(c_cur)))

        ref = make_mp_world()
        run_mp(ref)
        ref_snap = sha256_str(oaCanonical_([[k, ref["staging"][k]] for k in sorted(ref["staging"])]))
        assert ref["writes"] == 30
        cases_mp = 0
        for k in range(ref["writes"] + 2):
            for mode in ("before", "after", "httpbefore", "httpafter"):
                w = make_mp_world()
                w["crashAt"], w["crashMode"] = k, mode
                try:
                    run_mp(w)
                except FaultCrash:
                    pass
                w["crashAt"] = -1
                if w["control"]["status"] != "COMPLETE":
                    run_mp(w)
                snap = sha256_str(oaCanonical_([[key_s, w["staging"][key_s]] for key_s in sorted(w["staging"])]))
                assert snap == ref_snap and w["control"]["status"] == "COMPLETE" and (w["http"] - ref["http"]) <= 4
                cases_mp += 1
        assert cases_mp == 128
        print(f"    -> Multipage single-crash sweep: {cases_mp}/128 PASS (maxExtraHTTP <= 4)")
    run_case("Multipage Core 128/128 single-crash sweep (sim_multipage equivalence)", case_multipage_128)

    # 2. Full Checkpoint 163 -> 192/192 simulation (Nov 27 target session on Nov 30 execution day)
    def case_cp163_complete():
        w = SandboxWorld(ctl, plan_data, stage_data)
        out = w.run_task(cont_task)
        assert out["processed"] == 29
        assert out["sessionProcessed"] == 192
        assert out["protectedSymbolsPreserved"] == 163
        assert out["protectedCandlesPreserved"] == 3538
        assert out["historyPreserved"] == 952
        assert out["uniqueCandles"] == 3538 + 29
        assert out["duplicateKeys"] == 0
        assert out["dailyQuota"] == "DAILY_QUOTA_UNVERIFIED"
        assert out["used"] == {"executions": 1, "auth": 1, "ohlc": 29, "directory": 0}
        assert out["sessionUsed"] == {"executions": 3, "auth": 2, "ohlc": 193, "directory": 3}
        assert out["executionDayUsed"] == {"executions": 1, "auth": 1, "ohlc": 29, "directory": 0}
        # Parent control & 192 plan rows & 163 staging rows preserved verbatim
        seal_rows = w.sheets["OHLC_TASK_LEDGER"].data[1:]
        assert len(seal_rows) == 1 and json.loads(seal_rows[0][3]) == ctl
        assert w.sheets["OHLC_PLAN"].data[1:193] == plan_data[1:193]
        assert w.sheets["OHLC_BATCH_STAGING"].data[1:164] == stage_data[1:164]
        child_rows = w.sheets["OHLC_PLAN"].data[193:]
        assert len(child_rows) == 29
        assert json.loads(child_rows[0][2])["symbol"] == "SMN" and json.loads(child_rows[0][2])["seq"] == 0
        assert json.loads(child_rows[28][2])["symbol"] == "TT6" and json.loads(child_rows[28][2])["seq"] == 28
        assert "OHLC_V32_DAY_2026-11-30" in w.props and "OHLC_V32_DAY_2026-11-27" not in w.props
    run_case("Checkpoint-163 handoff -> 29 child symbols (SMN..TT6) -> 192/192 COMPLETE, 3538 + 952 verbatim", case_cp163_complete)

    # 3. Child P4 interruption & cross-calendar-day recovery (2026-11-30 -> 2026-12-01)
    def case_p4_cross_day():
        w = SandboxWorld(ctl, plan_data, stage_data)
        t = {**cont_task, "interruptSeq": 14}
        try:
            w.run_task(t)
            assert False, "Expected TEST_P4"
        except RuntimeError as e:
            assert "TEST_P4_AFTER_STAGING_READBACK" in str(e)
        w.now_ms = int(dt.datetime(2026, 12, 1, 9, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
        w.cached_token = None
        out = w.run_task(t)
        assert out["processed"] == 29 and out["used"]["ohlc"] == 30
        assert w.get_prop_json("OHLC_V32_DAY_2026-11-30")["used"] == {"executions": 1, "auth": 1, "ohlc": 15, "directory": 0}
        assert w.get_prop_json("OHLC_V32_DAY_2026-12-01")["used"] == {"executions": 1, "auth": 1, "ohlc": 15, "directory": 0}
    run_case("Child P4 interruption (seq=14) + cross-day resume (2026-11-30 -> 2026-12-01 ICT)", case_p4_cross_day)

    # 4. Actual rowHash recomputation from staging cells & write-fence
    def case_staging_rehash_and_fence():
        bad_stage = copy.deepcopy(stage_data)
        apg_idx = next(i for i in range(1, len(bad_stage)) if bad_stage[i][0] == "APG")
        qs = json.loads(bad_stage[apg_idx][5])
        qs[-1]["close"] += 100
        bad_stage[apg_idx][5] = json.dumps(qs)
        w = SandboxWorld(ctl, plan_data, bad_stage)
        try:
            w.run_task(cont_task)
            assert False
        except RuntimeError as e:
            assert str(e) == "COMMIT_INTEGRITY"
        assert len(w.requests) == 0

        # Unplanned 193rd symbol
        extra_stage = copy.deepcopy(stage_data) + [["ZZZ", "HOSE", "D:2026-11-26", "2026-11-26T12:00:00.000Z", "MISSING", "[]", "D:2026-11-26", "BACKFILL", "INSUFFICIENT_DATA", ""]]
        w2 = SandboxWorld(ctl, plan_data, extra_stage)
        try:
            w2.run_task(cont_task)
            assert False
        except RuntimeError as e:
            assert str(e) == "STAGING_UNPLANNED_SYMBOL"
    run_case("Actual staging rowHash recomputation (APG candle tamper -> COMMIT_INTEGRITY, 0 HTTP) & unplanned guard", case_staging_rehash_and_fence)

    # 5. Safe-boundary enforcement (no attempt reset)
    def case_safe_boundary():
        unsafe_ctl = {**copy.deepcopy(ctl), "inflight": {"seq": 163, "symbol": "SMN", "attempt": 2, "page": 1}, "used": {**ctl["used"], "ohlc": 166}}
        w = SandboxWorld(unsafe_ctl, plan_data, stage_data)
        try:
            w.run_task(cont_task)
            assert False
        except RuntimeError as e:
            assert str(e) == "HANDOFF_UNSAFE_INFLIGHT"
        assert len(w.write_log) == 0 and len(w.requests) == 0

        dirty_stage = copy.deepcopy(stage_data) + [["SMN", "HNX", "D:2026-11-27", "2026-11-30T10:15:00.000Z", "MISSING", "[]", "D:2026-11-27", "BACKFILL", "INSUFFICIENT_DATA", ""]]
        w2 = SandboxWorld(ctl, plan_data, dirty_stage)
        try:
            w2.run_task(cont_task)
            assert False
        except RuntimeError as e:
            assert str(e) == "HANDOFF_UNSAFE_PARTIAL_STAGING"
    run_case("Safe-boundary handoff gate (rejects uncommitted inflight attempt=2 & partial staging)", case_safe_boundary)

    # 6. Exhaustive fault-injection sweep across all handoff & sequential reserve boundaries
    def case_fault_injection_sweep():
        probe = SandboxWorld(ctl, plan_data, stage_data)
        probe.run_task(cont_task)
        # Sweep steps 0..16 (covers H1a, H1b, H2 insert/header/row, H3 plan, H4 active, auth & ohlc sequential reserves)
        swept = 0
        for step in range(17):
            for mode in ("before", "after"):
                w = SandboxWorld(ctl, plan_data, stage_data)
                w.crash_step = step
                w.crash_mode = mode
                try:
                    w.run_task(cont_task)
                    assert False
                except FaultCrash:
                    pass
                w.crash_step = -1
                w.crash_mode = None
                w.cached_token = None
                out = w.run_task(cont_task)
                assert out["processed"] == 29 and out["sessionProcessed"] == 192
                assert len(w.sheets["OHLC_PLAN"].data) == 1 + 192 + 29
                assert len(w.sheets["OHLC_TASK_LEDGER"].data) == 2
                assert w.sheets["OHLC_PLAN"].data[1:193] == plan_data[1:193]
                assert w.sheets["OHLC_BATCH_STAGING"].data[1:164] == stage_data[1:164]
                day_u = w.get_prop_json("OHLC_V32_DAY_2026-11-30")["used"]
                sess_u = w.get_prop_json("OHLC_V32_SESSION_2026-11-27")["used"]
                ohlc_http = sum(1 for r in w.requests if r["kind"] == "ohlc")
                auth_http = sum(1 for r in w.requests if r["kind"] == "auth")
                assert day_u["ohlc"] >= ohlc_http and day_u["auth"] >= auth_http
                assert sess_u["ohlc"] >= 164 + ohlc_http and sess_u["auth"] >= 1 + auth_http
                swept += 1

        # Partial OHLC_PLAN write (12 of 29 rows written before crash)
        plan_step = next(idx for idx, d in probe.write_log if d.startswith("sheet:OHLC_PLAN:setValues:"))
        wp = SandboxWorld(ctl, plan_data, stage_data)
        wp.crash_step = plan_step
        wp.crash_mode = "partial"
        wp.partial_plan_rows = 12
        try:
            wp.run_task(cont_task)
            assert False
        except FaultCrash:
            pass
        assert len(wp.sheets["OHLC_PLAN"].data) == 1 + 192 + 12
        wp.crash_step = -1
        wp.crash_mode = None
        wp.partial_plan_rows = None
        out_p = wp.run_task(cont_task)
        assert out_p["processed"] == 29 and len(wp.sheets["OHLC_PLAN"].data) == 1 + 192 + 29
        print(f"    -> Verified {swept} before/after crash boundaries + 1 partial-plan-write recovery (0 duplicates, 0 under-counts)")
    run_case("Exhaustive fault-injection sweep (34 before/after boundaries + partial OHLC_PLAN repair)", case_fault_injection_sweep)

    # 7. Competing child rejection & LEDGER_ROLLBACK preservation
    def case_competing_and_rollback():
        w = SandboxWorld(ctl, plan_data, stage_data)
        w.crash_step = 1
        w.crash_mode = "after"
        try:
            w.run_task(cont_task)
            assert False
        except FaultCrash:
            pass
        w.crash_step = -1
        w.crash_mode = None
        competing = {**cont_task, "taskId": "OHLC_V32_20261127_C02"}
        try:
            w.run_task(competing)
            assert False
        except RuntimeError as e:
            assert str(e) == "PARENT_ALREADY_SUPERSEDED"
        w.run_task(cont_task)
        try:
            w.run_task(competing)
            assert False
        except RuntimeError as e:
            assert str(e) == "PARENT_ALREADY_SUPERSEDED"
    run_case("Competing child task rejected (PARENT_ALREADY_SUPERSEDED) mid-handoff & post-COMPLETE", case_competing_and_rollback)

    # 8. Budget caps across task / targetSession / executionDay + multipage + retry cap + 2-hop C02
    def case_budgets_and_multipage():
        # 8a. Task ohlc=20 stops RUNNING -> C02 finishes remaining 9 -> 192/192
        w = SandboxWorld(ctl, plan_data, stage_data)
        t1 = {**cont_task, "limits": {**cont_task["limits"], "executions": 1, "ohlc": 20}}
        try:
            w.run_task(t1)
            assert False
        except RuntimeError as e:
            assert str(e) == "BUDGET_ohlc"
        c1 = w.get_prop_json("OHLC_V32_ACTIVE")
        assert c1["status"] == "RUNNING" and c1["used"]["ohlc"] == 20
        t2 = {
            "taskId": "OHLC_V32_20261127_C02", "targetSession": "2026-11-27", "previousSession": "2026-11-26",
            "eodConfirmed": True, "maxSymbols": 9, "expectedSymbols": 0, "expectedCandles": 0, "interruptSeq": None,
            "limits": {"executions": 2, "auth": 2, "ohlc": 16, "directory": 0},
            "sessionLimits": {"executions": 4, "auth": 3, "ohlc": 200, "directory": 3},
            "executionDayLimits": {"executions": 3, "auth": 2, "ohlc": 36, "directory": 0},
            "continuation": {
                "parentTaskId": c1["taskId"], "parentTaskHash": c1["taskHash"], "parentPlanHash": c1["planHash"],
                "expectedParentCommitted": 20, "expectedProtectedSymbols": 183,
                "expectedProtectedCandles": 3538 + 20, "expectedBaselineCandles": 952,
            },
        }
        out2 = w.run_task(t2)
        assert out2["processed"] == 9 and out2["sessionProcessed"] == 192 and out2["uniqueCandles"] == 3538 + 29

        # 8b. Multipage 4 pages on SMN (4 + 28 = 32 <= 36)
        wm = SandboxWorld(ctl, plan_data, stage_data, multipage={"SMN": 4})
        out_m = wm.run_task(cont_task)
        assert out_m["used"]["ohlc"] == 32 and out_m["sessionUsed"]["ohlc"] == 196 and out_m["executionDayUsed"]["ohlc"] == 32

        # 8c. Retry cap ATTEMPTS_ROW:SMN
        wr = SandboxWorld(ctl, plan_data, stage_data, http_responder=lambda k, it, p: (200, {"accessToken": "tok"}) if k == "auth" else (500, {}))
        tr = {**cont_task, "limits": {"executions": 4, "auth": 2, "ohlc": 36, "directory": 0}, "sessionLimits": {"executions": 6, "auth": 3, "ohlc": 200, "directory": 3}, "executionDayLimits": {"executions": 4, "auth": 2, "ohlc": 36, "directory": 0}}
        for att in (1, 2, 3):
            try:
                wr.run_task(tr)
                assert False
            except RuntimeError as e:
                assert "HTTP_OR_QUOTA_500" in str(e)
            assert wr.get_prop_json("OHLC_V32_ACTIVE")["inflight"]["attempt"] == att
        try:
            wr.run_task(tr)
            assert False
        except RuntimeError as e:
            assert str(e) == "ATTEMPTS_ROW:SMN"
    run_case("Budget enforcement (task/session/day), safe RUNNING stop, C02 chain, 4-page & ATTEMPTS_ROW", case_budgets_and_multipage)

    print(f"\nSUMMARY: {passed}/{total} Python offline verification suites PASS_ISOLATED; 0 SSI requests, 0 Google services.")
    print("NODE_SUITES_LOCAL_EXECUTION: NOT_RUN (node binary unavailable on this Windows host; .cjs suites provided for Node v22.16.0 runner).")


if __name__ == "__main__":
    main()
