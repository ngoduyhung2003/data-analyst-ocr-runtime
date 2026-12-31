import json
import pathlib
import re

work = pathlib.Path("A2_R02_GAS_FIXTURE_R01_WORK/r02_source")
ma = (work / "Ma.gs").read_text("utf-8")
sl = (work / "SangLocThiTruong.gs").read_text("utf-8")


def extract_defs(text, fname):
    lines = text.splitlines()
    defs = {}
    i = 0
    while i < len(lines):
        m = re.match(r"^(function\s+([A-Za-z0-9_]+)\s*\(|const\s+([A-Za-z0-9_]+)\s*=)", lines[i])
        if m:
            name = m.group(2) or m.group(3)
            start = i
            depth = 0
            started = False
            j = i
            while j < len(lines):
                for ch in lines[j]:
                    if ch in "{([":
                        depth += 1
                        started = True
                    elif ch in "})]":
                        depth -= 1
                if started and depth <= 0 and (
                    lines[j].rstrip().endswith("}") or lines[j].rstrip().endswith(";")
                ):
                    break
                if not started and lines[j].rstrip().endswith(";"):
                    break
                j += 1
            defs[name] = {
                "file": fname,
                "start": start + 1,
                "end": j + 1,
                "body": "\n".join(lines[start : j + 1]),
            }
            i = j + 1
        else:
            i += 1
    return defs


defs = {}
defs.update(extract_defs(ma, "Ma.gs"))
defs.update(extract_defs(sl, "SangLocThiTruong.gs"))

roots = [
    "da5Snapshot_",
    "da5StoreScan_",
    "da5PersistDirectoryR02_",
    "da5LoadDirectoryR02_",
    "daScanState_",
    "daScanPersist_",
    "daScanCanResume_",
]

adapters = {
    "daNow_",
    "da5Watchlist_",
    "da5MarketRows_",
    "da5WatchSnapshot_",
    "da5Finance_",
    "da5EvidenceTtm_",
    "daIndexReadForDay_",
    "da5GeminiQuota_",
    "da5GeminiReview_",
    "da5Directory_",
    "ssiGetToken_",
    "da5DataSheet_",
    "ssiDateWindow_",
    "ssiRows_",
    "ssiGetOhlc_",
}

gas_globals = {
    "PropertiesService",
    "SpreadsheetApp",
    "Utilities",
    "Logger",
    "UrlFetchApp",
    "MailApp",
    "ScriptApp",
    "LockService",
    "Drive",
}

queue = list(roots)
seen = set()
graph = {}

while queue:
    sym = queue.pop(0)
    if sym in seen:
        continue
    seen.add(sym)
    if sym not in defs:
        graph[sym] = {"status": "MISSING_OR_EXTERNAL", "deps": []}
        continue
    body = defs[sym]["body"]
    tokens = set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", body))
    deps_internal = sorted([t for t in tokens if t in defs and t != sym])
    deps_gas = sorted([t for t in tokens if t in gas_globals])
    graph[sym] = {
        "file": defs[sym]["file"],
        "lines": f"{defs[sym]['start']}-{defs[sym]['end']}",
        "deps_code": deps_internal,
        "deps_gas": deps_gas,
        "role": "ADAPTER_OVERRIDDEN" if sym in adapters else "CORE_INCLUDED",
    }
    for d in deps_internal:
        if d not in adapters and d not in seen:
            queue.append(d)

# Also record adapters' original definitions for traceability
adapter_refs = {}
for a in sorted(adapters):
    if a in defs:
        body = defs[a]["body"]
        tokens = set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", body))
        adapter_refs[a] = {
            "file": defs[a]["file"],
            "lines": f"{defs[a]['start']}-{defs[a]['end']}",
            "original_gas_globals": sorted([t for t in tokens if t in gas_globals]),
        }

out = {
    "core_closure": graph,
    "overridden_adapters": adapter_refs,
}
print(json.dumps(out, indent=2))
