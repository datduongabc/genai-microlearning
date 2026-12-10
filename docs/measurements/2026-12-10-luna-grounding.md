# Mô-đun GPT-6 Luna bị chặn xuất vì kiểm tra chất lượng, 2026-12-10

## Vì sao đo

Từ sửa A2 của bản rà soát 04/12, mô-đun có phần Nội dung trượt kiểm nguồn không xuất được sang Moodle hay SCORM cho đến khi giảng viên sửa hoặc bấm xác nhận giữ nguyên.
Lúc đo, câu Quiz/Practice trượt bước kiểm chất lượng cũng chặn xuất, cho đến khi giảng viên sửa câu đó (`app/export/lesson.py`, `failing_questions`). Quy tắc này đã đổi sau lần đo, xem mục cuối.
Chưa biết với GPT-6 Luna, model mặc định, bao nhiêu mô-đun sẽ bị chặn khi demo.

## Cách đo

- 8 tài liệu, hai mỗi môn, nạp qua API vào bản Docker trên máy: Lập trình nâng cao (Chap1, Chap2), Giải tích 1 (1, 2), Hệ điều hành (Chapter 4, 5), CNXH khoa học (Chapter1, 2). Môn Học máy không có bản ghi âm trên máy.
- `backend/scripts/luna_grounding_rate.py`: một mô-đun RAG mỗi tài liệu, ghim `openai-fast`, tắt fallback (như `generate_study_pairs.py`), code của nhánh này, rồi đọc mọi bước kiểm đã lưu.
- Chi phí: khoảng 0,32 USD cả nạp tài liệu (nhúng, đọc công thức) và sinh 8 mô-đun.
- Dữ liệu: `luna-grounding/modules.jsonl`.

## Kết quả

| Bước kiểm | Trượt |
| --- | ---: |
| Nội dung, kiểm nguồn (chặn xuất, có nút xác nhận) | 1/8 mô-đun |
| Câu Quiz/Practice, ít nhất một câu trượt (chặn xuất đến khi sửa câu) | 8/8 mô-đun |
| Câu Quiz/Practice trượt trên tổng số câu | 22/32 |

- Nội dung trượt duy nhất (CNXH khoa học, Chapter1): một câu nói Tuyên ngôn là dấu mốc *do* trình bày các vấn đề cơ bản, trong khi hai đoạn nguồn nêu hai ý mà không nói quan hệ nhân quả. Bước kiểm khắt khe đúng như thiết kế; giảng viên đối chiếu rồi bấm xác nhận là xuất được.
- Lý do câu hỏi trượt: lời giải thích có ý ngoài nguồn 6, đáp án đúng nổi bật so với phương án nhiễu 5, mức Bloom không khớp nhãn (câu "phân tích" nhưng chỉ cần nhận lại) 5, phương án nhiễu kém 4, hai phương án gần trùng 1, đáp án không có trong nguồn 1.
- Câu Quiz thứ ba trượt ở cả 8 mô-đun, nhưng vì nhiều lý do khác nhau (Bloom 2, giải thích 2, phương án nhiễu 1, đáp án ngoài nguồn 1, trùng phương án 1, lộ đáp án 1); câu này là câu khó nhất của mỗi mô-đun.

## Ý nghĩa cho demo

Với Luna, gần như mọi mô-đun cần giảng viên xem lại vài câu hỏi trước khi xuất; phần Nội dung hiếm khi chặn.
Chỉ 1/22 câu trượt vì đáp án không có trong nguồn; phần lớn là lỗi viết câu hỏi mà giảng viên sửa nhanh, hoặc là đánh giá của chính model kiểm (cùng Luna) mà người có thể không đồng ý.

## Thay đổi sau lần đo

Từ cùng ngày, câu trượt chỉ chặn xuất khi đáp án có thể sai: đáp án không có trong nguồn (Groundedness), câu không có đúng một đáp án bảo vệ được (Answerability), hoặc thiếu/rỗng phương án.
Các lỗi viết câu còn lại (giải thích, phương án nhiễu, lộ đáp án, mức Bloom, trùng phương án) hiện nhãn vàng "Nên xem lại" kèm lý do, mô-đun vẫn xuất được; câu chặn xuất giữ nhãn đỏ "Cần xem lại".
Migration `0063_question_blocking` xếp lại các câu đã lưu theo nhãn lý do của chúng.
Với chính 8 mô-đun trên: 20/22 câu trượt thành cảnh báo, 6/8 mô-đun xuất được ngay.
Hai mô-đun còn chặn đều vì đáp án: CNXH khoa học Chapter2 (một ý của đáp án không có trong nguồn) và Chapter1 (bước kiểm không chắc đáp án đã chọn là đáp án duy nhất; mô-đun này còn cần xác nhận phần Nội dung).

## Giới hạn

- 8 mô-đun, một lượt mỗi tài liệu; bước kiểm do chính Luna chấm, chưa đối chiếu với người.

## Dữ liệu từng câu (bổ sung 2026-12-10)

`modules.jsonl` chỉ lưu kết quả gộp đạt/trượt của từng câu, không đủ để đếm theo tiêu chí.
Hai tệp sau được xuất từ database của bản Docker sau khi chạy migration `0063_question_blocking` (trường `blocking` được tính lại từ `fail_reason` theo quy tắc mới):

- `luna-grounding/questions.jsonl`: 32 câu Quiz/Practice, mỗi câu có `passed`, `blocking`, `fail_reason` gốc và `failed_criteria` tách từ `fail_reason`.
- `luna-grounding/export-decisions.jsonl`: mỗi mô-đun có kết quả kiểm Nội dung, số câu chặn xuất, và có xuất được mà không sửa hay không theo quy tắc mới (6/8).

Đếm theo tiêu chí trên 22 câu trượt: Wording 9, Bloom's level 8, Explanation groundedness 7, Distractors 4, Syntax/IWF 1, Groundedness 1, Answerability 1; 14 câu trượt một tiêu chí, 7 câu hai, 1 câu ba.
