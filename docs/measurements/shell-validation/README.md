# Kiểm chứng truy xuất trên The Unix Shell

Bộ câu hỏi được xây dựng từ [The Unix Shell](https://swcarpentry.github.io/shell-novice/) của Software Carpentry, Copyright © [The Carpentries](https://carpentries.org/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). [Bản nguồn cố định](https://github.com/swcarpentry/shell-novice/tree/d9a25b64b8e71ea4ddfb962eebb60659d2719625/episodes). Đã bỏ dòng định dạng khối, chia 7 bài Markdown theo đoạn trắng sau ít nhất 135 từ tách theo khoảng trắng, giữ phần cuối từng bài, soạn câu hỏi và đáp án tiếng Việt hoặc tiếng Anh. Không dùng pipeline OCR.

[Câu hỏi và nhãn](questions.tsv) đánh số q01 đến q40 theo thứ tự dòng dữ liệu. Mã 04-76 chỉ đoạn bắt đầu từ dòng 76 của bài 04. [Danh sách 146 đoạn và SHA-256](passages.sha256) cho phép đối chiếu nguồn. Mã băm của danh sách đoạn và nhãn đã được cố định trước khi gọi API trong [kết quả BM25](bm25.json). Không trùng câu sau chuẩn hóa với 8 tệp phát triển, pilot hoặc bộ tổng hợp 200 câu. Đây là học liệu thật của một khóa học mở. AI soạn câu hỏi và chọn đoạn đích, chưa có giảng viên kiểm định. 30 câu yêu cầu hai đoạn gồm cả câu ghép hai dữ kiện và câu suy luận. 10 câu yêu cầu một đoạn. Một số thông tin có thể lặp lại trong bài khác, phép đo chỉ chấp nhận đúng ID đã gán.

## Kết quả

[Điểm Dense và Jev](scores.json) gồm 186 văn bản nhúng bằng Gemini Embedding 001, 768 chiều và 1.200 điểm Jev 1.14.0 trên 30 ứng viên Hybrid mỗi câu. [Thứ hạng và kiểm định](comparison.json) sử dụng cùng cấu hình như thí nghiệm tổng hợp, không chọn lại trọng số hoặc tham số. BM25 dùng toàn bộ 146 đoạn làm một khóa học. Hybrid trộn hai danh sách top 30 với RRF 60. Xen kẽ lấy từng đoạn từ Jev trước rồi Hybrid, bỏ trùng.

| Phương pháp | Đủ @3 /40 | Đủ @5 /40 | Đủ @10 /40 | Đủ hai đoạn @5 /30 |
|---|---:|---:|---:|---:|
| BM25 | 15 | 20 | 32 | 13 |
| Dense | 23 | 28 | 33 | 19 |
| Hybrid | 21 | 30 | 36 | 20 |
| Weighted 4:1 | 22 | 27 | 35 | 18 |
| Có điều kiện 4:1 | 21 | 28 | 36 | 19 |
| Hybrid + Jev | 22 | 33 | 39 | 23 |
| Xen kẽ | 25 | 30 | 39 | 20 |

So với Jev ở top 5, xen kẽ thêm q02 và q19 nhưng mất q11, q14, q15, q18 và q23. McNemar exact hai phía p = 0,453125. Chưa đủ bằng chứng kết luận phương pháp nào vượt trội. Mức tăng quan sát trên bộ tổng hợp không lặp lại ở top 5. Các phép kiểm định ở nhiều k chưa hiệu chỉnh, một số câu dùng chung đoạn nguồn.

- q19 hỏi tên các tệp theo mẫu và kích thước cubane.pdb. Đoạn 03-788 từ hạng 8 lên 2, giúp có đủ hai đoạn ở top 5.
- q18 hỏi tổng số dòng của hai tệp theo mẫu. Đoạn 03-732 từ hạng 5 xuống 8 do Hybrid đặt ở hạng 23. Xen kẽ làm mất bằng chứng ở cùng ngân sách.
- Ở top 10, hai phương pháp cùng đạt 39/40 nhưng Jev thiếu q22 còn xen kẽ thiếu q20.

## Tái lập

Chạy từ backend. Tính lại từ điểm lưu không gọi API.

```sh
.venv/bin/python -m scripts.shell_validation > /tmp/shell-comparison.json
diff -u ../docs/measurements/shell-validation/comparison.json /tmp/shell-comparison.json
.venv/bin/python -m pytest -q tests/unit/test_shell_validation.py
```

Kiểm tra nguyên liệu từ [gói tar.gz](https://codeload.github.com/swcarpentry/shell-novice/tar.gz/d9a25b64b8e71ea4ddfb962eebb60659d2719625) lưu ở /tmp/shell.tar.gz bằng lệnh sau.

```sh
.venv/bin/python -m scripts.shell_course /tmp/shell.tar.gz | diff -u ../docs/measurements/shell-validation/passages.sha256 -
```

Chỉ dùng tùy chọn `--live /tmp/shell.tar.gz --cache /tmp/shell-cache` của scripts.shell_validation khi cần gọi lại API tính phí và ghi lại điểm.
