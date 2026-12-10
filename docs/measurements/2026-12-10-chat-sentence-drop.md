# Bộ lọc câu không có nguồn của chat, đo với GPT-6 Luna, 2026-12-10

## Vì sao đo

Từ khi sửa A4 của bản rà soát 04/12, chat chỉ gửi những câu có mã nguồn trỏ đúng một đoạn trong prompt; câu không có mã bị xóa, và câu trả lời không còn câu nào thì thành "Tài liệu môn học không đề cập nội dung này".
Chưa ai đo bộ lọc này xóa bao nhiêu và xóa những gì.

## Cách đo

- Script `backend/scripts/chat_sentence_drop.py`, ghim `openai-fast` (GPT-6 Luna), tắt fallback, một lượt hỏi không có lịch sử; ghi văn bản gốc của model bên cạnh câu trả lời người hỏi nhận.
- Bộ 50 câu: 50 câu của lần đo chat 07/11 (`chat-eval/answers-gemini-fast-v2.jsonl`), dùng lại đúng 8 đoạn đã đưa cho model ở mỗi câu.
- Bộ đối chứng 40 câu: 10 câu mỗi môn của bộ 250 câu (`chunking/truy_van.json`), trên 8 tài liệu nạp mới qua API vào bản Docker trên máy (Lập trình nâng cao, Giải tích 1, Hệ điều hành, CNXH khoa học, hai tệp mỗi môn), tìm đoạn đúng như chat (Gemini Embedding, BM25, Jev). Bộ này không dùng để sửa code hay prompt.
- Để so cùng một bộ lọc, văn bản gốc của mọi lượt được lọc lại bằng code cuối cùng, cho văn bản đến từng mẩu 3 ký tự như khi stream.
- Chi phí: khoảng 0,06 USD cho bốn lượt (2 × 50 câu, 2 × 40 câu) và 10 lượt hỏi lặp.
- Dữ liệu: `chat-sentence-drop/` (văn bản gốc từng câu, tóm tắt trong `ket_qua.json`). Hai tệp của bộ 50 câu được ghi trước khi script thêm hai trường `contexts` và `instruction`.

## Bộ lọc cũ xóa nhầm những gì

Với prompt và bộ lọc trên `main` trước lần sửa này, 7/50 câu trả lời mất chữ, giữ 94,0% số chữ; một câu thành "không đề cập".
Những câu bị mất thường là câu quan trọng nhất:

| Loại | Ví dụ thật | Người hỏi nhận được |
| --- | --- | --- |
| Model chỉ gắn mã ở cuối đoạn | "It prints `Subclass`. The `obj` reference ... [S1]" | mất câu trả lời "It prints `Subclass`." |
| Chữ viết tắt tên người | "... là C. Mác và Ph. Ăngghen. [S1]" | "Ăngghen. [S1]" |
| Công thức đang đến dở | "Kết quả cuối cùng là \\[ I = ... \\] [S1]" | "Tài liệu môn học không đề cập nội dung này." |
| Câu viết tiếp sau công thức | "ta có \\[ ... \\] do f'(0)=1. [S1]" | chỉ còn "do f'(0)=1." |
| Danh sách đánh số | "1. Make ... [S1] 2. Create ... [S1]" | mất số thứ tự và dòng mới |
| Câu hỏi trích trong ngoặc kép | "nêu câu hỏi “Thế nào là ...? Cực quyền?” bên cạnh ... [S1]" | chỉ còn phần từ "bên cạnh" |

## Sửa

- Code (`app/generation/inline_citations.py`, `app/chat/service.py`): không cắt câu sau chữ viết tắt tên người, sau số thứ tự của mục danh sách, hay trong ngoặc kép “...”; chưa cắt khi công thức hoặc đoạn code chưa đóng; dòng dẫn vào công thức và dòng viết tiếp bằng chữ thường thuộc cùng câu với công thức; dấu xuống dòng sau mã nguồn được giữ. Câu không có mã nguồn hoặc mã bịa vẫn bị xóa như trước.
- Prompt: nói rõ phải gắn mã ở cuối mỗi câu, kể cả câu trả lời ngắn đầu tiên và câu dẫn vào công thức, và câu không có mã riêng sẽ bị xóa; kèm một ví dụ hai câu.

## Kết quả, cùng bộ lọc mới

| Bộ câu | Prompt | Model tự nói "không đề cập" | Câu trả lời mất chữ | Số chữ giữ lại |
| --- | --- | ---: | ---: | ---: |
| 50 câu | cũ | 0 | 4/50 | 96,2% |
| 50 câu | mới | 0 | 0/50 | 100% |
| Đối chứng 40 câu | cũ | 2 | 5/38 | 94,7% |
| Đối chứng 40 câu | mới | 4 | 0/36 | 100% |

- Riêng phần code, không đổi prompt, cứu được câu Giải tích thành "không đề cập" và câu tên người.
- Prompt mới bỏ được loại lỗi còn lại (mã chỉ ở cuối đoạn) ở cả bộ đối chứng.
- Prompt mới có 4 câu model tự nói "không đề cập" so với 2. Một câu khác nhau thật ("ai khởi xướng cải cách năm 1978"): hỏi lại 5 lần mỗi prompt, prompt cũ trả lời 3/5, prompt mới 2/5, vì đoạn nguồn nêu tên Đặng Tiểu Bình nhưng không nói ông khởi xướng; câu còn lại, prompt cũ cũng nói tài liệu không nêu rõ. Không thấy prompt mới làm model từ chối nhiều hơn, nhưng 40 câu không đủ để loại trừ.

## Giới hạn

- Bộ lọc chỉ kiểm mã nguồn có trỏ đúng một đoạn trong prompt, không kiểm câu đó có đúng với đoạn ấy; prompt mới làm model gắn mã cho nhiều câu hơn, nên phần kiểm câu có đúng nguồn vẫn là của bước đánh giá faithfulness; lần đo faithfulness với Luna (`2026-11-28-chat-luna.md`) có trước bộ lọc và prompt này, chưa chạy lại.
- Một model, mỗi câu một lượt; hai bộ câu có 90 câu.
