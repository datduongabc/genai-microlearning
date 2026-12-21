# Nợ kỹ thuật về kiểm chứng module

## TD-01 · Tạm dừng đánh giá qua agy (21/12/2026)

**Trạng thái** Đang mở. Claude Opus 5.5 Medium trả HTTP 429 (RESOURCE_EXHAUSTED). Theo quyết định tạm dừng agy, không tự động chạy tiếp khi quota được cấp lại.

| Model agy | Đã lưu | Còn thiếu |
|---|---:|---:|
| Claude Opus 5.5 Medium | 7 module, 181 mục | 13 module, 324 mục |
| Gemini 4 Neon Medium | 12 module, 317 mục | 8 module, 188 mục |

19 phiếu trong `agy-partial/` chỉ dùng để tiếp tục thí nghiệm riêng. Mỗi phiếu thuộc một lần chấm cả module. Không gộp với kết quả OpenRouter vì khác model, cách chia lô và ngữ cảnh lời giải. Thống kê chính chỉ đọc `claude.jsonl` và `responses.jsonl`.

Khi có quyết định mở lại agy, kiểm tra quota và tên model rồi chạy từ thư mục backend bằng `.venv/bin/python -m scripts.module_agy --live`. Chương trình kiểm tra lại mã băm đầu vào, bỏ qua phản hồi đã lưu hợp lệ. Nếu quota hết, dừng cấp thêm việc cho model đó. Đóng TD-01 khi đủ 20 phiếu hợp lệ cho mỗi model, ghép đúng 505 mục, xuất riêng bảng đồng thuận, Cohen’s κ và bootstrap theo 10 cặp. Không dùng kết quả thiếu phiếu để suy luận cho toàn tập.

## TD-02 · Kiểm định với giảng viên

**Trạng thái** Chờ người chấm độc lập. Hai AI có thể cùng sai. Thu nhãn mù trước khi hiển thị lý do AI, bao gồm mẫu có và không có cảnh báo. Tách lỗi kiến thức khỏi thiếu bằng chứng. Dùng nhãn này để đo cảnh báo sai và bỏ sót theo từng thành phần.
