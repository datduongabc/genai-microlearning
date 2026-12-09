# GENAILMS: sinh mô-đun Microlearning từ tài liệu môn học

GENAILMS là công cụ cho giảng viên:

1. Tải tài liệu môn học lên: PDF, PPTX, DOCX, HTML, âm thanh hoặc video bài giảng.
2. Sinh một mô-đun Microlearning gồm bảy phần: Learning Objective, Content, Slides, Example, Practice, Quiz, Explanation.
3. Mỗi ý quan trọng trong bài có trích dẫn tới đúng đoạn nguồn (trang, slide hoặc mốc thời gian).
4. Giảng viên đối chiếu nguồn và sửa bài, bằng tay hoặc qua chat với AI; bản gốc AI luôn được giữ lại.
5. Bài có thể [xuất bản lên Moodle hoặc tải dưới dạng gói SCORM](#xuất-bài-sang-lms).

Giảng viên và sinh viên mở công cụ từ Moodle qua LTI 1.3. Sinh viên chỉ được hỏi đáp trên tài liệu của khóa học mình.

Báo cáo cuối kỳ: [`final-report/report.pdf`](final-report/report.pdf). Đề bài: [`GenerativeAI.md`](GenerativeAI.md).

## Tính năng chính

| Nhóm | Chức năng |
| --- | --- |
| Tài liệu | Upload ba bước, có thể gửi thẳng lên S3 bằng presigned POST. Đọc PDF, sửa công thức từ vùng ảnh đã cắt, OCR trang và chữ trong hình. Đọc slide, ghi chú và SmartArt của PPTX. Chép lời audio/video bằng Whisper sau khi người tải đồng ý gửi âm thanh gốc ra dịch vụ bên ngoài, giữ mốc thời gian. Chia đoạn theo cấu trúc nguồn. |
| Truy xuất | Dense (Gemini Embedding qua gateway) cộng BM25, gộp bằng Reciprocal Rank Fusion, rerank bằng Jev; Jev lỗi thì giữ thứ tự hybrid. Số đoạn chọn theo adaptive-k. |
| Sinh mô-đun | Planner đề xuất danh sách khái niệm để giảng viên chọn (không chọn thì lấy khái niệm ưu tiên nhất), sinh LO và sub-objective, kiểm tra độ liên quan rồi viết lại truy vấn khi thiếu nguồn, viết Content kèm `[S#]`, sau đó Slides và Example. Câu hỏi do model tự kiểm, có bẫy cú pháp và luật cân bằng độ dài; khi trượt thì giữ bản ít lỗi nhất. |
| Biên tập | Mở đoạn nguồn của từng trích dẫn, sửa từng thành phần hoặc từng câu hỏi, sửa qua chat, xuất slide ra PPTX. |
| Moodle | Liên kết tài khoản, xác nhận ngay trong Moodle. Kiểm quyền giảng viên theo khóa học. Tạo Book và thêm Practice (phản hồi ngay), Quiz (phản hồi sau khi nộp) khi có câu hỏi, kèm điều kiện hoàn thành để khóa học tính được và cấp chứng chỉ. |
| LTI 1.3 | Giảng viên và sinh viên vào thẳng từ hoạt động External tool. Danh sách lớp được đồng bộ qua NRPS, sinh viên rời lớp bị gỡ quyền sau khoảng một giờ. |
| Hỏi đáp | Chat theo khóa học, chỉ gửi và lưu các câu có mã nguồn hợp lệ hoặc lời báo thiếu nguồn. Sinh viên được 30 tin mỗi ngày. |
| Nghiên cứu | Cặp module RAG và không RAG, gói chấm mù với thứ tự xáo riêng cho từng người chấm, chấm bằng model judge, phân tích độ đồng thuận. |
| Quản trị | Quản lý tài khoản; xem job lỗi mà không đọc được nội dung của giảng viên, thử lại lỗi do hệ thống sau khi sửa nguyên nhân; lỗi do nội dung để giảng viên tự xử lý. |

Bài có phần Nội dung trượt kiểm tra nguồn được giữ ở dạng bản nháp.
Giảng viên đối chiếu tài liệu, sửa và lưu phần Nội dung trước khi tải SCORM, tải PPTX hoặc xuất bản lên Moodle.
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
| `backend/app` | API và worker, chia theo chức năng: `api`, `auth`, `ingestion`, `retrieval`, `generation`, `chat`, `jobs`, `llm`, `lti`, `moodle`, `study`, `models`. |
| `backend/alembic` | Migration, gồm cả role và policy RLS. |
| `backend/tests` | Test unit, integration và e2e. |
| `backend/scripts` | Script vận hành (tạo admin, đăng ký nền tảng LTI, embed lại) và các script đo. |
| `frontend/src` | Trang, component, API client và test. |
| `moodle-plugin/local_lms_bridge` | Plugin Moodle và test PHPUnit. |
| `devops` | Compose, cấu hình gateway, image reranker, Caddy, load test, các kịch bản e2e trình duyệt và LTI. |
| `infra` | Terraform cho AWS và script triển khai. |
| `docs` | Báo cáo đo kèm dữ liệu thô, rubric, giao thức nghiên cứu, ghi chú thiết kế. |
| `final-report` | Báo cáo cuối kỳ (chỉ lưu PDF trong git). |

## Yêu cầu

- Docker và Docker Compose. Muốn embed bằng GPU thì cần thêm NVIDIA Container Toolkit.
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

4. Tin chứng chỉ cục bộ của Caddy một lần, rồi tạo admin đầu tiên:

   ```bash
   docker exec do-an-proxy caddy trust
   docker exec -it -e PYTHONPATH=. do-an-backend uv run python scripts/create_admin.py admin@example.com --name "Admin"
   ```

5. Truy cập:
   - Ứng dụng: https://localhost:8443
   - Moodle: http://localhost:8081
   - API (chỉ trên máy): http://localhost:8000

6. Muốn mở công cụ từ Moodle thì:
   - Đăng ký nền tảng bằng `backend/scripts/register_lti_platform.py`, với các giá trị Moodle hiển thị cho công cụ.
   - Thêm một hoạt động External tool vào khóa học.
   - Giảng viên phải mở công cụ một lần trước, sinh viên mới vào được.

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

| Bộ test | Số test |
| --- | ---: |
| Backend unit / integration / e2e | 1.224 / 1.348 / 2 |
| Frontend unit / integration | 148 / 260 |
| Plugin Moodle (PHPUnit) | 42 |
| Terraform (`terraform test`, provider giả lập) | 8 |

CI (`.github/workflows/ci.yml`) có năm job: `backend`, `frontend`, `images`, `infra` và `moodle-plugin`.
Job `images` build image backend và gateway từ đúng Dockerfile mà `deploy.sh` dùng, rồi quét bằng Trivy: lỗ hổng CRITICAL hoặc HIGH đã có bản vá làm pull request trượt.
Triển khai lên AWS vẫn chạy bằng `infra/scripts/deploy.sh` có người duyệt bản plan, vì một role CI đủ quyền apply toàn bộ hạ tầng rủi ro hơn lợi ích cho bản demo.

Load test và kiểm thử lỗi nằm trong `devops/loadtest`. Kịch bản trình duyệt thật và LTI thật nằm trong `devops/browser-e2e` và `devops/lti-e2e`.

## Kết quả đo chính

Đo trên năm môn: Lập trình nâng cao, Giải tích 1, Học máy, Hệ điều hành, Chủ nghĩa xã hội khoa học (23 tệp, 920 đoạn theo cách cắt hiện tại). Chi tiết ở chương Results của báo cáo và trong `docs/measurements/`.

| Chỉ số | Kết quả |
| --- | --- |
| Truy xuất (hybrid + Jev, Gemini Embedding, 250 câu) | Hit Rate@1 0,884; MRR@10 0,931; nDCG@10 0,947; ngang Qwen3 tự host (0,884; 0,932; 0,947) |
| Jev so với Jina (200 câu giữ lại) | MRR@10 0,952 so với 0,909; p95 rerank thấp hơn 2,4–6,3 lần |
| Chat, bốn model hiện có (Ragas, 50 câu) | GPT-6 Luna (mặc định): faithfulness 0,917, answer relevancy 0,776; bốn model 0,872–0,939 faithfulness |
| Pilot 10 cặp module | RAG: 0/120 ý không có nguồn; không RAG: 17/101 |
| Năm môn với Jev và Gemini 3.5 Flash Lite | Upload 33,7 s/tệp, chat 2,1 s, mô-đun 28,9 s |
| Rubric v3, 19 cặp RAG / không RAG, hai judge khác họ | "Thông tin bịa": RAG 3,95 so với 2,84 (Claude) và 3,37 so với 2,21 (GPT), Holm p 0,007 và 0,018 |
| AWS, một môn (11/19) | Một task api 1 vCPU ~124 request/s, tự thêm task khi tải; chat 279 tin/phút; khôi phục RDS 16-18 phút, mất tối đa 7-8 phút dữ liệu |
| AWS, sinh đồng thời và đọc có nghỉ (11/22) | 10 giảng viên cùng sinh mô-đun, flashcard, video: mọi job xong, chờ do autoscale; một task api giữ p95 dưới 1 s tới 86 request/s, bão hoà ~127 |
| Mở LTI từ Moodle (đo ở máy) | Lần đầu 0,026 s; ~50-60 lượt/s mỗi vCPU; 300/300 học viên sau một địa chỉ NAT |
| Prompt injection trong chat | 22/80 → 4/80 sau khi thêm luật chống chỉ thị nhúng |

## Giới hạn hiện tại

- Chất lượng quiz còn thấp: đáp án đúng thường là phương án dài nhất, câu hỏi chủ yếu ở mức nhớ.
- Chưa có người chấm thật; điểm rubric mới đến từ hai model judge khác họ trên 19 cặp mô-đun.
- Trên AWS mới đo tải một môn; sức chứa 30.000 người dùng là ước tính từ số đo, chưa phải số đo ở quy mô đó.
- Chưa có LTI Deep Linking và chưa trả điểm về Moodle: quiz xuất sang hoạt động Quiz gốc của Moodle nên điểm đã nằm bên Moodle.
- Khi sửa công thức PDF bị vỡ, model chỉ nhận vùng ảnh quanh công thức. Nhưng nếu PDF có watermark email đã chuyển thành nét vẽ (không còn là chữ) và đè đúng lên công thức đó, email vẫn nằm trong ảnh gửi đi; watermark dạng chữ thì vẫn bị chặn.

Danh sách đầy đủ và kế hoạch phát triển nằm ở chương Conclusion của báo cáo.

## Tài liệu

- [docs/rubric.md](docs/rubric.md): rubric v3 chín tiêu chí kèm căn cứ khoa học, metric claim và trích dẫn, cách xuất và phân tích.
- [docs/studies.md](docs/studies.md): thiết lập nghiên cứu và chấm mù.
- [docs/gateway-routing.md](docs/gateway-routing.md): alias model, nhà cung cấp, fallback và chế độ thí nghiệm.
- [devops/README.md](devops/README.md): vận hành stack, phân quyền credential, scale và công khai.
- [docs/measurements/](docs/measurements/): mỗi lần đo một báo cáo, kèm script và dữ liệu thô.
