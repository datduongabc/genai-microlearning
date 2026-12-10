# Giới hạn tải lên trên tệp thật (N03), 2026-12-10

N03 yêu cầu từ chối tài liệu trên 25 MiB, âm thanh trên 200 MiB, video trên 1 GiB, PDF trên 150 trang và PPTX trên 150 slide; tệp đúng giới hạn phải được nhận.
Trước đây các test chỉ kiểm với giới hạn hạ thấp, chưa tải tệp thật cỡ lớn.

## Cách đo

Stack demo trên máy (`devops/scripts/compose.sh`, main `858a87b`), gọi qua proxy `https://localhost:8443/api` bằng tài khoản đo đạc.
Kho tệp trên máy nên bước gửi tệp là `PUT /documents/{id}/content`, nơi API đếm byte khi đang nhận.
Script: `2026-12-10-input-limits/run_input_limits.py` (tạo tệp và gọi API), `check_preflight.py` (hàm kiểm trước khi đọc của worker).

Tệp đúng giới hạn, đúng từng byte:

| Tệp | Byte | Nội dung |
| --- | ---: | --- |
| `limit.pdf` | 26.214.400 | 150 trang, phần đệm là tệp đính kèm trong PDF |
| `limit.wav` | 209.715.200 | 48 kHz stereo, 18 phút 12 giây im lặng |
| `limit.mp4` | 1.073.741.824 | Video 10 giây thật, phần đệm là hộp `free` của MP4 |
| `pages-151.pdf`, `slides-150.pptx`, `slides-151.pptx` | nhỏ | 151 trang, 150 và 151 slide |

ffprobe đọc được cả hai tệp media (`wav`, 1.092 s; `mp4`, 10 s).
Tệp vượt giới hạn là chính tệp đó cộng một byte, thử hai cách: khai đúng kích thước, và khai bằng giới hạn rồi gửi thêm một byte.

Phần kích thước chạy khi đã dừng worker, nên tệp được nhận không bị đọc hay gửi đi chép lời; mỗi khóa học thử được xóa ngay, kéo theo job còn chờ.
Phần số trang chạy với worker bật, đến tận bước worker từ chối.
Không tốn tiền gọi model.

## Kết quả

Kích thước (`results-sizes.json`):

| Tệp | Đúng giới hạn: xin, gửi, hoàn tất | Vượt 1 byte, khai đúng | Vượt 1 byte, khai bằng giới hạn |
| --- | --- | --- | --- |
| PDF 25 MiB | 200, 200 (0,2 s), 200 | 413 "Tài liệu tối đa 25 MB" | 413 khi gửi |
| WAV 200 MiB | 200, 200 (0,9 s), 200 | 413 "Tệp âm thanh tối đa 200 MB" | 413 khi gửi |
| MP4 1 GiB | 200, 200 (4,4 s), 200 | 413 "Tệp video tối đa 1 GB" | 413 khi gửi |

Số trang và slide:

| Tệp | Kết quả |
| --- | --- |
| PDF 150 trang (`limit.pdf`), PPTX 150 slide | Hàm kiểm của worker cho qua (`preflight.txt`) |
| PDF 151 trang | Worker từ chối ở lần chạy đầu: "Tài liệu có 151 trang, vượt giới hạn 150 trang. Hãy tách thành nhiều tệp nhỏ hơn." |
| PPTX 151 slide | Worker từ chối ở lần chạy đầu: "Tài liệu có 151 slide, vượt giới hạn 150 slide. Hãy tách thành nhiều tệp nhỏ hơn." |

Chỉ tệp vượt giới hạn bị từ chối, nên N03 đạt.

## Giới hạn

- Đường tải lên của AWS là form POST thẳng lên S3, với điều kiện `content-length-range` (`app/storage.py`); đường này có test với MinIO (`tests/integration/test_upload_through_s3.py`) nhưng lần đo này không chạy trên AWS.
- Tệp ở mức 150 trang chỉ qua hàm kiểm của worker, không đọc hết, để không tốn lượt nhúng và đọc công thức.
