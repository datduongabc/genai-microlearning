# R9 trước khi xuất bản Moodle

**Kết quả tạm thời, 10/20 module trên 5/10 chủ đề.** OpenRouter trả HTTP 402 khi hết credit. [Tổng hợp](summary.json) chỉ tính các cặp hoàn chỉnh trong [dữ liệu đo](runs/). Danh sách `missing_pairs` ghi năm nguồn còn thiếu. Các chủ đề hoàn thành trước có thể dễ xử lý hơn phần còn lại.

| Model sinh / kiểm | Bài | Sinh (s) | Kiểm R9 (s) | Toàn lượt (s) | USD cả nhóm | Mục cảnh báo | Bài có cảnh báo | Bài bị chặn |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Gemini / Claude | 5 | 228,03 | 26,60 | 267,00 | 1,20471 | 20/217 | 3/5 | 0/5 |
| Claude / Gemini | 5 | 256,35 | 40,11 | 302,13 | 0,55430 | 4/198 | 3/5 | 2/5 |
| Chung | 10 | 246,14 | 29,49 | 287,52 | 1,75901 | 24/415 | 6/10 | 2/10 |

Thời gian là trung vị từng cột. Toàn lượt cộng thời gian chuẩn bị, sinh, kiểm và dựng thử của từng bài trước khi lấy trung vị. Các lượt chạy song song, lô chính dùng tối đa sáu tiến trình. Hai model cùng đổi vai nên chưa thể tách ảnh hưởng của người viết và người kiểm.

R9 cảnh báo 23/237 câu nội dung, 1/98 bước ví dụ, 0/40 đáp án và 0/40 lời giải. Trong tám bài qua hai điều kiện về nội dung và câu hỏi của Moodle, năm bài có cảnh báo. Một trong hai bài bị chặn không có cảnh báo R9. Nên ưu tiên giảng viên đối chiếu các câu nội dung với nguồn. Chưa có nhãn giảng viên để xác định cảnh báo đúng hoặc sai. 10 bài này chỉ lưu tên mục và kết luận, còn cơ sở dữ liệu tạm đã xóa, nên không thể đưa giảng viên chấm lại các cảnh báo. Từ các lượt sau, script lưu thêm câu được kiểm, bối cảnh, lý do và số đoạn nguồn. Các mục cùng bài có liên hệ với nhau.

## Phạm vi và chi phí

Mỗi chủ đề dùng lại các đoạn nguồn, tên chủ đề và mục tiêu có sẵn từ một gói RAG tại commit `2584e49`. Mỗi lượt tạo dữ liệu riêng trong PostgreSQL tạm, nhúng nguồn, chạy pipeline sinh tiếng Việt với truy xuất và tự kiểm, lưu đủ sáu thành phần rồi kiểm bản đã lưu bằng model còn lại. R9 xét nội dung, ví dụ, đáp án và lời giải. Slide được sinh nhưng không được R9 chấm riêng. Bước cuối gọi `content_review_required`, `failing_questions` và dựng chương Book với công thức Moodle. Không tải tệp, lập kế hoạch lại, đo hàng đợi, thao tác giao diện hay kết nối Moodle. Không xuất bản.

Dùng Gemini 3.8 Flash và Claude Haiku 5.5 qua bộ chuyển tiếp cục bộ đọc cấu hình OpenRouter của dự án. Trong 379 phản hồi của 10 bài hoàn chỉnh, tổng `usage.cost` là 0,00780 USD chuẩn bị nguồn, 1,55498 USD sinh và 0,19623 USD kiểm R9. Chưa tính 1.572 phản hồi Jev, hạ tầng và công duyệt.

Sáu [lượt gián đoạn](runs/interrupted/) ghi nhận thêm 0,32450 USD. Tổng chi phí OpenRouter quan sát được ít nhất 2,08351 USD. Phiên bản đầu chỉ lưu cuối mỗi bước nên thiếu một số cuộc gọi đang xử lý khi nhóm tiến trình dừng. Hai cặp chưa bắt đầu. Bản chạy tiếp lưu sau từng phản hồi, ngừng gửi yêu cầu OpenRouter mới khi nhận 402 và giữ riêng lịch sử gián đoạn. Cơ sở dữ liệu tạm đã được dọn nên bài dở phải sinh lại.

## Tái lập từ thư mục backend

Tổng hợp ngoại tuyến bằng lệnh sau. Bỏ `--partial` để bắt buộc đủ 20 bài.

```sh
d=../docs/measurements/module-study/r9-e2e
uv run python -m scripts.summarize_r9_modules "$d/runs" --partial
```

Chạy tiếp có tính phí, cần Docker, OpenRouter và TypeSafe. Nên dùng bản sao thư mục dữ liệu để giữ nguyên mốc báo cáo này. Các bài đã hoàn tất sẽ được bỏ qua.

```sh
work=$(mktemp -d)
cp -R "$d/runs" "$work/runs"
uv run python -m scripts.measure_r9_modules --env ../devops/.env --out "$work/runs"
uv run python -m scripts.summarize_r9_modules "$work/runs" > "$work/summary.json"
```
