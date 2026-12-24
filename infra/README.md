# Triển khai lên AWS

Terraform cho [kiến trúc hiện hành](../docs/architecture/hld-lld.md) dùng một thư mục và một môi trường mỗi lần `apply`.

**Đã chạy trên AWS** từ ngày 2026-11-11 (commit `8c2f1e8`): apply, migration, rollout, frontend và smoke test qua CloudFront đều qua. Lần apply đầu ngày 2026-11-06 dừng ở CloudFront vì tài khoản chưa được xác minh; AWS xác minh xong ngày 2026-11-10. Lần deploy đầu, worker báo `password authentication failed for user "app_worker"` cho tới khi migration tạo xong vai trò DB, rồi tự hết.

## Có gì

| Phần | Tài nguyên | Ghi chú |
| --- | --- | --- |
| Mạng | VPC 2 AZ, subnet public cho task, subnet data không có đường ra Internet, S3 gateway endpoint | Không NAT: task có IP công khai, không có rule inbound từ Internet |
| Vào | CloudFront (`/api/*` tới ALB, còn lại là frontend trong S3), ALB chỉ nhận từ CloudFront | ALB kiểm header bí mật `X-Origin-Verify`, health check `/ready` |
| Tính toán | ECS Fargate: `api`, `worker`, `renderer`, `llm-gateway` | Service Connect: tên `gateway` giống compose; embedding (Gemini) và rerank (Jev) là API của nhà cung cấp, không có task chạy model |
| Dữ liệu | RDS PostgreSQL 16 (pgvector, bắt buộc TLS), ElastiCache Valkey một node, S3 cho tệp tải lên và media | Trình duyệt gửi tệp thẳng vào S3 bằng presigned POST (CORS chỉ cho phép POST từ địa chỉ CloudFront). Xem [quy tắc lưu tệp](#video-và-flashcard). |
| Bí mật | Parameter Store SecureString | Khóa nhà cung cấp chỉ tới `llm-gateway`; URL chủ DB chỉ tới task migrate |
| Scale | `api` theo request/task và CPU; `worker` theo `JobsReady`; `renderer` theo video chờ dựng | Worker có job đang chạy được bảo vệ khỏi scale-in |
| Giám sát | Log JSON 14 ngày, cảnh báo qua SNS, AWS Budgets $50/$100/$150 | Cảnh báo khi Jev rơi về thứ tự tìm kiếm hoặc từ chối khoá |

## Lần đầu

Cần: AWS CLI đã đăng nhập, Docker, Node, `jq`, Terraform ≥ 1.10.

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # sửa alarm_email
# Tag image sẽ đẩy ở bước 1. State mới chưa giữ tag nào, nên bước 1 và 2 truyền nó qua IMAGE_TAG;
# từ đó tag nằm trong state (output image_tag) và deploy.sh cập nhật nó mỗi lần rollout.
TAG=$(git rev-parse --short=7 HEAD)

# 0. Bucket giữ state, một lần cho mỗi tài khoản. State chứa mật khẩu DB sinh ra, nên bucket riêng
#    tư, mã hóa, chỉ nhận TLS, và có versioning để lấy lại bản cũ khi state hỏng.
B="microlearning-tfstate-$(aws sts get-caller-identity --query Account --output text)"
aws s3api create-bucket --bucket "$B" --region ap-southeast-1 --create-bucket-configuration LocationConstraint=ap-southeast-1
aws s3api put-bucket-versioning --bucket "$B" --versioning-configuration Status=Enabled
aws s3api put-public-access-block --bucket "$B" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-policy --bucket "$B" --policy "$(cat <<EOF
{"Version":"2012-10-17","Statement":[{"Sid":"DenyInsecureTransport","Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::$B","arn:aws:s3:::$B/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}
EOF
)"
cp backend.hcl.example backend.hcl              # điền tên bucket
terraform init -backend-config=backend.hcl

# 1. Kho ECR trước, để có chỗ đẩy image.
IMAGE_TAG=$TAG ../scripts/tf.sh apply -target=aws_ecr_repository.repo -target=aws_ecr_lifecycle_policy.keep_recent
IMAGES_ONLY=1 ../scripts/deploy.sh

# 2. Phần còn lại. Service khởi động trước migration, nên api chưa qua /ready và lần deploy đầu có
#    thể bị circuit breaker đánh dấu thất bại; bước 4 khởi động lại service đó sau migration.
#    Topic SNS mới gửi email xác nhận tới alarm_email: bấm Confirm, mỗi lần tạo lại stack.
IMAGE_TAG=$TAG ../scripts/tf.sh apply

# 3. Khóa nhà cung cấp. Terraform không bao giờ thấy chúng và không ghi đè sau lần tạo.
PREFIX=$(terraform output -raw ssm_prefix)
aws ssm put-parameter --overwrite --type SecureString --name "$PREFIX/openrouter-api-key" --value "..."
#   tương tự: gemini-api-key (tùy chọn, nhánh dự phòng khi OpenRouter sập), typesafe-api-key, moodle-token
aws ecs update-service --cluster "$(terraform output -raw cluster)" --service gateway --force-new-deployment
#   api, worker và renderer khởi động cùng lúc với gateway, trước khi Service Connect biết gateway, nên chúng không gọi được
#   http://gateway:4000 ("Connection error", mọi tài liệu tải lên đều lỗi) cho đến khi khởi động lại.
for s in api worker renderer; do aws ecs update-service --cluster "$(terraform output -raw cluster)" --service $s --force-new-deployment; done

# 4. Migration, frontend, smoke test.
SKIP_AI_CHECK=1 SKIP_BUILD=1 ../scripts/deploy.sh   # chưa có tài khoản nào để kiểm AI
```

Sau đó tạo một tài khoản giảng viên riêng cho việc kiểm trong trang quản trị, và chạy `infra/scripts/smoke_ai.py` với tài khoản đó.

## Mỗi lần deploy

```bash
export SMOKE_EMAIL=... SMOKE_PASSWORD=...   # tài khoản giảng viên dành riêng cho việc kiểm
infra/scripts/deploy.sh
```

Bước cuối dùng tài khoản đó để tải một tài liệu nhỏ, hỏi chat một câu và đòi câu trả lời có trích dẫn, rồi xóa môn thử.
Mỗi lần tốn chưa tới một cent tiền AI. `SKIP_AI_CHECK=1` bỏ qua bước này.
Khi có sự cố hoặc cần quay về bản cũ: [docs/runbook.md](../docs/runbook.md).

Chỉ commit đã nằm trên `origin/main` (đã qua review và CI) mới được deploy; commit khác thì script dừng trước khi build.
Ở bước rolling update, Terraform in plan và chờ gõ `yes`: đọc plan trước, nhất là khi có tài nguyên bị thay thế (RDS thay thế là một database mới, rỗng).

Thứ tự: build và đẩy image theo commit → chạy migration bằng image mới trong một task riêng → rolling update → frontend → gọi `/api/ready` qua CloudFront. Migration lỗi thì dừng, chưa service nào đổi. Task mới không qua health check thì circuit breaker của ECS tự quay về bản cũ.

Trong lúc rolling update, bản cũ và mới chạy cùng lúc trên schema mới, nên thay đổi phá vỡ tương thích phải tách hai lần deploy: thêm trước, bỏ sau.

Tag đang chạy nằm trong state của môi trường (output `image_tag`), và `tf.sh` đọc nó rồi truyền lại cho mọi `plan` và `apply`, nên một lệnh từ bất kỳ bản checkout nào cũng giữ đúng image của lần deploy cuối.
`deploy.sh` đặt `IMAGE_TAG` thành commit đang rollout cho lần apply của nó; `IMAGE_TAG` luôn thắng tag trong state.
Vì vậy mọi thay đổi hạ tầng khác chạy qua `infra/scripts/tf.sh apply`, không chạy `terraform apply` trực tiếp: tag cũ để trong `terraform.tfvars` sẽ đưa mọi service về image cũ.
State chưa có output đó (stack mới, hoặc lần apply đầu sau khi output này được thêm) thì `tf.sh` dừng: chạy `deploy.sh`, hoặc đặt tag đang chạy cho đúng một lệnh (`IMAGE_TAG=<commit> infra/scripts/tf.sh apply`, tag lấy từ `aws ecs describe-services`).
Đừng `export IMAGE_TAG`: biến còn lại trong shell sẽ thắng tag trong state ở lần sau và đưa service về image cũ.

## Staging

Staging là một bản sao của stack ở cỡ nhỏ nhất vẫn chạy đủ mọi service: api và worker tối đa 2 task, `db.t4g.small`, ngân sách riêng $30 một tháng (`infra/environments/staging.tfvars`).
Một commit được deploy lên staging và kiểm ở đó trước, rồi mới đưa sang demo.

`infra/scripts/tf.sh` chọn môi trường theo biến `ENVIRONMENT` (mặc định `demo`, chạy y như trước).
Môi trường khác demo có state riêng ở key `<môi trường>/terraform.tfstate` trong cùng bucket, thư mục `.terraform-<môi trường>` riêng, và đọc biến của nó sau `terraform.tfvars`.
Vì vậy một lệnh của staging không bao giờ đọc hay ghi vào state của demo.

Dựng lần đầu, giống mục "Lần đầu" nhưng qua `tf.sh`:

```bash
export ENVIRONMENT=staging
TAG=$(git rev-parse --short=7 HEAD)
IMAGE_TAG=$TAG infra/scripts/tf.sh apply -target=aws_ecr_repository.repo -target=aws_ecr_lifecycle_policy.keep_recent
IMAGES_ONLY=1 infra/scripts/deploy.sh
IMAGE_TAG=$TAG infra/scripts/tf.sh apply
PREFIX=$(infra/scripts/tf.sh output -raw ssm_prefix)   # /microlearning-staging, khác của demo
aws ssm put-parameter --overwrite --type SecureString --name "$PREFIX/openrouter-api-key" --value "..."
#   tương tự: typesafe-api-key; gemini-api-key chỉ được dùng khi đặt enable_gemini_fallback = true
for s in gateway api worker renderer; do
  aws ecs update-service --cluster "$(infra/scripts/tf.sh output -raw cluster)" --service $s --force-new-deployment
done   # api, worker và renderer phải khởi động lại sau gateway, như ở demo
SKIP_AI_CHECK=1 SKIP_BUILD=1 infra/scripts/deploy.sh
```

Mỗi lần phát hành:

```bash
ENVIRONMENT=staging infra/scripts/deploy.sh     # build, migrate, roll out, smoke test trên staging
# kiểm các luồng chính trên địa chỉ staging (output url): tải tài liệu, sinh module, chat, chấm mù, LTI
PROMOTE_FROM=staging infra/scripts/deploy.sh    # đưa đúng image đó sang demo, không build lại
```

`PROMOTE_FROM` đẩy image của commit từ kho ECR của staging sang kho của demo và so digest, nên demo chạy đúng những byte đã kiểm trên staging.
Build lại thì sẽ cài bản Debian mới nhất lúc build và ra image khác.
Commit chưa từng chạy trên staging thì lệnh dừng trước khi đổi gì.

Staging cũng tốn tiền theo giờ khi đang chạy. Kiểm xong thì xóa:

```bash
ENVIRONMENT=staging infra/scripts/tf.sh destroy
```

## Video và flashcard

- **Kho `media/`.** Hình, giọng và video do worker sinh nằm trong cùng bucket uploads, dưới tiền tố `media/` (`media_s3_prefix`).
  Tệp `uploads/` và `media/` của tài liệu được giữ đến khi xóa tài liệu, theo [quy tắc phiên bản ở production](#quyết-định-và-giới-hạn) nếu có bật versioning.
  Worker dọn bản tải bỏ dở mỗi giờ và S3 tự hủy multipart chưa hoàn tất dưới `uploads/` sau 1 ngày.
  `api` có quyền `PutObject`, `GetObject`, `DeleteObject` trên `media/*` để ký link phát video và xóa tệp, `worker` có cùng ba quyền để ghi và đọc lại khi dựng (`iam.tf`, statement `Media`).
- **Chromium trong image backend.** Slide của video được dựng bằng Chromium (headless shell của Playwright, cài ở `backend/Dockerfile` cùng `ffmpeg`).
  Worker dựng slide khi sinh video, `api` dùng nó để xem trước slide, nên cả hai chạy image `backend` này và không cần image riêng.
  Nhớ rằng `PLAYWRIGHT_VERSION` phải bằng bản trong `uv.lock` (`tests/unit/test_backend_image.py` kiểm).
- **Model giọng và hình.** Danh sách nằm trong `backend/app/llm/media.py`: giọng `voice-heygen` (mặc định), `voice-gemini-lite`, `voice-gemini-flash`; hình `image-nano-banana` (mặc định), `image-qwen`.
  Giảng viên chọn trong hộp sinh.
  Cả hai đi qua OpenRouter bằng khóa `openrouter-api-key` đã có trong SSM, và khóa đó vẫn chỉ tới `llm-gateway`: `devops/gateway/config.yaml` chuyển đúng ba đường `/openrouter/audio/speech`, `/openrouter/chat/completions`, `/openrouter/images`.
  Không có biến Terraform riêng cho nhà cung cấp giọng hay hình; đổi model là sửa `media.py`.
- **Hạn mức và chi phí.** Mỗi lần vẽ hình khoảng $0,037 (Nano Banana) hoặc $0,018 (Qwen), mỗi lần dựng tốn $0,03 đến $0,11 tiền giọng.
  `VIDEO_REDRAWS_PER_DAY` (mặc định 20) và `VIDEO_RENDERS_PER_DAY` (mặc định 10) giới hạn hai việc này, còn sinh video hoặc bộ thẻ tính vào hạn mức sinh hiện có.
  Số đo thật: [flashcard và video với GPT-6 Luna](../docs/measurements/2026-11-28-media-luna.md).

## Moodle cho bản AWS

Moodle không nằm trong stack.
Để thử LTI và xuất bài với một Moodle thật mà không tốn thêm tiền, chạy Moodle của kho mã trên máy mình và đưa nó ra Internet qua tên miền tĩnh miễn phí của ngrok.
Địa chỉ Moodle là issuer LTI, nên nó phải cố định: đổi địa chỉ là mất mọi tài khoản và khóa học đã tạo qua địa chỉ cũ.

Một lần: tạo tài khoản ngrok miễn phí, lấy authtoken và tên miền tĩnh (dạng `abc.ngrok-free.dev`), rồi thêm vào `devops/.env`:

```bash
NGROK_AUTHTOKEN=...
NGROK_DOMAIN=abc.ngrok-free.dev
```

Sau đó:

```bash
bash infra/scripts/moodle-demo.sh           # bật, hoặc dựng lần đầu
bash infra/scripts/moodle-demo.sh down      # tắt, giữ dữ liệu
bash infra/scripts/moodle-demo.sh destroy   # xóa hẳn Moodle và dữ liệu
```

- **Lần đầu** script cài Moodle 5.2, tạo khóa học, một giảng viên, một sinh viên và công cụ LTI trỏ tới output `url`.
  Nó đăng ký Moodle vào database trên AWS bằng một task ECS, nạp token web service vào SSM và ghi `moodle_base_url`, `moodle_wwwroot` vào `infra/terraform/demo.moodle.tfvars`.
  `tf.sh` chỉ đọc tệp này khi `ENVIRONMENT=demo`, nên staging và production không bao giờ nhận địa chỉ ngrok của máy cá nhân.
  Chạy `infra/scripts/deploy.sh` một lần để api nhận địa chỉ và token (chỉ api nhận `MOODLE_TOKEN`); các lần deploy sau không cần biến gì thêm.
- **Các lần sau** chỉ bật lại container; địa chỉ, dữ liệu và mật khẩu giữ nguyên.
  Nếu đang chạy khi mã plugin thay đổi, xem [cách nâng cấp Moodle bridge](../devops/README.md#moodle-bridge-upgrades).
- Dữ liệu nằm trong hai volume Docker, mật khẩu và token trong `devops/moodle-demo.env` (git bỏ qua).
  Container chạy với `--restart unless-stopped`: đóng terminal không tắt Moodle, và khởi động lại máy thì Moodle tự chạy lại khi Docker Desktop chạy (bật "Start Docker Desktop when you sign in").
- Máy tắt hay mất mạng thì Moodle tạm không truy cập được, nhưng bật lại vẫn đúng địa chỉ và dữ liệu cũ.
- Tài khoản ngrok miễn phí hiện một trang cảnh báo ở lần đầu trình duyệt mở Moodle; bấm "Visit Site" một lần. Lệnh gọi từ AWS không bị trang này chặn.
- Thử luồng launch không cần trình duyệt: `MOODLE=<Moodle> TOOL=<url> E2E_USER_PASSWORD=<USER_PW> python devops/lti-e2e/browser.py ~/.local/share/microlearning-moodle-demo/moodle.json e2eteacher`.
- Lưu lượng đi qua ngrok, nên chỉ dùng với dữ liệu thử.

Cần Moodle chạy cả khi máy tắt thì thay bằng một EC2 nhỏ chạy Moodle (khoảng $15 đến $25 một tháng), chưa có trong Terraform này.

## Tạm dừng khi không dùng

```bash
infra/scripts/stack-power.sh down     # mọi service ECS về 0 task, ngưng autoscaling, dừng RDS
infra/scripts/stack-power.sh up       # bật RDS, đưa service về mức tối thiểu, gọi /api/ready
infra/scripts/stack-power.sh status   # task đang chạy/mong muốn của từng service, trạng thái RDS
```

Chạy `down` sau mỗi buổi demo hay đo, khi vài giờ tới không ai dùng.
Lúc chạy, stack tốn khoảng $14,4 một ngày, trong đó Fargate khoảng $9,7 và RDS khoảng $2,4.
Lúc dừng, còn tính tiền ALB, Valkey, IPv4 công khai của ALB, ổ đĩa RDS và S3: ước tính khoảng $1 đến $1,5 một ngày, chưa đo trên hóa đơn.
`up` mất khoảng 10 đến 15 phút, phần lớn là chờ RDS khởi động.
`ENVIRONMENT=staging` dùng được như với `tf.sh`.

RDS tự bật lại sau 7 ngày dừng và tính tiền từ lúc đó, nên trong vòng một tuần phải chạy `down` lại.
`down` trên stack đã về 0 task chỉ dừng lại database.

Trong lúc dừng, chạy `up` trước mọi `tf.sh apply` hay `deploy.sh`.
`deploy.sh` tự dừng khi RDS không ở trạng thái `available`, vì migration và smoke test cần database.
`tf.sh apply` không bật task và không bật lại autoscaling (service bỏ qua `desired_count`, scalable target bỏ qua `suspended_state`), nhưng AWS không cho sửa một RDS đang dừng, và đổi `min`/`max` của scalable target có thể bật task của service đó khi chưa có database.
Script đọc cluster, database và số task từ output của Terraform (`cluster`, `db_instance`, `service_counts`); state cũ chưa có hai output sau thì chạy `tf.sh apply` một lần.

## Xóa

```bash
infra/scripts/tf.sh destroy
```

Còn lại sau khi xóa: snapshot cuối của RDS (`microlearning-<environment>-final-<8 ký tự hex>`, tên mới mỗi lần nên không đụng snapshot của lần trước). Muốn xóa hẳn: `aws rds delete-db-snapshot --db-snapshot-identifier <tên>`.

Kho ECR cũng bị xóa cùng image, nên lần dựng sau bắt đầu lại từ bước 1 và đẩy lại khoảng 2.5 GB image.

## Quyết định và giới hạn

- **Worker không về 0.** Chính worker báo độ sâu hàng đợi. Không còn worker nào thì không có metric, và không gì scale nó lên lại. Biến `worker.min` bị chặn ở mức tối thiểu 1.
- **Scale-in không giết job.** Worker có job đang chạy xin ECS bảo vệ (`app/jobs/ecs_protection.py`). Khi task bị dừng vì deploy, worker cho job 100 s để xong, rồi trả job về hàng đợi mà không tính là một lần thử. Trước đây job đó phải chờ sweeper 5 phút (`STUCK_THRESHOLD_SECONDS`).
- **Địa chỉ client.** Uvicorn chỉ tin VPC (ALB) và dải IP của CloudFront, nên rate limit theo IP thấy đúng địa chỉ người dùng mà người dùng không giả được. Tin `*` thì client tự ghi được `X-Forwarded-For`.
- **CloudFront tới ALB mặc định là HTTP.** Muốn HTTPS ở chặng này, đặt `alb_domain_name` và `alb_acm_certificate_arn` (chứng chỉ ACM cùng region với ALB). Terraform không tạo bản ghi DNS cho `alb_domain_name`, nên phải tự trỏ tên miền đó về ALB. Chặng người dùng tới CloudFront vẫn là HTTPS.
- **Ngân sách theo môi trường.** `aws_budgets_budget.monthly` chỉ đếm chi phí có tag `Environment` của môi trường đó.
  AWS chỉ lọc được theo tag này sau khi nó được bật làm cost allocation tag, và Terraform không làm việc đó.
  Một lần cho mỗi tài khoản, sau lần `apply` đầu: AWS Billing, Cost allocation tags, chọn `Environment`, Activate (hoặc `aws ce update-cost-allocation-tags-status --cost-allocation-tags-status TagKey=Environment,Status=Active`).
  Chưa bật thì mọi ngân sách đo $0 và không bao giờ cảnh báo. Chi phí không gắn tag được (một phần truyền dữ liệu, support) không được tính.
- **Tệp đã xóa ở production giữ 30 ngày.** Khi `db_deletion_protection` bật (production), bucket tải lên có versioning: tệp bị xóa hay ghi đè vẫn lấy lại được trong 30 ngày, sau đó bản cũ tự hết hạn.
- **Gemini dự phòng.** `enable_gemini_fallback` mặc định bật cho demo, để gateway vẫn gọi thẳng Google AI Studio khi OpenRouter sập. Staging và production tắt nó cho tới khi SSM có `gemini-api-key` thật, nên gateway không gửi giá trị `unset` tới Google.
- **Ngân sách kết nối DB.** `check "connection_budget"` cảnh báo khi `api.max`, `worker.max` và `renderer.max` cộng lại có thể mở nhiều kết nối hơn RDS nhận.
  Mặc định dùng tối đa 393 trên 407 kết nối, còn hồ sơ production dùng tối đa 741 trên 897.
- **Không có task embedder.** Embedding là Gemini Embedding 001 qua gateway (`embed-default`). Qwen3 tự host cần task 4 vCPU, 8 GB chạy cả ngày (2 vCPU thì một PDF 1,2 MB giữ 98% CPU hơn 8 phút và ECS thay task giữa chừng), trong khi Gemini truy xuất ngang bằng trên 250 câu hỏi, xem `docs/measurements/2026-11-22-gemini-embedding.md`. Qwen3 tự host đã bỏ khỏi compose của ứng dụng, chỉ bộ thử tải `devops/loadtest` còn dùng; số đo của nó vẫn ở `docs/measurements`.
- **Moodle không nằm trong stack này.** Điền `moodle_base_url` nếu có.
- **Không tự đăng ký tài khoản.** Hạn mức sinh module tính theo tài khoản, nên để ai cũng đăng ký được thì một người tạo nhiều tài khoản để tiêu tiền nhà cung cấp. Biến `self_registration` mặc định tắt: admin tạo tài khoản, còn người mở từ Moodle có tài khoản qua LTI. Bản chạy trên máy (compose) vẫn mở.
- **Valkey không có mật khẩu,** chỉ có TLS và security group. Nó chỉ giữ bộ đếm rate limit.
