# HLD và LLD

Cập nhật theo kiến trúc hiện hành ngày 2026-12-10.
Thay bộ ảnh PNG ngày 05-06/11 trong `hld-lld/`, vốn thiếu flashcard, video, SCORM, trang học viên, OpenRouter, đồng giảng viên và hồ sơ production.
Hình viết bằng Mermaid để GitHub tự vẽ và sửa được bằng tay; script vẽ ảnh cũ đã mất.
Xem [các báo cáo đo](../measurements/) để biết kết quả ở từng thời điểm.

## 1. HLD

Hình triển khai trên AWS: [aws-architecture.svg](aws-architecture.svg), nguồn draw.io ở [aws-architecture.drawio](aws-architecture.drawio).

```mermaid
flowchart LR
  subgraph Clients
    L[Giảng viên<br/>SPA React]
    S[Sinh viên<br/>/learn qua LTI]
    A[Quản trị viên]
    M[Moodle 5.2<br/>LTI 1.3 + plugin bridge]
  end
  CF[CloudFront] --> FE[S3 frontend]
  CF --> ALB[ALB] --> API
  L & S & A --> CF
  M -- LTI launch --> CF
  subgraph ECS[ECS Fargate]
    API[api<br/>REST, SSE chat, LTI]
    W[worker<br/>job queue]
    R[renderer<br/>dựng video, 0-n task]
    GW[llm-gateway<br/>LiteLLM, min 2 task]
  end
  API & W & R --> DB[(RDS PostgreSQL 16<br/>pgvector, RLS, queue)]
  API --> VK[(Valkey<br/>rate limit)]
  API & W & R --> S3[(S3<br/>uploads/, media/, study-files/)]
  API & W & R --> GW --> OR[OpenRouter<br/>chat, embedding, judge, TTS, ảnh, Whisper]
  GW -. dự phòng khi OpenRouter lỗi .-> GEM[Gemini API]
  API & W -. tùy chọn .-> JEV[Jev rerank API]
  W -- Book, Quiz, NRPS --> M
```

Kiểu kiến trúc: modular monolith.
Một image backend chạy thành ba service với tín hiệu scale khác nhau: `api` theo request và CPU, `worker` theo số job đang chờ (`JobsReady`), `renderer` theo số video chờ dựng (`RenderJobsReady`).
Renderer chỉ nhận job `video_render`, mỗi task một video (2 vCPU, 4 GB), và về 0 task khi không có video nào chờ, nên ffmpeg và Chromium không làm chậm job khác và hai video dựng trên hai task.
Mọi service đều stateless: dữ liệu, vector và hàng đợi ở Postgres, file ở S3, bộ đếm rate limit ở Valkey (mất cũng không sao).
Mọi lệnh gọi model đi qua gateway, chỉ gateway giữ khóa OpenRouter; reranker là ngoại lệ, gọi thẳng từ backend.

### Hai hồ sơ triển khai

| | Demo (`terraform.tfvars`, mặc định) | Production (`infra/environments/production.tfvars`) |
| --- | --- | --- |
| Mục tiêu | Chạy khi cần đo hoặc demo, vừa $200 credit | Khoảng 30.000 người dùng, 10-20% online cùng lúc |
| api | 1-4 task | 2-12 task, 1 vCPU, 2 GB |
| worker | 1-8 task, 4 job mỗi task | 2-12 task, 1 vCPU, 3 GB, 4 job mỗi task |
| renderer | 0-4 task, 2 vCPU, 4 GB, 1 video mỗi task | 0-8 task |
| gateway | 2-4 task, scale theo CPU | 2-6 task, 1 vCPU |
| RDS | `db.t4g.medium`, single-AZ, backup 7 ngày | `db.m7g.large`, Multi-AZ, chống xóa, backup 14 ngày |

Xem [ngân sách kết nối DB](../../infra/README.md#quyết-định-và-giới-hạn) cho hai hồ sơ.
Hồ sơ production chưa được apply và chưa load test; nó được `terraform test` kiểm tra trên AWS giả lập trong CI.
Quá 12 api và 12 worker, bước tiếp theo là PgBouncer ở transaction mode (`scalable-design.md`, mục 7).

## 2. LLD theo module

### 2.1 API và phân quyền

```mermaid
flowchart TB
  R[Request] --> MW[Concurrency limit<br/>≤ pool DB]
  MW --> AUTH[JWT access token<br/>refresh token trong DB]
  AUTH --> DEP{Kiểm tra trong code}
  DEP -->|tác giả: owner hoặc teacher| AUTHOR[documents, modules,<br/>flashcards, videos, jobs]
  DEP -->|chỉ owner| OWN[đổi tên, xóa môn,<br/>liên kết Moodle]
  DEP -->|member learner| LEARN["/learn: đọc, chat riêng"]
  DEP -->|admin| ADM[tài khoản, job lỗi,<br/>nghiên cứu, chuyển môn,<br/>erase_user]
  AUTHOR & OWN & LEARN & ADM --> RLS[(RLS trong Postgres<br/>app.current_user_id)]
```

Mỗi request chạy bằng role `app_runtime`, đặt `app.current_user_id` cho phiên; RLS lọc lại ở tầng DB nên một lỗi kiểm tra trong code không lộ dữ liệu tenant khác.
`app_authored_course_ids()` (migration 0049) trả các môn mình sở hữu cộng các môn mình là `teacher`; mọi policy của documents, chunks, modules, jobs, flashcard_sets, review_sets, videos dùng nó.
Không có quyền thì trả 404, không phải 403, để một id không tự xác nhận là có tồn tại; riêng đồng giảng viên chạm vào việc chỉ owner được làm thì nhận 403 có lý do.
API trả 422 nếu dữ liệu gửi lên có ký tự hoặc số mà cơ sở dữ liệu không thể lưu.
API trả 503 nếu dịch vụ AI từ chối hoặc không trả lời khi xử lý yêu cầu đồng bộ.
Thao tác admin xuyên tenant đi qua hàm `SECURITY DEFINER` có kiểm tra `current_user_is_admin()`.
`erase_user` (0048) xóa email, tên, mật khẩu, liên kết Moodle, chat, membership, phiên đăng nhập và tên trong danh sách người chấm; giữ dòng user để lượt chấm còn khóa ngoại; từ chối khi người đó còn sở hữu môn học.
`transfer_course` (0050, sửa ở 0060) chuyển một môn cho giảng viên khác: đổi `courses.owner_id` và xóa `lti_owner_role`, nên tài liệu, module, flashcard, video và liên kết Moodle đi theo môn và quyền chủ mới không phụ thuộc Moodle; người cũ ở lại làm `teacher` với `source = 'transfer'` nếu admin chọn, nên đồng bộ danh sách lớp không thu hồi quyền này (xem [LTI: Rời lớp](../integration/lti.md#rời-lớp)). Admin chuyển hết môn trước, rồi mới xóa dữ liệu được.

### 2.2 LTI 1.3 và người trong môn

```mermaid
sequenceDiagram
  participant M as Moodle
  participant API as api
  participant DB as Postgres
  M->>API: /lti/login (OIDC)
  API->>DB: lưu state, nonce (10 phút)
  API-->>M: redirect tới auth Moodle
  M->>API: /lti/launch id_token
  API->>API: kiểm cookie gắn state, chữ ký JWKS, iss, aud, nonce, deployment
  alt Instructor, môn chưa mở
    API->>DB: tạo course, lti_context, chủ sở hữu
  else Instructor, môn đã có chủ khác
    API->>DB: course_members role=teacher
  else Learner
    API->>DB: course_members role=learner
  end
  API-->>M: redirect về SPA, code trong fragment
  Note over API: SPA đổi code lấy token, course_role owner hoặc member
```

Vai trò do Moodle ký, nên sinh viên được Moodle chuyển thành instructor (trợ giảng) sẽ thành `teacher`.
Danh sách lớp đồng bộ qua NRPS trong job của worker.

### 2.3 Hàng đợi job

```mermaid
stateDiagram-v2
  [*] --> queued: enqueue cùng transaction với dữ liệu
  queued --> running: FOR UPDATE SKIP LOCKED
  running --> done
  running --> queued: lỗi tạm thời, backoff 30-240 s
  running --> queued: mất 5 heartbeat (sweeper) hoặc task dừng
  running --> failed: hết 5 lần hoặc lỗi vĩnh viễn
  failed --> queued: Thử lại (giảng viên, hoặc admin nếu lỗi do hệ thống)
```

Tám loại job: `document_pipeline`, `module_generation`, `flashcard_generation`, `review_generation`, `video_script`, `video_images`, `video_render`, `study_judge`.
`handle_job_error` đánh dấu job và đối tượng của nó (document, set, video) thất bại trong một transaction.
Worker và renderer xin ECS scale-in protection khi đang có job; khi bị dừng, nó trả job về hàng đợi sau 100 s mà không tính một lần thử.
Luồng quét lease chạy riêng với các job, dọn dữ liệu và đồng bộ danh sách Moodle.
Thời hạn giữ job tính từ lúc chuyển sang `done` hoặc `failed`.
Lỗi đã có job thay thế vẫn được ẩn khi job thay thế hết thời hạn giữ.

### 2.4 Nạp tài liệu

```mermaid
flowchart LR
  U[Trình duyệt] -->|B1: tạo document| API
  U -->|B2: presigned POST| S3[(S3 uploads/)]
  U -->|B3: báo xong| API --> SEAL[Bản gốc đã chốt] --> Q[job document_pipeline]
  Q --> LIM{giới hạn đầu vào<br/>số trang, thời lượng,<br/>dung lượng giải nén}
  LIM -->|vượt| FAIL[thất bại, báo lý do<br/>không thử lại]
  LIM --> X[extract<br/>PDF: PyMuPDF + OCR + đọc lại công thức<br/>PPTX: slide, bảng, notes<br/>audio/video: Whisper 600 s]
  X --> C[chunk theo cấu trúc, có locator<br/>trang/slide 250 token, trần 340]
  C --> E[embed qua gateway<br/>embed-default]
  E --> DB[(chunks + vector)]
  SEAL --> REF[Giữ bản gốc để tham chiếu trong nghiên cứu]
```

API chốt bản sao riêng trên S3 trước khi ghi nhận tải xong.
Biểu mẫu ký sẵn chỉ ghi vào khóa đầu vào.
Với kho local, API kiểm tra lại trạng thái dưới khóa hàng ngay trước khi đổi tên tệp đã nhận.
Một lần báo xong gửi lại trả về cùng job nhập liệu trong thời gian job đó còn được giữ.
Các thao tác xóa ghi khóa tệp cần dọn trong cùng giao dịch với việc xóa hàng dữ liệu.
Worker dọn các khóa này và thử lại từng khóa khi kho lưu trữ gặp lỗi.

Xem [quy tắc lưu tệp gốc trên S3](../../infra/README.md#video-và-flashcard).

### 2.5 Truy hồi

```mermaid
flowchart LR
  Q[Câu hỏi] --> DENSE[pgvector cosine]
  Q --> BM[BM25<br/>cache theo scope]
  DENSE & BM --> RRF[RRF k=60]
  RRF --> RR{Jev}
  RR -->|lỗi hoặc thiếu khóa| RRF2[giữ thứ tự hybrid]
  RR & RRF2 --> K[adaptive-k, sàn 8<br/>hoặc k cố định]
  K --> N[+ 2 chunk lân cận<br/>cho Content]
```

Phạm vi: module trong một tài liệu, chat trong cả môn.

### 2.6 Sinh mô-đun

```mermaid
flowchart TB
  P[planner: 8 khái niệm<br/>cache theo tài liệu, ngôn ngữ, yêu cầu<br/>giảng viên chọn một khái niệm] --> LO[LO + Bloom + sub-objectives]
  LO --> RET[truy hồi + relevance check<br/>viết lại query 1 lần]
  RET --> CT["Content có [S#]"]
  CT --> SC{tự kiểm}
  SC -->|trượt| CT
  SC --> SL[Slides, Example]
  SC --> QZ[1 Practice + tối đa 3 Quiz<br/>mỗi sub-objective một câu, sinh song song]
  QZ --> SV{kiểm trên server<br/>miễn phí}
  SV -->|trượt, ≤ 2 lần| QZ
  SV --> QC{tự kiểm của model}
  QC --> CH[cân bằng độ dài<br/>và xáo phương án]
  CH --> EXP[Explanation gom từ câu hỏi]
  EXP --> MOD[(module + evaluations)]
```

Với tài liệu dài, Planner nhận tối đa 8.000 ký tự: trước hết là tiêu đề và câu mở đầu của mọi mục, phần còn lại chia cho các mục dài dưới dạng đoạn trích rải từ đầu đến cuối mục.
Mỗi mô-đun khoảng 14-25 lệnh gọi model.
Khi sinh theo RAG, lượt tự kiểm đối chiếu từng ý trong lời giải và lý do loại mỗi phương án nhiễu với các đoạn nguồn của câu hỏi.
Sau khi sinh bộ câu hỏi, pipeline có thể sinh lại tối đa hai lần để giảm số câu có đáp án đúng dài nhất, rồi xáo phương án và cập nhật vị trí đáp án đúng.
Điều kiện no-RAG của nghiên cứu chạy cùng các bước, bỏ khối nguồn; mô-đun đối chứng không xuất bản được.
Worker kiểm tra lease trước khi ghi mỗi bước đã xong (Learning Objective, Content, Slides, Example, từng câu hỏi) vào `jobs.checkpoint`.
Checkpoint lưu đầu ra, model thực tế và số liệu thời gian, token, chi phí đã nhận.
Lần chạy tiếp tục dùng lại đầu ra và gộp số liệu của từng bước đã lưu vào mô-đun.

Với mô-đun có nguồn và có mục tiêu thành phần, giảng viên có thể tạo một bộ câu hỏi ôn tập.
Job `review_generation` tính một lượt vào hạn mức ngày và lưu kế hoạch, từng câu đã sinh, mô hình và chi phí vào checkpoint của mục tiêu.
Nếu job lỗi, giảng viên xem lý do, thử lại từ phần đã lưu hoặc xóa bộ để tạo mới.
Job dùng mô hình, ngôn ngữ và chỉ dẫn của mô-đun để sinh tối đa 3 câu cho mỗi mục tiêu. Kế hoạch xác định phạm vi và mức Bloom theo động từ của mục tiêu và neo hành vi của mô-đun, ưu tiên động từ nếu nó thuộc mức thấp hơn. Mỗi ý ghi phần mục tiêu được kiểm tra, 1 đến 3 dữ kiện từ nguồn và kết luận người học cần rút ra. Kế hoạch ưu tiên ý chưa hỏi trong quiz và thực hành, rồi dùng lại ý thuộc cùng phạm vi trong tình huống mới. Nếu hết ý phù hợp thì sinh ít câu hơn. Từ mức áp dụng trở lên, câu hỏi nêu dữ kiện của tình huống để người học tự rút ra kết luận.
Các câu của cùng một mục tiêu được sinh lần lượt theo kế hoạch, dùng cùng đoạn nguồn và đọc các câu đã hỏi cùng đáp án để tránh lặp.
Khi sinh lại một câu để cân bằng độ dài phương án, chỉ dẫn yêu cầu giữ ý của câu đó và dùng các câu khác để tránh lặp.
Ngoài tự kiểm của quiz, mô hình xét độc lập cả bốn phương án theo kiến thức giáo trình chuẩn. Mô hình chỉ thấy câu hỏi và các phương án được sắp theo văn bản, rồi nêu lý do trước khi kết luận đúng, sai hoặc chưa chắc. Hệ thống đối chiếu kết luận với đáp án đã chọn và chặn giao bộ nếu phương án nhiễu thực tế đúng hoặc đáp án đã chọn thực tế sai. Sau tự kiểm, chỉ lỗi chặn mới khiến mô hình sinh lại. Lỗi hình thức có tối đa một lượt sửa riêng.

Giảng viên xem nguồn, sửa câu hỏi và giao bộ đã có câu hỏi và đã xử lý hết lỗi chặn.
Sửa câu hỏi, phương án hoặc đáp án đúng sẽ đổi mã câu. Sửa riêng lời giải giữ nguyên mã.
Sau khi giao, giảng viên vẫn sửa được bộ. Muốn xóa hết câu hỏi thì phải ngừng giao trước.
Sinh viên mở bộ đã giao từ trang học của khóa học. Trang ôn tập chỉ hiện mục tiêu có câu hỏi. Với mỗi mục tiêu, trang lấy kết quả của câu quiz được làm gần nhất trong cùng mô-đun và cùng mục tiêu, rồi xếp các mục tiêu có kết quả sai lên đầu.
Mỗi câu ôn tập chỉ lưu lần trả lời đầu tiên và không tính điểm. Đáp án đúng và lời giải hiện sau khi sinh viên trả lời. Giảng viên xem thử nhận phản hồi mà không lưu câu trả lời.
Một mục tiêu được đánh dấu đã nắm khi sinh viên trả lời đúng ít nhất hai phần ba số câu hiện có. Nếu chưa đạt mức đó, mục tiêu cần ôn lại khi câu quiz gần nhất làm sai hoặc khi sinh viên đã trả lời hết các câu ôn tập.
Với mục tiêu cần ôn lại, trang chỉ vị trí cần xem trong tài liệu và gợi ý thẻ từ các bộ đã giao, ưu tiên thẻ có nhiều đoạn nguồn trùng với câu hỏi.

`GET /courses/{course_id}/class-results` cho chủ khóa học và đồng giảng viên xem kết quả theo mô-đun và mục tiêu. Quiz lấy câu mới nhất của mục tiêu, gộp các lần xuất bản có cùng nội dung và chỉ tính lần trả lời đầu tiên của mỗi sinh viên. Phần ôn tập chỉ tính các câu còn trong bộ, kể cả khi bộ chưa được giao. Sinh viên hoàn thành mục tiêu khi đã nắm hoặc đã trả lời hết. Trong nhóm hoàn thành, báo cáo cho biết bao nhiêu sinh viên từng làm sai quiz đã nắm mục tiêu.

Khi có đủ dữ liệu, mục tiêu được đánh dấu yếu nếu ít nhất một nửa số sinh viên trả lời sai câu quiz hoặc chưa đến một nửa nhóm hoàn thành ôn tập đã nắm mục tiêu. Báo cáo chỉ hiện số liệu khi nhóm tương ứng có ít nhất 5 sinh viên, kèm phương án sai được chọn nhiều nhất nếu xác định được. Hàm `course_class_results` kiểm tra quyền và ngưỡng ngay trong PostgreSQL, chỉ trả số liệu tổng hợp. RLS tiếp tục giới hạn mỗi tài khoản đọc câu trả lời của chính mình.

### 2.7 Flashcard và video

```mermaid
flowchart TB
  F[focus + tài liệu] --> FP[focus_passages]
  FP --> FG[flashcard_generation<br/>model sinh thẻ]
  FG --> FC[fact check bằng model<br/>khác họ]
  FC --> FS[(flashcard_set<br/>thẻ bị nghi được gắn cờ, không xóa)]
  FP --> VS["video_script<br/>6-9 cảnh, câu nào cũng phải có [S#]"]
  VS --> VC[fact check khác họ]
  VC --> VE[giảng viên sửa kịch bản]
  VE --> VI[video_images<br/>≤ 5 ảnh minh họa, chỉ vẽ lại cảnh đổi]
  VE --> VR[video_render]
  VI --> VR
  VR --> TTS[TTS mỗi cảnh<br/>giữ giọng nếu lời không đổi]
  VR --> SLD[slide HTML + KaTeX + Mermaid<br/>Chromium chụp PNG, không mạng]
  TTS & SLD --> FF[ffmpeg ghép MP4 + phụ đề<br/>trần 8 phút]
  FF --> S3[(S3 media/)]
```

Ảnh, giọng và chữ tách nhau: model ảnh chỉ vẽ hình minh họa khái niệm, không có số; biểu đồ và sơ đồ là cảnh `diagram` viết bằng Mermaid, do trang slide tự vẽ.
Chữ trên slide do hệ thống in từ kịch bản nên luôn đúng chính tả và khớp nguồn.
Ảnh và giọng đã trả tiền được giữ khi một cảnh khác lỗi; job lỗi nêu tên cảnh lỗi.
Trình duyệt hỏi lại slide đã có sẽ nhận 304 theo ETag, không render lại.

### 2.8 Chat

```mermaid
sequenceDiagram
  participant B as Trình duyệt
  participant API as api
  participant DB as Postgres
  participant GW as gateway
  B->>API: POST tin nhắn
  API->>DB: che dữ liệu nhạy cảm, lưu câu hỏi, commit, đóng session
  alt chào hỏi
    API-->>B: câu đáp cố định
  else câu đầu, đã có câu trả lời cho cùng câu hỏi trên cùng tài liệu
    API-->>B: câu trả lời đã lưu (Valkey), không gọi model
  else
    API->>GW: viết lại câu hỏi nối tiếp
    API->>API: truy hồi (≤ 8 song song), rerank (≤ 2 lần)
    alt điểm đoạn tốt nhất dưới ngưỡng
      API-->>B: "Tài liệu môn học không đề cập nội dung này."
    else
      API->>GW: sinh câu trả lời (stream)
      API-->>B: SSE delta: chỉ câu có marker nguồn trỏ tới đoạn được đưa vào
      API->>API: lưu vào bộ đệm nếu không câu nào bị bỏ
    end
  end
  API->>DB: lưu câu trả lời, nguồn và route
```

Không giữ kết nối DB khi chờ model; `chat_max_streams` trả 503 trước khi task quá tải.
Sửa mô-đun qua chat, đối chiếu tài liệu và xuất bản mô-đun sang Moodle cũng trả kết nối trước khi chờ, và có giới hạn riêng `api_max_waiting_requests` (10 mỗi task), nên AI hay Moodle chậm không chiếm chỗ của các yêu cầu khác.
Sinh viên có trần chat mỗi ngày; giảng viên không đọc chat của sinh viên.

### 2.9 Xuất bản

```mermaid
flowchart LR
  MOD[(module)] --> GATE{Content đạt hoặc đã xác nhận,<br/>không câu hỏi nào có cờ chặn?}
  GATE -->|không| STOP[422, nêu phần cần sửa]
  GATE --> LES[lesson.py<br/>Markdown → HTML, lọc bằng nh3]
  LES --> BOOK[Moodle Book + Quiz<br/>qua plugin bridge, cần liên kết Moodle<br/>khóa yêu cầu ổn định, thử lại an toàn]
  LES --> SCORM[gói SCORM 1.2<br/>một SCO]
  SCORM --> LMS[LMS hỗ trợ SCORM 1.2]
```

API lưu mã lần xuất bản và đích Moodle trước khi gọi plugin, rồi dùng mã lần xuất bản để tạo khóa yêu cầu riêng cho Book, Practice và Quiz.
Plugin lưu khóa cùng ID của hoạt động trong cùng giao dịch với thao tác tạo, nên có thể trả lại ID cũ nếu phản hồi bị mất.
Practice và Quiz lấy chủ đề từ bản ghi yêu cầu của Book.
Trong lúc xuất bản, `modules.moodle_publishing_until` chặn lượt xuất bản thứ hai. Nếu task dừng giữa chừng, dấu này tự hết hạn sau 3 phút.
Xem [mã xử lý yêu cầu của plugin](../../moodle-plugin/local_lms_bridge/classes/activity_requests.php) và [hướng dẫn xuất bài](../../README.md#xuất-bài-sang-lms).

### 2.10 Nghiên cứu chấm điểm

```mermaid
flowchart LR
  ADM[Admin] --> ST[study]
  ST --> PAIR[cặp RAG / no-RAG<br/>mã ẩn danh, trộn lại]
  ST --> MED[gói flashcard / video<br/>chụp lúc thêm, video được sao chép<br/>sang study-files/video-copies/]
  ST --> REF[tài liệu gốc cho người chấm]
  PAIR & MED --> RAT[người chấm: chấm mù theo rubric]
  PAIR & MED --> JUD[study_judge: model chấm]
  RAT & JUD --> RES[kết quả, xuất CSV]
```

Gói là ảnh chụp tại lúc thêm, nên giảng viên sửa, dựng lại hay xóa bản gốc không đổi thứ đã được chấm.

## 3. Còn thiếu so với kiến trúc đầy đủ

- Chưa có PgBouncer; cần khi vượt 12 api và 12 worker.
- Hồ sơ production chưa được apply và chưa load test.
- Chưa có giao diện nhập mô-đun mẫu do giảng viên viết (nhóm `human` đã có ở backend).
