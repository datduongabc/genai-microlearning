# Xử lý sự cố trên AWS

Chạy mọi lệnh từ thư mục gốc của một bản checkout sạch. Thêm `ENVIRONMENT=staging` trước lệnh nếu không phải bản demo.
Trạng thái thử của từng mục nằm ở [cuối trang](#đã-thử-đến-đâu).

```bash
TF=infra/scripts/tf.sh
CLUSTER=$($TF output -raw cluster); DB=$($TF output -raw db_instance)
PREFIX=$($TF output -raw ssm_prefix); URL=$($TF output -raw url)
aws logs tail "/ecs/$CLUSTER/api" --since 30m --filter-pattern '{ $.level = "ERROR" }'   # hoặc worker, renderer
aws logs tail "/ecs/$CLUSTER/gateway" --since 30m
```

## Nhận được email cảnh báo

| Cảnh báo (phần cuối của tên) | Nghĩa là | Làm gì |
| --- | --- | --- |
| `llm-key-or-credit` | OpenRouter từ chối khóa (401) hoặc không đủ tiền (402). Chat và sinh bài hỏng, hoặc đang chạy bằng đường dự phòng | [Hết tiền hoặc sai khóa AI](#hết-tiền-hoặc-sai-khóa-ai) |
| `jev-key-or-credit`, `jev-fallbacks` | Bước xếp lại đoạn nguồn không chạy. Chat vẫn trả lời nhưng chọn đoạn kém hơn | Nạp tiền hoặc thay khóa `typesafe-api-key` |
| `chat-failing` | Hơn 3 câu trả lời hỏng trong 5 phút | Xem log `api`. Nếu có cả `llm-key-or-credit` thì xử lý mục đó trước. Nếu bắt đầu ngay sau deploy thì [quay về bản cũ](#quay-về-bản-cũ) |
| `chat-slow` | 5% câu chat chậm nhất phải chờ hơn 7 giây mới có chữ đầu tiên, kéo dài 15 phút | Tìm `chat_trace` trong log `api`: `condense_seconds` và `rerank_seconds` cho biết bước nào chậm. Còn lại thường là nhà cung cấp AI |
| `read-slow` | 5% lượt đọc trang chậm nhất quá 0,5 giây, kéo dài 15 phút | Trong log `api`, lọc `message = "request"` và sắp theo `seconds` để thấy đường dẫn nào chậm, rồi kiểm `db-cpu` |
| `job-failed` | Một tác vụ nền đã hết lượt thử vì lỗi hệ thống | [Tác vụ nền hỏng hoặc kẹt](#tác-vụ-nền-hỏng-hoặc-kẹt) |
| `job-waiting` | Có tác vụ chờ hơn 15 phút | Kiểm worker có đang chạy và có tự tăng số lượng không |
| `fact-check-failing` | Flashcard và video tới giảng viên mà chưa được đối chiếu nguồn | Xem log `worker`, thường cùng nguyên nhân với `llm-key-or-credit` |
| `api-5xx`, `api-unhealthy` | API trả lỗi hoặc không nối được database | Kiểm `curl $URL/api/ready` và trạng thái RDS |
| `db-cpu`, `db-storage`, `db-connections` | Database sắp quá tải | Xem câu lệnh chậm trong log RDS. Tăng `db_instance_class` trong tệp biến của môi trường |

## Lần theo một yêu cầu bị lỗi

Mỗi câu trả lời của api có header `X-Request-ID` (xem trong tab Network của trình duyệt). Trong CloudWatch Logs Insights, chọn log của api, worker, renderer và gateway, rồi chạy:

```
fields @timestamp, @log, @message
| filter @message like "<mã>"
| sort @timestamp
```

Nếu chỉ biết mã tác vụ nền thì tìm theo mã đó: mỗi dòng log của tác vụ có cả `job_id` và `request_id` của yêu cầu đã tạo ra nó.

## Kiểm AI có thật sự trả lời không

```bash
SMOKE_EMAIL=... SMOKE_PASSWORD=... python3 infra/scripts/smoke_ai.py "$URL"
```

Lệnh tải một tài liệu nhỏ, hỏi một câu, đòi câu trả lời có trích dẫn rồi xóa môn thử. Khi hỏng, nó nói hỏng ở bước nào.

## Xuất hội thoại để phân tích

Luôn dùng lệnh này, không đọc thẳng từ database: trang "Dữ liệu của bạn" đã hứa bỏ tên và email. Lưu tệp ngoài repo, vì repo công khai.

```bash
(umask 077; ./devops/scripts/compose.sh run --rm -T -e PYTHONPATH=. migrate uv run python scripts/export_chat.py > ~/chat.jsonl)
```

Tên gọi một chữ, biệt danh và tên người không có tài khoản không được che, nên đọc lại trước khi chia sẻ.

## Hết tiền hoặc sai khóa AI

1. Xem số dư ở trang Credits của OpenRouter. Số dư nhỏ nhưng còn dương vẫn có thể bị từ chối, vì OpenRouter giữ chỗ trước cho câu trả lời dài nhất được phép (`LLM_MAX_OUTPUT_TOKENS`).
2. Nạp tiền là đủ, không cần khởi động lại gì.
3. Nếu khóa sai hoặc bị lộ, tạo khóa mới, thay theo mục dưới, chạy lệnh kiểm AI, rồi mới thu hồi khóa cũ.

## Đổi khóa

Khóa của nhà cung cấp (`openrouter-api-key`, `gemini-api-key`, `typesafe-api-key`, `moodle-token`):

```bash
read -rs NEW_KEY
aws ssm put-parameter --overwrite --type SecureString --name "$PREFIX/openrouter-api-key" --value "$NEW_KEY"
aws ecs update-service --cluster "$CLUSTER" --service gateway --force-new-deployment
aws ecs wait services-stable --cluster "$CLUSTER" --services gateway
```

`openrouter-api-key` và `gemini-api-key` cần khởi động lại `gateway`. `typesafe-api-key` cần `api` và `worker`. `moodle-token` cần `api`.

`secret-key` do Terraform sinh. Đổi nó làm mọi người phải đăng nhập lại:

```bash
$TF apply -replace=random_password.secret_key
aws ecs update-service --cluster "$CLUSTER" --service api --force-new-deployment
```

**Không dùng `-replace` cho `random_password.db_runtime` và `random_password.db_worker`.** Mật khẩu của hai vai trò này chỉ được đặt vào database ở migration đầu tiên. Terraform sẽ đổi địa chỉ kết nối mà không đổi mật khẩu trong database, và cả hệ thống mất kết nối. Muốn đổi thì phải chạy `ALTER ROLE` bằng tài khoản chủ database cùng lúc. Chưa có lệnh sẵn cho việc này. Script `rotate_secrets.py` chỉ dùng cho bản chạy trên máy.

## Quay về bản cũ

Khi bản mới không khởi động được, ECS tự quay về và `deploy.sh` báo lỗi. Vẫn nên chạy lệnh dưới với commit cũ, vì Terraform đang ghi nhớ bản hỏng và lần `apply` sau sẽ đưa nó lên lại. Khi bản mới chạy được nhưng sai, quay về bằng tay:

```bash
ROLLBACK_TO=<commit> infra/scripts/deploy.sh
```

- Lệnh dùng lại image của commit đó, dựng lại giao diện từ commit đó, kiểm AI ở cuối. Đọc Terraform plan trước khi gõ `yes`.
- Lệnh không đổi database. Vì vậy chỉ quay về an toàn khi các migration ở giữa chỉ thêm, không bỏ hay đổi tên cột. Xem bằng `git diff <commit> HEAD --stat -- backend/alembic/versions`.
- Hạ tầng (Terraform) vẫn theo bản checkout hiện tại.
- ECR giữ 10 image gần nhất của mỗi kho. Image đã hết hạn thì lệnh dừng trước khi đổi gì.

## Tác vụ nền hỏng hoặc kẹt

- Worker chết giữa chừng: sau khoảng 5 phút hệ thống tự đưa tác vụ về hàng đợi. Không cần làm gì.
- Đã hết lượt thử vì lỗi hệ thống: sửa nguyên nhân trước, rồi vào trang quản trị, chọn các tác vụ và bấm "Thử lại". Hình và video phải thử lại trong trình sửa video.
- Lỗi do tệp của giảng viên không được tính là sự cố và không gửi cảnh báo.

## Khôi phục dữ liệu

Dùng khi dữ liệu bị xóa hoặc hỏng. Bước này thay cả database, nên mọi thay đổi sau mốc khôi phục sẽ mất.

1. Dừng ghi. Không dùng `stack-power.sh down` ở đây: nó dừng cả RDS, mà AWS không cho đổi tên database đang dừng, và dừng rồi bật lại mất thêm khoảng 11 phút.

   ```bash
   for s in api worker renderer; do
     aws application-autoscaling register-scalable-target --service-namespace ecs --scalable-dimension ecs:service:DesiredCount \
       --resource-id "service/$CLUSTER/$s" --suspended-state DynamicScalingInSuspended=true,DynamicScalingOutSuspended=true,ScheduledScalingSuspended=true
     aws ecs update-service --cluster "$CLUSTER" --service "$s" --desired-count 0
   done
   ```

2. Ghi lại nhóm mạng, nhóm bảo mật và nhóm tham số của database hiện tại: `aws rds describe-db-instances --db-instance-identifier "$DB"`.
3. Tạo database mới ở mốc trước sự cố, dùng đúng các nhóm vừa ghi:

   ```bash
   aws rds restore-db-instance-to-point-in-time --source-db-instance-identifier "$DB" \
     --target-db-instance-identifier "$DB-restored" --restore-time 2026-01-31T08:00:00Z \
     --db-subnet-group-name ... --vpc-security-group-ids ... --db-parameter-group-name ... --no-publicly-accessible
   aws rds wait db-instance-available --db-instance-identifier "$DB-restored"
   ```

4. Kiểm dữ liệu trong bản mới trước khi đổi.
5. Đổi tên để địa chỉ kết nối giữ nguyên: bản hiện tại thành `$DB-old`, bản mới thành `$DB`, bằng `aws rds modify-db-instance --new-db-instance-identifier ... --apply-immediately`.
6. Cho Terraform biết database mới: `$TF state rm aws_db_instance.main`, rồi `$TF import aws_db_instance.main "$DB"`. Chạy `$TF plan` và chỉ tiếp tục khi plan không thay thế database, rồi `$TF apply`: database khôi phục mất thiết lập tự tăng dung lượng và snapshot cuối, `apply` đặt lại.
7. `infra/scripts/stack-power.sh up`, rồi chạy lệnh kiểm AI. Chỉ xóa `$DB-old` sau khi đã yên tâm; nó không còn trong Terraform nên phải xóa bằng tay, và chưa xóa thì `tf.sh destroy` sẽ lỗi.

Tệp bị xóa ở production lấy lại được trong 30 ngày từ các phiên bản cũ của bucket. Demo và staging không giữ phiên bản cũ.

## Đã thử đến đâu

Đợt thử ngày 22/12/2026 trên staging, commit `e785629`:

| Mục | Đã thử |
| --- | --- |
| Kiểm AI | Qua ở cuối `deploy.sh`: trả lời từ tài liệu mới, có trích dẫn, sau 19 giây |
| Quay về bản cũ | Qua, 7 phút 33 giây. Gọi `/api/ready` mỗi giây trong lúc đó: 415 lần đều trả 200 |
| Cảnh báo | `llm-key-or-credit`, `chat-failing` và `job-failed` kêu bằng lỗi thật (khóa sai), khoảng 1 phút sau lỗi. 11 cảnh báo còn lại chỉ được ép trạng thái để thử đường gửi, chưa gây lỗi thật |
| Khôi phục dữ liệu | Qua: môn đã xóa có lại. Tạo database mất 11 phút. Lần thử dùng `stack-power.sh down` ở bước 1; cách dừng riêng dịch vụ đang ghi ở trên chưa chạy thử |
| Đổi khóa | Qua với `openrouter-api-key` và `secret-key` (đăng nhập cũ bị từ chối, đăng nhập lại được) |
| Tạm dừng và bật lại | Qua, bật lại mất hơn 2 phút khi database đã chạy sẵn |
| Mất một máy api | Tắt đột ngột 1 trong 2 task khi có 20 người đọc liên tục: hỏng 1 trên 5.610 lượt |
| Tự tăng máy | api lên 2 task, nhưng khoảng 5 phút 30 giây sau khi quá tải. Trong lúc chờ, một task nhỏ (0,5 vCPU) chịu 55 lượt/giây, p95 4,2 giây |

Chưa thử trên AWS ở đợt này: mở từ Moodle, sinh module, dựng video, và xuất hội thoại.
