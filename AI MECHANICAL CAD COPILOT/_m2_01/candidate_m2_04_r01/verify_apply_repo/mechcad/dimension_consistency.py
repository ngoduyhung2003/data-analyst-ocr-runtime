"""Offline candidate: geometry/witness/dimension consistency for reviewed DXF bindings.

Inspired by OmniCAD-Skill v1.3 dimensions.geometry_errors and units.py.
See reference/omnicad/LICENSE and PROVENANCE.md. No drawing writes or LLM calls.
Scope: model-space WCS XY LINE and CIRCLE, declared millimetres only.
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

import ezdxf

SCHEMA = "cad-dimension-consistency-pilot/0.1"


def _sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _positive(x):
    return type(x) in (int, float) and math.isfinite(x) and x > 0


def _xy(v):
    if len(v) != 3 or not all(math.isfinite(x) for x in v) or v[2] != 0:
        raise ValueError("not finite WCS XY")
    return (float(v[0]), float(v[1]))


def _normal(entity):
    return tuple(entity.dxf.get_default("extrusion")) == (0.0, 0.0, 1.0)


def _pair_matches(a, b, c, d, tol):
    return min(max(math.dist(a,c), math.dist(b,d)),
               max(math.dist(a,d), math.dist(b,c))) <= tol


def _audit_one(doc, dim, feature, expected, tol, out):
    issues = out["findings"]
    if dim is None or feature is None:
        issues.append("MISSING_MODELSPACE_HANDLE")
        return "UNVERIFIED"
    if dim.dxftype() != "DIMENSION" or not _normal(dim):
        issues.append("UNSUPPORTED_DIMENSION_OR_PLANE")
        return "UNVERIFIED"
    typ = dim.dimtype
    out["dimension_type"] = typ
    raw = dim.dxf.get_default("text")
    out["dimension_text_raw"] = raw
    if typ in (0, 1) and feature.dxftype() == "LINE":
        a, b = _xy(feature.dxf.start), _xy(feature.dxf.end)
        c, d = _xy(dim.dxf.defpoint2), _xy(dim.dxf.defpoint3)
        if not _positive(math.dist(a,b)) or math.dist(a,b) <= tol:
            issues.append("DEGENERATE_FEATURE")
            return "UNVERIFIED"
        actual = math.dist(a,b)
        witnesses_ok = _pair_matches(a,b,c,d,tol)
        if typ == 0:
            # Rotated dimensions measure a projection, not necessarily LINE length.
            angle = math.radians(dim.dxf.get_default("angle"))
            projection = abs((b[0]-a[0])*math.cos(angle)+(b[1]-a[1])*math.sin(angle))
            if abs(projection-actual) > tol:
                issues.append("PROJECTED_DIMENSION_NOT_FULL_LINE_LENGTH")
                return "UNVERIFIED"
    elif typ in (3,4) and feature.dxftype() == "CIRCLE" and _normal(feature):
        center = _xy(feature.dxf.center)
        radius = feature.dxf.radius
        if not _positive(radius) or radius <= tol:
            issues.append("DEGENERATE_FEATURE")
            return "UNVERIFIED"
        a, b = _xy(dim.dxf.defpoint), _xy(dim.dxf.defpoint4)
        if typ == 3:
            actual = 2*radius
            mid = ((a[0]+b[0])/2,(a[1]+b[1])/2)
            witnesses_ok = (math.dist(mid,center) <= tol and
                            abs(math.dist(a,center)-radius) <= tol and
                            abs(math.dist(b,center)-radius) <= tol)
        else:
            actual = radius
            witnesses_ok = math.dist(a,center) <= tol and abs(math.dist(b,center)-radius) <= tol
    else:
        issues.append("UNSUPPORTED_FEATURE_DIMENSION_PAIR")
        return "UNVERIFIED"
    measured = dim.get_measurement()  # native DXF witness measurement, not independent feature geometry
    if not _positive(actual) or not _positive(measured):
        issues.append("INVALID_MEASUREMENT")
        return "UNVERIFIED"
    out.update(feature_geometry_mm=actual, dimension_witness_mm=measured,
               witness_binding_matches=witnesses_ok, delta_design_mm=actual-expected,
               delta_dimension_mm=measured-actual)
    if not witnesses_ok:
        issues.append("WITNESS_FEATURE_MISMATCH")
    if abs(actual-expected) > tol:
        issues.append("GEOMETRY_DESIGN_MISMATCH")
    if abs(measured-actual) > tol:
        issues.append("DIMENSION_GEOMETRY_MISMATCH")
    if abs(measured-expected) > tol:
        issues.append("DIMENSION_DESIGN_MISMATCH")
    mismatch = bool(issues)
    if not doc.dimstyles.has_entry(dim.dxf.dimstyle):
        issues.append("MISSING_DIMSTYLE")
        return "FAIL_NUMERIC_SCOPE" if mismatch else "UNVERIFIED"
    style = dim.override()
    # Resolve entity override, then named style, then DXF attribute default.
    def effective(k):
        return style.get(k, style.dimstyle.dxf.get_default(k))
    effective_style = {k:effective(k) for k in
                       ("dimlfac","dimpost","dimalt","dimrnd","dimtol","dimlim","dimlunit")}
    out["effective_style"] = effective_style
    simple = (effective_style["dimlfac"] == 1 and effective_style["dimpost"] in ("", "<>") and
              all(effective_style[k] == 0 for k in ("dimalt","dimrnd","dimtol","dimlim")) and
              effective_style["dimlunit"] == 2)
    if not simple:
        issues.append("UNSUPPORTED_DISPLAY_STYLE")
    if raw not in ("", "<>"):
        issues.append("EXPLICIT_TEXT_OVERRIDE")
        if isinstance(raw,str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?",raw.strip()) and simple:
            value = float(raw)
            out["literal_override_mm"] = value if math.isfinite(value) else None
            if math.isfinite(value) and (abs(value-actual)>tol or abs(value-expected)>tol):
                issues.append("OVERRIDE_NUMERIC_MISMATCH")
                mismatch = True
        # A matching literal is still an override; do not attest automatic display.
        return "FAIL_NUMERIC_SCOPE" if mismatch else "UNVERIFIED"
    if mismatch:
        return "FAIL_NUMERIC_SCOPE"
    return "PASS_NUMERIC_SCOPE" if simple else "UNVERIFIED"


def audit(path, *, reviewed_sha256, bindings, numeric_tol_mm):
    """Read an unchanged DXF against caller-reviewed handle/expected-mm bindings.

    The hash binds the supplied review to the source bytes; it does not prove review
    authenticity. Numeric tolerance is a comparison epsilon, NOT manufacturing tolerance.
    PASS_NUMERIC_SCOPE does not verify rendered text, drawing completeness, GD&T, or part quality.
    Unsupported, ambiguous or unbound dimensions remain unverified.
    """
    path = Path(path)
    if path.suffix.lower() != ".dxf" or not path.is_file():
        raise ValueError("DXF file required")
    if not _positive(numeric_tol_mm):
        raise ValueError("explicit finite positive numeric comparison tolerance required")
    if not isinstance(reviewed_sha256,str) or not re.fullmatch(r"[a-fA-F0-9]{64}",reviewed_sha256):
        raise ValueError("reviewed source SHA-256 required")
    before = _sha(path)
    if reviewed_sha256.lower() != before:
        raise ValueError("reviewed source SHA-256 mismatch")
    if not isinstance(bindings,list) or not bindings:
        raise ValueError("nonempty reviewed bindings required")
    seen = set()
    for b in bindings:
        if not isinstance(b,dict) or set(b) != {"dimension_handle","feature_handle","expected_mm"}:
            raise ValueError("invalid binding schema")
        if any(not isinstance(b[k],str) or not re.fullmatch(r"[0-9A-Fa-f]+",b[k]) for k in ("dimension_handle","feature_handle")) or not _positive(b["expected_mm"]):
            raise ValueError("invalid binding values")
        key = b["dimension_handle"].upper()
        if key in seen:
            raise ValueError("duplicate dimension binding")
        seen.add(key)
    doc = ezdxf.readfile(path)
    model = {str(e.dxf.handle).upper():e for e in doc.modelspace()}
    dim_handles = {h for h,e in model.items() if e.dxftype()=="DIMENSION"}
    units_ok = doc.header.get("$INSUNITS",0) == 4
    results=[]
    for b in bindings:
        out = dict(b,findings=[],rendered_text_verified=False)
        if not units_ok:
            out["findings"].append("UNITS_NOT_DECLARED_MM")
            status="UNVERIFIED"
        else:
            try:
                status=_audit_one(doc,model.get(b["dimension_handle"].upper()),model.get(b["feature_handle"].upper()),b["expected_mm"],numeric_tol_mm,out)
            except (ValueError,TypeError,KeyError,AttributeError,ArithmeticError,ezdxf.DXFError) as exc:
                out["findings"].append("UNVERIFIED_INPUT_OR_MEASUREMENT:"+type(exc).__name__)
                status="UNVERIFIED"
        out["status"]=status
        results.append(out)
    after=_sha(path)
    if before != after:
        raise RuntimeError("DXF changed during audit; discard results")
    return {"schema":SCHEMA,"source_sha256_before":before,"source_sha256_after":after,
            "numeric_tol_mm":numeric_tol_mm,"insunits":doc.header.get("$INSUNITS",0),
            "results":results,"unmapped_modelspace_dimensions":sorted(dim_handles-seen),
            "drawing_acceptance":"NOT_ASSESSED","mode":"READ_ONLY"}
