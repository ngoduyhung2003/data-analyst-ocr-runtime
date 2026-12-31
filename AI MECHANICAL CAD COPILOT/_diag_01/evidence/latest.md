# AI Mechanical CAD Copilot — Báo cáo chẩn đoán

- Python: `3.15.2` | Hệ điều hành: `Windows`
- Kiểm thử hồi quy: **ĐẠT**
- Ollama: **CHƯA KẾT NỐI**
- Models: chưa xác định
- GPU NVIDIA: NVIDIA GeForce GTX 1650, 4096 MiB, 566.07

## Nhật ký kiểm thử
```
test_bbox_and_coords (test_cad_copilot.TestReader.test_bbox_and_coords) ... ok
test_count_and_handle (test_cad_copilot.TestReader.test_count_and_handle) ... ok
test_duplicate_candidate_not_error (test_cad_copilot.TestReader.test_duplicate_candidate_not_error) ... ok
test_no_source_modification (test_cad_copilot.TestReader.test_no_source_modification) ... ok
test_output_files (test_cad_copilot.TestReader.test_output_files) ... ok
test_unsupported_dwg (test_cad_copilot.TestReader.test_unsupported_dwg) ... ok
test_answer_is_unverified (test_gateway.TestGateway.test_answer_is_unverified) ... ok
test_health (test_gateway.TestGateway.test_health) ... ok
test_no_file_or_command_endpoint (test_gateway.TestGateway.test_no_file_or_command_endpoint) ... C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\Lib\tempfile.py:538: ResourceWarning: Implicitly cleaning up <HTTPError 404: 'Not Found'>
  _warnings.warn(self.warn_message, ResourceWarning)
ok
test_no_weak_static_token (test_gateway.TestGateway.test_no_weak_static_token) ... ok
test_ollama_error_not_success (test_gateway.TestGateway.test_ollama_error_not_success) ... C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\Lib\tempfile.py:538: ResourceWarning: Implicitly cleaning up <HTTPError 503: 'Service Unavailable'>
  _warnings.warn(self.warn_message, ResourceWarning)
ok
test_reject_bad_request (test_gateway.TestGateway.test_reject_bad_request) ... C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\Lib\tempfile.py:538: ResourceWarning: Implicitly cleaning up <HTTPError 400: 'Bad Request'>
  _warnings.warn(self.warn_message, ResourceWarning)
ok
test_unauthorized (test_gateway.TestGateway.test_unauthorized) ... C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\Lib\tempfile.py:538: ResourceWarning: Implicitly cleaning up <HTTPError 401: 'Unauthorized'>
  _warnings.warn(self.warn_message, ResourceWarning)
ok
test_benchmark_retrieval (test_knowledge.TestKnowledge.test_benchmark_retrieval) ... ok
test_cards_unique_and_source_grounded (test_knowledge.TestKnowledge.test_cards_unique_and_source_grounded) ... ok
test_no_hallucinate_cad_data (test_knowledge.TestKnowledge.test_no_hallucinate_cad_data) ... ok
test_25_questions (test_lab.TestLab.test_25_questions) ... ok
test_evidence (test_lab.TestLab.test_evidence) ... ok
test_failure_handling (test_lab.TestLab.test_failure_handling) ... ok
test_no_answer_file_usage (test_lab.TestLab.test_no_answer_file_usage) ... ok
test_retry (test_lab.TestLab.test_retry) ... ok
test_deterministic_ratio (test_ollama_resilience.TestOllamaResilience.test_deterministic_ratio) ... ok
test_retrieve_preserved (test_ollama_resilience.TestOllamaResilience.test_retrieve_preserved) ... ok
test_retry_failure_keeps_message (test_ollama_resilience.TestOllamaResilience.test_retry_failure_keeps_message) ... ok
test_retry_then_success (test_ollama_resilience.TestOllamaResilience.test_retry_then_success) ... ok

----------------------------------------------------------------------
Ran 25 tests in 0.756s

OK
```

Lưu ý: Ollama offline không làm bộ đọc DXF hoặc các kiểm thử mock trở thành lỗi.
Không cài, tải, đổi mô hình hoặc fine-tune trong lệnh này.
