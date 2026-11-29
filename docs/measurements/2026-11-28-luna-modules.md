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
