"""Model Routing Policy. Logical names only; no model-ID/API mapping is assumed.

Every model entry ships with ``agentapi_model: null`` and ``verified: false``.
An unverified entry is NEVER passed to agentapi (no --model flag is emitted).
"""
import json
from dataclasses import dataclass
from pathlib import Path

from .protocol import ProtocolError
from .validator import FORBIDDEN_MODEL_TERMS

DOCUMENTED_TIERS = ("flash_lite", "flash", "pro")  # from agentapi --help


@dataclass(frozen=True)
class RoutingDecision:
    logical_model: str
    agentapi_model: object  # str or None
    verified: bool
    reason: str
    preference_honored: bool


class RoutingPolicy:
    def __init__(self, data):
        self.data = data
        self.models = data["models"]
        self.routes = data["routes"]
        for name, m in self.models.items():
            if any(t in name.casefold() for t in FORBIDDEN_MODEL_TERMS):
                raise ValueError("forbidden model in policy: " + name)
            if m.get("verified") and not m.get("agentapi_model"):
                raise ValueError("verified model needs agentapi_model: " + name)
        for t, r in self.routes.items():
            for n in [r["default"], *r["allowed_overrides"]]:
                if n not in self.models:
                    raise ValueError("route %s references unknown model %s" % (t, n))

    @classmethod
    def load(cls, path):
        with open(Path(path), "r", encoding="utf-8") as fh:
            return cls(json.load(fh))

    def decide(self, task_type, preference):
        route = self.routes.get(task_type)
        if route is None:
            raise ProtocolError("task_type_unknown")
        chosen, honored, reason = route["default"], False, "policy_default"
        if preference:
            if any(t in preference.casefold() for t in FORBIDDEN_MODEL_TERMS):
                raise ProtocolError("model_pref_forbidden")
            by_fold = {n.casefold(): n for n in self.models}
            pref = by_fold.get(preference.casefold())
            if pref == route["default"]:
                honored, reason = True, "preference_equals_default"
            elif pref and pref in route["allowed_overrides"]:
                chosen, honored, reason = pref, True, "preference_override_allowed"
            else:
                reason = "preference_ignored_not_allowed_for_task_type"
        m = self.models[chosen]
        arg = m.get("agentapi_model") if m.get("verified") else None
        return RoutingDecision(chosen, arg, bool(m.get("verified")), reason, honored)
