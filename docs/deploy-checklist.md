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
| D-01 | Cảnh báo khi AI hỏng: **đã thử trên staging ngày 22/12: ba cảnh báo này kêu khi có lỗi thật** | Chat đã gửi mã 200 trước khi gọi AI, nên lỗi giữa chừng không vào cảnh báo `api-5xx`. Nay có thêm `chat-failing`, `job-failed` và `llm-key-or-credit` | Giả lập từng lỗi trên staging thì có email | GENOPS02-BP01, SRE |
| D-02 | Không có trần chi tiêu AI chung cho cả hệ thống | Hạn mức hiện tính theo từng tài khoản, 30.000 người thì tổng không bị chặn. Ngân sách AWS không thấy tiền OpenRouter. Chưa kiểm trần đặt trên trang quản lý của OpenRouter | Khóa OpenRouter của từng môi trường có trần riêng, và có cảnh báo trước khi chạm trần | LLM06, OpenAI |
| D-03 | Kiểm AI sau deploy: **đã chạy qua trên staging ngày 22/12** | `/ready` chỉ kiểm database. Nay `deploy.sh` tải một tài liệu, hỏi một câu và đòi câu trả lời có trích dẫn. Nó cũng báo lỗi khi ECS đã tự quay về bản cũ, việc trước đây bị báo là thành công | Chạy qua một lần trên staging | SRE, GENOPS04-BP02 |
| D-05 | Hướng dẫn xử lý sự cố: **đã làm thử trên staging ngày 22/12**, kết quả và phần còn thiếu ở cuối [runbook.md](runbook.md) | Thiết kế yêu cầu hướng dẫn quay về bản cũ, khôi phục dữ liệu, tác vụ kẹt, đổi khóa | Làm thử từng mục trên staging | SRE, Thiết kế |

Đã đóng ngày 22/12/2026:

- **D-04:** ô hỏi của chat nhắc rằng câu trả lời do AI viết và có thể sai.
- **D-06:** repo đã bật quét khóa bí mật, chặn đẩy khóa lên, cảnh báo thư viện lỗi và bảo vệ nhánh `main` (phải qua CI, không đẩy thẳng).
- **D-09:** mỗi câu trả lời của AI có giới hạn 32.000 token. Thiếu giới hạn này không chỉ tốn tiền: OpenRouter giữ chỗ 65.536 token cho mỗi lần gọi và từ chối khi số dư không đủ chừng đó, nên ngày 22/12 mọi câu chat trên bản chạy ở máy đều hỏng.
- **D-08:** mỗi câu trả lời chat lưu `prompt_version`, tính từ chính các câu lệnh gửi AI. Bản đang dùng ghi trong [baseline.json](measurements/chat-release/baseline.json), nên `git log -S <mã> -- docs/measurements/chat-release/baseline.json` chỉ ra commit của bản đó.
- **D-10:** mỗi yêu cầu có một mã, trả về ở header `X-Request-ID`. Mã này có trong log của api, của tác vụ nền mà yêu cầu tạo ra, và của gateway khi gọi AI hỏng.
- **D-12:** quyết định của dự án là giữ nội dung chat để phân tích, nên `CHAT_RETENTION_DAYS` (Terraform: `chat_retention_days`) để mặc định 0, không tự xóa. Trường muốn có thời hạn thì đặt số ngày, tác vụ nền tự xóa hẳn tin quá hạn. Trang `/privacy` nêu dữ liệu gửi cho ai, thời hạn đang áp dụng, và việc nhóm phát triển có thể xem nội dung để phân tích sau khi bỏ tên và email.
- **D-13:** mỗi vector lưu tên model đã tạo ra nó. Tìm kiếm bỏ qua vector của model khác, tác vụ nền tự tạo lại chúng. Test bắt buộc tên này khớp cấu hình gateway.
- **D-14:** log ghi nguyên văn lỗi của nhà cung cấp khi tạo giọng đọc hoặc hình hỏng.
- **D-15:** tệp PDF bị cắt cụt bị từ chối, và giảng viên được báo lấy lại tệp gốc. Trước đó tệp vẫn được nhận là "Sẵn sàng" dù mất chữ.

Đã quét toàn bộ lịch sử của `main` (326 commit) bằng gitleaks 8.30.0 và không thấy khóa thật: 20.858 kết quả đều là mã băm trong dữ liệu đo, khóa giả trong test hoặc biến rỗng.

## Nên làm, không chặn việc mở lớp

| Mã | Việc thiếu | Xong khi | Nguồn |
| --- | --- | --- | --- |
| D-07 | Bộ câu hỏi chuẩn cho chat: **đã viết ngày 22/12, chưa có kết quả gốc**. `scripts/chat_release_check.py` hỏi 35 câu và báo hỏng khi tụt quá 2 câu ở một chỉ số. CI chặn việc đổi câu lệnh hoặc model chat khi kết quả gốc chưa được cập nhật. Chưa bao gồm cách tìm kiếm và phần sinh module | Chạy một lần có trả tiền và lưu kết quả gốc | GENOPS01-BP01, GENPERF01-BP01 |
| D-11 | Cảnh báo khi chậm: **đã viết ngày 22/12, mới thử đường gửi thông báo, chưa gây chậm thật đủ 15 phút**. `read-slow` khi 5% lượt đọc chậm nhất quá 0,5 giây, `chat-slow` khi 5% câu chat chậm nhất quá 7 giây mới có chữ đầu tiên, cả hai kéo dài 15 phút. Mốc 7 giây cao hơn mục tiêu 3 giây vì p95 đo được là 4,82 giây | Giả lập trên staging thì có email | SRE, Thiết kế |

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
| Tự quay về khi bản mới không khỏe | Một phần | Circuit breaker của ECS đã bật nhưng chưa thử trên AWS. Quay về bằng tay đã thử ngày 22/12 | SRE |
| Sao lưu và khôi phục | Một phần | Sao lưu 7 ngày, production 14 ngày. Một lần khôi phục mất 16-18 phút, mất tối đa 7-8 phút dữ liệu, trong khi thiết kế đặt mức mất dữ liệu là 5 phút | SRE |
| Đo tải | Một phần | Đọc với 4 task: 175 yêu cầu/giây thì p95 74 ms, 345 yêu cầu/giây thì p95 770 ms, vượt mục tiêu 500 ms. Mốc 30.000 người dùng là ước tính | GENPERF02-BP01 |

## Checklist cũ của dự án đã lỗi thời ở đâu

`docs/architecture/scalable-design.md` là bản thiết kế, không phải trạng thái hiện tại. Hai điểm dưới đây khác với mã:

- Ghi GitHub Actions đăng nhập AWS bằng OIDC để deploy: hiện chỉ có `ci.yml`, deploy chạy tay bằng `deploy.sh`.
- Ghi tệp trên S3 tự hết hạn sau 7 ngày: hiện tệp được giữ đến khi xóa tài liệu.

## Mỗi lần phát hành

1. CI của commit trên `main` xanh. Nếu đổi câu lệnh hoặc model của chat, chạy `scripts/chat_release_check.py` rồi lưu kết quả bằng `--accept`. Nếu đổi cách tìm kiếm hoặc phần sinh module, chạy lại phép đo tương ứng trong [measurements](measurements/).
2. Nếu đổi model tạo vector: đổi cả `embedding_space` trong `backend/app/config.py`. Tác vụ nền tự tạo lại vector, trong lúc đó tìm kiếm chỉ dựa vào từ khóa ở các đoạn chưa xong, nên chọn giờ vắng. `deploy.sh` đưa cổng AI và tác vụ nền lên cùng lúc, nên trong vài phút tác vụ nền mới có thể nhận vector từ cổng AI cũ mà ghi tên model mới. Khi deploy đã ổn định, chạy `UPDATE chunks SET embedding_model = NULL` để tạo lại tất cả một lần nữa.
3. Kiểm số dư và trần của khóa OpenRouter, số dư Jev.
4. Deploy lên staging, đọc Terraform plan, dừng nếu database bị thay thế.
5. Trên staging, làm bằng trình duyệt: tải tài liệu, sinh module, hỏi chat và mở đoạn nguồn, dựng video, mở từ Moodle, đưa một bài sang Moodle.
6. Ghi lại commit đang chạy để biết quay về đâu, rồi chuyển sang môi trường đích bằng `PROMOTE_FROM=staging`.
7. Đọc kết quả bước kiểm AI ở cuối `deploy.sh`. Nếu hỏng, làm theo [runbook.md](runbook.md).
8. Theo dõi bảng chất lượng AI và cảnh báo trong giờ đầu. Xóa staging khi xong.
