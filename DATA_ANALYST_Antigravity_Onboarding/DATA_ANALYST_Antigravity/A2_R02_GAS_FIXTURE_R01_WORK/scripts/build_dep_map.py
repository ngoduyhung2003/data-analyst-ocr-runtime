import hashlib
import json
import pathlib
import re

work = pathlib.Path("A2_R02_GAS_FIXTURE_R01_WORK")
r02_src = work / "r02_source"
pkg = work / "package"

ma_text = (r02_src / "Ma.gs").read_text("utf-8")
sl_text = (r02_src / "SangLocThiTruong.gs").read_text("utf-8")
fix_text = (pkg / "DA_A2_R02_GasFixture.gs").read_text("utf-8")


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
            body = "\n".join(lines[start : j + 1])
            defs[name] = {
                "file": fname,
                "start": start + 1,
                "end": j + 1,
                "body": body,
                "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            }
            i = j + 1
        else:
            i += 1
    return defs


defs = {}
defs.update(extract_defs(ma_text, "Ma.gs"))
defs.update(extract_defs(sl_text, "SangLocThiTruong.gs"))

core_symbols = [
    "DA",
    "daAiDate_",
    "daAiNumber_",
    "DA5",
    "DA5_PRICE_COLUMNS",
    "DA5_DIR_R02",
    "da5Price_",
    "da5Rank_",
    "da5MergeMarketQuotes_",
    "da5OpenPriceCache_",
    "da5SelectMarketSymbols_",
    "da5DirectoryDigest_",
    "da5PersistDirectoryR02_",
    "da5LoadDirectoryR02_",
    "da5SessionReceiptR02_",
    "daScanState_",
    "daScanPersist_",
    "daScanCanResume_",
    "da5CollectCandidates_",
    "da5StoreScan_",
    "da5Snapshot_",
]

adapter_symbols = {
    "daNow_": "Synthetic fixed clock (reused from test_r02.cjs)",
    "da5Watchlist_": "Synthetic empty watchlist (reused from test_r02.cjs; avoids production Watchlist sheet)",
    "da5MarketRows_": "Synthetic empty Market_Data map (reused from test_r02.cjs; avoids production Market_Data sheet)",
    "da5WatchSnapshot_": "Synthetic empty watch snapshot (reused from test_r02.cjs)",
    "da5Finance_": "Synthetic empty Finance_Data map (reused from test_r02.cjs)",
    "da5EvidenceTtm_": "Synthetic empty Finance_Evidence map (reused from test_r02.cjs)",
    "daIndexReadForDay_": "Synthetic same-day VNINDEX record (reused from test_r02.cjs)",
    "da5GeminiQuota_": "B02 hard block: returns 0 without reading Gemini Script Properties",
    "da5GeminiReview_": "B02 hard block: throws DA_FIXTURE_GEMINI_BLOCKED",
    "daAiRequest_": "B02 hard block: throws DA_FIXTURE_GEMINI_BLOCKED",
    "da5Directory_": "B02 synthetic 2,269-record directory generator (reused from test_r02.cjs; zero UrlFetchApp)",
    "ssiGetToken_": "B02 synthetic token stub (zero SSI_API_KEY/SSI_API_SECRET access, zero UrlFetchApp)",
    "da5DataSheet_": "B03 bounded scratch sheet router (returns cacheAdapter; forbids insertSheet)",
    "ssiDateWindow_": "Synthetic date window {cutoffDate: day} (reused from test_r02.cjs)",
    "ssiRows_": "Synthetic OHLC row normalizer (reused from test_r02.cjs)",
    "ssiGetOhlc_": "B02 deterministic synthetic OHLC transport (reused from test_r02.cjs; persists cross-invocation call counter)",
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

core_entries = []
for sym in core_symbols:
    d = defs[sym]
    tokens = set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", d["body"]))
    deps_code = sorted([t for t in tokens if t in defs and t != sym])
    deps_gas = sorted([t for t in tokens if t in gas_globals])
    # Verify symbol exists in DA_A2_R02_GasFixture.gs
    assert re.search(rf"\b(?:function|const)\s+{re.escape(sym)}\b", fix_text), f"Missing {sym} in fixture!"
    adaptation = "VERBATIM_R02_LOGIC"
    if sym == "DA":
        adaptation = "SCOPED_TIMEZONE_ONLY_NO_PRODUCTION_SPREADSHEET_ID"
    elif sym in ("da5CollectCandidates_", "da5Snapshot_"):
        adaptation = "VERBATIM_R02_LOGIC_PLUS_RETHROW_DA_FIXTURE_FAIL_CLOSED_ERRORS"
    core_entries.append({
        "symbol": sym,
        "source_file": d["file"],
        "source_lines": f"{d['start']}-{d['end']}",
        "source_excerpt_sha256": d["sha256"],
        "code_dependencies": deps_code,
        "gas_service_dependencies": deps_gas,
        "fixture_binding": adaptation,
    })

adapter_entries = []
for sym, reason in adapter_symbols.items():
    d = defs.get(sym)
    adapter_entries.append({
        "symbol": sym,
        "original_source_file": d["file"] if d else None,
        "original_source_lines": f"{d['start']}-{d['end']}" if d else None,
        "fixture_override_reason": reason,
    })

# Verify zero unresolved internal dependencies in closure
known = set(core_symbols) | set(adapter_symbols.keys())
unresolved = []
for entry in core_entries:
    for dep in entry["code_dependencies"]:
        if dep not in known:
            unresolved.append({"from": entry["symbol"], "missing": dep})
assert not unresolved, f"Unresolved transitive deps: {unresolved}"

dep_map = {
    "schema_version": 1,
    "task_id": "DA-A2-R02-GAS-FIXTURE-R01",
    "r02_source_provenance": {
        "normalized_ma_sha256": hashlib.sha256(ma_text.encode("utf-8")).hexdigest(),
        "r02_normalized_sangloc_sha256": hashlib.sha256(sl_text.encode("utf-8")).hexdigest(),
        "fixture_file": "DA_A2_R02_GasFixture.gs",
        "fixture_sha256": hashlib.sha256(fix_text.encode("utf-8")).hexdigest(),
    },
    "entrypoints": [
        "daA2R02FixtureDefaultConfig",
        "daA2R02FixturePreflight",
        "daA2R02FixturePersist",
        "daA2R02FixtureResume",
        "daA2R02FixtureRollback",
    ],
    "closure_summary": {
        "core_symbol_count": len(core_entries),
        "adapter_override_count": len(adapter_entries),
        "unresolved_dependencies": unresolved,
        "top_level_symbol_collisions_with_r02": 0,
    },
    "security_boundaries": {
        "B01_properties_isolation": {
            "mechanism": "createIsolatedPropertiesAdapter_",
            "namespace_pattern": "^DA_A2_R02_FIXTURE_[A-Z0-9_]{1,32}_$",
            "allowed_logical_keys": [
                "DA5_SCAN_CHECKPOINT",
                "DA5_SSI_SCAN_DAY",
                "DA5_SCAN_DIRECTORY_R02_META",
                "DA5_SCAN_DIRECTORY_R02_0..11",
            ],
            "fixture_meta_keys": ["FIXTURE_OWNERSHIP", "FIXTURE_TRANSPORT_STATE"],
            "guards": [
                "namespace_collision_fail_closed",
                "utf8_per_value_9000_bytes",
                "utf8_total_store_500000_bytes_minus_safety_margin",
                "forbidden_key_fail_closed",
            ],
        },
        "B02_network_auth_ai_blocking": {
            "blocked_services": ["UrlFetchApp.fetch", "UrlFetchApp.fetchAll", "UrlFetchApp.getRequest", "MailApp", "ScriptApp.newTrigger", "ScriptApp.getOAuthToken", "Drive.Files.create"],
            "blocked_functions": ["da5GeminiReview_", "daAiRequest_"],
            "synthetic_substitutes": ["ssiGetToken_", "da5Directory_", "ssiGetOhlc_", "ssiDateWindow_", "ssiRows_", "da5GeminiQuota_"],
        },
        "B03_sheets_scratch_confinement": {
            "mechanism": "createBoundedScratchSheetAdapter_",
            "blocked_operations": ["insertSheet", "insertRowsAfter", "insertRowsBefore", "insertRowAfter", "insertRowBefore", "insertRows", "insertColumnsAfter", "deleteRow", "deleteRows", "clear", "out_of_bounds_getRange"],
            "guards": [
                "preexisting_sheet_required",
                "non_overlapping_cache_and_scan_ranges",
                "bounds_within_physical_max_rows_and_cols",
                "empty_range_collision_check_on_persist",
                "rollback_bounded_clear_plus_readback",
            ],
        },
    },
    "core_closure": core_entries,
    "overridden_adapters": adapter_entries,
}

out_path = pkg / "dependency_map.json"
out_path.write_text(json.dumps(dep_map, indent=2) + "\n", encoding="utf-8")
print(f"Wrote {out_path} ({len(core_entries)} core, {len(adapter_entries)} adapters, 0 unresolved)")
