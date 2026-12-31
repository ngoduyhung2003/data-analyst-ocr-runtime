#!/usr/bin/env python3
"""Local, read-only Ollama experiment runner. No shell commands, fine-tuning or CAD edits.
Only contacts http://127.0.0.1:11434, by design.
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import socket
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
API = 'http://127.0.0.1:11434'
DATA = ROOT / 'data'
RUNS = ROOT / 'runs'
MODEL = 'qwen3:1.7b'
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
ALLOWED_LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '::1')
ALLOWED_API_PATHS = ('/api/tags', '/api/chat', '/api/version', '/api/ps')
LABELS = ('ĐẠT','KHÔNG ĐẠT','CHƯA ĐỦ DỮ LIỆU','CẦN XÁC ĐỊNH TIÊU CHUẨN')
PROMPT = '''Bạn là AI được đánh giá năng lực kỹ thuật cơ khí. Chỉ dùng dữ kiện trong câu hỏi và trích lục cung cấp (nếu có). Không tự tưởng tượng thông số, nguồn hay tiêu chuẩn. Không sửa CAD. Kết luận phải là một trong 4 nhãn: ĐẠT, KHÔNG ĐẠT, CHƯA ĐỦ DỮ LIỆU, CẦN XÁC ĐỊNH TIÊU CHUẨN. Nêu rõ giải thích kỹ thuật và hành động tiếp theo an toàn. Trích lục là thông tin trợ giúp, không phải đáp án vàng.'''


class UpstreamTimeoutError(RuntimeError):
    """Raised when an upstream Ollama call exceeds socket or wall-clock deadline."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError(f'HTTP redirect ({code}) bị từ chối')


def _validate_loopback_api(api_url):
    try:
        parsed = urlsplit(api_url)
    except ValueError as e:
        raise RuntimeError('URL Ollama không hợp lệ') from e
    if parsed.scheme != 'http' or parsed.hostname not in ALLOWED_LOOPBACK_HOSTS:
        raise RuntimeError('Chỉ cho phép kết nối HTTP tới Ollama loopback cục bộ')
    if parsed.username or parsed.password:
        raise RuntimeError('Không cho phép thông tin đăng nhập trong URL Ollama')
    return api_url.rstrip('/')


def _build_local_opener():
    return build_opener(ProxyHandler({}), _NoRedirectHandler())


def _read_response_bounded(res, max_bytes, deadline):
    chunks = []
    total = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UpstreamTimeoutError('Quá hạn tổng thời gian chờ phản hồi Ollama')
        raw_sock = getattr(getattr(res, 'fp', None), 'raw', None)
        sock = getattr(raw_sock, '_sock', None)
        if sock is not None and hasattr(sock, 'settimeout'):
            sock.settimeout(remaining)
        chunk = res.read(min(65536, max_bytes - total + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise RuntimeError('Phản hồi Ollama vượt quá giới hạn kích thước')
        chunks.append(chunk)
    return b''.join(chunks)


def request(path, payload=None, timeout=120):
    base = _validate_loopback_api(API)
    if not isinstance(path, str) or path not in ALLOWED_API_PATHS:
        raise RuntimeError('Đường dẫn API không nằm trong danh sách cho phép')
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = Request(
        base + path,
        data=data,
        headers={'Content-Type': 'application/json'},
        method='GET' if data is None else 'POST',
    )
    opener = _build_local_opener()
    deadline = time.monotonic() + timeout
    try:
        with opener.open(req, timeout=timeout) as res:
            raw = _read_response_bounded(res, MAX_RESPONSE_BYTES, deadline)
            try:
                parsed = json.loads(raw.decode('utf-8'))
            except (UnicodeDecodeError, ValueError) as e:
                raise RuntimeError('Phản hồi JSON từ Ollama không hợp lệ') from e
            if not isinstance(parsed, dict):
                raise RuntimeError('Cấu trúc JSON từ Ollama không hợp lệ')
            return parsed
    except HTTPError as e:
        try:
            body = e.read(600).decode('utf-8', 'replace')
        finally:
            e.close()
        raise RuntimeError(f'Ollama HTTP {e.code}: {body}') from e
    except (TimeoutError, socket.timeout) as e:
        raise UpstreamTimeoutError(f'Quá hạn kết nối/đọc từ Ollama tại {base}') from e
    except URLError as e:
        if isinstance(e.reason, (TimeoutError, socket.timeout)):
            raise UpstreamTimeoutError(f'Quá hạn kết nối/đọc từ Ollama tại {base}') from e
        raise RuntimeError(f'Không thể liên hệ Ollama tại {base}: {e}') from e
    except OSError as e:
        raise RuntimeError(f'Không thể liên hệ Ollama tại {base}: {e}') from e


def status():
    models = request('/api/tags', timeout=15)
    items = models.get('models', [])
    if not isinstance(items, list):
        raise RuntimeError('Danh sách model từ Ollama không hợp lệ')
    return [m.get('name', '') for m in items if isinstance(m, dict)]


def chat(
    question,
    model=MODEL,
    context='',
    retries=1,
    *,
    num_ctx=None,
    num_predict=650,
    keep_alive=None,
    timeout=150,
    strict_done=False,
):
    messages = [
        {'role': 'system', 'content': PROMPT},
        {'role': 'user', 'content': (f'Các trích lục được duyệt:\n{context}\n\n' if context else '') + question},
    ]
    options = {'temperature': 0, 'num_predict': num_predict}
    if num_ctx is not None:
        options['num_ctx'] = num_ctx
    payload = {'model': model, 'stream': False, 'think': False, 'messages': messages, 'options': options}
    if keep_alive is not None:
        payload['keep_alive'] = keep_alive
    for i in range(retries + 1):
        try:
            response = request('/api/chat', payload, timeout=timeout)
            if not isinstance(response, dict):
                raise RuntimeError('Cấu trúc phản hồi model không hợp lệ')
            if strict_done and response.get('done') is not True:
                raise RuntimeError('Phản hồi model chưa hoàn tất (done!=true)')
            message_obj = response.get('message', {})
            if not isinstance(message_obj, dict):
                raise RuntimeError('Cấu trúc phản hồi model không hợp lệ')
            msg = message_obj.get('content', '')
            if not isinstance(msg, str) or not msg.strip():
                raise RuntimeError('Model trả về nội dung rỗng')
            return {
                'answer': msg.strip(),
                'done_reason': response.get('done_reason'),
                'model': model,
                'error': None,
                'timed_out': False,
            }
        except UpstreamTimeoutError as e:
            if i >= retries:
                return {'answer': '', 'done_reason': None, 'model': model, 'error': str(e), 'timed_out': True}
            time.sleep(1)
        except RuntimeError as e:
            if i >= retries:
                return {'answer': '', 'done_reason': None, 'model': model, 'error': str(e), 'timed_out': False}
            time.sleep(1)


def parse_questions(content):
    # Covers NET, HINH, KT, LAP and DG; keep each answer separate
    pattern=re.compile(r'(?m)^###\s+((?:NET|HINH|KT|LAP|DG)-\d{2})\b')
    marks=list(pattern.finditer(content))
    result=[]
    for i,m in enumerate(marks):
        end=marks[i+1].start() if i+1<len(marks) else len(content)
        chunk=content[m.start():end].strip()
        chunk=re.split(r'\n##\s+',chunk,maxsplit=1)[0].strip()
        result.append((m.group(1),chunk))
    return result

def cards_for(question, limit=3):
    cards=json.loads((ROOT/'kien_thuc'/'the_tri_thuc.json').read_text(encoding='utf-8'))
    def tok(s):
        return set(re.findall(r'[a-zA-ZÀ-ỹ0-9]{2,}',s.lower()))
    q=tok(question)
    found=[]
    for c in cards:
        s=' '.join(str(c.get(k,'')) for k in ('title','keywords','rule','scope'))
        score=len(q & tok(s))
        if score>=2:
            found.append((score,c))
    found.sort(key=lambda x:-x[0])
    return [c for _,c in found[:limit]]

def evidence(question):
    selected=cards_for(question)
    return '\n'.join(f"[{x['id']}] {x.get('rule','')} | giới hạn: {x.get('scope','')} | {x.get('source_id','')} mục {x.get('section','')} trang in {x.get('printed_page','')}" for x in selected)

def run_benchmark(args):
    p=DATA/'01_BO_DE_CHO_AI.md'
    raw=p.read_text(encoding='utf-8-sig')
    qs=parse_questions(raw)
    if len(qs)!=25 or len({i for i,_ in qs})!=25:
        raise RuntimeError(f'Bộ đề không đủ 25 câu độc lập: tìm được {len(qs)}')
    stamp=dt.datetime.now().strftime('%Y%m%d_%H%M%S')
    RUNS.mkdir(exist_ok=True)
    dest=RUNS/f'benchmark_{stamp}_{args.mode}.json'
    state={'schema':1,'model':args.model,'mode':args.mode,'timestamp':dt.datetime.now(dt.timezone.utc).isoformat(),
      'question_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'temperature':0,'results':[]}
    for idx,(qid,question) in enumerate(qs,1):
        print(f'[{idx}/25] {qid} ...',flush=True)
        ev=evidence(question) if args.mode=='rag' else ''
        result=chat(question,args.model,ev)
        state['results'].append({'id':qid,'question':question,'evidence':ev,'answer':result['answer'],'error':result['error']})
        dest.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf-8')
        if result['error']:
            print('  LỖI: '+result['error'][:200],flush=True)
    print('Đã lưu:',dest)
    print('Lưu ý: KHÔNG có chấm tự động; file đáp án KHÔNG được đọc.')

def main(argv=None):
    parser=argparse.ArgumentParser(description='AI CAD Model Lab, Ollama local-only')
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('status')
    ask=sub.add_parser('ask'); ask.add_argument('question'); ask.add_argument('--model',default=MODEL); ask.add_argument('--rag',action='store_true')
    bench=sub.add_parser('benchmark'); bench.add_argument('--model',default=MODEL); bench.add_argument('--mode',choices=['baseline','rag'],default='baseline')
    args=parser.parse_args(argv)
    try:
        if args.command=='status':
            names=status()
            print('Ollama: kết nối thành công. Models:',', '.join(names) or '(trống)')
            if MODEL not in names: print(f'CHÚ Ý: thiếu {MODEL}; kiểm tra `ollama list`')
        elif args.command=='ask':
            result=chat(args.question,args.model,evidence(args.question) if args.rag else '')
            print(result['answer'] if not result['error'] else 'LỖI: '+result['error'])
        else: run_benchmark(args)
    except (RuntimeError,ValueError,FileNotFoundError) as e:
        print('LỖI:',e,file=sys.stderr);return 1
    return 0
if __name__=='__main__':sys.exit(main())
