import datetime, json, os
from pathlib import Path

receipt = Path(r"D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\native_activation_probe_r01\probe_receipt.json")
fd = os.open(str(receipt), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
try:
    payload = {
        "attempt_id": "a5158530-cb80-48b1-a07f-18bacdca7406",
        "utc_timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pid": os.getpid(),
        "ppid": os.getppid(),
    }
    os.write(fd, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))
finally:
    os.close(fd)
