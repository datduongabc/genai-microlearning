# Chấm chéo các đoạn bằng chứng được gắn cờ

[Bộ 200 câu có nhãn đề xuất](questions-200-audited.json) · [Lý do của từng model](decisions.json) · [Thống kê](summary.json)

## Kết quả ngày 21/12/2026

Sau khi mất thư mục tạm, chạy lại toàn bộ 10 lô bằng đúng giáo trình, mã băm, prompt và mức medium. Kết quả dưới đây chỉ dùng lần chạy hoàn chỉnh đã lưu, không ghép các lượt sinh cũ.

Hai model thống nhất toàn bộ tập bằng chứng tối thiểu ở 50/68 câu (73,53%). Có 10 câu thống nhất một phần, 8 câu không có tổ hợp chung. Không suy rộng tỷ lệ này ra 200 câu vì chỉ xét những câu đã gắn cờ.

Trong 50 câu đồng thuận, 19 câu chỉ có đúng tổ hợp gốc. 31 câu có đề xuất khác hoặc thêm lựa chọn. Có 24 câu mà một đoạn đã đủ, 13 câu có nhiều lựa chọn. Hai nhóm sau có giao nhau. Ví dụ Shell q14, đoạn 03-352 đã mô tả cả đổi tên lẫn di chuyển vào thư mục hiện tại. Đoạn 03-389 minh họa thêm bằng lệnh. Với Shell q18, chỉ Gemini chấp nhận 04-31 thay cho 04-76 nên không tự động thêm lựa chọn này.

| Lượt bị gắn cờ | Cùng tổ hợp đủ | Đủ theo hai cách khác nhau | Chỉ một model thấy đủ | Cả hai thấy thiếu |
|---|---:|---:|---:|---:|
| Đủ ID gốc, 23 lượt | 21 | 1 | 1 | 0 |
| Rút một ID, 48 lượt | 27 | 2 | 7 | 12 |

Ưu tiên xem lại 12 lượt mà cả hai model đều thấy thiếu nhưng R9 từng chấm đúng và có căn cứ. Có thể tìm trong decisions.json với arms.missing bằng neither. Hai model đánh giá câu hỏi có thể trả lời đầy đủ không, còn R9 đánh giá nội dung của câu trả lời thực tế. Hai phép đo có thể khác nhau khi câu trả lời thiếu một phần yêu cầu.

## Độ nhạy Top 5 trên 200 câu

Giữ nguyên thứ hạng và cho phép thêm các tổ hợp đồng thuận hoàn toàn bên cạnh nhãn gốc. Việc chỉ thêm phương án có thể làm điểm tăng hoặc giữ nguyên. Đây là phân tích sau khi xem lỗi, không thay thế benchmark đã khóa và không đo cải tiến thuật toán.

| Phương pháp | Nhãn gốc | Cho phép thêm tổ hợp |
|---|---:|---:|
| BM25 | 98 | 111 |
| Dense | 149 | 157 |
| Hybrid | 139 | 148 |
| Weighted 4:1 | 146 | 154 |
| Weighted có điều kiện | 141 | 149 |
| Hybrid + Jev | 153 | 159 |
| Xen kẽ | 161 | 168 |

## Thiết kế

Từ [kết quả R9](../summary.json), chọn 23 lượt có đủ ID nhưng không đạt đồng thời đúng và có căn cứ, cùng 48 lượt vẫn đạt sau khi rút một ID. Ba câu xuất hiện trong cả hai nhóm. Hai model chấm 68 câu riêng biệt, không đếm đôi ba câu này khi đo đồng thuận.

Mỗi câu có bốn đoạn từ hợp của hai ngữ cảnh. Đảo thứ tự theo model và mã câu, đổi tên thành A, B, C, D. Claude Opus 5.5 Medium và Gemini 4 Neon Medium nhận câu hỏi và các đoạn văn theo lô từng môn. Không cung cấp đáp án, nhãn gốc, xếp hạng, điều kiện gắn cờ, kết quả R9 hay phản hồi của model kia. Mỗi model được yêu cầu tự trả lời và tìm mọi tổ hợp tối thiểu đủ chứng minh câu trả lời trong bốn đoạn. Kiểm tra ID, loại tổ hợp lặp và báo lỗi khi một tập chứa tập khác đã liệt kê. Cả hai họ model cũng từng tham gia soạn câu hỏi. Đây là đánh giá AI, chưa có người thẩm định.

Nguồn học liệu, giấy phép CC BY 4.0 và phiên bản gốc được ghi trong [hồ sơ năm môn](../README.md). Các ID nguồn chỉ có ý nghĩa trong môn tương ứng. Mỗi tệp JSONL chứa một phản hồi theo dòng với thứ tự trường gồm mã câu, các tổ hợp, câu trả lời và lý do. Tra mapping trong decisions.json để đổi chữ cái thành ID.

## Cách dùng nhãn

Giữ nguyên required và answer ở cả 200 câu. candidate_sets là danh sách tổ hợp đề xuất, mỗi tổ hợp yêu cầu đủ mọi ID trong đó. Chỉ cần thỏa một tổ hợp. Giá trị null có nghĩa chưa đề xuất, không hàm ý câu hỏi không có đáp án.

- exact ghi nhận hai model chọn cùng danh sách tổ hợp không rỗng sau khi chuẩn hóa thứ tự. Đây là đồng thuận về bằng chứng, chưa chứng minh hai câu trả lời tương đương.
- partial có tổ hợp chung nhưng hai danh sách khác nhau.
- disjoint không có tổ hợp chung, ít nhất một model tìm được bằng chứng.
- both_insufficient nghĩa là cả hai không tìm được tập đủ trong bốn đoạn.
- unreviewed chỉ các câu không được chọn trong đợt này.

Trong decisions.json, arms cho biết khả năng tìm được bằng chứng trong ba đoạn của từng lượt bị gắn cờ. same_evidence nghĩa là có ít nhất một tổ hợp chung nằm trọn trong ngữ cảnh. different_evidence nghĩa là hai model đều thấy có thể trả lời nhưng dựa trên tổ hợp khác nhau. split chỉ một model tìm thấy tập đủ, neither là không model nào tìm thấy. Đây không phải chấm lại câu trả lời Luna.

## Tái lập

Chạy từ backend với dữ liệu lưu trong repo, không cần gọi API.

```sh
.venv/bin/python -m scripts.audit_course_labels
.venv/bin/python -m pytest -q tests/unit/test_audit_course_labels.py
```

Để tạo lại đầu vào từ các gói giáo trình đã khóa, dùng --prepare THU_MUC_NGUON --folder THU_MUC_DE. Mỗi model nhận nội dung tệp .prompt tương ứng. Lưu phản hồi thành .prompt.out cạnh đề. Dùng --folder THU_MUC_DE riêng để nhập phản hồi sau khi đã sao lưu kết quả hiện tại. Lượt sinh mới có thể khác lượt được lưu.
