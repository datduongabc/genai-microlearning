# Kiểm chứng 20 module theo từng thành phần

Bộ `packets/` gồm 10 cặp cùng chủ đề, mỗi cặp có một module sinh với RAG và một module sinh không dùng RAG. Khi chấm, cả hai nhóm đều được đối chiếu với các đoạn nguồn trong gói. Đây là phép đo riêng trên module lưu trữ, tách khỏi tập truy vấn 200 câu.

## Kết quả

Có 92 cảnh báo trên 505 mục gốc (18,2%), nằm trong 15/20 module. Bảng ghi số cảnh báo trên tổng số mục. Mỗi câu hỏi có hai mục được chấm riêng.

| Thành phần | RAG | Không RAG | Tổng |
|---|---:|---:|---:|
| Nội dung | 19/139 | 58/135 | 77/274 |
| Phân tích ví dụ | 2/35 | 5/36 | 7/71 |
| Quiz, gồm đáp án và giải thích | 4/60 | 2/60 | 6/120 |
| Practice, gồm đáp án và giải thích | 0/20 | 2/20 | 2/40 |
| Tổng | 25/254 | 67/251 | 92/505 |

Chênh lệch tập trung ở nội dung. Riêng Quiz có nhiều cảnh báo hơn ở nhóm RAG. Các mục trong cùng module có liên hệ với nhau và độ dài module khác nhau. Chưa thể suy ra hiệu quả nhân quả hoặc chất lượng học tập từ tỷ lệ gộp.

## Thử nghiệm có đối chứng trên đáp án

Mỗi câu có một lần chấm lựa chọn theo khóa AI và một lần chấm lựa chọn khác kế tiếp theo vòng tròn. Mỗi lượt chỉ nhận đề, các phương án, lựa chọn cần xét và nguồn. Lời giải, khóa, tên nhóm và nhãn đối chứng không xuất hiện trong lượt này.

| Phép đo theo khóa AI | Quiz | Practice | Tổng |
|---|---:|---:|---:|
| Cảnh báo đáp án gốc | 1/60 | 1/20 | 2/80 (2,5%) |
| Bỏ sót đáp án nhiễu | 0/60 | 0/20 | 0/80 (0%) |
| Cảnh báo lời giải gốc | 5/60 | 1/20 | 6/80 (7,5%) |

Hai đáp án bị cảnh báo đều thuộc M-c6ede4a6 (Quiz 2 và Practice 1). AI cho rằng nguồn chưa giải thích cách tham số θ điều chỉnh mức độ quan trọng của đặc trưng. Giảng viên cần kiểm tra độ đầy đủ của tài liệu trước khi sửa đáp án.

Tỷ lệ 2,5% và 0% chỉ là ước tính theo khóa tạm do AI soạn. Đáp án đúng có thể thiếu căn cứ trong đoạn trích, một câu có thể có nhiều lựa chọn hợp lý và phương án nhiễu có thể dễ phát hiện. Chưa có nhãn độc lập cho nội dung, ví dụ và lời giải. Chưa đo được tỷ lệ sai thực của cảnh báo trên toàn module.

## Phương pháp và giới hạn

- Tách theo dòng và câu, ghép tiêu đề để giữ ngữ cảnh. Một câu có thể chứa nhiều mệnh đề. AI được yêu cầu cảnh báo nếu bất kỳ mệnh đề nào sai hoặc thiếu nguồn. Phần phân tích của 40 ví dụ được tách thành 71 phần, có kèm bối cảnh giả định. Ranh giới câu có thể khác ranh giới bước giải. Chưa xét slide.
- Dùng `google/gemini-3.8-flash` qua OpenRouter, nhiệt độ 0, tối đa bốn mục mỗi lượt. Mô hình sinh `gemini-fast` cùng họ với mô hình chấm nên có nguy cơ thiên lệch. Đây là thí nghiệm ngoại tuyến trên dữ liệu lưu trữ, độc lập với luồng xuất bản.
- Mỗi mục ghi một số thứ tự nguồn (từ 1) hoặc 0 nếu không xác định được. Có 29 mục gốc không có nguồn được chọn. Chương trình kiểm tra số thứ tự và phạm vi, mức độ liên quan của đoạn vẫn cần người đọc xác nhận.
- `responses.jsonl` lưu 152 phản hồi theo SHA-256 của tên mô hình, chỉ dẫn và dữ liệu đầu vào. Màn hình rà soát ẩn nhóm và bỏ 80 đáp án nhiễu. Do có hiển thị nhận xét AI, nên dùng bộ chấm mù riêng khi thu nhãn độc lập từ giảng viên.

## Tái lập từ thư mục backend

```sh
.venv/bin/python -m scripts.module_audit
.venv/bin/python -m scripts.module_review /tmp/module-review.html
.venv/bin/python -m pytest -q tests/unit/test_module_audit.py
```

Mở tệp HTML cục bộ để xem cảnh báo và nguồn. Tệp chứa cả học liệu gốc, cần giữ trong phạm vi được phép chia sẻ. Hai lệnh đầu dùng các kết quả đã lưu. Chỉ thêm `--live` vào lệnh đầu khi cần gọi API tính phí để chấm các lượt còn thiếu.
