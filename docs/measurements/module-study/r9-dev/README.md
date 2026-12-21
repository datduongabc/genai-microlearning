# R9 sau PR #259

## Phân tích 62 bất đồng

Đọc nhận định và hai lý do đối lập trong [bộ 505 mục](../audit/README.md), gán một chủ đề chính cho mỗi bất đồng. [Danh sách mã hóa](disagreements.tsv) do AI phân loại để tìm giả thuyết, chưa có giảng viên phân xử. Một mục có thể có nhiều vấn đề. Hai cột giữa đếm model duy nhất cảnh báo.

| Chủ đề | Tổng | Claude | Gemini | Cùng chọn một đoạn |
|---|---:|---:|---:|---:|
| Suy luận, ví dụ hoặc cách diễn đạt tương đương | 25 | 2 | 23 | 18 |
| Phạm vi, điều kiện, chi tiết hoặc nguyên nhân thêm vào | 25 | 14 | 11 | 16 |
| Miền xác định, biên, lượng từ hoặc công thức | 7 | 2 | 5 | 7 |
| Đáp án hoặc cách bác bỏ phương án khác | 3 | 3 | 0 | 0 |
| Nhầm mã trích dẫn với vị trí đoạn được cấp | 2 | 0 | 2 | 2 |
| Tổng | 62 | 21 | 41 | 43 |

43 mục có cùng số đoạn nguồn nhưng ngược kết luận, 9 mục chọn hai đoạn khác nhau, 10 mục có một bên không chọn nguồn. Cùng chọn một đoạn không bảo đảm đoạn đó đủ căn cứ. Nhánh có RAG chiếm 15 bất đồng trên 254 mục, nhánh không RAG có 47 trên 251. Chưa thể quy bất đồng cho lỗi của một model.

Ví dụ, một bên chấp nhận phép đổi ký hiệu dãy, bên kia nghi ngờ miền chỉ số đã đổi. Với câu về chương trình lưu trên đĩa, một bên chấp nhận ý chính, bên kia phản đối phần thêm rằng chương trình không tiêu tốn tài nguyên. Hai lời giải Quiz dùng S1 bị đối chiếu với vị trí 6 và 11 trong gói chấm. Mã dùng khi sinh và vị trí khi chấm không cùng hệ đánh số.

## Thử nghiệm riêng

[16 tình huống tổng hợp](cases.json) do AI soạn sau bước phân tích. Mỗi dòng gồm chủ đề, đoạn nguồn, hai nhận định được hỗ trợ và hai nhận định sai hoặc thiếu căn cứ. Mỗi lô có bốn đoạn và bốn nhận định thuộc bốn tình huống khác nhau. Thứ tự được xáo với seed 259. Model chỉ nhận các đoạn và nhận định. Các phép kiểm tra loại trừ trùng nguyên văn với tập cũ, chưa loại trừ tương đồng ngữ nghĩa.

Dùng Claude Haiku 5.5 và Gemini 3.8 Flash. Mỗi cấu hình chấm cùng 64 mục. Hai model dùng lại kết quả gốc ở lô duy nhất có đầu vào không đổi sau tiền xử lý, nên [bộ lưu](responses.jsonl) có 94 phản hồi cho 96 lô logic. Không gọi lại model trên 505 mục gốc.

| Cấu hình | Claude cảnh báo sai / 32 | Gemini cảnh báo sai / 32 | Claude bỏ sót / 32 | Gemini bỏ sót / 32 |
|---|---:|---:|---:|---:|
| Chỉ dẫn hiện hành | 2 | 4 | 0 | 0 |
| Bổ sung quy tắc vào chỉ dẫn | 0 | 1 | 0 | 0 |
| Xử lý mã trước khi chấm, giữ chỉ dẫn gốc | 0 | 0 | 0 | 0 |

Cả sáu cảnh báo sai theo nhãn tạm tập trung ở nhóm trích dẫn. Chỉ bốn nhận định khác nhau bị ảnh hưởng. Hai model đều đã đạt trần ở ba nhóm còn lại nên chưa thấy bằng chứng thay đổi quy tắc suy luận có ích.

**Phạm vi áp dụng.** Chỉ xử lý mã nguồn trong bản sao lời giải Quiz và Practice gửi đi kiểm chứng. Giữ nguyên câu hỏi, phương án, dữ liệu đã lưu và chỉ dẫn gốc. Đánh giá nội dung và xác thực vị trí trích dẫn là hai việc riêng. Không xem kết quả chấm nội dung là xác nhận mã trích dẫn chính xác.

**Giới hạn.** Đây là tập phát triển nhỏ, có chủ đích và đã dùng để chọn cách xử lý. Các mục cùng tình huống phụ thuộc nhau. Thử nghiệm dùng nhận định ngắn, chưa mô phỏng đủ ngữ cảnh của lời giải dài hoặc ba bất đồng về lựa chọn đáp án. Bước tiếp theo là kiểm tra trên các lời giải mới có phương án nhiễu, mã nguồn, ký hiệu và nhãn giảng viên độc lập.

## Tái lập ngoại tuyến

Chạy từ thư mục backend. Lệnh thứ nhất kiểm tra đủ từng bất đồng. Lệnh thứ hai đối chiếu phản hồi với mã băm của model, chỉ dẫn và dữ liệu. Các chỉ số có giá trị 0 có thể vắng trong kết quả đếm.

```sh
.venv/bin/python -m scripts.r9_disagreements
.venv/bin/python -m scripts.r9_dev
.venv/bin/python -m pytest -q tests/unit/test_r9_dev.py tests/unit/test_module_review.py
```

Chỉ dùng `--live` với `scripts.r9_dev` khi muốn gọi OpenRouter tính phí cho các lô thiếu.
