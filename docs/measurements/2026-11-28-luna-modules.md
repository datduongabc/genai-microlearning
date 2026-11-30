# Mô-đun do GPT-6 Luna sinh: rubric v3 và thời gian, chi phí, 2026-11-28

GPT-6 Luna (`openai-fast`) là model mặc định từ PR #118, nhưng hai bộ cặp đã chấm (`2026-11-27-rubric-v3-judge.md`) đều do Gemini 3.5 Flash Lite và DeepSeek sinh, và chưa có lần đo nhiều lần cho thời gian, chi phí sinh một mô-đun bằng Luna.

## Cách sinh

- Một bản sao tạm của database dev, trong RAM (`pg_dump` rồi `pg_restore`, chỉ đọc database dev), migration 0059, Gemini Embedding, Jev.
- Đúng 10 tài liệu của bộ Gemini và bộ DeepSeek (`2026-11-07-module-study-pairs.md`), hai mỗi môn, ở các môn "Đo ...".
- `scripts/generate_study_pairs.py --model openai-fast`: sinh một mô-đun RAG ở chế độ thí nghiệm (không fallback), rồi bản không RAG cùng Learning Objective; gói ở `module-study/packets-luna/`.
- Code của `main` tại `53fd25e` (sau PR #214); đo từ máy ở Việt Nam qua gateway và OpenRouter.

## Rubric v3

`scripts/run_judge.py --judges claude-fast,gemini-flash`: Claude Haiku 5.5 và Gemini 3.8 Flash, cả hai khác hãng với Luna; Claude cũng là judge của hai bộ trước.
40/40 lượt chấm, mỗi lượt do đúng model judge phục vụ (`judge-v3-luna.jsonl`). Wilcoxon theo cặp, Holm trên chín tiêu chí.

### Riêng bộ Luna, 10 cặp

| Tiêu chí | Judge | Không RAG | RAG | Holm p |
| --- | --- | ---: | ---: | ---: |
| Không bịa thông tin (`hallucination_score`) | Claude | 3,20 | 4,50 | 0,035 |
| Không bịa thông tin | Gemini | 4,20 | 4,80 | 1,000 |

- Không tiêu chí nào khác khác biệt sau hiệu chỉnh, với cả hai judge.
- Mô-đun có ít nhất một chỗ bịa: Claude 5/10 RAG so với 10/10 không RAG (McNemar p 0,062); Gemini 2/10 so với 6/10 (p 0,125).
- Gemini cho gần như mọi tiêu chí 4,7 đến 5,0 ở cả hai nhóm, nên khó thấy khác biệt; độ đồng thuận giữa hai judge: kappa -0,04 đến 0,34, AC2 0,80 đến 0,99.
- Phân tích: `module-study/analysis-v3-luna.json`.

### Gộp ba bộ, 29 cặp (Gemini Flash Lite 10, DeepSeek 9, Luna 10)

Chỉ Claude chấm cả ba bộ; GPT-6 Luna chấm hai bộ đầu (19 cặp), Gemini 3.8 Flash chấm bộ Luna (10 cặp).

| Tiêu chí | Judge | n | Không RAG | RAG | Holm p |
| --- | --- | ---: | ---: | ---: | ---: |
| Không bịa thông tin | Claude | 29 | 2,97 | 4,14 | < 0,001 |
| Chính xác | Claude | 29 | 4,10 | 4,55 | 0,013 |
| Đầy đủ | Claude | 29 | 3,79 | 4,28 | 0,045 |
| Không bịa thông tin | GPT-6 Luna | 19 | 2,21 | 3,37 | 0,018 |

- Mô-đun có ít nhất một chỗ bịa theo Claude: 20/29 RAG so với 27/29 không RAG, McNemar p 0,039.
- Không tiêu chí nào cho thấy RAG kém hơn sau hiệu chỉnh.
- Phân tích: `module-study/analysis-v3-three-sets.json`.

### Chấm lại bộ Luna đã làm sạch, 2026-11-29

Làm sạch 34 trong 40 câu Quiz/Practice của nhóm RAG bằng `backend/scripts/blind_study_packets.py` và giữ nguyên 10 gói không RAG.
Sau khi làm sạch, cả 20 gói đều không còn ký hiệu nội bộ `S1` đến `S5` trong câu hỏi, lựa chọn và giải thích.
Mỗi cặp giữ nguyên mã, đáp án và bộ đoạn nguồn chung.
SHA-256 của danh sách `sha256sum` theo thứ tự tên tệp là `53c85972be05118c4c7ff596fa6e51723dba9ea9c4db4b49087ec7112e4a7218`.
Dùng bản sao này để nhập nghiên cứu cho giảng viên.

Claude Haiku 5.5 và Gemini 3.8 Flash hoàn thành 40 lượt chấm trong [kết quả chấm lại](module-study/judge-v3-luna-clean.jsonl).
Với 10 cặp Luna, điểm Không bịa thông tin theo Claude là 4,60 cho RAG và 3,10 cho không RAG (Wilcoxon Holm p = 0,070).
Mô-đun có ít nhất một chỗ bịa theo Claude là 3/10 RAG và 10/10 không RAG (McNemar p = 0,016).
Không tiêu chí Wilcoxon nào đạt ngưỡng 0,05 sau hiệu chỉnh Holm ở riêng bộ Luna với cả hai judge.

Khi ghép 10 cặp Luna đã chấm lại với 19 cặp lịch sử, điểm Không bịa thông tin theo Claude là 4,17 cho RAG và 2,93 cho không RAG (Wilcoxon Holm p < 0,001).
Chính xác (Holm p = 0,0022) và Đầy đủ (Holm p = 0,0124) cũng cao hơn ở nhóm RAG.
Mô-đun có ít nhất một chỗ bịa theo Claude là 18/29 RAG và 27/29 không RAG (McNemar p = 0,012).
Các lượt chấm gốc và phép đo sinh mô-đun vẫn được lưu theo các mục tương ứng ở trên.

Tạo lại các gói và phân tích kết quả từ thư mục `backend/`:

```sh
PYTHONPATH=. uv run python scripts/blind_study_packets.py \
  ../docs/measurements/module-study/packets-luna --out /tmp/packets-luna-clean
PYTHONPATH=. uv run python scripts/analyze_study.py \
  ../docs/measurements/module-study/judge-v3-luna-clean.jsonl
PYTHONPATH=. uv run python scripts/analyze_study.py \
  ../docs/measurements/module-study/judge-v3.jsonl \
  ../docs/measurements/module-study/judge-v3-deepseek.jsonl \
  ../docs/measurements/module-study/judge-v3-luna-clean.jsonl
```

### Đo A/B prompt sinh ví dụ trên GPT-6 Luna

Chạy lại riêng bước sinh Example cho 10 gói RAG Luna, với prompt tại `53fd25e` và prompt yêu cầu mô tả lựa chọn sai dưới dạng giả định.
Mỗi cặp dùng cùng mục tiêu, nội dung bài và đoạn nguồn theo thứ tự trong gói nghiên cứu đã xuất.
Các đoạn nguồn cố định này có thể khác danh sách truy hồi lúc sinh bài gốc.
Giữ nguyên mọi thành phần ngoài ví dụ và xáo thứ tự 20 gói để Claude Haiku 5.5 chấm mù theo rubric v3.
Gateway xác nhận đúng model cho cả 20 lượt sinh và 20 lượt chấm, với tổng chi phí báo cáo là 0,133 USD.

- Khẳng định lỗi “thường gặp” hoặc “dễ mắc” giảm từ 4/20 ví dụ trong 3/10 mô-đun xuống 0/20 ví dụ.
- Claude đánh dấu ví dụ có khẳng định thiếu căn cứ ở 3/10 mô-đun với prompt cũ và 0/10 với prompt mới (McNemar hai phía p = 0,250).
- Điểm Không bịa thông tin trung bình tăng từ 4,60 lên 4,90 (Wilcoxon theo cặp, p chưa hiệu chỉnh = 0,250).
- Cả hai prompt đạt 5,00/5 ở tiêu chí Ví dụ và lời giải, với 20/20 ví dụ có các bước và kết luận.
- Một gói dùng prompt mới còn bị đánh dấu ở lời giải quiz, một phần giữ nguyên trong hai gói của cặp đó.

Ba mô-đun từng bị đánh dấu trong lần chấm bộ Luna đã làm sạch không lặp lại lỗi ngay cả khi sinh lại bằng prompt cũ.
Các lỗi cùng kiểu xuất hiện ở ba mô-đun khác của lượt đo này.
Phép đo kiểm tra lỗi trong bước sinh ví dụ trên bộ tài liệu đã biết và dùng một judge.
Xem [đầu ra và phiếu chấm A/B](module-study/example-prompt-luna-ab.jsonl).

### Mở rộng A/B thêm 15 tài liệu, 2026-11-30

Chọn 15 tài liệu có tên và mã khác bộ Luna ban đầu từ database phát triển ở chế độ chỉ đọc.
Mẫu gồm 13 tài liệu từ năm môn ban đầu và hai bài nhập môn phát triển ứng dụng di động của hai tác giả khác nhau.
Kiểm tra trùng đoạn dài với gói cũ trước khi gọi model.
Mỗi tài liệu dùng một bài nền do GPT-6 Luna sinh từ các đoạn nguồn cố định.
Ba tài liệu trên 64 đoạn dùng 16 đoạn BM25 theo chủ đề do planner chọn, còn các tài liệu khác dùng toàn bộ đoạn đã nạp.
Câu hỏi nền dùng tối đa năm đoạn BM25 trong cùng bộ nguồn, qua bộ sinh và tự kiểm câu hỏi của dự án.
Hai prompt nhận cùng mục tiêu, nội dung và đoạn nguồn, và chỉ phần ví dụ thay đổi khi gửi cả mô-đun cho Claude Haiku 5.5 chấm mù theo rubric v3.
Tiêu chí chính chốt trước khi chạy là mô-đun có ít nhất một khẳng định thiếu căn cứ trong phần ví dụ, dùng McNemar chính xác hai phía.
Gộp với 10 cặp đã dùng để chẩn đoán lỗi cho một phân tích thăm dò.

| Chỉ số | Prompt cũ, 15 cặp mới | Prompt mới, 15 cặp mới | Prompt cũ, gộp 25 cặp | Prompt mới, gộp 25 cặp |
| --- | ---: | ---: | ---: | ---: |
| Mô-đun có ví dụ bị đánh dấu thiếu căn cứ | 4/15 | 1/15 | 7/25 | 1/25 |
| Mô-đun có ví dụ nói lỗi “thường gặp” hoặc “dễ mắc” | 3/15 | 0/15 | 6/25 | 0/25 |
| Điểm Không bịa thông tin trung bình | 4,27 | 4,60 | 4,40 | 4,72 |
| Điểm Ví dụ và lời giải trung bình | 4,67 | 4,73 | 4,80 | 4,84 |

Ở tiêu chí chính, 4 cặp tốt lên và 1 cặp kém đi trong mẫu mới (McNemar p = 0,375), với 7 cặp tốt lên và 1 cặp kém đi khi gộp (p = 0,0703).
Điểm Không bịa thông tin có Wilcoxon mặc định p = 0,096 ở 15 cặp mới và p = 0,021 ở 25 cặp, trước hiệu chỉnh đa kiểm định.
Kiểm tra độ nhạy bằng hoán vị dấu chính xác trên các chênh lệch khác 0 cho p = 0,188 và p = 0,035 tương ứng.
Ở mô-đun duy nhất có ví dụ bị đánh dấu với prompt mới, Claude đánh dấu hai phép tính đạo hàm được suy ra từ định nghĩa hoặc định lý vì nguồn không in đúng các phép tính đó.
Các nhận xét này được giữ nguyên trong thống kê theo rubric.
Chi phí 0,639 USD theo gateway gồm 0,440 USD tạo bài nền, 0,041 USD sinh hai biến thể ví dụ và 0,158 USD chấm.
Gateway ghi đúng model cho đủ 30 lượt sinh ví dụ và 30 lượt chấm mới.
Xem [đầu ra và phiếu chấm của 15 cặp mới](module-study/example-prompt-luna-ab-extension.jsonl) và [thống kê cùng danh mục tài liệu](module-study/example-prompt-luna-ab-extension-analysis.json).

## Thời gian và chi phí sinh một mô-đun

Lấy từ `modules.generation_timings` (tổng các giai đoạn, chi phí OpenRouter của từng lời gọi).

### 10 tài liệu, một lần mỗi tài liệu

| | Trung bình | Thấp nhất - cao nhất |
| --- | ---: | ---: |
| Thời gian | 192 s (trung vị 177 s) | 100 - 329 s |
| Chi phí | 0,033 USD | 0,019 - 0,048 USD |
| Lời gọi model | 35,5 | 24 - 47 |
| Token vào / ra | 133.366 / 44.348 | |

Cả 355 lời gọi do `openai/gpt-6-luna` phục vụ; không lần rerank nào rơi về thứ tự tìm kiếm. Chi tiết: `module-study/luna-generation.json`.

### Ba lần trên năm tài liệu (một mỗi môn)

| Tài liệu | Thời gian ba lần | Hệ số biến thiên | Chi phí ba lần (USD) |
| --- | --- | ---: | --- |
| Chap1_Encapsulation.pptx | 102, 140, 123 s | 0,16 | 0,022; 0,022; 0,024 |
| 1. Giới hạn dãy số.pdf | 103, 107, 146 s | 0,20 | 0,022; 0,021; 0,040 |
| Week02.mp4 | 250, 142, 122 s | 0,40 | 0,040; 0,032; 0,026 |
| Chapter 3_Processes.pdf | 265, 250, 222 s | 0,09 | 0,037; 0,046; 0,040 |
| Chapter1.pptx | 329, 378, 381 s | 0,08 | 0,045; 0,054; 0,051 |

- 15 lần: trung bình 204 s và 0,035 USD mỗi mô-đun; con số trên AWS ngày 18/11 là 0,034 USD.
- Tài liệu dài và nhiều khái niệm (CNXH khoa học, Hệ điều hành) cần nhiều lời gọi hơn, và chậm hơn ổn định; độ dao động lớn nhất ở Week02 (một lần cần thêm lượt sinh lại câu hỏi).
- Thời gian tính cả độ trễ từ Việt Nam tới nhà cung cấp, khoảng 3 s mỗi lời gọi; trên AWS ở Singapore thời gian sẽ ngắn hơn.
- Chi tiết: `module-study/luna-repeat-runs.json`.

## Lỗi tìm ra

Lần sinh thứ 16 (Giải tích, lần ba) hỏng ở bước lưu: model viết một ký tự U+0000 (dạng `\u0000` trong JSON), và PostgreSQL từ chối nó trong JSONB, nên cả mô-đun đã trả tiền bị bỏ.
Gateway nay bỏ U+0000 khỏi mọi câu trả lời của model (văn bản, JSON đã đọc, và chat trả lời dần); kiểm thử `test_a_nul_character_never_leaves_the_gateway` trượt trước bản sửa và đạt sau.
Lần sinh đó được chạy lại sau bản sửa và nằm trong bảng trên.

## Chi phí

Đọc `data.usage` của khoá OpenRouter trước và sau từng bước:

| Bước | USD |
| --- | ---: |
| Sinh 10 cặp (10 mô-đun RAG, 10 bản không RAG) | 0,611 |
| Chấm 40 lượt (Claude Haiku 5.5, Gemini 3.8 Flash) | 0,534 |
| Sinh lặp 10 mô-đun (một lần hỏng ở bước lưu) | 0,390 |

## Giới hạn

- Judge là model, chưa có người chấm; độ đồng thuận người và model vẫn còn mở.
- Bộ Luna được chấm bởi Claude và Gemini, khác với Claude và GPT của hai bộ trước, nên chỉ con số của Claude gộp được cả ba bộ.
- Mỗi mô-đun chỉ được sinh từ một Learning Objective do model chọn; ba lần trên cùng tài liệu có thể chọn mục tiêu khác nhau, nên phần dao động gồm cả khác biệt nội dung.
