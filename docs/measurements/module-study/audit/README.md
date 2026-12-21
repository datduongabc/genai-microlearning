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

## Đối chiếu hai mô hình ngày 21/12/2026

[Thống kê tái lập](statistics.json) · [Nợ kỹ thuật](TECH_DEBT.md)

Đối chiếu Claude Haiku 5.5 và Gemini 3.8 Flash qua OpenRouter trên cùng 505 mục gốc. Hai mô hình không thấy nhãn nhóm hay nhận xét của nhau. Dùng lại 152 phản hồi Gemini và thu thêm 152 phản hồi Claude trong `claude.jsonl`. Cả hai dùng cùng chỉ dẫn, đoạn nguồn và lô tối đa bốn mục. Với Claude, giữ cấu hình nhiệt độ mặc định của nhà cung cấp. Sau 118 lô hợp lệ, chạy lại 34 lô không qua kiểm tra với giới hạn đầu ra tăng từ 1.200 lên 8.192 token. Không trộn phiếu từ agy.

### Mức đồng thuận

| Claude / Gemini | Gemini xác nhận | Gemini cảnh báo |
|---|---:|---:|
| Claude xác nhận | 392 | 41 |
| Claude cảnh báo | 21 | 51 |

Hai bên đồng ý 443/505 mục (87,72%). Cohen’s κ = 0,550, khoảng tin cậy bootstrap 95% [0,401, 0,677]. Chỉ 51 trong 113 mục bị ít nhất một model cảnh báo được cả hai cùng đánh dấu. Nên xem xét 62 bất đồng và kiểm tra ngẫu nhiên cả những mục cùng được xác nhận khi có giảng viên chấm. Mức đồng thuận không đo độ chính xác.

### Chênh lệch tỷ lệ cảnh báo theo cặp

Mỗi chủ đề có trọng số bằng nhau. Tính tỷ lệ cảnh báo riêng cho từng module rồi lấy trung bình 10 hiệu số RAG trừ không RAG. Vì độ dài module khác nhau, các tỷ lệ này có thể khác tỷ lệ gộp đầu báo cáo. Với 20.000 lần lấy mẫu có hoàn lại 10 cặp, giữ cả hai nhánh và mọi mục trong từng cặp. Dùng phân vị 2,5% và 97,5%, seed 20261221. Khi tính κ, bỏ lượt có đồng thuận kỳ vọng bằng 1 và ghi số lượt hợp lệ trong JSON.

| Model | RAG | Không RAG | Hiệu số (điểm %) | Khoảng 95% |
|---|---:|---:|---:|---:|
| Claude | 7,24% | 21,73% | -14,49 | [-19,87, -9,80] |
| Gemini | 9,94% | 27,15% | -17,21 | [-22,28, -11,45] |

| Thành phần | κ | Claude, hiệu số [95%] | Gemini, hiệu số [95%] |
|---|---:|---:|---:|
| Nội dung | 0,609 | -21,00 [-27,68, -14,16] | -31,10 [-41,75, -19,95] |
| Ví dụ | 0,368 | -13,00 [-26,00, 0,50] | -8,50 [-24,50, 5,00] |
| Quiz | 0,106 | -5,00 [-15,00, 3,33] | +3,33 [-3,33, 11,67] |
| Practice | 0,474 | -10,00 [-25,00, 0,00] | -10,00 [-25,00, 0,00] |

Kết quả nhất quán nhất ở phần nội dung. Với Quiz, chỉ một mục bị cả hai đánh dấu, chiều hiệu số trái nhau và cả hai khoảng đều chứa 0. Chưa đủ căn cứ kết luận RAG cải thiện Quiz, Practice hay ví dụ riêng lẻ. Các so sánh thành phần mang tính thăm dò, chưa hiệu chỉnh đa kiểm định. Chỉ có 10 cặp, cùng một họ mô hình sinh và chưa có giảng viên xác nhận.

### Đối chứng bổ sung và cách chạy

Loại 80 đáp án nhiễu khỏi κ và bootstrap. Cả Claude và Gemini đều cảnh báo 2/80 đáp án gốc theo khóa AI. Claude phát hiện 79/80 đáp án nhiễu, Gemini phát hiện 80/80. Claude chấp nhận phương án nhiễu ở Practice 1 của M-6c8605e4 về phân bổ tài nguyên và bảo vệ truy cập. Giữ nguyên kết quả để giảng viên phân xử.

Từ thư mục backend, chạy ngoại tuyến bằng các lệnh sau.

```sh
.venv/bin/python -m scripts.module_audit --model anthropic/claude-haiku-5.5
.venv/bin/python -m scripts.module_statistics
.venv/bin/python -m pytest -q tests/unit/test_module_audit.py tests/unit/test_module_review.py
```

### Giao diện giảng viên

Trong trang xem trước mô-đun, mở **Đối chiếu tài liệu** rồi chọn **Kiểm tra bằng AI**. API `POST /modules/{module_id}/review` nhận các phiên bản thành phần, kiểm tra quyền tác giả và dùng bản đã lưu gần nhất. Module đối chứng không có chức năng này. Giao diện ưu tiên cảnh báo, cho phép mở đoạn nguồn liên quan, xem cả mục AI xác nhận và quay lại phần cần sửa. Kết quả chỉ tồn tại trên trang và được xóa khi phiên bản thay đổi.

Để hạn chế chi phí, mỗi lần bấm dùng một model khác họ theo alias sinh (Gemini Flash nếu sinh bằng Claude, Claude Fast cho các họ đã biết khác), chấm chung các mục trong một yêu cầu. Tài liệu lớn dùng tối đa 12 đoạn truy xuất và giao diện báo độ phủ một phần. Quy trình trực tiếp khác cách chia lô trong nghiên cứu. Không áp dụng các tỷ lệ trong bảng như cam kết chất lượng cho giao diện.
