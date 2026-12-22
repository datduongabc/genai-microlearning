# Chi phí và độ trễ R9 ngày 21/12/2026

Đo trên [100 lời giải tổng hợp](../r9-holdout/items.json) tại commit `0f7c3b7`, sau khi sửa tên trạng thái S1/S2. [Dữ liệu thô](pairs.jsonl) và [tổng hợp](summary.json) là phép đo mới trên cùng mẫu. Nhãn do AI soạn, gồm 50 mục đúng, 32 sai đáp án và 18 đúng đáp án nhưng lập luận sai. Chưa có giảng viên xác nhận.

## Phương pháp

25 lô tuần tự, mỗi lô bốn tình huống khác nhau. Trong một lô, hai luồng gửi đồng thời cùng nội dung và chỉ dẫn đến OpenRouter. Mỗi model dùng lại một kết nối HTTP client riêng. Không chuyển nhà cung cấp khi lỗi. Claude Haiku 5.5 qua Anthropic dùng nhiệt độ mặc định và giới hạn 8.192 token đầu ra. Gemini 3.8 Flash qua Google AI Studio dùng nhiệt độ 0, suy luận minimal và tối đa 600 token. Khác biệt hiệu năng bao gồm cả cấu hình và hạ tầng nhà cung cấp.

Đồng hồ đơn điệu đo từ lúc bắt đầu gọi đến khi nhận và kiểm tra phản hồi. Thời gian song song đo từ trước khi giao việc đến khi nhận đủ hai kết quả. P95 là quan sát thứ 24 theo thứ tự tăng dần của 25 lô. 50/50 yêu cầu hợp lệ ngay lần đầu. Chi phí USD lấy từ trường `usage.cost` của từng phản hồi, chưa gồm truy xuất, hạ tầng hoặc thời gian duyệt của giảng viên. Đây là độ trễ của lời gọi trong phép đo song song. Giao diện thật còn các bước khác và có thể dùng ngữ cảnh dài hơn.

| Model | Token vào | Token ra | USD / 100 mục | Trung vị (giây/lô) | P95 (giây/lô) |
|---|---:|---:|---:|---:|---:|
| Claude | 28.351 | 23.490 | 0,0145801 | 4,338 | 5,790 |
| Gemini | 16.002 | 5.168 | 0,0313815 | 2,913 | 3,379 |
| Song song | 44.353 | 28.658 | 0,0459616 | 4,338 | 5,790 |

Claude trả lời sau Gemini trong cả 25 lô. Vì thế độ trễ song song và Claude gần như trùng nhau khi làm tròn. Tổng chi phí của phép đo là 0,0459616 USD. Các phương án dưới đây dùng lại cùng phản hồi.

| Quy tắc | Đúng / tự quyết | Cảnh báo sai | Bỏ sót | Chuyển giảng viên |
|---|---:|---:|---:|---:|
| Claude | 98/100 | 2 | 0 | 0 |
| Gemini | 99/100 | 0 | 1 | 0 |
| Ít nhất một model cảnh báo | 98/100 | 2 | 0 | 0 |
| Cả hai cùng cảnh báo | 99/100 | 0 | 1 | 0 |
| Chỉ tự quyết khi đồng thuận | 97/97 | 0 | 0 | 3 |

Ba bất đồng gồm T05.4 (tính giờ), T13.2 (mã nguồn trong ngoặc) và T14.4 (câu hỏi đảo thứ tự phép chia mơ hồ). Với T14.4, giữ nguyên khóa tạm. 97/97 chỉ tính phần đã tự quyết. Chưa biết độ chính xác cuối cùng khi giảng viên xử lý ba mục. Tỷ lệ chuyển 3% không đại diện cho module hoàn chỉnh, nơi hai AI từng bất đồng 62/505 mục.

Nên duy trì một model khác họ với model sinh. Nếu có thể chọn cả hai thì Claude có chi phí thấp hơn và ít bỏ sót hơn trong lần đo này, Gemini phản hồi nhanh hơn. Dùng hai model có ích khi cần tìm mục để phân xử. Chưa có bằng chứng từ mẫu này cho thấy kết hợp tự động tốt hơn từng model. Chưa thay đổi chính sách trên sản phẩm.

## Tái lập

Từ backend, hai lệnh sau chỉ dùng tệp đã lưu. Đối chiếu bằng mã băm của chỉ dẫn, hai tên model và dữ liệu từng lô. Cờ `--live` chỉ dùng khi cần mua thêm lượt chấm còn thiếu. Các lượt thất bại, nếu có trong lần đo khác, được lưu riêng theo dòng và loại khỏi thống kê lô hợp lệ.

```sh
.venv/bin/python -m scripts.r9_cost
.venv/bin/python -m pytest -q tests/unit/test_r9_cost.py
```

Bản nháp [Chương 5](evaluation.tex) viết bằng tiếng Anh, chỉ tập trung vào truy xuất và kiểm chứng. Biên dịch `xelatex draft.tex` hai lần trong thư mục này. Chọn các mục thích hợp khi tích hợp vào luận văn. Mẫu module ở đây dùng gemini-fast, khác thử nghiệm Luna của báo cáo giai đoạn 1.
