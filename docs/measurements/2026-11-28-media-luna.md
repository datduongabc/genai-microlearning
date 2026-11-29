# Flashcard và video với GPT-6 Luna sau khi đổi cách sinh, 2026-11-28

Cách sinh flashcard và lời thoại video đổi ngày 26/11 (PR #204: không còn khớp riêng một môn, cảnh sơ đồ Mermaid, giảng viên chọn khái niệm), sau lần đo bốn model (`2026-11-16-four-models-rest.md`).
Lần này đo lại với model mặc định `openai-fast` (GPT-6 Luna) qua API thật.

## Cách đo

- Stack `docker compose` của repo (image dựng lại từ `main` tại `53fd25e` cùng bản sửa U+0000 của nhánh này), các tài liệu vừa nạp ở `2026-11-28-five-subjects-gemini.md`.
- Mỗi môn: tài liệu đầu theo tên; một bộ flashcard và một lời thoại video, toàn tài liệu (không đặt trọng tâm), tiếng Việt, model mặc định.
- Hai video (Giải tích, Hệ điều hành) được vẽ hình rồi dựng thành tệp video, giọng `voice-heygen`.
- Script: `media-2026-11-28/media_run.py`, chạy trong container `backend` với token của giảng viên lần đo; kết quả thô: `media-2026-11-28/run.jsonl`.

## Flashcard

| Môn | Tài liệu | Thẻ | Thời gian | USD |
| --- | --- | ---: | ---: | ---: |
| CNXH khoa học | Chapter1.pptx | 11 | 35 s | 0,0030 |
| Giải tích 1 | 1. Giới hạn dãy số.pdf | 5 | 15 s | 0,0015 |
| Hệ điều hành | Chapter 4_Threads & Concurency.pdf | 4 | 15 s | 0,0016 |
| Lập trình nâng cao | Chap1_Encapsulation.pptx | 9 | 25 s | 0,0022 |
| Học máy | Week02.mp4 | 4 | 15 s | 0,0015 |

- 5/5 bộ ở trạng thái `draft`, không lỗi, không thẻ nào bị bước kiểm chứng gắn cờ.
- Thời gian tính tới khi bộ thẻ xong, hỏi trạng thái mỗi 5 s.

## Lời thoại video

| Môn | Cảnh | Câu bị gắn cờ | Thời lượng ước tính | Thời gian sinh |
| --- | ---: | ---: | ---: | ---: |
| CNXH khoa học | 8 | 7 | 227 s | 75 s |
| Giải tích 1 | 8 | 4 | 206 s | 80 s |
| Hệ điều hành | 9 | 1 | 247 s | 100 s |
| Lập trình nâng cao | 9 | 6 | 252 s | 100 s |
| Học máy | 9 | 5 | 230 s | 90 s |

- 5/5 lời thoại ở trạng thái `draft`, không lỗi.
- "Câu bị gắn cờ" là các mục mà bước kiểm chứng (một model khác hãng đọc từng câu so với đoạn nguồn nó trích) thấy chưa có căn cứ; chúng chỉ được đánh dấu cho giảng viên xem, không bị xoá.

## Dựng video

| Môn | Vẽ hình | Dựng | Độ dài video |
| --- | --- | ---: | ---: |
| Giải tích 1 | không có cảnh minh hoạ nào cần vẽ | 30 s | 194,5 s |
| Hệ điều hành | không có cảnh minh hoạ nào cần vẽ | 35 s | 209,3 s |

- Cả hai lời thoại không có cảnh ảnh minh hoạ: cách sinh mới dùng chữ, công thức, code, bảng và sơ đồ Mermaid, vẽ bằng trình duyệt trong lúc dựng, nên không tốn tiền ảnh.
- Cả hai video dựng xong ở trạng thái `ready`, không có vấn đề nào chặn việc dựng.

## Chi phí

0,089 USD cho cả bước (5 bộ flashcard, 5 lời thoại kèm kiểm chứng, giọng đọc cho hai video), đọc `data.usage` của khoá OpenRouter trước và sau; giọng `voice-heygen` cũng đi qua OpenRouter.
Ngày 16/11 mỗi video tốn 0,11-0,19 USD, chủ yếu là tiền ảnh.

## Giới hạn

- Một lần mỗi tài liệu; không có judge chấm chất lượng thẻ hay lời thoại, chỉ có cờ của bước kiểm chứng.
- Số câu bị gắn cờ ở video còn cao (1 đến 7 trên 8-9 cảnh), giảng viên cần xem trước khi giao.
