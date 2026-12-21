# Kiểm chứng truy xuất và R9 trên năm giáo trình mở

[Bộ 200 câu kèm đáp án và ID nguồn](questions-200.json) · [Kết quả có thể tính lại](summary.json)

[Chấm chéo 71 lượt bằng hai model và phân tích độ nhạy của nhãn](audit/README.md). Giữ nguyên số liệu gốc dưới đây.

[R9 ba tiêu chí trên 150 cặp và phân tích 12 lượt nghi vấn](r9-dimensions/README.md).

[Kiểm chứng từng yêu cầu và đoạn nguồn trên cùng 150 cặp](r9-evidence/README.md).

## Kết quả truy xuất

Số câu tìm đủ đoạn đã gán. Bốn môn mới loại Unix Shell khỏi phép so sánh vì đã đọc kết quả Shell trước khi mở rộng.

| Phương pháp | Top 5 mới /160 | Top 3 /200 | Top 5 /200 | Top 10 /200 | Hai đoạn top 5 /150 |
|---|---:|---:|---:|---:|---:|
| BM25 | 78 | 78 | 98 | 137 | 63 |
| Dense | 121 | 117 | 149 | 173 | 100 |
| Hybrid | 109 | 110 | 139 | 174 | 95 |
| Weighted 4:1 | 119 | 117 | 146 | 177 | 98 |
| Weighted có điều kiện | 113 | 114 | 141 | 176 | 93 |
| Hybrid + Jev | 120 | 118 | 153 | 182 | 103 |
| Xen kẽ | 131 | 129 | 161 | 186 | 111 |

Xen kẽ so với Jev ở top 5 trên bốn môn mới có 15 câu tăng và 4 câu giảm, McNemar exact hai phía p = 0,0192. Trên cả năm môn là 17 tăng và 9 giảm, p = 0,1686. Đây là hai tập chồng lấn. Các p-value chưa điều chỉnh đa kiểm định hoặc phụ thuộc do dùng chung đoạn. Chưa đủ cơ sở thay đổi production.

## R9 trên 150 cặp

| Môn | Jev @5 /40 | Xen kẽ @5 /40 | Đúng và có căn cứ khi đủ /30 | Sau khi rút một đoạn /30 |
|---|---:|---:|---:|---:|
| Unix Shell | 33 | 30 | 19 | 7 |
| Git | 35 | 36 | 29 | 10 |
| SQL | 20 | 24 | 26 | 9 |
| Python | 32 | 36 | 29 | 13 |
| R | 33 | 35 | 24 | 9 |

Với đủ hai ID gán nhãn, có 3 lượt từ chối, 142 câu khớp đáp án, 129 câu được chấm có căn cứ và 127 câu đạt cả hai. Khi rút một ID, tương ứng là 42, 77, 64 và 48. Trong số 77 câu khớp đáp án sau khi rút nguồn, 29 câu bị đánh giá thiếu căn cứ.

Trường review_arms trong bộ 200 câu chỉ ra 71 lượt cần rà. Có 23 lượt không đạt cả hai tiêu chí đồng thời dù đủ ID và 48 lượt vẫn đạt khi đã rút một ID. Ví dụ Shell q18, đoạn thay thế 04-31 chứa lại số dòng hai tệp mà 04-76 cung cấp. Ở Shell q05, riêng 04-615 đã nêu trực tiếp kết quả 240 dòng. Cần xem lại tập bằng chứng tương đương và tính cần thiết của từng đoạn trước khi diễn giải thành khả năng suy luận đa chặng. Giữ nguyên nhãn gốc của lần chạy này.

## Thiết kế

Mỗi môn có chỉ mục riêng và 40 câu. Giữ nguyên 40 câu Unix Shell đã xem kết quả truy xuất trước đó. Tách 160 câu mới trong mục `new` của summary.json và báo cáo cả năm môn trong `all`. Đã cố định câu hỏi, đáp án và nhãn trước khi tính thứ hạng từng môn. Kiểm tra trùng câu sau chuẩn hóa giữa các môn và với các tập phát triển trước. Không loại trừ trùng nghĩa hoặc các ví dụ tương đồng giữa Python và R.

| Học liệu và phiên bản nguồn | Số đoạn | Câu hỏi và nhãn | Lượt sinh và chấm |
|---|---:|---|---|
| [Unix Shell](https://github.com/swcarpentry/shell-novice/tree/d9a25b64b8e71ea4ddfb962eebb60659d2719625/episodes) | 146 | [AI soạn trước đó](../shell-validation/questions.tsv) | [Shell](../shell-validation/r9.json) |
| [Git](https://github.com/swcarpentry/git-novice/tree/13568b4aa711cc24ee1373075d0b8a00abf0b453/episodes) | 134 | [Gemini 4 Neon Medium](git-novice/questions.tsv) | [Git](git-novice/r9.json) |
| [SQL](https://github.com/swcarpentry/sql-novice-survey/tree/8d39edcaf7c3be01c705ebab273042ece2602cea/episodes) | 103 | [Claude Opus 5.5 Medium](sql-novice-survey/questions.tsv) | [SQL](sql-novice-survey/r9.json) |
| [Python](https://github.com/swcarpentry/python-novice-inflammation/tree/c3708dae3c6db02d0a6b59c8edd8548737413aa2/episodes) | 186 | [Gemini 4 Neon Medium](python-novice-inflammation/questions.tsv) | [Python](python-novice-inflammation/r9.json) |
| [R](https://github.com/swcarpentry/r-novice-inflammation/tree/5fcf723360b816c7f187f9330357f5765bef0167/episodes) | 167 | [Claude Opus 5.5 Medium](r-novice-inflammation/questions.tsv) | [R](r-novice-inflammation/r9.json) |

Tài liệu phái sinh từ Software Carpentry, Copyright © [The Carpentries](https://carpentries.org/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Đã lược dòng đánh dấu khối trong Markdown và R Markdown, chia tại dòng trắng sau ít nhất 135 từ, giữ phần cuối. Không thực thi mã trong giáo trình. Mã 03-47 chỉ đoạn bắt đầu từ dòng 47 bài 03 của môn tương ứng. Có thể kiểm tra bằng passages.sha256 từng môn. Khi soạn câu hỏi cho bốn môn mới, AI nhận tối đa 85 đoạn đầu dài hơn 350 ký tự từ 10 bài đầu, tối đa 1.250 ký tự mỗi đoạn. Truy xuất dùng toàn bộ giáo trình. Đây là câu hỏi tổng hợp trên nguồn thật, chưa có người xác nhận nhãn.

## Cách đọc số liệu

Mỗi môn có 10 câu gán một đoạn và 30 câu gán hai đoạn. Nhóm thứ hai gồm cả câu so sánh, ghép hai dữ kiện và suy luận qua nhiều bước. Phải tìm được toàn bộ ID được gán trong top k mới tính là đủ. Có thể tồn tại bằng chứng thay thế. Gemini Embedding 001, 768 chiều, kết hợp BM25 bằng RRF 60. Jev 1.14.0 chấm riêng 30 ứng viên Hybrid mỗi câu. Phương pháp xen kẽ ưu tiên Jev, lấy luân phiên với Hybrid và bỏ trùng. Không dùng đáp án để xếp hạng.

R9 chỉ áp dụng cho 150 câu gán hai đoạn. Cùng một prompt cho hai ngữ cảnh mỗi câu. Nhánh full có cả hai đoạn gán nhãn và một đoạn Hybrid khác. Nhánh missing thay một đoạn được gán bằng đoạn Hybrid tiếp theo, cân bằng vị trí loại bỏ. Vì đoạn thay thế có thể đủ căn cứ, tên missing chỉ thể hiện thao tác loại ID. GPT-6 Luna trả lời ngắn hoặc từ chối. Gemini 3.8 Flash chấm căn cứ chỉ từ câu trả lời và ngữ cảnh, chấm đúng sai riêng từ câu hỏi và đáp án AI. Không chấm lượt từ chối. Chỉ số both dùng toàn bộ số câu làm mẫu số. Đây là can thiệp vào ngữ cảnh, không phải phép đo đầu cuối của một thứ hạng cụ thể hay đánh giá toàn bộ module.

## Tái lập

Chạy tại backend để tính lại ngoại tuyến từ bm25.json, scores.json, r9.json và các nhãn. Lệnh đầu chỉ in kết quả. Thêm --export để ghi lại hai tệp tổng hợp.

```sh
.venv/bin/python -m scripts.course_report
.venv/bin/python -m pytest -q tests/unit/test_course_study.py tests/unit/test_shell_validation.py
```

Nếu cần thu mới, tải tar.gz từ từng commit theo mẫu https://codeload.github.com/swcarpentry/REPO/tar.gz/COMMIT và lưu thành REPO.tgz. Dùng `scripts.course_study REPO --live THU_MUC --stage rank` sau đó `--stage r9` với Python -m. Chạy trực tuyến dùng API có tính phí và ghi lại dữ liệu. Dùng bản sao và cache riêng nếu cần giữ nguyên kết quả gốc. Lệnh new chỉ bổ sung tệp còn thiếu của bốn môn mới.
