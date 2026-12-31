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
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
API = 'http://127.0.0.1:11434'
DATA = ROOT / 'data'
RUNS = ROOT / 'runs'
MODEL = 'qwen3:1.7b'
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_HEADER_BYTES = 65536
MAX_ERROR_BODY_BYTES = 600
MAX_ERROR_WIRE_BYTES = 65536
MAX_CHUNK_LINE_BYTES = 1024
MAX_TRAILER_BYTES = 8192
MAX_CHUNK_METADATA_BYTES = 65536
MAX_CHUNKS = 65536
MAX_CONTENT_LENGTH_DIGITS = 10
ALLOWED_LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '::1')
ALLOWED_API_PATHS = ('/api/tags', '/api/chat', '/api/version', '/api/ps')
_STATUS_LINE_RE = re.compile(r'^HTTP/1\.[01] ([1-5][0-9]{2})(?: [\t\x20-\x7e]*)?$')
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_HEADER_VALUE_BAD_RE = re.compile(r'[\x00-\x08\x0a-\x1f\x7f]')
_CHUNK_SIZE_RE = re.compile(rb'^[0-9A-Fa-f]{1,16}$')
LABELS = ('ĐẠT','KHÔNG ĐẠT','CHƯA ĐỦ DỮ LIỆU','CẦN XÁC ĐỊNH TIÊU CHUẨN')
PROMPT = '''Bạn là AI được đánh giá năng lực kỹ thuật cơ khí. Chỉ dùng dữ kiện trong câu hỏi và trích lục cung cấp (nếu có). Không tự tưởng tượng thông số, nguồn hay tiêu chuẩn. Không sửa CAD. Kết luận phải là một trong 4 nhãn: ĐẠT, KHÔNG ĐẠT, CHƯA ĐỦ DỮ LIỆU, CẦN XÁC ĐỊNH TIÊU CHUẨN. Nêu rõ giải thích kỹ thuật và hành động tiếp theo an toàn. Trích lục là thông tin trợ giúp, không phải đáp án vàng.'''


class UpstreamTimeoutError(RuntimeError):
    """Raised when an upstream Ollama call exceeds hard monotonic wall-clock deadline."""


class UpstreamNotDispatchedError(RuntimeError):
    """Raised only when there is positive proof zero request bytes were sent upstream."""


class UpstreamHTTPError(RuntimeError):
    """Raised when Ollama returns an HTTP 4xx/5xx response after dispatch.

    HTTP transaction completion is NOT proof of runner termination.
    """

    def __init__(self, status_code, message, *, framing_verified=True, total_bytes_read=0, retained_bytes=0):
        super().__init__(message)
        self.status_code = status_code
        self.framing_verified = bool(framing_verified)
        self.total_bytes_read = int(total_bytes_read)
        self.retained_bytes = int(retained_bytes)


class UpstreamUnknownCompletionError(RuntimeError):
    """Raised when a request may have been dispatched upstream and completion could not be verified."""


class UpstreamProtocolError(UpstreamUnknownCompletionError):
    """Raised when an upstream HTTP response violates framing, status, header, or strict JSON rules."""


class _ChunkErrorWithState(Exception):
    """Internal wrapper preserving partial wire/retained accounting when chunked error framing fails."""

    def __init__(self, message, total_bytes_read, retained_preview):
        super().__init__(message)
        self.total_bytes_read = total_bytes_read
        self.retained_preview = retained_preview


def _no_duplicate_keys(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError('Duplicate JSON key')
        obj[k] = v
    return obj


def _reject_json_constant(val):
    raise ValueError(f'Unsupported JSON constant: {val}')


def _parse_strict_json_object(body_bytes):
    if body_bytes.startswith(b'\xef\xbb\xbf'):
        raise UpstreamProtocolError('Phản hồi JSON từ Ollama chứa UTF-8 BOM không hợp lệ')
    try:
        text = body_bytes.decode('utf-8')
        parsed = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, ValueError) as e:
        raise UpstreamProtocolError('Phản hồi JSON từ Ollama không hợp lệ') from e
    if not isinstance(parsed, dict):
        raise UpstreamProtocolError('Cấu trúc JSON từ Ollama không hợp lệ')
    return parsed


def _validate_loopback_api(api_url):
    try:
        parsed = urlsplit(api_url)
        port = parsed.port or 80
    except ValueError as e:
        raise UpstreamNotDispatchedError('URL Ollama không hợp lệ') from e
    if parsed.scheme != 'http' or parsed.hostname not in ALLOWED_LOOPBACK_HOSTS:
        raise UpstreamNotDispatchedError('Chỉ cho phép kết nối HTTP tới Ollama loopback cục bộ')
    if parsed.username or parsed.password:
        raise UpstreamNotDispatchedError('Không cho phép thông tin đăng nhập trong URL Ollama')
    return parsed.hostname, port, api_url.rstrip('/')


def _remaining(deadline, base):
    rem = deadline - time.monotonic()
    if rem <= 0:
        raise UpstreamTimeoutError(f'Quá hạn tổng thời gian chờ phản hồi Ollama tại {base}')
    return rem


def _recv_deadline(sock, max_chunk, deadline, base):
    rem = _remaining(deadline, base)
    sock.settimeout(rem)
    try:
        chunk = sock.recv(max_chunk)
    except (TimeoutError, socket.timeout) as e:
        raise UpstreamTimeoutError(f'Quá hạn đọc từ Ollama tại {base}') from e
    if time.monotonic() > deadline:
        raise UpstreamTimeoutError(f'Quá hạn tổng thời gian chờ phản hồi Ollama tại {base}')
    return chunk


def _send_all_deadline(sock, data, deadline, base, send_started_flag=None):
    view = memoryview(data)
    sent = 0
    while sent < len(view):
        rem = _remaining(deadline, base)
        sock.settimeout(rem)
        if send_started_flag is not None:
            send_started_flag[0] = True
        try:
            n = sock.send(view[sent:])
        except (TimeoutError, socket.timeout) as e:
            raise UpstreamTimeoutError(f'Quá hạn gửi yêu cầu tới Ollama tại {base}') from e
        if n <= 0:
            raise UpstreamUnknownCompletionError(f'Kết nối tới Ollama tại {base} bị đóng khi đang gửi')
        sent += n


def _parse_header_line(line):
    if '\r' in line or '\n' in line or ':' not in line:
        raise UpstreamProtocolError('Header phản hồi từ Ollama không hợp lệ')
    name, value = line.split(':', 1)
    if not name or not _HEADER_NAME_RE.fullmatch(name):
        raise UpstreamProtocolError('Tên header phản hồi từ Ollama không hợp lệ')
    if _HEADER_VALUE_BAD_RE.search(value):
        raise UpstreamProtocolError('Giá trị header phản hồi từ Ollama không hợp lệ')
    return name.lower(), value.strip(' \t')


def _decode_chunked_deadline(
    sock,
    initial_buf,
    *,
    max_body_bytes,
    retain_cap,
    max_wire_bytes,
    header_wire_bytes,
    deadline,
    base,
    is_error=False,
):
    buf = bytearray(initial_buf)
    retained = bytearray()
    decoded_total = 0
    chunk_count = 0
    metadata_bytes = 0
    wire_received = header_wire_bytes + len(initial_buf)
    wire_consumed = header_wire_bytes

    def fail_chunk(msg):
        if is_error:
            raise _ChunkErrorWithState(msg, wire_received, bytes(retained))
        raise UpstreamProtocolError(msg)

    def recv_more(want=4096):
        nonlocal wire_received
        if max_wire_bytes is not None:
            rem_wire = max_wire_bytes - wire_received
            if rem_wire <= 0:
                fail_chunk('Phản hồi chunked từ Ollama vượt quá giới hạn wire budget')
            want = min(want, rem_wire)
        chunk = _recv_deadline(sock, want, deadline, base)
        wire_received += len(chunk)
        return chunk

    def ensure_line(limit=MAX_CHUNK_LINE_BYTES):
        nonlocal metadata_bytes, wire_consumed
        while True:
            idx = buf.find(b'\r\n')
            if idx != -1:
                if idx > limit:
                    fail_chunk('Chunk metadata từ Ollama vượt quá giới hạn')
                line_wire = idx + 2
                if max_wire_bytes is not None and wire_consumed + line_wire > max_wire_bytes:
                    fail_chunk('Phản hồi chunked từ Ollama vượt quá giới hạn wire budget')
                line = bytes(buf[:idx])
                del buf[:line_wire]
                wire_consumed += line_wire
                metadata_bytes += line_wire
                if metadata_bytes > MAX_CHUNK_METADATA_BYTES:
                    fail_chunk('Chunk metadata tích lũy từ Ollama vượt quá giới hạn')
                if b'\r' in line or b'\n' in line:
                    fail_chunk('Chunk metadata từ Ollama chứa ký tự xuống dòng không hợp lệ')
                return line
            if len(buf) > limit:
                fail_chunk('Chunk metadata từ Ollama vượt quá giới hạn')
            chunk = recv_more(4096)
            if not chunk:
                fail_chunk('Phản hồi chunked từ Ollama kết thúc sớm')
            buf.extend(chunk)

    while True:
        raw_line = ensure_line(MAX_CHUNK_LINE_BYTES)
        if b';' in raw_line:
            size_part = raw_line.split(b';', 1)[0].rstrip(b' \t')
        else:
            size_part = raw_line
        if not _CHUNK_SIZE_RE.fullmatch(size_part):
            fail_chunk('Kích thước chunk từ Ollama không hợp lệ')
        chunk_size = int(size_part, 16)
        if chunk_size == 0:
            trailer_bytes = 0
            while True:
                tline = ensure_line(MAX_CHUNK_LINE_BYTES)
                if tline == b'':
                    break
                trailer_bytes += len(tline) + 2
                if trailer_bytes > MAX_TRAILER_BYTES:
                    fail_chunk('Chunk trailer từ Ollama vượt quá giới hạn')
                try:
                    _parse_header_line(tline.decode('iso-8859-1'))
                except UpstreamProtocolError as e:
                    fail_chunk(str(e))
            if buf:
                fail_chunk('Phản hồi chunked từ Ollama có dữ liệu thừa sau phần kết thúc')
            break
        chunk_count += 1
        if chunk_count > MAX_CHUNKS:
            fail_chunk('Số lượng chunk từ Ollama vượt quá giới hạn')
        if max_body_bytes is not None and decoded_total + chunk_size > max_body_bytes:
            fail_chunk('Phản hồi Ollama vượt quá giới hạn kích thước')
        need = chunk_size + 2
        if max_wire_bytes is not None and wire_consumed + need > max_wire_bytes:
            fail_chunk('Phản hồi chunked từ Ollama vượt quá giới hạn wire budget')
        while len(buf) < need:
            chunk = recv_more(min(4096, need - len(buf)))
            if not chunk:
                fail_chunk('Phản hồi chunked từ Ollama bị cắt ngắn')
            buf.extend(chunk)
        if bytes(buf[chunk_size:need]) != b'\r\n':
            fail_chunk('Chunk terminator từ Ollama không hợp lệ')
        wire_consumed += need
        metadata_bytes += 2
        if metadata_bytes > MAX_CHUNK_METADATA_BYTES:
            fail_chunk('Chunk metadata tích lũy từ Ollama vượt quá giới hạn')
        decoded_total += chunk_size
        remaining_retain = retain_cap - len(retained)
        if remaining_retain > 0:
            retained.extend(buf[:min(chunk_size, remaining_retain)])
        del buf[:need]
    return bytes(retained), wire_consumed, decoded_total


def request(path, payload=None, timeout=120):
    host, port, base = _validate_loopback_api(API)
    if not isinstance(path, str) or path not in ALLOWED_API_PATHS:
        raise UpstreamNotDispatchedError('Đường dẫn API không nằm trong danh sách cho phép')
    if timeout <= 0:
        raise UpstreamTimeoutError(f'Timeout không hợp lệ cho Ollama tại {base}')

    data = b'' if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
    method = 'GET' if payload is None else 'POST'
    host_hdr = f'{host}:{port}' if ':' not in host else f'[{host}]:{port}'
    req_lines = [
        f'{method} {path} HTTP/1.1',
        f'Host: {host_hdr}',
        'Content-Type: application/json',
        'Connection: close',
    ]
    if payload is not None:
        req_lines.append(f'Content-Length: {len(data)}')
    raw_req = ('\r\n'.join(req_lines) + '\r\n\r\n').encode('ascii') + data

    deadline = time.monotonic() + timeout
    sock = None
    send_started = [False]
    try:
        try:
            sock = socket.create_connection((host, port), timeout=_remaining(deadline, base))
        except (TimeoutError, socket.timeout) as e:
            raise UpstreamTimeoutError(f'Quá hạn kết nối tới Ollama tại {base}') from e
        except OSError as e:
            raise UpstreamNotDispatchedError(f'Không thể liên hệ Ollama tại {base}: {e}') from e

        _send_all_deadline(sock, raw_req, deadline, base, send_started)

        # Read status line and headers with unbuffered recv + hard monotonic deadline
        buf = bytearray()
        header_end = -1
        while header_end == -1:
            chunk = _recv_deadline(sock, 4096, deadline, base)
            if not chunk:
                raise UpstreamProtocolError(f'Ollama tại {base} đóng kết nối trước khi gửi headers')
            buf.extend(chunk)
            header_end = buf.find(b'\r\n\r\n')
            if (header_end == -1 and len(buf) > MAX_HEADER_BYTES) or (header_end != -1 and header_end > MAX_HEADER_BYTES):
                raise UpstreamProtocolError('Headers phản hồi từ Ollama vượt quá giới hạn')

        header_wire_bytes = header_end + 4
        raw_headers = bytes(buf[:header_end]).decode('iso-8859-1')
        rest = bytes(buf[header_wire_bytes:])
        header_lines = raw_headers.split('\r\n')
        status_match = _STATUS_LINE_RE.fullmatch(header_lines[0])
        if not status_match:
            raise UpstreamProtocolError('Status line từ Ollama không hợp lệ')
        status_code = int(status_match.group(1))

        if status_code in (301, 302, 303, 307, 308):
            raise UpstreamProtocolError(f'HTTP redirect ({status_code}) bị từ chối')

        is_error = 400 <= status_code <= 599
        if not is_error and status_code != 200:
            raise UpstreamProtocolError(f'HTTP status không được hỗ trợ từ Ollama: {status_code}')

        headers_multi = {}
        for line in header_lines[1:]:
            k, v = _parse_header_line(line)
            headers_multi.setdefault(k, []).append(v)

        te_values = headers_multi.get('transfer-encoding', [])
        cl_values = headers_multi.get('content-length', [])
        if te_values and cl_values:
            raise UpstreamProtocolError('Phản hồi từ Ollama chứa đồng thời Transfer-Encoding và Content-Length')
        if len(cl_values) > 1:
            raise UpstreamProtocolError('Content-Length trùng lặp hoặc mâu thuẫn từ Ollama')

        if te_values:
            codings = [tok.strip(' \t').lower() for val in te_values for tok in val.split(',')]
            if codings != ['chunked']:
                raise UpstreamProtocolError('Transfer-Encoding từ Ollama không được hỗ trợ')
            if is_error:
                if header_wire_bytes > MAX_ERROR_WIRE_BYTES:
                    raise UpstreamHTTPError(
                        status_code,
                        f'Ollama HTTP {status_code}: (headers vượt giới hạn wire budget)',
                        framing_verified=False,
                        total_bytes_read=len(buf),
                        retained_bytes=0,
                    )
                try:
                    preview, total_wire, _ = _decode_chunked_deadline(
                        sock,
                        rest,
                        max_body_bytes=None,
                        retain_cap=MAX_ERROR_BODY_BYTES,
                        max_wire_bytes=MAX_ERROR_WIRE_BYTES,
                        header_wire_bytes=header_wire_bytes,
                        deadline=deadline,
                        base=base,
                        is_error=True,
                    )
                except _ChunkErrorWithState as ce:
                    err_text = ce.retained_preview.decode('utf-8', 'replace')
                    raise UpstreamHTTPError(
                        status_code,
                        f'Ollama HTTP {status_code}: {err_text}',
                        framing_verified=False,
                        total_bytes_read=ce.total_bytes_read,
                        retained_bytes=len(ce.retained_preview),
                    ) from None
                err_text = preview.decode('utf-8', 'replace')
                raise UpstreamHTTPError(
                    status_code,
                    f'Ollama HTTP {status_code}: {err_text}',
                    framing_verified=True,
                    total_bytes_read=total_wire,
                    retained_bytes=len(preview),
                )
            body_bytes, _, _ = _decode_chunked_deadline(
                sock,
                rest,
                max_body_bytes=MAX_RESPONSE_BYTES,
                retain_cap=MAX_RESPONSE_BYTES,
                max_wire_bytes=None,
                header_wire_bytes=header_wire_bytes,
                deadline=deadline,
                base=base,
                is_error=False,
            )
        elif cl_values:
            cl_str = cl_values[0]
            if (
                not cl_str
                or not cl_str.isascii()
                or not cl_str.isdigit()
                or len(cl_str) > MAX_CONTENT_LENGTH_DIGITS
            ):
                raise UpstreamProtocolError('Content-Length phản hồi từ Ollama không hợp lệ')
            cl = int(cl_str)
            if is_error:
                if header_wire_bytes + cl > MAX_ERROR_WIRE_BYTES:
                    preview = rest[:min(len(rest), cl, MAX_ERROR_BODY_BYTES)]
                    err_text = preview.decode('utf-8', 'replace')
                    raise UpstreamHTTPError(
                        status_code,
                        f'Ollama HTTP {status_code}: {err_text}',
                        framing_verified=False,
                        total_bytes_read=len(buf),
                        retained_bytes=len(preview),
                    )
                if len(rest) > cl:
                    preview = rest[:min(cl, MAX_ERROR_BODY_BYTES)]
                    err_text = preview.decode('utf-8', 'replace')
                    raise UpstreamHTTPError(
                        status_code,
                        f'Ollama HTTP {status_code}: {err_text}',
                        framing_verified=False,
                        total_bytes_read=len(buf),
                        retained_bytes=len(preview),
                    )
                retained = bytearray(rest[:min(len(rest), MAX_ERROR_BODY_BYTES)])
                received = len(rest)
                while received < cl:
                    chunk = _recv_deadline(sock, min(4096, cl - received), deadline, base)
                    if not chunk:
                        break
                    received += len(chunk)
                    rem_cap = MAX_ERROR_BODY_BYTES - len(retained)
                    if rem_cap > 0:
                        retained.extend(chunk[:rem_cap])
                framing_ok = (received == cl)
                err_text = bytes(retained).decode('utf-8', 'replace')
                raise UpstreamHTTPError(
                    status_code,
                    f'Ollama HTTP {status_code}: {err_text}',
                    framing_verified=framing_ok,
                    total_bytes_read=header_wire_bytes + received,
                    retained_bytes=len(retained),
                )
            if cl > MAX_RESPONSE_BYTES:
                raise UpstreamProtocolError('Phản hồi Ollama vượt quá giới hạn kích thước')
            if len(rest) > cl:
                raise UpstreamProtocolError('Phản hồi từ Ollama vượt quá Content-Length khai báo')
            body_buf = bytearray(rest)
            while len(body_buf) < cl:
                chunk = _recv_deadline(sock, min(4096, cl - len(body_buf)), deadline, base)
                if not chunk:
                    break
                body_buf.extend(chunk)
            if len(body_buf) < cl:
                raise UpstreamProtocolError('Phản hồi từ Ollama bị cắt ngắn trước Content-Length')
            body_bytes = bytes(body_buf[:cl])
        else:
            if is_error:
                # Close-delimited HTTP error: reject/mark unverified without waiting for EOF.
                preview = rest[:MAX_ERROR_BODY_BYTES]
                err_text = preview.decode('utf-8', 'replace')
                raise UpstreamHTTPError(
                    status_code,
                    f'Ollama HTTP {status_code}: {err_text}',
                    framing_verified=False,
                    total_bytes_read=len(buf),
                    retained_bytes=len(preview),
                )
            raise UpstreamProtocolError('Phản hồi HTTP 200 từ Ollama thiếu Content-Length và Transfer-Encoding hợp lệ')

        return _parse_strict_json_object(body_bytes)
    except (UpstreamTimeoutError, UpstreamNotDispatchedError, UpstreamHTTPError, UpstreamUnknownCompletionError):
        raise
    except OSError as e:
        if send_started[0]:
            raise UpstreamUnknownCompletionError(f'Không thể xác minh hoàn tất phản hồi từ Ollama tại {base}: {e}') from e
        raise UpstreamNotDispatchedError(f'Không thể liên hệ Ollama tại {base}: {e}') from e
    except RuntimeError as e:
        if send_started[0]:
            raise UpstreamUnknownCompletionError(str(e)) from e
        raise
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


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
    effective_retries = 0 if strict_done else max(0, int(retries))
    for i in range(effective_retries + 1):
        try:
            response = request('/api/chat', payload, timeout=timeout)
            if not isinstance(response, dict):
                raise UpstreamUnknownCompletionError('Cấu trúc phản hồi model không hợp lệ')
            done_val = response.get('done')
            done_is_true = (type(done_val) is bool and done_val is True)
            if strict_done and not done_is_true:
                raise UpstreamUnknownCompletionError('Phản hồi model chưa hoàn tất (done!=true)')
            message_obj = response.get('message')
            if not isinstance(message_obj, dict):
                if done_is_true:
                    return {
                        'answer': '',
                        'done_reason': response.get('done_reason'),
                        'model': model,
                        'error': 'Cấu trúc phản hồi model không hợp lệ',
                        'timed_out': False,
                        'completion_state': 'completed_unusable',
                    }
                raise UpstreamUnknownCompletionError('Cấu trúc phản hồi model không hợp lệ')
            msg = message_obj.get('content', '')
            if not isinstance(msg, str) or not msg.strip():
                if done_is_true:
                    return {
                        'answer': '',
                        'done_reason': response.get('done_reason'),
                        'model': model,
                        'error': 'Model trả về nội dung rỗng',
                        'timed_out': False,
                        'completion_state': 'completed_unusable',
                    }
                raise RuntimeError('Model trả về nội dung rỗng')
            return {
                'answer': msg.strip(),
                'done_reason': response.get('done_reason'),
                'model': model,
                'error': None,
                'timed_out': False,
                'completion_state': 'completed' if done_is_true else 'legacy_completed',
            }
        except UpstreamTimeoutError as e:
            if strict_done or i >= effective_retries:
                return {
                    'answer': '',
                    'done_reason': None,
                    'model': model,
                    'error': str(e),
                    'timed_out': True,
                    'completion_state': 'timed_out',
                }
            time.sleep(1)
        except UpstreamNotDispatchedError as e:
            if strict_done or i >= effective_retries:
                return {
                    'answer': '',
                    'done_reason': None,
                    'model': model,
                    'error': str(e),
                    'timed_out': False,
                    'completion_state': 'not_dispatched',
                }
            time.sleep(1)
        except UpstreamHTTPError as e:
            if strict_done or i >= effective_retries:
                return {
                    'answer': '',
                    'done_reason': None,
                    'model': model,
                    'error': str(e),
                    'timed_out': False,
                    'completion_state': 'http_error' if e.framing_verified else 'unknown',
                }
            time.sleep(1)
        except UpstreamUnknownCompletionError as e:
            if strict_done or i >= effective_retries:
                return {
                    'answer': '',
                    'done_reason': None,
                    'model': model,
                    'error': str(e),
                    'timed_out': False,
                    'completion_state': 'unknown',
                }
            time.sleep(1)
        except Exception as e:
            if strict_done or i >= effective_retries:
                return {
                    'answer': '',
                    'done_reason': None,
                    'model': model,
                    'error': str(e),
                    'timed_out': False,
                    'completion_state': 'unknown',
                }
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
    from .knowledge_retrieval import retrieve_cards
    cards=json.loads((ROOT/'kien_thuc'/'the_tri_thuc.json').read_text(encoding='utf-8'))
    return retrieve_cards(question, cards, limit=limit)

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
