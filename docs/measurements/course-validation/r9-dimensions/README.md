# R9 với ba tiêu chí cho 150 cặp câu trả lời ngắn

[Kết quả từng lượt và danh sách cần rà](summary.json) · [Prompt, danh sách yêu cầu và lý do chấm](judgments.json) · [Nghiên cứu gốc](../README.md) · [Chấm chéo bằng chứng](../audit/README.md)

## Kết luận

Không phát hiện thêm câu thiếu ý trong 12 lượt từng bị nghi ngờ sau chấm chéo. Cả 12 đều đạt ba tiêu chí. Hai model trong đợt chấm chéo đã đánh giá liệu có thể suy ra **toàn bộ đáp án** từ nguồn. Kiểm tra độ đầy đủ ở đây chỉ xét yêu cầu nào được **đề cập trong câu trả lời**. Một câu nêu đủ kết quả có thể bỏ qua mối liên hệ từ câu hỏi đến bằng chứng. Cần kiểm chứng từng yêu cầu trong ngữ cảnh câu hỏi và nguồn để giải quyết vấn đề này. Chưa có cơ sở dùng độ đầy đủ làm điều kiện chặn xuất bản.

## Thiết kế

Giữ nguyên 300 lượt GPT-6 Luna từ năm môn. Mỗi câu có hai lượt, một lượt chứa cả hai ID được gán, lượt kia thay một ID bằng đoạn Hybrid tiếp theo. Đoạn thay thế có thể chứa bằng chứng tương đương. Giữ cách nhận diện từ chối của lần chạy gốc để so sánh được. Chỉ chuỗi KHÔNG ĐỦ sau chuẩn hóa được tính là từ chối. Các câu dài hơn diễn đạt thiếu dữ liệu vẫn được chấm.

Gemini 3.8 Flash tách 287 yêu cầu từ 150 câu hỏi trước khi thấy câu trả lời. Dùng chung danh sách cho hai lượt. Ba tiêu chí dùng đầu vào riêng biệt nhưng cùng họ model, nên không phải ba người chấm độc lập.

- **Đúng** xét thông tin đã khẳng định so với câu hỏi và đáp án AI, bỏ qua phần không trả lời. Chấm lại vì prompt cũ đã trừ điểm khi thiếu ý.
- **Có căn cứ** dùng nguyên phán quyết đã lưu từ câu trả lời và ba đoạn nguồn, không có câu hỏi. Giới hạn này có thể bỏ sót việc gán nhầm đối tượng.
- **Đủ ý** chỉ xét câu hỏi, danh sách yêu cầu và câu trả lời. Từng yêu cầu phải có một giá trị boolean. Một kết quả sai vẫn có thể trả lời đủ ý. Nếu thiếu phải nêu lý do. Cho phép lý do trống nếu không thiếu ý.

Mọi cột dưới đây là số lượt trên 150 mỗi nhánh. Lượt từ chối không được chấm từng tiêu chí, không được tính đạt.

| Chỉ số | Đủ hai ID | Thay một ID |
|---|---:|---:|
| Từ chối | 3 | 42 |
| Có chấm | 147 | 108 |
| Đúng phần đã trả lời | 142 | 89 |
| Có căn cứ | 129 | 64 |
| Đủ ý | 141 | 87 |
| Đạt hai tiêu chí cũ | 127 | 48 |
| Giữ điểm cũ và thêm đủ ý | 123 | 48 |
| Đúng theo prompt mới và có căn cứ | 127 | 57 |
| Đạt cả ba | 123 | 50 |

Với prompt mới, tiêu chí đủ ý loại 4/127 và 7/57 lượt đúng và có căn cứ. So với nhãn cũ, 4 lượt từ đạt thành trượt và 2 lượt từ trượt thành đạt. Trên 120 cặp của riêng bốn môn mới, số đạt cả ba là 106 và 43. Trên cả năm môn có 77 cặp chỉ đạt khi đủ hai ID, 4 cặp chỉ đạt sau khi thay ID. Không suy diễn chất lượng sư phạm hoặc độ chính xác so với người chấm từ các con số này.

## Rà soát lỗi

Trong summary.json, issues chứa 12 lượt nghi vấn. review_queue chứa 27 lượt bị chấm thiếu ý và 2 lượt khác đổi trạng thái. Một số quyết định có dấu hiệu chấm quá chặt, giữ nguyên dữ liệu để đối chiếu.

| Lượt | Nhận xét khi đọc lại |
|---|---|
| Shell q17 và q25, đủ ID | Đề chỉ hỏi tổng hoặc hiệu. Câu trả lời nêu đúng 62 và 2. Danh sách yêu cầu đòi thêm các số thành phần. |
| SQL q17, đủ ID | Model báo thiếu họ tên dù câu trả lời đã ghi Anderson Lake, trùng tên trong đáp án. |
| Python q10, đủ ID | Model đòi so sánh chi tiết từng đối số mặc dù đề không yêu cầu rõ mức chi tiết này. |
| SQL q01 và q22, thay ID | Cả hai được chấp nhận sau khi chấm lại độ đúng. Cần xác minh việc đổi thang đo độ mặn khi đề không chỉ định đơn vị. |
| Git q04, thay ID | Câu trả lời nêu cấu hình cho từng hệ điều hành nhưng không đưa lệnh xem cấu hình toàn cục. Đây là ví dụ thiếu một yêu cầu rõ ràng. |

## Tái lập ngoại tuyến

Chạy từ backend. Lệnh đầu xác minh prompt và mã băm đầu vào rồi tính lại summary.json. Không gọi dịch vụ khi không truyền --live.

```sh
.venv/bin/python -m scripts.r9_dimensions
.venv/bin/python -m pytest -q tests/unit/test_r9_dimensions.py
```

Muốn thu dữ liệu mới qua OpenRouter có tính phí, dùng --live THU_MUC_CACHE và --out THU_MUC_MOI. Kết quả sinh mới có thể thay đổi. Không dùng cùng thư mục kết quả với bản gốc.
