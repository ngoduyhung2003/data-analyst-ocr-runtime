"""Read the exact private historical archive, without exporting it into the deliverable."""
import hashlib, json, pathlib, re, sys, zipfile
PIN="e04bbf4c751137a84d4336c8993d14675a38e30a32c590baae7a372d572ec7fd"
def sha(b): return hashlib.sha256(b).hexdigest()
def main():
    source=pathlib.Path(sys.argv[1]); target=pathlib.Path(sys.argv[2])
    data=source.read_bytes()
    assert len(data)==6858739 and sha(data)==PIN, "HISTORICAL_ARCHIVE_PIN"
    with zipfile.ZipFile(source) as z:
        names=z.namelist()
        assert len(names)==19 and len(set(names))==len(names) and z.testzip() is None, "ZIP_INTEGRITY"
        items={}
        for line in z.read("SHA256SUMS.txt").decode("utf-8").splitlines():
            m=re.fullmatch(r"([a-f0-9]{64})  (plan\.json|checkpoint\.json|chunk-[0-9]+\.bin)",line)
            assert m and m[2] not in items and sha(z.read(m[2]))==m[1], "MANIFEST_INTEGRITY"
            items[m[2]]=m[1]
        assert set(items)==set(names)-{"SHA256SUMS.txt"} and len(items)==18
        s=json.loads(z.read("checkpoint.json"))
        assert s["schema"]=="HNX_RANGE_CHECKPOINT_R01" and s["state"]=="ASSEMBLED_ENVELOPE_PASS" and s["rejected"] is None
        assert s["assembly"]["size"]==s["total"] and s["nextOffset"]==s["total"] and s["assembly"]["envelope"]=="PASS"
        assert len(s["records"])==16
        expected={"plan.json","checkpoint.json"}|{f"chunk-{j*s['chunkSize']}.bin" for j in range(len(s["records"]))}
        assert set(items)==expected
        for n in items:
            (target/n).write_bytes(z.read(n))
        print(json.dumps({"archiveSha256":PIN,"manifestMatched":len(items),"crc":"PASS"}))
if __name__=="__main__": main()
