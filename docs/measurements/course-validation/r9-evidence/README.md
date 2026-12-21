# Kiểm chứng từng yêu cầu bằng đoạn nguồn

[Điểm từng lượt và 42 trường hợp cần đọc lại](summary.json) · [Phản hồi của model](judgments.json) · [Mốc đối chiếu ba tiêu chí](../r9-dimensions/README.md)

## Thiết kế

Giữ nguyên 150 cặp GPT-6 Luna, danh sách 287 yêu cầu, điểm đúng sai của phần đã trả lời và cách nhận diện từ chối. Với 255 lượt có câu trả lời, Gemini 3.8 Flash nhận câu hỏi, câu trả lời, các yêu cầu và đúng ba đoạn đã cấp cho Luna theo thứ tự cũ. Không gửi đáp án tham chiếu, tên nhánh, nhãn đoạn bắt buộc, phán quyết cũ hoặc kết quả chấm chéo. Kiểm tra mã băm của 736 đoạn từ [năm giáo trình](../README.md) trước khi chấm.

Mỗi yêu cầu nhận một trạng thái. supported cần chỉ ra ít nhất một đoạn chứng minh kết luận trong ngữ cảnh câu hỏi. unsupported nghĩa là có trả lời nhưng chưa đủ căn cứ. omitted là bỏ sót phần cần trả lời. not_required đánh dấu yêu cầu phát sinh ngoài đề. Mỗi lượt phải có ít nhất một ý được hỗ trợ, không có ý thiếu hoặc không được hỗ trợ, đồng thời đạt điểm đúng sai đã lưu thì mới được tính đạt. Mã A, B, C trong lý do đối chiếu qua passage_map. Trình kiểm tra xác nhận ID hợp lệ, không thể tự xác nhận suy luận của model.

Git q04 ở nhánh rút đoạn phải chạy lại với lời nhắc bổ sung vì model gán supported nhưng không dẫn đoạn. Lời nhắc nhấn mạnh quy tắc nguồn và coi việc nêu rõ không đủ thông tin là bỏ sót. Kết quả cuối có hai ý được hỗ trợ và một ý bỏ sót. Các lượt khác giữ kết quả đã lưu.

## Kết quả

| Trên 150 lượt mỗi nhánh | Đủ hai ID | Thay một ID |
|---|---:|---:|
| Từ chối, không chấm từng ý | 3 | 42 |
| Đạt theo ba tiêu chí trước | 123 | 50 |
| Mọi yêu cầu cần thiết được hỗ trợ | 139 | 66 |
| Đạt theo quy tắc mới, kể cả độ đúng | 139 | 60 |
| Đạt theo cả hai quy tắc | 122 | 48 |
| Chuyển từ trượt sang đạt | 17 | 12 |
| Chuyển từ đạt sang trượt | 1 | 2 |

Quy tắc mới thay thế cách đánh giá căn cứ và độ đầy đủ cũ. Nếu chỉ bổ sung một điều kiện chặn vào quy tắc cũ, dùng hàng đạt theo cả hai. Số lượt đạt tăng chưa chứng minh model chấm chính xác hơn. Khi thay một ID, các đoạn còn lại có thể đủ trả lời.

| Cấp yêu cầu, loại các lượt từ chối | Đủ hai ID | Thay một ID |
|---|---:|---:|
| Được hỗ trợ | 268 | 154 |
| Thiếu căn cứ | 6 | 45 |
| Bỏ sót | 2 | 4 |
| Ngoài đề | 4 | 0 |

## Kiểm tra bất đồng

Trong 12 lượt từng được chấm đạt nhưng hai model kiểm tra nguồn đều nghi ngờ, 10 lượt vẫn đạt. Đây là tập chọn theo lỗi, không phải nhãn chuyên gia.

- Shell q23 bị đánh dấu vì thiếu tổng số dòng từ wc để tính số dòng không chứa từ cần tìm. Đoạn 07-175 có đánh số đến 11 nhưng không trực tiếp cho kết quả đếm tổng bằng wc.
- Python q19 bị đánh dấu ở phần so sánh cách dùng list và NumPy. Phần so sánh list và chuỗi được hỗ trợ.
- Git q17 nhánh đủ ID chuyển thành trượt. Model dựa vào 05-37 và bỏ qua 05-94, nơi giải thích phép so sánh với thư mục làm việc. Đây là dấu hiệu chấm nhầm.
- Shell q17, Shell q25 và SQL q17 nhánh đủ ID chuyển thành đạt, phù hợp với nhận xét khi rà lần trước. Python q10 vẫn bị trừ vì không phân tích chi tiết cú pháp.
- Điểm từng yêu cầu có thể bỏ qua thông tin sai ngoài phạm vi đề. Không dùng kết quả này để thay thế kiểm duyệt module hoặc tự động chặn xuất bản.

## Tái lập

Từ backend, chạy ngoại tuyến để tính lại summary.json từ phản hồi đã lưu.

```sh
.venv/bin/python -m scripts.r9_evidence
.venv/bin/python -m pytest -q tests/unit/test_r9_evidence.py
```

Thu mới có tính phí qua OpenRouter. Dùng --live THU_MUC_TGZ --cache CACHE_MOI --out THU_MUC_MOI với năm gói nguồn đã khóa. Mỗi lần sinh có thể khác. Ở lần chạy này cache lưu một lần nhắc lại định dạng cho Git q04.
