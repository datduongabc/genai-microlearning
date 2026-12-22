# Kiểm tra R9 trên 100 lời giải mới

So sánh đầu vào lời giải trước tiền xử lý trên main tại `025fc36` và sau tiền xử lý tại `4463149`. Giữ nguyên chỉ dẫn, câu hỏi, lựa chọn, đáp án được chọn và thứ tự đoạn nguồn. Đơn vị chấm là **lời giải kèm ngữ cảnh câu hỏi**. Không chạy lại toàn bộ giao diện hay quá trình sinh module.

## Kết quả chính

| Model | Phiên bản | Cảnh báo sai / 50 đúng | Bỏ sót / 32 đáp án sai | Bỏ sót / 18 lập luận sai | Đúng / 100 |
|---|---|---:|---:|---:|---:|
| Claude Haiku 5.5 | Gốc | 5 | 0 | 0 | 95 |
| Claude Haiku 5.5 | 4463149 | 2 | 0 | 0 | 98 |
| Gemini 3.8 Flash | Gốc | 2 | 1 | 1 | 96 |
| Gemini 3.8 Flash | 4463149 | 0 | 1 | 0 | 99 |

| Model | Quiz đúng / 50, trước → sau | Practice đúng / 50, trước → sau | Chênh lệch chung (điểm %) | Khoảng bootstrap 95% |
|---|---:|---:|---:|---:|
| Claude | 48 → 49 | 47 → 49 | +3 | [0, 6] |
| Gemini | 49 → 50 | 47 → 49 | +3 | [0, 7] |

Cả hai model sửa được ba lỗi và không phát sinh lỗi phân loại mới theo khóa tạm. Khoảng tin cậy đều chạm 0, nên chưa thể kết luận mức tăng ổn định trên học liệu mới. Chênh lệch Quiz và Practice cần đọc cùng cơ cấu lỗi, vì cả 18 trường hợp đáp án đúng nhưng lập luận sai nằm ở Practice. Không dùng 50% lỗi cố ý trong tập này để ước lượng tỷ lệ lỗi thực tế.

## Các trường hợp đáng chú ý

- T10.3 và T12.2 được cả hai model sửa sau khi bỏ mã nguồn cục bộ. Claude còn sửa T04.4. Gemini sửa T07.3 do lần chấm sau phát hiện lời giải bác bỏ phương án nhiễu dựa vào số điểm sai. Chỉ có một lần đo cho mỗi đầu vào khác nhau nên biến thiên của model có thể góp phần.
- T13.2 vẫn bị Claude cảnh báo vì mã (S7) còn lại. Bộ xử lý hiện chỉ nhận mã trong ngoặc tròn từ S1 đến S5. Bốn trong tám mục có mã ngoặc tròn không đổi. Cần xác minh nguồn của các mã ngoài phạm vi trước khi mở rộng quy tắc.
- T14.4 có thể hiểu là đổi thứ tự hai toán hạng hoặc hoán đổi giá trị hai biến rồi mới chia. Khóa tạm dùng cách thứ nhất, Claude dùng cách thứ hai. Giữ nguyên nhãn đã khóa. Nếu loại mục này để kiểm tra độ nhạy, Claude đúng 94/99 trước và 97/99 sau, Gemini đúng 95/99 trước và 98/99 sau.
- T05.4 bị Gemini bỏ sót ở cả hai phiên bản. 14 giờ 45 cộng 80 phút là 16 giờ 05, trễ 5 phút. Đây là lỗi tính giờ, đầu vào không có mã trích dẫn và phản hồi được dùng lại.

## Thiết kế và giới hạn

- [100 mục và nhãn](items.json) do AI soạn, khóa tại `80f9886` trước khi gọi model. Mỗi tình huống có hai câu Quiz và hai bài Practice. Mỗi phần có 25 lời giải đúng, 25 sai. Có 50 lời giải gắn mã và 50 không gắn mã. Các lựa chọn được xáo khi tạo tập. Nhãn gồm `supported`, `bad_answer` và `bad_reason`.
- Tập mới được kiểm tra trùng nguyên văn với 64 mục phát triển và 505 mục module. Không bảo đảm độc lập về chủ đề hay cấu trúc ngôn ngữ. Đây là đánh giá tổng hợp theo nhãn AI, chưa có giảng viên xác nhận.
- Dùng 25 lô, mỗi lô gồm bốn tình huống khác nhau. Tách mục có và không thay đổi văn bản để không làm biến đổi ngữ cảnh của nhóm đối chứng. Không gửi nhãn, loại lỗi hay ID cho model. Lưu [48 biến đổi gốc](processed-4463149.json) để việc sửa mã sau đó không thay đổi phép đo.
- Có 74 phản hồi riêng cho 100 lô logic ban đầu, vì 13 lô không đổi trên mỗi model dùng chung kết quả. [Kho phản hồi](responses.jsonl) chứa thêm 4 phản hồi kiểm tra sau sửa, tổng 78. Mỗi phản hồi được đối chiếu bằng mã băm model, chỉ dẫn và đầu vào.
- Bootstrap phân vị với seed 259100, 20.000 lượt lấy mẫu 25 tình huống có hoàn lại. Mỗi lượt giữ cả bốn lời giải và hai điều kiện trong từng tình huống. Đây là ước lượng mô tả, chưa tính biến thiên giữa các lần gọi model hoặc giữa người gán nhãn.

## Sửa lỗi sau khi khóa tập

Ở T11.3 và T11.4, tiền xử lý thay nhầm tên trạng thái trong “ở S2” hoặc “ở S1” thành “ở tài liệu”. Bản sửa chỉ xử lý lời dẫn nguồn rõ ràng và mã đặt trong ngoặc, giữ nguyên tên trạng thái trong văn xuôi. Đã tái hiện lỗi qua dữ liệu Practice và thêm kiểm thử hồi quy. Cả 50 mục không gắn mã đều được bảo toàn sau sửa. Chấm lại hai lô có thay đổi trên hai model cho kết quả phân loại không đổi. Đây là kiểm tra sau sửa trên chính tập đã quan sát, không phải bằng chứng độc lập mới.

## Tái lập ngoại tuyến

Chạy từ thư mục backend. Hai lệnh đầu đọc kết quả lưu sẵn. Các bộ đếm bằng 0 có thể vắng trong JSON.

```sh
.venv/bin/python -m scripts.r9_holdout
.venv/bin/python -m scripts.r9_holdout --patched
.venv/bin/python -m pytest -q tests/unit/test_r9_holdout.py tests/unit/test_module_review.py
```

Chỉ thêm `--live` nếu cần gọi OpenRouter tính phí cho đầu vào chưa lưu.
