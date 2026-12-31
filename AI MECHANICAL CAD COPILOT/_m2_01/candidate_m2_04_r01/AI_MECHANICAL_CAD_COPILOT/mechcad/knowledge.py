#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M1: the tri thuc da doi chieu, RAG local voi Ollama, khong huan luyen mo hinh.
- Python standard library only; no remote requests, localhost Ollama optional.
- Source cards were curated from original scanned PDFs, NOT OCR-transcribed.
- NEVER writes or alters DXF/PDF files.
"""
from __future__ import annotations

import argparse
import time
from decimal import Decimal
import json
import math
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CARDS = ROOT / "kien_thuc" / "the_tri_thuc.json"
SOURCES = ROOT / "kien_thuc" / "nguon_sach.json"
REPORT = ROOT / "BAO_CAO_M1_AUTO.md"
BENCH = ROOT / "benchmark" / "cau_hoi_truy_xuat.json"
OLLAMA_API = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen3:1.7b"
STOP = set("la cua va voi trong theo can co cho tu nay nhu tren duoc mot hai ba bon nam neu khong thi de ve khi do voi cac the nao duoc hay".split())


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", str(s).lower().replace("đ", "d"))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s


def tokens(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+(?:[.,][0-9]+)?", norm(s))
            if len(w) > 1 and w not in STOP]


def load_data():
    cards = json.loads(CARDS.read_text(encoding="utf-8"))
    sources = json.loads(SOURCES.read_text(encoding="utf-8"))
    if not cards or len({x['id'] for x in cards}) != len(cards):
        raise ValueError("Bo tri thuc rong/bi trung ma quy tac")
    for c in cards:
        for k in ("id", "rule", "scope", "source_id", "section", "pdf_page", "printed_page"):
            if k not in c or c[k] in (None, ""):
                raise ValueError(f"Thieu truong {k} tai {c.get('id')}")
        if c["source_id"] not in sources:
            raise ValueError(f"Nguon khong co trong danh muc: {c['source_id']}")
    return cards, sources


def retrieve(question: str, cards: list, limit: int = 3) -> list:
    q = set(tokens(question))
    if not q:
        return []
    # Weighted keyword retrieval. This is deliberately transparent, not semantic embedding.
    n = len(cards)
    documents = []
    df = Counter()
    for card in cards:
        text = " ".join(str(card.get(k, "")) for k in ("title", "keywords", "rule", "scope", "domain"))
        term_counts = Counter(tokens(text))
        documents.append(term_counts)
        df.update(term_counts.keys())
    found = []
    for card, tf in zip(cards, documents):
        matched = q.intersection(tf)
        if not matched:
            continue
        score = sum((1 + math.log1p(tf[w])) * (1 + math.log((n + 1) / (df[w] + 1))) for w in matched)
        score /= math.sqrt(max(1, len(q)))
        important = set(tokens(card.get("keywords", "")))
        score += 0.4 * len(matched.intersection(important))
        # Avoid claiming a match for a single commonplace term.
        if len(matched) < 2 and len(q) > 1:
            continue
        found.append((score, card))
    found.sort(key=lambda x: (-x[0], x[1]["id"]))
    if not found:
        return []
    best = found[0][0]
    # Exclude weak co-occurrence matches (e.g. unrelated CAD areas).
    return [c for score, c in found if score >= 0.65 * best][:limit]


def source_label(card: dict, sources: dict) -> str:
    return f"{sources[card['source_id']]['title']}, {card['section']}, trang in {card['printed_page']} (PDF trang {card['pdf_page']})"


def evidence_text(question: str, cards: list, sources: dict) -> str:
    selected = retrieve(question, cards)
    out = [f"Câu hỏi: {question}", "", "TÌM KIẾM TÀI LIỆU (không phải kết luận thẩm định CAD):", ""]
    if not selected:
        return "\n".join(out + ["CHƯA ĐỦ CĂN CỨ trong bộ thẻ đã kiểm chứng. Không đoán và không tự sửa CAD."])
    for c in selected:
        out.extend([f"[{c['id']}] {c['title']}", f"  Nguyên lý: {c['rule']}", f"  Điều kiện/giới hạn: {c['scope']}",
                    f"  Nguồn: {source_label(c, sources)}", f"  Tình trạng nguồn: {c['review']}", ""])
    out.append("GHI CHÚ: Đây là dữ liệu tra cứu có điều kiện, không xác nhận một bản vẽ cụ thể đúng/sai chỉ từ câu hỏi.")
    return "\n".join(out)


def _post_ollama(payload: dict, timeout: int) -> str:
    """Send one request. Propagate network errors to the caller for diagnostics."""
    request = Request(
        OLLAMA_API,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    answer = data.get("message", {}).get("content", "").strip()
    if not answer:
        raise ValueError("Ollama phản hồi thành công nhưng không có nội dung trả lời")
    return answer


def _http_details(exc: HTTPError) -> str:
    """Capture Ollama error body, not just generic HTTP Error 500."""
    try:
        raw = exc.read(4096).decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return "Không đọc được nội dung lỗi từ Ollama"
    try:
        payload = json.loads(raw)
        detail = payload.get("error") or payload.get("message") or raw
    except (ValueError, TypeError):
        detail = raw
    return str(detail).replace("\n", " ")[:650]


def ask_ollama(question: str, cards: list, sources: dict, model=MODEL, timeout=120) -> str:
    selected = retrieve(question, cards)
    if not selected:
        return "KHÔNG GỌI OLLAMA: chưa có tài liệu đủ liên quan trong bộ thẻ kiểm chứng."
    context = "\n\n".join(
        f"[{c['id']}] {c['rule']}\nGiới hạn: {c['scope']}\nNguồn: {source_label(c, sources)}" for c in selected
    )
    system = (
        "Bạn là công cụ giải thích kỹ thuật cơ khí bằng tiếng Việt. "
        "CHỈ sử dụng những thẻ tri thức được cung cấp trong NGỮ CẢNH. "
        "Nếu ngữ cảnh không đủ, nói rõ CHƯA ĐỦ CĂN CỨ. "
        "Mỗi nguyên lý cần dẫn mã thẻ [ID] đã cung cấp, không bịa trang/tiêu chuẩn. "
        "Đưa ra: Căn cứ tài liệu / Những điều chưa được xác minh / Bước kiểm tra tiếp theo. "
        "KHÔNG sửa CAD, KHÔNG tự chọn tiêu chuẩn, KHÔNG tuyên bố thẩm định an toàn."
    )
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": f"NGỮ CẢNH ĐÃ DUYỆT:\n{context}\n\nCÂU HỎI:\n{question}"}]
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "messages": messages,
        "options": {"temperature": 0, "num_predict": 600},
    }
    try:
        return _post_ollama(payload, timeout)
    except HTTPError as exc:
        first_detail = _http_details(exc)
        # Retry only errors that are often transient. Reduce load rather than
        # repeating an identical request indefinitely.
        if exc.code not in (500, 502, 503, 504):
            return f"LỖI OLLAMA HTTP {exc.code}: {first_detail}. Không có kết luận AI."
        retry_payload = dict(payload)
        retry_payload["options"] = {"temperature": 0, "num_predict": 300, "num_ctx": 2048}
        time.sleep(1)
        try:
            ans = _post_ollama(retry_payload, timeout)
            return "[Ollama đã tự phục hồi sau một lần thử lại với ngữ cảnh giới hạn]\n" + ans
        except HTTPError as retry_err:
            detail = _http_details(retry_err)
            return (f"LỖI OLLAMA HTTP {exc.code}: {first_detail}. "
                    f"Đã thử lại một lần với ngữ cảnh nhỏ; HTTP {retry_err.code}: {detail}. "
                    "Chỉ dùng bằng chứng tra cứu, không có kết luận AI.")
        except (URLError, TimeoutError, OSError, ValueError) as retry_err:
            return (f"LỖI OLLAMA HTTP {exc.code}: {first_detail}. "
                    f"Thử lại thất bại: {retry_err}. Chỉ dùng bằng chứng tra cứu.")
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return f"KHÔNG CÓ PHẢN HỒI OLLAMA: {exc}. Chỉ dùng bằng chứng tra cứu."


def independent_calculation(question: str) -> str:
    """A simple deterministic calculation where math, not an LLM, suffices."""
    if "0,35" in question and "0,25" in question and "nét" in question.lower():
        d = Decimal("0.35") / Decimal("0.25")
        return (f"TÍNH TOÁN ĐỘC LẬP: 0,35 / 0,25 = {str(d).replace('.', ',')}. "
                "Theo thẻ VKT1-NET-02, yêu cầu >= 2:1; tỷ lệ này KHÔNG ĐẠT "
                "quy tắc nêu trong giáo trình (chưa xét tiêu chuẩn dự án cụ thể).")
    return ""


def run_benchmark(cards, sources):
    bench = json.loads(BENCH.read_text(encoding="utf-8"))
    results = []
    for item in bench:
        got = [card["id"] for card in retrieve(item["question"], cards, limit=3)]
        good = item["expected_id"] in got
        results.append((item, got, good))
    return results


def write_auto_report(cards, sources, model=MODEL, with_ollama=True):
    results = run_benchmark(cards, sources)
    passed = sum(ok for _, _, ok in results)
    lines = ["# M1 - Báo cáo kiểm tra tra cứu kiến thức cơ khí", "",
             f"- Ngày tạo (UTC): {datetime.now(timezone.utc).isoformat()}",
             f"- Thẻ kiến thức có trích dẫn: {len(cards)}", f"- Nguồn trong danh mục: {len(sources)}",
             f"- Kiểm thử truy xuất top-3: {passed}/{len(results)}",
             "- Đây là kiểm tra *truy xuất thẻ*, KHÔNG phải điểm kiến thức hay kết quả fine-tuning của Qwen.",
             "- Bộ đề 25 câu và đáp án cũ KHÔNG được gửi cho Qwen qua chương trình này.", "", "## Kiểm thử truy xuất", ""]
    for item, got, ok in results:
        lines.extend([f"- {'ĐẠT' if ok else 'CHƯA ĐẠT'} — {item['question']}",
                      f"  - Cần: `{item['expected_id']}`; nhận: `{', '.join(got)}`"])
    examples = [
        "Một lỗ Ø25H7 có đủ để kết luận là lắp lỏng hay không?",
        "Lực kẹp W có được cộng vào số bậc tự do định vị không?",
        "Nét đậm 0,35 mm và nét mảnh 0,25 mm có đúng tỷ lệ trong giáo trình không?",
    ]
    lines += ["", "## Ba ví dụ tra cứu nguồn", ""]
    # Save base report BEFORE contacting the model, so an Ollama process crash
    # cannot erase retrieval evidence from already completed work.
    REPORT.write_text("\n".join(lines + ["ĐANG CHẠY: câu hỏi Ollama được cập nhật lần lượt.", ""]), encoding="utf-8")
    for i, q in enumerate(examples, start=1):
        lines += [f"### Ví dụ {i}", "", f"**Hỏi:** {q}", "", "```", evidence_text(q, cards, sources), "```", ""]
        calc = independent_calculation(q)
        if calc:
            lines += ["**Kiểm tra tính toán không phụ thuộc Qwen:**", "", calc, ""]
        if with_ollama:
            lines += [f"**Qwen qua Ollama ({model}), chỉ là lời giải thích chưa được thẩm định:**", "",
                      ask_ollama(q, cards, sources, model=model), ""]
        # Keep partial results on disk after every example.
        REPORT.write_text("\n".join(lines + ["ĐANG CHẠY: đã ghi ví dụ " + str(i) + "/3", ""]), encoding="utf-8")
    lines += ["## Giới hạn", "", "- PDF scan chưa được chuyển OCR hàng loạt.",
              "- Thẻ là tóm tắt thủ công theo trang đã xem, không phải toàn bộ nội dung 11 PDF.",
              "- Chưa fine-tune hoặc thay đổi trọng số mô hình.",
              "- Không xác định nghĩa cạnh thấy/khuất từ layer đơn lẻ.",
              "- Không sửa DXF/DWG và không đủ điều kiện phê duyệt kỹ thuật tự động.", ""]
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    return passed, len(results)


def main(argv=None):
    p = argparse.ArgumentParser(description="Tra cứu thẻ kiến thức có dẫn trang; tùy chọn gọi Ollama local.")
    p.add_argument("--question", type=str, help="Câu hỏi tiếng Việt")
    p.add_argument("--ollama", action="store_true", help="Nhờ Qwen giải thích dựa trên các thẻ đã chọn")
    p.add_argument("--model", default=MODEL, help="Model đã cài trong Ollama")
    p.add_argument("--auto", action="store_true", help="Tự chạy kiểm tra truy xuất và thử Ollama trên 3 câu mẫu")
    p.add_argument("--no-ollama", action="store_true", help="Chỉ kiểm tra RAG offline, không gọi Ollama")
    args = p.parse_args(argv)
    cards, sources = load_data()
    if args.auto:
        passed, total = write_auto_report(cards, sources, model=args.model, with_ollama=not args.no_ollama)
        print(f"Đã tạo {REPORT.name}. Truy xuất top-3: {passed}/{total}. Không thay đổi PDF/DXF.")
        return 0 if passed == total else 1
    if args.question:
        print(evidence_text(args.question, cards, sources))
        if args.ollama:
            print("\n--- GIẢI THÍCH CỦA QWEN (chưa thẩm định) ---\n")
            print(ask_ollama(args.question, cards, sources, model=args.model))
        return 0
    p.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
