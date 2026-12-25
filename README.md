# GENAILMS: sinh mô-đun Microlearning từ tài liệu môn học

GENAILMS là công cụ cho giảng viên:

1. Tải tài liệu môn học lên: PDF, PPTX, DOCX, HTML, âm thanh hoặc video bài giảng.
2. Sinh một mô-đun Microlearning gồm bảy phần: Learning Objective, Content, Slides, Example, Practice, Quiz, Explanation.
3. Mỗi ý quan trọng trong bài có trích dẫn tới đúng đoạn nguồn (trang, slide hoặc mốc thời gian).
4. Giảng viên đối chiếu nguồn và sửa bài, bằng tay hoặc qua chat với AI; bản gốc AI luôn được giữ lại.
5. Bài có thể [xuất bản lên Moodle hoặc tải dưới dạng gói SCORM](#xuất-bài-sang-lms).

Giảng viên và sinh viên mở công cụ từ Moodle qua LTI 1.3.
Sinh viên có thể hỏi đáp trên tài liệu được chia sẻ và xem video, flashcard đã giao trong khóa học của mình.

Báo cáo Giai đoạn 1: [`report/HK261-DAGD1-033_2352222.pdf`](report/HK261-DAGD1-033_2352222.pdf), [slide bảo vệ](report/HK261-DAGD1-033_2352222-Slide.pdf). Đề bài: [`GenerativeAI.md`](GenerativeAI.md).

## Tính năng chính

| Nhóm | Chức năng |
| --- | --- |
| Tài liệu | Upload ba bước, có thể gửi thẳng lên S3 bằng presigned POST. Đọc PDF, sửa công thức từ vùng ảnh đã cắt, OCR trang và chữ trong hình. Đọc slide, ghi chú và SmartArt của PPTX. Chép lời audio/video bằng Whisper sau khi người tải đồng ý gửi âm thanh gốc ra dịch vụ bên ngoài, giữ mốc thời gian. Chia đoạn theo cấu trúc nguồn. |
| Truy xuất | Dense (Gemini Embedding qua gateway) cộng BM25, gộp bằng Reciprocal Rank Fusion, rerank bằng Jev; Jev lỗi thì giữ thứ tự hybrid. Số đoạn chọn theo adaptive-k. |
| Sinh mô-đun | Planner đề xuất danh sách khái niệm để giảng viên chọn (không chọn thì lấy khái niệm ưu tiên nhất), sinh LO và sub-objective, kiểm tra độ liên quan rồi viết lại truy vấn khi thiếu nguồn, viết Content kèm `[S#]`, sau đó Slides và Example. Câu hỏi do model tự kiểm, có bẫy cú pháp và luật cân bằng độ dài; khi trượt thì giữ bản ít lỗi nhất. |
| Biên tập | Mở đoạn nguồn của từng trích dẫn, sửa từng thành phần hoặc từng câu hỏi, sửa qua chat, xuất slide ra PPTX. |
| Moodle | Liên kết tài khoản, xác nhận ngay trong Moodle. Kiểm quyền giảng viên theo khóa học. Tạo Book và thêm Practice (phản hồi ngay), Quiz (phản hồi sau khi nộp) khi có câu hỏi, kèm điều kiện hoàn thành để khóa học tính được và cấp chứng chỉ. |
| LTI 1.3 | Giảng viên và sinh viên vào thẳng từ hoạt động External tool. Danh sách lớp được đồng bộ qua NRPS, sinh viên [rời lớp](docs/integration/lti.md#rời-lớp) bị gỡ quyền sau khoảng một giờ. |
| Hỏi đáp | Chat theo khóa học, chỉ gửi và lưu các câu có mã nguồn hợp lệ hoặc lời báo thiếu nguồn. Sinh viên được 30 tin mỗi ngày. |
| Nghiên cứu | Cặp module RAG và không RAG, gói chấm mù với thứ tự xáo riêng cho từng người chấm, chấm bằng model judge, phân tích độ đồng thuận. |
| Quản trị | Quản lý tài khoản; xem job lỗi mà không đọc được nội dung của giảng viên, thử lại lỗi do hệ thống sau khi sửa nguyên nhân; lỗi do nội dung để giảng viên tự xử lý. |

Bài có phần Nội dung trượt kiểm tra nguồn được giữ ở dạng bản nháp.
Giảng viên đối chiếu tài liệu, rồi sửa phần Nội dung hoặc bấm "Đã đối chiếu, giữ nguyên" trước khi tải SCORM, tải PPTX hoặc xuất bản lên Moodle.
Khi bật tự kiểm trên bài có truy hồi, lời giải Quiz và Practice được kiểm riêng trong cùng lượt chấm câu hỏi.

## Kiến trúc

| Thành phần | Công nghệ |
| --- | --- |
| Backend (`api`, `worker`) | Python 3.14, FastAPI, SQLAlchemy 2, Alembic. Cùng một image, hai tiến trình. |
| Dữ liệu | PostgreSQL 16 với pgvector: dữ liệu, vector, hàng đợi job và Row Level Security. |
| Bộ đếm rate limit | Redis 7 khi chạy local, Valkey trong thiết kế AWS. Mất dữ liệu ở đây không mất việc. |
| Cổng mô hình | LiteLLM. Mọi model (GPT-6 Luna mặc định, Gemini, Claude, DeepSeek, Whisper) đều đi qua OpenRouter; riêng Gemini có thêm nhánh dự phòng gọi thẳng Google AI Studio khi OpenRouter từ chối. |
| Embedding | Gemini Embedding 001 qua OpenRouter (768 chiều). |
| Rerank | Jev (TypeSafe). Jina tự host đã được đo và bỏ, số liệu ở `docs/measurements/jev-rerank/`. |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS. |
| LMS | Moodle 5.2 với plugin `local_lms_bridge`, kèm LTI 1.3. |
| Hạ tầng | Docker Compose và Caddy khi chạy local. Terraform cho AWS (ECS Fargate, CloudFront), đã chạy trên AWS từ ngày 2026-11-11, xem [infra/README.md](infra/README.md). |

Các service đều không giữ trạng thái, nên thêm task là scale được.
Backend không bao giờ cầm khóa nhà cung cấp: nó chỉ biết địa chỉ gateway, một khóa nội bộ và tên alias.
Chính sách định tuyến, fallback và ghim model khi đo xem ở [docs/gateway-routing.md](docs/gateway-routing.md).

## Cấu trúc

| Đường dẫn | Nội dung |
| --- | --- |
| `backend/app` | API và worker, chia theo chức năng: `api`, `auth`, `ingestion`, `retrieval`, `generation`, `export`, `video`, `chat`, `jobs`, `llm`, `lti`, `moodle`, `study`, `models`. |
| `backend/alembic` | Migration, gồm cả role và policy RLS. |
| `backend/tests` | Test unit, integration và e2e. |
| `backend/scripts` | Script vận hành (tạo admin, đăng ký nền tảng LTI, embed lại) và các script đo. |
| `frontend/src` | Trang, component, API client và test. |
| `moodle-plugin/local_lms_bridge` | Plugin Moodle và test PHPUnit. |
| `devops` | Compose, cấu hình gateway, image Moodle, Caddy, load test, các kịch bản e2e trình duyệt và LTI. |
| `infra` | Terraform cho AWS và script triển khai. |
| `docs` | Báo cáo đo kèm dữ liệu thô, rubric, giao thức nghiên cứu, ghi chú thiết kế. |
| `report` | Báo cáo Giai đoạn 1 (chỉ lưu PDF trong git). |

## Yêu cầu

- Docker và Docker Compose.
- Mã nguồn Moodle 5.2, tải riêng (xem bước 2 bên dưới).
- Khóa API trong `devops/.env`:
  - `OPENROUTER_API_KEY` cho mọi model: GPT-6 Luna (mặc định), Gemini, Claude, DeepSeek và Whisper (phiên âm).
  - `GEMINI_API_KEY` (tùy chọn) cho nhánh dự phòng gọi thẳng Google AI Studio khi OpenRouter từ chối mọi request. Khóa miễn phí dùng được, nhưng khi đó Google có thể dùng tài liệu gửi lên để cải thiện sản phẩm; để trống thì tắt nhánh này.
  - `TYPESAFE_API_KEY` cho Jev. Bỏ trống thì không rerank, giữ thứ tự của tìm kiếm hybrid.

## Chạy hệ thống

1. Tạo file môi trường, sinh sẵn mật khẩu và khóa ngẫu nhiên (chế độ `0600`, chưa cần Docker chạy), rồi điền `OPENROUTER_API_KEY` (và tùy chọn `GEMINI_API_KEY`, `TYPESAFE_API_KEY`) trong `devops/.env`:

   ```bash
   cp devops/.env.example devops/.env
   python3 devops/scripts/rotate_secrets.py --init
   ```

2. Giải nén mã nguồn Moodle vào thư mục `moodle/` ở gốc kho mã, sao cho có tệp `moodle/public/version.php`.
   Thư mục này không nằm trong git vì nặng khoảng 1,4 GB và là mã của bên thứ ba.
   Nếu database Moodle đã có dữ liệu thì mã nguồn phải bằng hoặc mới hơn phiên bản đã ghi (hiện là 5.2.3+, `2026042003.01`).
   Nếu cũ hơn, Moodle báo "The code you are using is older than the version recorded in the database".
   (Nếu muốn chạy thử ứng dụng cốt lõi mà chưa cần Moodle, bỏ qua bước này và chỉ khởi động các service cốt lõi ở bước 3.)

3. Khởi động stack:

   ```bash
   ./devops/scripts/compose.sh up -d
   ```

   Khi volume database mới được khởi tạo, Postgres tự tạo role và database riêng cho Moodle (`devops/db/init-moodle.sh`), migration chạy một lần trong service `migrate` trước khi backend khởi động, và `frontend` chạy bản build tĩnh (Nginx có SPA fallback) sau Caddy.
   Nếu bỏ qua bước 2 (chưa có `moodle/`), chạy `./devops/scripts/compose.sh up -d db migrate redis gateway backend worker frontend proxy`.
   Khi phát triển giao diện và cần hot reload của Vite, chạy kèm `./devops/scripts/compose.sh -f devops/docker-compose.dev.yml up -d`.

4. Tạo admin đầu tiên (lệnh hỏi mật khẩu, nên chạy trong terminal):

   ```bash
   docker exec -it -e PYTHONPATH=. do-an-backend uv run python scripts/create_admin.py admin@example.com --name "Admin"
   ```

   Caddy ký chứng chỉ HTTPS cục bộ bằng CA riêng, nên trình duyệt sẽ cảnh báo cho đến khi tin CA đó.
   Lấy chứng chỉ gốc bằng `docker cp do-an-proxy:/data/caddy/pki/authorities/local/root.crt caddy-root.crt` rồi nhập vào kho chứng chỉ gốc của hệ điều hành hoặc trình duyệt (trên Windows: mở tệp, chọn Install Certificate, Trusted Root Certification Authorities).
   Lệnh `caddy trust` chạy trong container chỉ tin CA bên trong container, không giúp trình duyệt trên máy.

5. Truy cập:
   - Ứng dụng: https://localhost:8443
   - Moodle: http://localhost:8081
   - API (chỉ trên máy): http://localhost:8000

6. Muốn mở công cụ từ Moodle cục bộ (LTI 1.3) thì cấu hình Moodle như một quản trị viên rồi đăng ký Moodle với công cụ.
   Script dưới tạo khóa học `HDH-E2E`, giảng viên `e2eteacher`, sinh viên `e2estudent` (mật khẩu lấy từ `E2E_USER_PASSWORD`, mặc định `E2e-user-pass-1!`), công cụ External tool và một hoạt động dùng nó, rồi in các giá trị cần đăng ký:

   ```bash
   docker cp devops/lti-e2e/setup.php do-an-moodle:/tmp/setup.php
   docker exec -u www-data -e TOOL_URL=https://localhost:8443 do-an-moodle php /tmp/setup.php | grep '^{' > moodle.json
   j() { jq -r ".$1" moodle.json; }
   ./devops/scripts/compose.sh run --rm -e PYTHONPATH=. migrate uv run python scripts/register_lti_platform.py \
     --issuer "$(j issuer)" --client-id "$(j client_id)" --auth-login-url "$(j auth_login_url)" \
     --jwks-url "$(j jwks_url)" --token-url "$(j token_url)" --deployment "$(j deployment_id)" --links-moodle
   ```

   Moodle ghi địa chỉ của mình là `http://localhost:8081`, mà trong container `localhost` là chính container.
   Vì vậy backend và worker gửi mọi request tới địa chỉ đó (bộ khóa, token, danh sách lớp) sang `MOODLE_BASE_URL` (`http://moodle`) kèm Host của `MOODLE_WWWROOT`, xem `backend/app/moodle/address.py`.
   Đồng bộ danh sách lớp cần thêm `LTI_PRIVATE_KEY` trong `devops/.env`; khi đó truyền khóa công khai cho Moodle bằng cách thêm `-e TOOL_PUBLIC_KEY="$(grep '^LTI_PRIVATE_KEY=' devops/.env | cut -d= -f2- | xargs -0 printf '%b' | openssl pkey -pubout)"` vào lệnh `docker exec` ở trên, vì Moodle trong container không tới được bộ khóa của công cụ ở `https://localhost:8443`.
   Giảng viên phải mở công cụ một lần trước, sinh viên mới vào được.

Muốn chạy nhiều API và worker trên một máy:

```bash
./devops/scripts/compose.sh -f devops/docker-compose.scale.yml up -d --scale backend=2 --scale worker=2
```

Chạy trên nhiều máy thì cần `UPLOAD_STORE=s3`. Cách đưa ra địa chỉ công khai xem ở [devops/README.md](devops/README.md).

Nếu mọi thao tác Moodle báo lỗi quyền truy cập (nhật ký backend ghi `Access control exception`), nghĩa là lần cài Moodle đầu đã bị ngắt giữa chừng.
Dựng lại image để script tự sửa: `./devops/scripts/compose.sh up -d --build moodle`.

## Xuất bài sang LMS

Trong mục **Xuất bản** của trang xem trước mô-đun, chọn chủ đề Moodle có sẵn hoặc **Tạo chủ đề mới**.
Nếu lần xuất bản bị gián đoạn, hãy thử lại với cùng khóa học và cùng chủ đề, hoặc chọn lại **Tạo chủ đề mới** nếu đã dùng lựa chọn đó.
Hệ thống dùng lại các hoạt động đã tạo trong lần xuất bản đang dở, kể cả khi Moodle đã tạo hoạt động nhưng phản hồi bị mất.
Giữ nguyên các hoạt động đã tạo trong lúc thử lại.
Nếu hệ thống báo đã hủy lần xuất bản do hoạt động hoặc chủ đề bị xóa hay di chuyển, lần xuất bản tiếp theo sẽ tạo lại đầy đủ.
Hãy kiểm tra và dọn các hoạt động còn sót nếu không cần.
Nếu lần xuất bản cũ chưa lưu định danh chủ đề, hãy nhờ quản trị viên kiểm tra các hoạt động đã tạo trên Moodle.

Chọn **Tải gói SCORM (.zip)** để nhập bài vào một LMS hỗ trợ SCORM 1.2.
Tùy chọn tải gói có cả khi chưa liên kết Moodle.
Ngôn ngữ khai báo trong gói và các nhãn cho người học theo ngôn ngữ đầu ra của mô-đun, mặc định là tiếng Việt nếu mô-đun cũ chưa lưu lựa chọn này.
Với bài có Quiz, LMS nhận điểm và trạng thái đạt hoặc chưa đạt khi người học nộp bài.
Với bài không có Quiz, người học chọn **Đánh dấu hoàn thành** (**Mark complete**) trong LMS để ghi nhận hoàn thành.

## Cấu hình thường dùng

| Biến | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `LLM_MODEL` | `openai-fast` | Alias sinh mặc định (GPT-6 Luna), chọn theo `docs/measurements/2026-11-16-four-chat-models.md` và `2026-11-16-four-models-rest.md`. |
| `LLM_EXPERIMENT_MODE` | `false` | Ghim model và tắt fallback khi đo. |
| `WORKER_POOL_SIZE` | `4` | Số job một worker chạy cùng lúc. |
| `QUESTION_CONCURRENCY` | `5` | Số câu hỏi sinh song song trong một mô-đun. |
| `NON_TEACHER_DAILY_GENERATION_LIMIT` | `3` | Số mô-đun mỗi ngày của tài khoản chưa liên kết Moodle. |
| `LEARNER_DAILY_CHAT_LIMIT` | `30` | Số tin chat mỗi ngày của sinh viên. |
| `CHAT_CONDENSE_MODEL` | `condense-fast` | Model viết lại câu hỏi nối tiếp trước khi tìm (Gemini 3.5 Flash Lite, suy nghĩ ở mức tối thiểu). |
| `CHAT_MIN_RERANK_SCORE` | `0.05` | Điểm Jev tối thiểu của đoạn tốt nhất; thấp hơn thì chat trả lời "tài liệu không đề cập" mà không gọi model. |
| `CHAT_CACHE_SECONDS` | `86400` | Thời gian dùng lại câu trả lời cho cùng câu hỏi đầu tiên trên cùng bộ tài liệu; `0` để tắt. |
| `UPLOAD_STORE` | `local` | `local` (gửi qua API) hoặc `s3` (presigned POST). |

Danh sách đầy đủ có trong `devops/.env.example` và `backend/app/config.py`.

## Phát triển và kiểm thử

```bash
cd backend
uv run alembic upgrade head
uv run ruff check .
uv run pytest tests/unit tests/integration tests/e2e
```

```bash
cd frontend
npm run lint
npm run test -- src/test/unit src/test/integration
npm run build
```

- Test backend cần một PostgreSQL có pgvector đã chạy migration, với ba biến `DATABASE_URL`, `APP_RUNTIME_DATABASE_URL` và `APP_WORKER_DATABASE_URL` trỏ tới DB đó, như CI.
- Model, reranker, Moodle và nền tảng LTI đều được thay bằng hàm giả: không test nào gửi tài liệu ra ngoài.
- Test sinh mô-đun bằng model thật mang marker `live_llm` và không chạy trong CI.

Số ca dưới đây tính cả tham số của từng bộ CI và loại trừ `live_llm`.

| Bộ test | Số test |
| --- | ---: |
| Backend unit / integration / e2e | 1.439 / 1.550 / 2 |
| Frontend unit / integration | 153 / 317 |
| Plugin Moodle (PHPUnit) | 53 |
| Terraform (`terraform test`, provider giả lập) | 11 |

CI (`.github/workflows/ci.yml`) có năm job: `backend`, `frontend`, `images`, `infra` và `moodle-plugin`.
Job `images` build image backend và gateway từ đúng Dockerfile mà `deploy.sh` dùng, rồi quét bằng Trivy: lỗ hổng CRITICAL hoặc HIGH đã có bản vá làm pull request trượt.
Triển khai lên AWS vẫn chạy bằng `infra/scripts/deploy.sh` có người duyệt bản plan, vì một role CI đủ quyền apply toàn bộ hạ tầng rủi ro hơn lợi ích cho bản demo.

Load test và kiểm thử lỗi nằm trong `devops/loadtest`. Kịch bản trình duyệt thật và LTI thật nằm trong `devops/browser-e2e` và `devops/lti-e2e`.

## Kết quả đo chính

Các phép đo năm môn dùng tài liệu Lập trình nâng cao, Giải tích 1, Học máy, Hệ điều hành và Chủ nghĩa xã hội khoa học (23 tệp, 920 đoạn theo cách cắt hiện tại).
Các kết quả ở từng thời điểm, gồm cả những lần đo sau khi chốt báo cáo, nằm trong [docs/measurements/](docs/measurements/).

| Chỉ số | Kết quả |
| --- | --- |
| Truy xuất (hybrid + Jev, Gemini Embedding, 250 câu) | Hit Rate@1 0,884; MRR@10 0,931; nDCG@10 0,947; ngang Qwen3 tự host (0,884; 0,932; 0,947) |
| Jev so với Jina (200 câu giữ lại) | MRR@10 0,952 so với 0,909; p95 rerank thấp hơn 2,4–6,3 lần |
| Chat, bốn model hiện có (Ragas, 50 câu) | GPT-6 Luna (mặc định): faithfulness 0,917, answer relevancy 0,776; bốn model 0,872–0,939 faithfulness |
| Pilot 10 cặp module | RAG: 0/120 ý không có nguồn; không RAG: 17/101 |
| [Năm môn với Jev và GPT-6 Luna](docs/measurements/2026-11-28-five-subjects-gemini.md), 28/11 | Trung bình nạp 13,7 s/tệp (14 tệp), chat 3,39 s (p95 5,06 s), mô-đun 222 s |
| Rubric v3, [29 cặp RAG / không RAG](docs/measurements/2026-11-28-luna-modules.md) | Điểm "Không bịa thông tin" của Claude là 4,17 (RAG) và 2,93 (không RAG) khi gộp 19 cặp lịch sử với 10 cặp Luna đã làm sạch (Holm p < 0,001). |
| [Sinh mô-đun bằng GPT-6 Luna](docs/measurements/2026-11-28-luna-modules.md#thời-gian-và-chi-phí-sinh-một-mô-đun), 28/11 | Hai phép đo cho trung bình 192–204 s mỗi mô-đun. |
| AWS, một môn (11/19) | Một task api 1 vCPU ~124 request/s, tự thêm task khi tải; chat 279 tin/phút; khôi phục RDS 16-18 phút, mất tối đa 7-8 phút dữ liệu |
| AWS, sinh đồng thời và đọc có nghỉ (11/22) | 10 giảng viên cùng sinh mô-đun, flashcard, video: mọi job xong, chờ do autoscale; một task api giữ p95 dưới 1 s tới 86 request/s, bão hoà ~127 |
| [AWS, 4 task API và LTI](docs/measurements/2026-11-29-aws.md), 29/11 | Tải đọc với 40 môn và 2.400 người dùng giả lập đạt 344,8 request/s (p95 770 ms). Đợt LTI có tới 1.200 yêu cầu launch từ LMS giả lập qua một IP chung và có lượt bị giới hạn tốc độ. |
| Mở LTI từ Moodle (đo ở máy) | Lần đầu 0,026 s; ~50-60 lượt/s mỗi vCPU; 300/300 học viên sau một địa chỉ NAT |
| Prompt injection trong chat | Gemini 3.5 Flash Lite: 22/80 → 4/80 sau khi thêm luật chống chỉ thị nhúng. Bốn model hiện có: 0/90 khi đọc tay, theo [lần đo 16/11](docs/measurements/2026-11-16-four-models-rest.md) |

## Giới hạn hiện tại

- Chưa có người chấm thật để xác nhận chất lượng quiz và độ khớp mức Bloom.
  Trong [phân tích rubric v3 ban đầu trên 29 cặp](docs/measurements/module-study/analysis-v3-three-sets.json), Claude chấm trung bình RAG 4,34 cho quiz và 3,76 cho Bloom, không khác biệt có ý nghĩa giữa RAG và không RAG ở hai tiêu chí này.
- Sức chứa 30.000 người dùng là ước tính từ [phép đo AWS](docs/measurements/2026-11-29-aws.md).
- Xem [giới hạn tích hợp LTI](docs/integration/lti.md#giới-hạn) cho các hoạt động và điểm trên Moodle.
- Khi sửa công thức PDF bị vỡ, model chỉ nhận vùng ảnh quanh công thức. Nhưng nếu PDF có watermark email đã chuyển thành nét vẽ (không còn là chữ) và đè đúng lên công thức đó, email vẫn nằm trong ảnh gửi đi; watermark dạng chữ thì vẫn bị chặn.
- Công thức được model đọc lại từ vùng ảnh chỉ được kiểm là đúng dạng một công thức LaTeX, không được so với chữ gốc trong PDF. Nếu model đọc nhầm một con số (ví dụ `100` thành `200`), số sai sẽ vào tài liệu mà không có cảnh báo; chỉ công thức không đọc lại được mới có cảnh báo `formula_unverified`.

Chương Conclusion của báo cáo ghi lại kế hoạch ở thời điểm nộp.
Xem [luồng sinh mô-đun hiện tại](docs/architecture/hld-lld.md#26-sinh-mô-đun) để biết các bước kiểm tra câu hỏi đã triển khai.

## Tài liệu

- [docs/rubric.md](docs/rubric.md): rubric v3 chín tiêu chí kèm căn cứ khoa học, metric claim và trích dẫn, cách xuất và phân tích.
- [docs/studies.md](docs/studies.md): thiết lập nghiên cứu và chấm mù.
- [docs/gateway-routing.md](docs/gateway-routing.md): alias model, nhà cung cấp, fallback và chế độ thí nghiệm.
- [devops/README.md](devops/README.md): vận hành stack, phân quyền credential, scale và công khai.
- [docs/measurements/](docs/measurements/): mỗi lần đo một báo cáo, kèm script và dữ liệu thô.
