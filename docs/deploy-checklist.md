# Đối chiếu checklist triển khai

Đối chiếu ngày 22/12/2026, trên mã ở `d7cd7ec`. AWS chỉ được dựng cho từng đợt đo, nên cột "Bằng chứng" nói về mã, cấu hình và các lần đo trước, không phải về một hệ thống đang chạy.

Nguồn đối chiếu:

- [AWS Generative AI Lens](https://docs.aws.amazon.com/wellarchitected/latest/generative-ai-lens/generative-ai-lens.html), mã `GEN...`
- [OWASP Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/), mã `LLM..`. Mới đối chiếu theo tên mục, chưa rà từng khuyến nghị của bản 2026.
- [Google SRE Launch Coordination Checklist](https://sre.google/sre-book/launch-checklist/), ghi là `SRE`
- [OpenAI Production best practices](https://developers.openai.com/api/docs/guides/production-best-practices) và [Safety best practices](https://developers.openai.com/api/docs/guides/safety-best-practices), ghi là `OpenAI`
- Checklist của chính dự án: [scalable-design.md](architecture/scalable-design.md), ghi là `Thiết kế`

Ký hiệu: **Đạt**, **Một phần**, **Thiếu**.

## Cần xử lý trước khi mở cho lớp thật

| Mã | Việc thiếu | Vì sao cần | Xong khi | Nguồn |
| --- | --- | --- | --- | --- |
| D-01 | Cảnh báo khi AI hỏng: **đã viết ngày 22/12, chưa thử email trên AWS** | Chat đã gửi mã 200 trước khi gọi AI, nên lỗi giữa chừng không vào cảnh báo `api-5xx`. Nay có thêm `chat-failing`, `job-failed` và `llm-key-or-credit` | Giả lập từng lỗi trên staging thì có email | GENOPS02-BP01, SRE |
| D-02 | Không có trần chi tiêu AI chung cho cả hệ thống | Hạn mức hiện tính theo từng tài khoản, 30.000 người thì tổng không bị chặn. Ngân sách AWS không thấy tiền OpenRouter. Chưa kiểm trần đặt trên trang quản lý của OpenRouter | Khóa OpenRouter của từng môi trường có trần riêng, và có cảnh báo trước khi chạm trần | LLM06, OpenAI |
| D-03 | Kiểm AI sau deploy: **đã viết ngày 22/12, chưa chạy trên AWS** | `/ready` chỉ kiểm database. Nay `deploy.sh` tải một tài liệu, hỏi một câu và đòi câu trả lời có trích dẫn. Nó cũng báo lỗi khi ECS đã tự quay về bản cũ, việc trước đây bị báo là thành công | Chạy qua một lần trên staging | SRE, GENOPS04-BP02 |
| D-05 | Hướng dẫn xử lý sự cố: **đã viết ngày 22/12, chưa làm thử** ([runbook.md](runbook.md)) | Thiết kế yêu cầu hướng dẫn quay về bản cũ, khôi phục dữ liệu, tác vụ kẹt, đổi khóa | Làm thử từng mục trên staging | SRE, Thiết kế |

Đã đóng ngày 22/12/2026:

- **D-04:** ô hỏi của chat nhắc rằng câu trả lời do AI viết và có thể sai.
- **D-06:** repo đã bật quét khóa bí mật, chặn đẩy khóa lên, cảnh báo thư viện lỗi và bảo vệ nhánh `main` (phải qua CI, không đẩy thẳng).
- **D-09:** mỗi câu trả lời của AI có giới hạn 32.000 token. Thiếu giới hạn này không chỉ tốn tiền: OpenRouter giữ chỗ 65.536 token cho mỗi lần gọi và từ chối khi số dư không đủ chừng đó, nên ngày 22/12 mọi câu chat trên bản chạy ở máy đều hỏng.

Đã quét toàn bộ lịch sử của `main` (326 commit) bằng gitleaks 8.30.0 và không thấy khóa thật: 20.858 kết quả đều là mã băm trong dữ liệu đo, khóa giả trong test hoặc biến rỗng.

## Nên làm, không chặn việc mở lớp

| Mã | Việc thiếu | Xong khi | Nguồn |
| --- | --- | --- | --- |
| D-07 | Đổi câu lệnh gửi AI hoặc đổi model không bắt buộc chạy lại bộ câu hỏi chuẩn. Có đủ công cụ đo, nhưng chạy tay và không có ngưỡng | Có một lệnh chạy bộ nhỏ, so với kết quả gốc và báo hỏng khi tụt quá ngưỡng. Lệnh này tốn tiền, nên chạy trước khi phát hành thay vì ở mọi PR | GENOPS01-BP01, GENPERF01-BP01 |
| D-08 | Câu trả lời chat đã lưu model, đoạn nguồn và điểm, nhưng không lưu phiên bản câu lệnh | Truy được mỗi câu trả lời về đúng bản câu lệnh | GENOPS03-BP01 |
| D-10 | Không có mã chung để lần theo một yêu cầu qua api, tác vụ nền và gateway. Thiết kế ghi log có `request_id`, mã thì chưa có | Từ một lỗi tìm được mọi dòng log liên quan | GENOPS03-BP02, Thiết kế |
| D-11 | Không có cảnh báo khi chậm. Thiết kế yêu cầu cảnh báo p95, Terraform chưa có | Có cảnh báo cho thời gian đọc và thời gian tới chữ đầu tiên của chat | SRE, Thiết kế |
| D-12 | Nội dung chat được giữ không thời hạn. Quản trị viên xóa được dữ liệu của một người khi họ yêu cầu, nhưng không có thời hạn chung và không có thông báo cho sinh viên | Trường chốt thời hạn, hệ thống tự xóa, có trang nêu dữ liệu nào được gửi cho nhà cung cấp AI | LLM02 |
| D-13 | Không có tín hiệu báo rằng vector trong database thuộc model nào. Đổi model mà quên bước xóa vector cũ thì kết quả tìm kiếm sai âm thầm | Lưu tên model cạnh vector và từ chối tìm khi không khớp | LLM09 |
| D-14 | Lỗi giọng đọc của video chỉ báo "không trả về âm thanh", không ghi nguyên nhân thật vào log (`backend/app/video/render.py`) | Log có lỗi gốc | GENOPS02-BP01 |

## Đã có

| Hạng mục | Kết quả | Bằng chứng | Nguồn |
| --- | --- | --- | --- |
| Mỗi người chỉ tìm được trong tài liệu mình có quyền | Đạt | Lọc theo môn khi tìm, quyền ở mức dòng trong Postgres, vai trò database riêng cho api và worker, test chéo tài khoản | LLM09, GENSEC01-BP03 |
| Chống chỉ thị cài trong tài liệu | Một phần | Đo trên 80 lần tấn công chat: 22 xuống 4 lần thành công. Còn 5% lọt | LLM01, GENSEC02-BP01 |
| AI không tự hành động | Đạt | Chat không có công cụ thay đổi dữ liệu. Giảng viên xem trước khi đưa bài sang Moodle | LLM03 |
| Nói "không có trong tài liệu" thay vì đoán | Đạt | Ngưỡng điểm 0,05, đo trên 250 câu trong tài liệu và 200 câu ngoài lề | LLM07 |
| Kiểm chất lượng bằng dữ liệu chuẩn | Một phần | Tìm kiếm 250 câu, chat 50 câu, 29 cặp module. Nhãn do AI chấm, chờ giảng viên: [TD-02, TD-03](measurements/module-study/audit/TECH_DEBT.md) | GENOPS01-BP01 |
| Theo dõi chất lượng AI khi chạy | Một phần | Có biểu đồ tỷ lệ từ chối, thiếu trích dẫn, bịa nguồn. Chưa đặt ngưỡng cảnh báo vì chưa có số liệu lớp thật | GENOPS02-BP02 |
| Người dùng báo câu trả lời sai | Một phần | Có nút góp ý và công cụ biến góp ý thành câu kiểm tra. Bộ câu kiểm tra đó chưa được tạo | GENOPS01-BP02 |
| Giữ khóa bí mật | Đạt | Parameter Store, chỉ gateway đọc được khóa OpenRouter và khóa Gemini. Không khởi động ở production với mật khẩu mặc định | GENSEC01-BP01, OpenAI |
| Nhà cung cấp AI không giữ dữ liệu | Một phần | Đường chính đặt `data_collection: deny`. Đường dự phòng thẳng tới Google không có cam kết đó, đã tắt ở staging và production | LLM02 |
| Dự phòng khi nhà cung cấp lỗi | Đạt | Thử lại, chuyển model, chat tìm theo từ khóa khi không tạo được vector, tác vụ nền tự chạy lại | GENREL03-BP01 |
| Cố định phiên bản | Đạt | Tên model, LiteLLM, thư viện Python và Node, Terraform. Image đánh dấu theo commit và không ghi đè | LLM04, GENREL04-BP02 |
| Kiểm lỗ hổng trước khi gộp | Đạt | `pip-audit`, `npm audit`, Trivy trên hai image | LLM04 |
| Hạ tầng bằng mã, có staging | Đạt | Terraform có test, đưa đúng image đã kiểm từ staging sang demo | GENOPS04-BP01 |
| Tự quay về khi bản mới không khỏe | Một phần | Circuit breaker của ECS đã bật. Thiết kế ghi chưa thử trên AWS | SRE |
| Sao lưu và khôi phục | Một phần | Sao lưu 7 ngày, production 14 ngày. Một lần khôi phục mất 16-18 phút, mất tối đa 7-8 phút dữ liệu, trong khi thiết kế đặt mức mất dữ liệu là 5 phút | SRE |
| Đo tải | Một phần | Đọc với 4 task: 175 yêu cầu/giây thì p95 74 ms, 345 yêu cầu/giây thì p95 770 ms, vượt mục tiêu 500 ms. Mốc 30.000 người dùng là ước tính | GENPERF02-BP01 |

## Checklist cũ của dự án đã lỗi thời ở đâu

`docs/architecture/scalable-design.md` là bản thiết kế, không phải trạng thái hiện tại. Bốn điểm dưới đây khác với mã:

- Ghi log có `request_id`: chưa có (D-10).
- Ghi có cảnh báo p95: chưa có (D-11).
- Ghi GitHub Actions đăng nhập AWS bằng OIDC để deploy: hiện chỉ có `ci.yml`, deploy chạy tay bằng `deploy.sh`.
- Ghi tệp trên S3 tự hết hạn sau 7 ngày: hiện tệp được giữ đến khi xóa tài liệu.

## Mỗi lần phát hành

1. CI của commit trên `main` xanh. Nếu đổi câu lệnh gửi AI, model hoặc cách tìm kiếm thì chạy lại phép đo tương ứng trong [measurements](measurements/).
2. Nếu đổi model tạo vector: có migration xóa vector cũ, và kế hoạch cho khoảng thời gian tạo lại.
3. Kiểm số dư và trần của khóa OpenRouter, số dư Jev.
4. Deploy lên staging, đọc Terraform plan, dừng nếu database bị thay thế.
5. Trên staging, làm bằng trình duyệt: tải tài liệu, sinh module, hỏi chat và mở đoạn nguồn, dựng video, mở từ Moodle, đưa một bài sang Moodle.
6. Ghi lại commit đang chạy để biết quay về đâu, rồi chuyển sang môi trường đích bằng `PROMOTE_FROM=staging`.
7. Đọc kết quả bước kiểm AI ở cuối `deploy.sh`. Nếu hỏng, làm theo [runbook.md](runbook.md).
8. Theo dõi bảng chất lượng AI và cảnh báo trong giờ đầu. Xóa staging khi xong.
