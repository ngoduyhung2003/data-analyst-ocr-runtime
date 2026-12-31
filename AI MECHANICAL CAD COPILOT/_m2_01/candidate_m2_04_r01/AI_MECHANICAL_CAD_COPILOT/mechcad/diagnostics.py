"""One-click, non-destructive environment diagnostic with a shareable report."""
from __future__ import annotations

import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .ollama_lab import status

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'reports' / 'diagnostics'


def _command(argv: list[str], *, timeout: int = 45) -> dict:
    try:
        done = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True,
                              encoding='utf-8', errors='replace', timeout=timeout,
                              shell=False)
        return {'returncode': done.returncode, 'stdout': done.stdout[-12000:], 'stderr': done.stderr[-18000:]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'returncode': None, 'stdout': '', 'stderr': str(exc)}


def collect() -> dict:
    tests = _command([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'])
    try:
        models = status()
        ollama = {'reachable': True, 'models': models}
    except RuntimeError as exc:
        ollama = {'reachable': False, 'error_type': type(exc).__name__}
    gpu = _command(['nvidia-smi', '--query-gpu=name,memory.total,driver_version', '--format=csv,noheader'], timeout=8)
    return {
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'python_version': sys.version.split()[0],
        'os_name': platform.system(),
        'tests_passed': tests['returncode'] == 0,
        'test_details': tests['stderr'],
        'ollama': ollama,
        'nvidia_gpu': gpu['stdout'].strip() if gpu['returncode'] == 0 else 'not detected / nvidia-smi unavailable',
        'notice': 'No CAD files, model weights or system settings were changed.',
    }


def main() -> int:
    data = collect()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / 'latest.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    md = [
        '# AI Mechanical CAD Copilot — Báo cáo chẩn đoán', '',
        f"- Python: `{data['python_version']}` | Hệ điều hành: `{data['os_name']}`",
        f"- Kiểm thử hồi quy: **{'ĐẠT' if data['tests_passed'] else 'CHƯA ĐẠT'}**",
        f"- Ollama: **{'KẾT NỐI ĐƯỢC' if data['ollama']['reachable'] else 'CHƯA KẾT NỐI'}**",
        f"- Models: {', '.join(data['ollama'].get('models', [])) if data['ollama']['reachable'] else 'chưa xác định'}",
        f"- GPU NVIDIA: {data['nvidia_gpu']}",
        '', '## Nhật ký kiểm thử', '```', data['test_details'].rstrip(), '```', '',
        'Lưu ý: Ollama offline không làm bộ đọc DXF hoặc các kiểm thử mock trở thành lỗi.',
        'Không cài, tải, đổi mô hình hoặc fine-tune trong lệnh này.',
    ]
    (OUTPUT / 'latest.md').write_text('\n'.join(md) + '\n', encoding='utf-8')
    print('Hoàn tất chẩn đoán. Tệp:', OUTPUT / 'latest.md')
    print('Tests:', 'PASS' if data['tests_passed'] else 'FAIL', '| Ollama:', data['ollama']['reachable'])
    return 0 if data['tests_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
