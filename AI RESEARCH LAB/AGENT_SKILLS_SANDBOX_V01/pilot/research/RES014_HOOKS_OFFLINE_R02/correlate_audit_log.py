"""Offline PreToolUse/PostToolUse audit log correlation verifier for RES-014 R02.

Standard library only. Reads JSONL audit entries and matches Pre/Post events
by pseudonymized toolCallIdHash. Detects unmatched Post, unmatched Pre,
duplicate events, and tool name mismatches.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any


def correlate_entries(entries: list[dict[str, Any]]) -> dict[str, Any]:
    pre_seen: dict[str, dict[str, Any]] = {}
    post_seen: dict[str, dict[str, Any]] = {}
    matched: list[str] = []
    unmatched_post: list[str] = []
    duplicate_events: list[dict[str, str]] = []
    tool_mismatches: list[dict[str, str]] = []

    for entry in entries:
        event = entry.get("hookEventName")
        id_hash = entry.get("toolCallIdHash")
        tool_name = entry.get("toolName")
        if not isinstance(id_hash, str) or id_hash == "missing":
            continue

        if event == "PreToolUse":
            if id_hash in pre_seen:
                duplicate_events.append({"hookEventName": "PreToolUse", "toolCallIdHash": id_hash})
            else:
                pre_seen[id_hash] = entry
        elif event == "PostToolUse":
            if id_hash in post_seen:
                duplicate_events.append({"hookEventName": "PostToolUse", "toolCallIdHash": id_hash})
                continue
            post_seen[id_hash] = entry
            if id_hash not in pre_seen:
                unmatched_post.append(id_hash)
            else:
                pre_tool = pre_seen[id_hash].get("toolName")
                if pre_tool != tool_name:
                    tool_mismatches.append(
                        {
                            "toolCallIdHash": id_hash,
                            "preToolName": str(pre_tool),
                            "postToolName": str(tool_name),
                        }
                    )
                else:
                    matched.append(id_hash)

    unmatched_pre = [
        id_hash
        for id_hash, pre_entry in pre_seen.items()
        if id_hash not in post_seen and pre_entry.get("decision") in ("allow", "force_ask")
    ]

    return {
        "matched": matched,
        "unmatchedPre": unmatched_pre,
        "unmatchedPost": unmatched_post,
        "duplicateEvents": duplicate_events,
        "toolMismatches": tool_mismatches,
    }


def correlate_jsonl_file(path: pathlib.Path) -> dict[str, Any]:
    entries = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return correlate_entries(entries)
