"""Reuse R01 exact labelled-field checks without issuer-domain or OCR promotion."""
import sys, json, base64
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "legacy/verifier"))
from authority_verifier import compare_directories, unique_json, sha

def main():
    x=unique_json(sys.stdin.buffer.read(1_400_001))
    raw={k:base64.b64decode(x["raw"][k],validate=True) for k in ("hnx","vsdc")}
    if any(not 0<len(v)<=500000 for v in raw.values()): raise ValueError("SIZE")
    ss={k:{"sha256":sha(b)} for k,b in raw.items()}
    compare_directories(raw,ss,x["identity"])
    print(json.dumps({"matched":True,"source_pins":{k:ss[k]["sha256"] for k in ss}}))
if __name__=="__main__":
    try: main()
    except Exception: sys.exit(1)
