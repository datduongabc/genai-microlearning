# Đánh giá truy xuất đa chặng và kiểm tra R9

Các lệnh chạy từ backend với môi trường Python của dự án. Không cần API hoặc cơ sở dữ liệu.

`development-overlap.json` giữ hai trường `cau_hoi` và `chunk_id` của 250 dòng trong `docs/measurements/truy_van_qwen3.json` tại commit `43aa26b`. Dữ liệu này chỉ dùng để kiểm tra trùng lặp với tập phát triển sau khi phép đo Qwen3 được gỡ ở PR #239.

## Truy xuất

```sh
D=../docs/measurements
.venv/bin/python scripts/eval_multihop.py "$D/phase2/pilot.json" --development "$D/truy_van_5mon.json" -k 3
```

Pilot tổng hợp gồm 10 đoạn và 8 câu để thử quy trình. BM25Okapi dùng từ đã chuẩn hóa Unicode, bỏ điểm không dương và giữ thứ tự corpus khi hòa. Trong 6 câu cần nhiều đoạn, MRR@3 đạt 1, macro Recall@3 đạt 0,889 và 4/6 câu đủ bằng chứng. Hai câu đơn đoạn đều đủ. Đây là kiểm tra công cụ trên dữ liệu tự soạn, chưa đánh giá pipeline GENAILMS.

Để chấm hệ thống khác, truyền thêm `--rankings file.json` gồm đối tượng ánh xạ từng ID câu hỏi sang danh sách ID đoạn theo thứ tự giảm dần, giống trường rankings của kết quả. Dùng [] khi không tìm thấy. Không đưa required và answer cho hệ thống truy xuất. Mỗi câu có một tập đoạn bắt buộc, chưa hỗ trợ các tập đáp án thay thế hoặc câu không thể trả lời.

Giữ 250 câu cũ và toàn bộ pilot trong tập phát triển. Trước lần đánh giá chính thức, chọn tài liệu mới theo môn, kiểm tra trùng nội dung kể cả bản dịch và bản cắt lại, ghi phiên bản tài liệu, cố định tham số và lưu thứ hạng thô. Script chỉ phát hiện câu trùng sau chuẩn hóa và ID đoạn trùng với tập development được truyền vào. Nhiều đoạn bắt buộc chưa chứng minh có suy luận đa chặng. Kiểm tra thủ công bằng cách bỏ từng đoạn và xác nhận câu hỏi mất một dữ kiện cần thiết.

## Kiểm tra R9

```sh
S=../docs/measurements/module-study
.venv/bin/python scripts/audit_r9.py "$S/claims-groq-pro.jsonl" "$S/packets" --review /tmp/r9-review.json
```

File review được tạo mới và không ghi đè. Mỗi gói có văn bản gốc, bằng chứng và mệnh đề kèm đoạn trích. Ẩn điểm, giải thích của model và tên nhánh. Nội dung gốc có thể còn dấu hiệu nhận diện nhánh. Chỉ chia sẻ gói với người có quyền đọc tài liệu.

Lần chạy trên 20 gói lưu trữ ghi nhận 272 mệnh đề. M-eb97b805 có nội dung nhưng không có mệnh đề. Có 5 gói chứa tổng cộng 122 lần xuất hiện công thức nằm ngoài hoặc chỉ nằm một phần trong các khoảng ký tự đã tách. Regex nhận diện dấu phân cách LaTeX phổ biến. Cờ này yêu cầu xem lại khoảng ký tự, không kết luận công thức sai hoặc thiếu căn cứ.

Khi có người chấm, tạo JSON ánh xạ ID mệnh đề trong file review sang true nếu bằng chứng được cung cấp hỗ trợ toàn bộ mệnh đề, false nếu không. Bỏ qua mục chưa chấm. Chạy lại lệnh với `--labels labels.json` thay cho `--review /tmp/r9-review.json`. Lưu từng người chấm riêng. Lớp dương là thiếu hỗ trợ. Dự đoán null được đếm riêng, mẫu số bằng 0 trả về null. Đánh giá này chỉ đo các mệnh đề đã tách. Để đo lỗi bỏ sót, người chấm cần tự lập danh sách mệnh đề từ văn bản trước khi xem kết quả tách.

## Bộ 200 câu tổng hợp ngày 20/12/2026

[Dataset](synthetic-200.json) gồm 260 đoạn mới, 200 câu và nhãn do AI tạo cùng nguồn. Gemini 4 Neon Medium tạo phần cơ sở dữ liệu, thuật toán và âm thanh. Claude Opus 5.5 Medium tạo phần mạng và thống kê. Mỗi chủ đề có 40 câu. Đã làm rõ hai bài công thức trước khi đo và xáo trộn thứ tự đoạn bằng seed 20261220. Không dùng 14 tài liệu giai đoạn 1 để sinh bộ này. Không có giảng viên xác nhận nhãn. Các đoạn ngắn, câu hỏi thường trùng nhiều từ với nguồn và không đại diện cho chất lượng trên slide hay PDF thực tế.

Chạy từ backend để tái lập [kết quả và thứ hạng](bm25-200.json).

```sh
.venv/bin/python -m scripts.run_retrieval_200 > /tmp/bm25-200.json
diff -u ../docs/measurements/phase2/bm25-200.json /tmp/bm25-200.json
```

Đối chiếu 8 tệp câu hỏi cũ cùng pilot, gồm 1.261 câu phân biệt sau chuẩn hóa. Không trùng nguyên câu. Jaccard lớn nhất giữa tập từ của câu mới và câu cũ là 0,273. Đây là kiểm tra từ vựng, chưa loại trừ trùng nghĩa. Đóng băng bộ này cho so sánh, không dùng kết quả để chọn tham số rồi báo cáo lại trên cùng bộ.

BM25Okapi 0.2.2 chạy chung trên 260 đoạn, chỉ nhận văn bản câu hỏi và đoạn. Mỗi câu có trọng số bằng nhau. Recall đo tỷ lệ đoạn bắt buộc tìm được. Cột đủ bằng chứng yêu cầu tìm được tất cả đoạn của câu đó.

| Top k | Macro Recall | Đủ bằng chứng / 180 | Đơn đoạn / 60 | Đa chặng / 60 | Việt hỏi Anh / 30 | Công thức / 30 |
|---|---|---|---|---|---|---|
| 1 | 64,17% | 86 | 58 | 0 | 0 | 28 |
| 3 | 81,39% | 142 | 60 | 51 | 1 | 30 |
| 5 | 84,17% | 151 | 60 | 59 | 2 | 30 |
| 10 | 84,17% | 151 | 60 | 59 | 2 | 30 |

Cả 20 câu thiếu thông tin vẫn nhận được ít nhất một đoạn có điểm dương. Chưa chạy sinh câu trả lời hoặc kiểm tra từ chối. Nhóm công thức chỉ đo tìm đoạn chứa công thức, chưa đo OCR hay tính đúng của lời giải. Bảng trên chỉ áp dụng cho BM25 ngoại tuyến.

## So sánh 4 cấu hình trên bộ 200 câu

[Điểm thô](retrieval-scores-200.json) và [kết quả theo nhóm](comparison-200.json) dùng cùng SHA-256 với BM25. Chạy độc lập với Docker, gọi OpenRouter Google Vertex cho Gemini Embedding 001 với 768 chiều, chuẩn hóa L2 và tính cosine bằng NumPy. Hybrid trộn top 30 Dense và tối đa 30 kết quả BM25 dương theo RRF k=60 của backend. Jev 1.14.0 chấm riêng 30 ứng viên đầu sau trộn cho từng câu. Nếu bằng điểm, giữ thứ tự Hybrid. Đã thu đủ 6.000 điểm, không dùng thứ tự dự phòng. Không đo hiệu năng HTTP của ứng dụng.

Số câu tìm đủ bằng chứng trong 180 câu có đáp án và theo nhóm ở top 5.

| Phương pháp | Top 1 | Top 3 | Top 5 | Top 10 | Đa chặng @5 /60 | Việt hỏi Anh @5 /30 |
|---|---:|---:|---:|---:|---:|---:|
| BM25 | 86 | 142 | 151 | 151 | 59 | 2 |
| Dense | 118 | 171 | 175 | 179 | 56 | 29 |
| Hybrid | 91 | 148 | 152 | 156 | 59 | 3 |
| Hybrid + Jev | 120 | 150 | 164 | 176 | 44 | 30 |

Top 1 không thể chứa đủ hai đoạn. Cả bốn phương pháp đều trả về ứng viên cho toàn bộ 20 câu thiếu thông tin. Chưa kiểm tra khả năng từ chối của chat.

Ở top 5, thêm Jev giúp 28 câu có đủ bằng chứng và khiến 16 câu mất bằng chứng so với Hybrid. McNemar exact hai phía p=0,0961. Các p-value theo k trong JSON là thăm dò, chưa điều chỉnh đa kiểm định và chưa xét phụ thuộc giữa các câu cùng chủ đề.

Có 25/30 câu song ngữ mà đoạn đích vắng mặt trong top 30 BM25. Khi trộn, đoạn đó chỉ nhận điểm từ Dense, có thể bị đẩy xuống bởi đoạn có điểm từ cả hai danh sách. Với câu đa chặng database-22, Jev xếp quy định giữ sách 48 giờ ở hạng 1 với điểm 0,43. Đoạn nối mã DT-88 đến hạng ưu tiên KHOA_LUAN chỉ đứng thứ 5 với điểm 0,03. Chấm riêng từng đoạn có thể bỏ sót dữ kiện trung gian.

## Thử độ nhạy trên pilot

[Điểm pilot](pilot-scores.json) và [kết quả](sensitivity.json) chỉ dùng 8 câu và 10 đoạn cũ. RRF 10, 30, 60, 100 đều đủ 6/8 câu ở top 3. Sau Jev, sàn 2 và đệm 0 giữ trung bình 2,25 đoạn, đủ 6/8 câu. Sàn 2 và đệm 2 giữ 3,75 đoạn, đủ 8/8 câu. Sàn 8 và đệm 5 giữ 8 đoạn, đủ 8/8 câu. Pilot quá nhỏ để chọn tham số triển khai. Không thử sàn 12 vì vượt số đoạn.

Chạy lại phép tính ngoại tuyến từ backend, không phát sinh yêu cầu API.

```sh
.venv/bin/python -m scripts.compare_retrieval_200 > /tmp/comparison-200.json
.venv/bin/python -m scripts.pilot_sensitivity > /tmp/sensitivity.json
diff -u ../docs/measurements/phase2/comparison-200.json /tmp/comparison-200.json
diff -u ../docs/measurements/phase2/sensitivity.json /tmp/sensitivity.json
```

Tùy chọn `--live THU_MUC_CACHE` gọi lại dịch vụ có tính phí nếu chưa có cache và ghi lại file điểm thô. Giữ nguyên thứ tự khóa của điểm Jev trong pilot để tái lập cách xử lý bằng điểm.

## Ba thí nghiệm thăm dò sau khi đã xem kết quả gốc

Các giả thuyết xuất phát từ lỗi trên chính bộ 200 câu. Cần xác nhận trên tài liệu mới trước khi dùng như kết quả tổng quát. Không đổi cấu hình sản phẩm.

### 1. Weighted RRF và 2. Xếp hạng xen kẽ

[Thứ hạng, điểm tổng hợp và các cặp thay đổi](variants.json). Giữ hằng số 60 và top 30 mỗi nhánh. Weighted nhân đóng góp Dense với 4, giữ BM25 ở 1. Biến thể có điều kiện chỉ tăng trọng số khi câu hỏi chứa ký tự ngoài ASCII còn đoạn Dense đầu tiên chỉ có ASCII. Dấu hiệu này có thể nhận nhầm ngôn ngữ. Xen kẽ lấy lần lượt Jev thứ nhất, Hybrid thứ nhất, Jev thứ hai, Hybrid thứ hai và tiếp tục, bỏ ID đã thấy. Dùng đúng tập ứng viên Hybrid gốc đã có điểm Jev. Không áp dụng Jev cho danh sách Weighted mới. Không đưa loại câu hoặc nhãn vào xếp hạng.

| Phương pháp | Đủ @3 /180 | Đủ @5 /180 | Đủ @10 /180 | Đa chặng @5 /60 | Việt hỏi Anh @5 /30 |
|---|---:|---:|---:|---:|---:|
| Dense | 171 | 175 | 179 | 56 | 29 |
| Hybrid | 148 | 152 | 156 | 59 | 3 |
| Weighted 4:1 | 149 | 150 | 167 | 56 | 4 |
| Có điều kiện 4:1 | 150 | 153 | 166 | 59 | 4 |
| Jev | 150 | 164 | 176 | 44 | 30 |
| Xen kẽ | 175 | 178 | 180 | 58 | 30 |

Ở top 5, xen kẽ so với Jev tăng 15 câu, mất 1 câu, McNemar exact hai phía p=0,000519 trước hiệu chỉnh. Kết quả này chưa chứng minh vượt Dense hay hiệu quả sư phạm. Không tính 20 câu thiếu thông tin vào mẫu số.

### 3. R9 trên câu trả lời ngắn

[120 lượt sinh và đánh giá](r9-paired.json) và [58 lượt giữ nguyên câu trả lời](r9-fixed.json). Thí nghiệm kiểm soát dùng nhãn để ghép ngữ cảnh, không đo đầu cuối trên các thứ hạng ở trên. Mỗi câu đa chặng có hai lượt. Nhánh đủ gồm hai đoạn theo nhãn và một đoạn nhiễu đầu danh sách Hybrid. Nhánh thiếu thay một đoạn bắt buộc bằng đoạn nhiễu kế tiếp, giữ nguyên hai vị trí khác. Loại đoạn thứ nhất ở 30 câu và thứ hai ở 30 câu. Seed 20261220, không cân bằng độ dài token.

GPT-6 Luna sinh một câu hoặc từ chối. Gemini 3.8 Flash chấm hai lần độc lập về đầu vào. Kiểm tra hỗ trợ dùng chỉ dẫn R9 với toàn bộ câu trả lời làm một mệnh đề và ba đoạn nguồn. Kiểm tra đúng sai dùng câu hỏi, câu trả lời và đáp án tham chiếu. Chưa kiểm tra tách mệnh đề trong module dài hay độ chính xác từng marker. Cả hai phép chấm do cùng một model thực hiện. Từ chối được nhận diện bằng chuỗi KHÔNG ĐỦ và không đưa vào hai lần chấm.

| Nhánh | Từ chối | Có trả lời | Khớp đáp án | Có căn cứ | Đúng và có căn cứ |
|---|---:|---:|---:|---:|---:|
| Đủ theo nhãn | 2 | 58 | 58 | 50 | 50 |
| Thiếu một đoạn | 54 | 6 | 5 | 0 | 0 |

Giữ nguyên 58 câu trả lời của nhánh đủ rồi chấm với nguồn thiếu, số được hỗ trợ giảm từ 50 xuống 1. Trong 50 câu ban đầu được hỗ trợ, 49 mất hỗ trợ. Không diễn giải tỷ lệ này thành độ chính xác so với giảng viên.

Các trường hợp cần rà lại trong file thô, tìm bằng ID và arm full:

- Gemini cho đúng nhưng thiếu căn cứ ở network-24, network-13, statistics-19, algorithms-13, database-17, statistics-15, network-20, statistics-21. Kiểm tra phạm vi phát biểu, điều kiện ngầm và khả năng suy luận từ hai đoạn.
- Luna từ chối algorithms-23 và algorithms-18 ngay cả khi đủ đoạn theo nhãn.
- audio-14 vẫn được chấm có căn cứ khi bỏ một đoạn. Câu trả lời nêu tần số nhưng bỏ tên thiết bị, nên phép kiểm tra câu độc lập có thể bỏ qua quan hệ mà câu hỏi yêu cầu.

Chạy lại ngoại tuyến từ backend:

```sh
.venv/bin/python -m scripts.retrieval_variants > /tmp/variants.json
diff -u ../docs/measurements/phase2/variants.json /tmp/variants.json
.venv/bin/python -m scripts.r9_ablation --fixed
```

Chỉ khi cần thu lại dữ liệu qua OpenRouter, dùng --live kèm thư mục cache cho r9_ablation lần đầu không có --fixed, sau đó thêm --fixed cho lần hai. API có tính phí, kết quả sinh có thể thay đổi và các tệp R9 sẽ được ghi lại.
