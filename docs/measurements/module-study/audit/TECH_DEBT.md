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

### Quy trình chấm mù đã chuẩn bị cho TD-02

Từ thư mục `backend`, tạo phiếu bằng lệnh sau. Tệp đích phải chưa tồn tại.

```sh
.venv/bin/python -m scripts.blind_module_review /tmp/phieu-cham-mu-128.html
```

Phiếu trên gồm cả năm môn. Để mỗi giảng viên chỉ chấm môn mình dạy, thêm `--subject` với một trong các mã `lap-trinh` (17 mục), `giai-tich` (20), `hoc-may` (43), `he-dieu-hanh` (18), `cnxhkh` (30).

Chỉ đưa tệp HTML cho người có quyền đọc học liệu. Mỗi người chấm một bản riêng trước khi xem báo cáo AI. Mở bằng trình duyệt, đọc nhận định và ngữ cảnh, tra cứu trong toàn bộ đoạn nguồn của chủ đề. Đánh giá độc lập hai câu.

1. Nhận định có đúng về kiến thức và lập luận? Với câu hỏi, kiểm tra đáp án được chọn. Với lời giải, kiểm tra lập luận cho đáp án đó.
2. Tài liệu có đủ căn cứ cho toàn bộ nhận định? Cho phép diễn đạt tương đương và suy luận hợp lý. Nếu thiếu căn cứ cho một phần, chọn Không kể cả khi kiến thức đúng.

Chọn Chưa xác định khi không thể đánh giá. Ghi số đoạn hoặc giải thích ngắn khi cần. Nút **Tải câu trả lời** giữ tiến độ trong JSON, **Mở phiếu đã lưu** cho phép tiếp tục. Phiếu không tự gửi dữ liệu. Không đưa tệp trả lời cá nhân vào Git. Công cụ không xác thực danh tính người chấm.

### Cách lấy mẫu và diễn giải

Từ 505 mục gốc, lấy cả 62 bất đồng. Trong từng thành phần, lấy ngẫu nhiên tối đa 12 mục cùng cảnh báo và 12 mục cùng xác nhận, không hoàn lại, seed 20261221. Kết quả gồm 18 mục cùng cảnh báo và 48 mục cùng xác nhận. Tổng cộng 63 mục nội dung, 26 bước ví dụ, 24 mục Quiz và 15 mục Practice. Loại 80 đáp án nhiễu. Phiếu ẩn nhãn nhóm, kết luận và lý do của hai AI. Văn phong vẫn có thể gợi ý cách sinh.

Sau khi một người chấm xong, tạo một báo cáo riêng cho người đó. Nếu người đó chấm nhiều môn, lặp lại `--labels` cho từng tệp. Trọng số giữ nguyên theo mẫu chung, nên kết quả của phiếu theo môn chỉ mô tả các môn đã chấm.

```sh
.venv/bin/python -m scripts.blind_module_review --labels /tmp/phieu-hoc-lieu.json /tmp/ket-qua.json
```

- `sample_correct_by_supported` đếm trực tiếp số mục trong mẫu theo tính đúng (hàng) và căn cứ (cột). Không suy rộng các tỷ lệ thô này cho toàn bộ 505 mục.
- Quy ước cần cảnh báo khi ít nhất một tiêu chí là Không. Chỉ hai câu Có mới là không cần cảnh báo. Các trường hợp còn lại được đếm trong `indeterminate` và loại khỏi mẫu số.
- `weighted_matrix` có hàng là nhãn giảng viên, cột là cảnh báo AI, thứ tự không rồi có. Mỗi mục có trọng số bằng số mục trong tầng chia số mục đã lấy ở tầng đó. `fpr` tính trên mục giảng viên xác nhận, `fnr` tính trên mục giảng viên yêu cầu cảnh báo. Mẫu số bằng 0 cho kết quả `null`.
- Đây là ước lượng theo mẫu phân tầng với số lượng nhỏ, có thể lệch nếu nhiều mục chưa xác định. Chưa có nhãn thật. Chỉ đóng TD-02 sau khi thu nhãn độc lập và rà soát các bất đồng.

## TD-03 · So sánh ba nhóm với giảng viên (22/12/2026)

**Trạng thái** Chờ người. Phần mềm đã xong: phiếu soạn và phiếu duyệt có đồng hồ, nạp ba nhóm vào nghiên cứu, chấm mù, chương trình phân tích. Chưa có bài giảng viên tự soạn, chưa có điểm chấm nào, nên chưa được kết luận bài AI ngang hay hơn bài giảng viên.

Việc còn lại, theo thứ tự. Bước sau cần kết quả của bước trước.

1. Giảng viên hướng dẫn chốt số chủ đề, số người chấm, mức chênh lệch chấp nhận được, mức tiết kiệm thời gian cần đạt và danh sách môn. Các con số này phải chốt trước khi có điểm đầu tiên.
2. Một người ngoài nhóm nghiên cứu làm thử từ đầu đến cuối. Sửa hướng dẫn nếu người đó vướng. Không gộp kết quả làm thử vào số liệu chính.
3. Sinh bài của hệ thống và bài AI không có tài liệu cho các chủ đề đã chốt. Bước này tốn tiền, cần đồng ý chi trước.
4. Người tự soạn và người duyệt làm phiếu, nạp đủ ba bài của mỗi chủ đề, rồi mới mở chấm.
5. Chạy `analyze_three_arms.py` với đúng các số đã chốt ở bước 1.

Cách làm ở [docs/studies.md](../../../studies.md#so-sánh-với-bài-giảng-viên-tự-soạn). Không đưa tên, điểm hay tệp trả lời của từng giảng viên vào Git.

Đóng TD-03 khi đủ số chủ đề và số người chấm đã chốt, đã công bố điểm, độ đồng thuận và thời gian soạn, kể cả khi kết quả bất lợi. Nếu không tìm đủ người, ghi rõ số đã có và chỉ báo cáo như một lượt thử.

## TD-04 · Chạy lại phép kiểm bằng chứng trên 20 module (22/12/2026)

**Trạng thái** Chờ TD-02 và ngân sách. Lượt chạy lại ước tính khoảng 3,5 USD. Chạy trước khi có nhãn của giảng viên chỉ thêm một lượt AI chấm AI, không trả lời được phép kiểm báo sai và bỏ sót bao nhiêu.

Đóng TD-04 khi đã chạy trên đúng tập có nhãn của TD-02 và công bố tỷ lệ báo sai, bỏ sót theo từng thành phần.
