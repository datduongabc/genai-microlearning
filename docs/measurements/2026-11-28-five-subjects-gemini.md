# Năm môn trên stack compose với Gemini Embedding, Jev và GPT-6 Luna, 2026-11-28

Lặp lại lần đo `2026-11-08-jev-five-subjects.md` trên code hiện tại (`main` tại `53fd25e` cùng bản sửa U+0000 của nhánh này): tải tài liệu lên, hỏi chat, sinh module, qua HTTP như một giảng viên.
Bảng nạp tài liệu trong báo cáo vẫn là số của Qwen3 chạy trong hệ thống; từ 22/11 việc nhúng do Gemini Embedding làm qua mạng.

## Cách đo

- Stack `docker compose` của repo trên một máy (WSL, 12 GB RAM): một `backend`, một `worker` (4 luồng job), gateway LiteLLM tới OpenRouter, Jev `jev-1.14.0`.
- Model: `openai-fast` (GPT-6 Luna) cho chat và module; đọc lại công thức: `claude-fast`; phiên âm: `whisper-large-v3-turbo` qua OpenRouter; nhúng: `embed-default` (Gemini Embedding, 768 chiều).
- `scripts/measure_subjects.py` với `MODEL=openai-fast` và bộ câu hỏi `chat-eval-gemini/questions.json`, một tài khoản mới, mỗi môn một khóa học mới; tải từng tệp rồi chờ `embedded`, hỏi 10 câu, sinh hai module từ hai tệp đầu.
- Giới hạn 3 module mỗi ngày của tài khoản chưa liên kết Moodle được nâng lên 1.000 cho lần đo (`NON_TEACHER_DAILY_GENERATION_LIMIT` trong môi trường của lệnh `compose up`, không sửa `devops/.env`), và trả lại sau.
- Một lần chạy, một người dùng, từ Việt Nam. Kết quả thô: `subjects-2026-11-28/run.jsonl`.
- Lần chạy đầu dừng giữa chừng (giới hạn module, và token đăng nhập hết hạn vì script không đăng nhập lại); dữ liệu của nó đã được xoá và script nay đăng nhập lại trước mỗi bước.

## Nạp tài liệu

`docs/documents` nay còn 14 tệp (mỗi môn ba, Học máy hai), so với 23 tệp ngày 08/11; bảng so cùng tệp.

| Tệp | MB | 08/11 (Qwen3) | 28/11 (Gemini) |
| --- | ---: | ---: | ---: |
| Chap1_Encapsulation.pptx | 2,9 | 54,8 s | 6,1 s |
| Chap2_Inheritance.pptx | 2,5 | 18,2 s | 6,1 s |
| Chap3_Polymorphism.pptx | 2,1 | 6,1 s | 4,1 s |
| 1. Giới hạn dãy số.pdf | 1,2 | 46,5 s | 16,1 s |
| 2. Giới hạn và liên tục hàm một biến.pdf | 0,5 | 34,4 s | 18,2 s |
| 3. Đạo hàm và vi phân.pdf | 1,8 | 66,7 s | 28,3 s |
| Week02.mp4 | 401,2 | 74,4 s | 33,5 s |
| Week04.mp3 | 83,3 | 45,0 s | 24,6 s |
| Chapter 4_Threads & Concurency.pdf | 1,6 | 20,2 s | 10,1 s |
| Chapter 5_CPU Scheduling.pdf | 3,2 | 32,3 s | 16,2 s |
| Chapter 6_Synchronization Tools.pdf | 1,5 | 22,3 s | 8,1 s |
| Chapter 3.pptx | 2,9 | 8,1 s | 4,1 s |
| Chapter1.pptx | 3,5 | 16,2 s | 8,1 s |
| Chapter2.pptx | 7,7 | 16,2 s | 8,1 s |
| **Trung bình** | | **33,0 s** | **13,7 s** |

- 14/14 tệp `embedded`. Thời gian tính từ lúc xin chỗ tải lên tới lúc tệp `embedded`, hỏi trạng thái mỗi 2 s.
- Giải tích vẫn chậm nhất trong các PDF: trang có công thức vỡ được đọc lại bằng model ảnh (`claude-fast`); một trang (trang 38 của "Đạo hàm") giữ cảnh báo `formula_unverified`.
- Video và audio: phiên âm thật (Week02 60.440 ký tự, 93 đoạn; Week04 49.645 ký tự, 80 đoạn), cắt thành các khúc phiên âm song song.
- Che dữ liệu lúc nạp: bốn tệp có một email bị thay bằng nhãn.
- Phần nhanh hơn chủ yếu là bước nhúng: Qwen3 chạy trên CPU của chính máy đó, còn Gemini Embedding trả lời qua mạng.

## Chat

50 câu, mỗi môn 10, lần lượt, câu đầu của một cuộc trò chuyện mới mỗi lần.

- 50/50 trả về 200. Chữ đầu tiên: trung bình 3,27 s, trung vị 3,33 s, p95 4,54 s; cả câu trả lời: trung bình 3,39 s, p95 5,06 s (từ Việt Nam; 08/11: 2,05 s trung bình với Gemini 3.5 Flash Lite).
- Chỉ 14/50 câu có tài liệu nguồn trong số tệp còn lại ở `docs/documents`; cả 14 câu đều trích đúng đoạn nguồn. 36 câu còn lại hỏi về tệp không được tải lên lần này, nên lần này chỉ đo độ trễ chat, không đo chất lượng (chất lượng ở `2026-11-28-chat-luna.md`).

## Module

10/10 `done`, không lỗi. Từ lúc gửi yêu cầu tới khi job `done` (hỏi mỗi 5 s): trung bình 222 s, trung vị 235 s, từ 106 s tới 327 s; khớp với 192 s trung bình của 10 module sinh trực tiếp trong `2026-11-28-luna-modules.md`.

## Chi phí

0,488 USD cho cả lần chạy (đọc `data.usage` của khoá OpenRouter trước và sau): phiên âm hai tệp Học máy, đọc lại công thức, nhúng, 50 câu chat, 10 module.

## Giới hạn

- Một lần chạy, một người dùng, không tải song song: đây là độ trễ của một người, không phải năng lực chịu tải.
- Thời gian đo từ Việt Nam; trên AWS ở Singapore mọi lời gọi ra ngoài đều gần hơn.
