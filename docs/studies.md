# R18: thiết lập nghiên cứu và chấm mù

R18 có ba bảng `studies`, `study_items`, `ratings` và một router `/studies`.
Phần thiết lập (tạo nghiên cứu, nạp đơn vị, mời người chấm) chỉ dành cho admin
đang hoạt động; người chưa đăng nhập nhận 401, giảng viên nhận 404. Phần
[chấm mù](#cham-mu) dành cho tài khoản được mời. [LLM judge](#llm-judge)
ghi điểm vào cùng bảng; trang kết quả thuộc phần sau.

Chạy migration `alembic upgrade head` để thêm revision `0018_study_model`,
`0019_blind_ratings`, `0020_study_judge` và `0021_remove_textbook_scope`.

Phạm vi và độ phủ gói đối chiếu theo [rubric R9](rubric.md#7-r9-claim-không-có-căn-cứ-và-độ-chính-xác-trích-dẫn). Migration `0021` giữ module,
job, thành phần, câu hỏi, liên kết cặp và đơn vị nghiên cứu, nhưng bỏ dữ liệu
chương/mục. Job theo mục đang queued/running được đánh dấu failed để không
tự chuyển thành lượt sinh toàn tài liệu; cần sinh lại cho cả tài liệu. Module cũ sinh theo mục không còn tái lập được phạm vi đối chiếu
cũ; các hàng hiện có chỉ là dữ liệu thử, chưa dùng cho đánh giá chính thức.
Downgrade dựng lại cấu trúc mục rỗng, không khôi phục dữ liệu mục đã bỏ.

Phạm vi môn đánh giá được ghi tại [README](../README.md). Script
`benchmark_rerank.py` chỉ nhận các môn trong phạm vi này và bỏ dữ liệu môn khác khỏi kết quả gộp mới; các tệp đo
lịch sử được giữ làm bằng chứng của những lần đo trước.

| API | Nội dung |
| --- | --- |
| `POST /studies` | JSON `{"name":"Nghiên cứu 1"}`; trả 201, nghiên cứu ở trạng thái `draft`, rubric do máy chủ đặt theo `RUBRIC_VERSION` (hiện là `v3`) |
| `GET /studies` | Danh sách nghiên cứu |
| `GET /studies/{id}` | Nghiên cứu cùng toàn bộ đơn vị, gồm nhóm dành cho admin |
| `POST /studies/{id}/items` | JSON có `module_ids` và/hoặc `human_packets`; trả 201 với toàn bộ đơn vị sau khi gán lại mã |
| `GET /studies/{id}/raters` | Danh sách email người chấm được mời: `{"emails": [...]}` |
| `POST /studies/{id}/judge` | Không có body; trả 202 với `job_id` của job chấm nền |
| `GET /studies/{id}/judge/{job_id}` | Tiến độ và kết quả từng đơn vị của job chấm |
| `PUT /studies/{id}/raters` | JSON `{"emails": [...]}` thay toàn bộ danh sách; danh sách rỗng thu hồi mọi lời mời |

`module_ids` là danh sách UUID của module RAG đã có do admin hiện tại sở hữu.
Cả module RAG và bản đối chứng phải thuộc môn học của admin đó; nguồn thuộc
người khác nhận cùng lỗi 404 như module không tồn tại. Mỗi UUID nạp một cặp:
`rag_llm` trỏ tới module thật và `llm_no_rag` chỉ giữ gói JSON tự chứa. Bản đối
chứng phải đã sinh xong bằng nhánh `use_retrieval=False`, với `paired_module_id`
và các điều kiện sinh khớp module RAG (alias, self-check, ngôn ngữ, chỉ dẫn).
Nếu chưa có bản đối chứng phù hợp, API trả 409; hãy sinh bản đối chứng trước
bằng API sinh module hoặc `scripts/export_study_pair.py`. Nạp vào nghiên cứu
không gọi bước sinh LLM.

Điều kiện sinh và liên kết cặp được lưu trên module, độc lập với việc dọn job.
Migration điền dữ liệu cho module cũ từ các job sinh còn tồn tại; module chưa
được điền vẫn dùng job làm nguồn dự phòng. Các trường điều kiện bị thiếu dùng
mặc định trong `normalize_generation_payload` của
`app/generation/module_generation_pipeline.py`; alias được chọn tường minh
phải khớp, còn alias bỏ trống vẫn biểu thị dùng cấu hình mặc định.

Gói được dựng bằng `module_packet` và `reference_chunks` hiện có trong
`app/generation/study_packets.py`; hai nhóm dùng chung bộ tài liệu đối chiếu.
Phạm vi lớn có thể cần lượt nhúng/truy hồi để chọn đoạn đối chiếu, như script
xuất cặp hiện tại. Quyền đọc module, tài liệu, đoạn nguồn và job giữ nguyên
RLS theo chủ môn học; admin không được đọc nội dung của giảng viên khác.

`human_packets` là danh sách JSON đúng schema `ModuleContentInput` trong
`app/generation/evaluation.py`, gồm `anon_id`, `topic`, `bloom_level`,
`learning_objective`, `sub_objectives`, `content_markdown`, `slides`, `examples`,
`quiz`, `practice`, `source_chunks`. Ít nhất một câu quiz là bắt buộc. Mỗi câu
quiz và practice phải có danh sách `choices` không rỗng và đáp án thỏa
`0 <= correct_index < len(choices)`; packet vi phạm bị từ chối với 422. Admin
chịu trách nhiệm soạn nội dung không tiết lộ nhóm, tên model hoặc tên nguồn.
`anon_id` nhập vào luôn bị thay bằng mã do nghiên cứu gán.

Ví dụ nạp một cặp RAG/đối chứng và một gói người soạn từ tệp JSON:

```sh
jq --arg mid "$module_id" '{module_ids: [$mid], human_packets: [.]}' human-packet.json > items.json
curl -H "Authorization: Bearer $access_token" -H 'Content-Type: application/json' \
  --data-binary @items.json "http://localhost:8000/studies/$study_id/items"
```

### So sánh với bài giảng viên tự soạn

Một chủ đề có thể có ba bài: giảng viên tự soạn (`human`), bài của hệ thống đã được giảng viên
duyệt (`rag_llm` với `reviewed = true`) và bài AI không có tài liệu (`llm_no_rag`). Ba bài mang cùng
`pair_id`, nên được giao cho người chấm và xóa khỏi nghiên cứu cùng nhau.

1. Admin sinh mô-đun trong môn học của mình. Trong `Thêm nội dung`, chọn "So sánh với bài giảng
   viên tự soạn", rồi tải `Phiếu soạn` cho người tự soạn và `Phiếu duyệt` cho người dùng hệ thống.
   Chưa bấm `Thêm` ở bước này.
2. Phiếu là một tệp HTML chạy không cần mạng, có đồng hồ bấm giờ và lưu bản nháp. Phiếu soạn nêu
   mục tiêu, số phần cần có và đoạn nguồn, không chứa nội dung AI đã sinh. Người duyệt sửa bài trong
   hệ thống và chỉ dùng phiếu để tính giờ. Cả hai bấm `Hoàn tất` rồi gửi lại tệp JSON.
3. Khi việc duyệt xong, admin bấm `Thêm` với lựa chọn trên vẫn bật để lấy bản đã sửa. Hệ thống không
   tự biết giảng viên đã duyệt xong hay chưa, tệp giờ của phiếu duyệt là căn cứ.
4. Trong bảng nội dung, menu của chủ đề có `Thêm bài giảng viên soạn` để nạp tệp JSON của phiếu soạn.
   Chủ đề, mục tiêu và đoạn nguồn lấy từ bài của hệ thống, không lấy từ tệp.

Qua API: `POST /studies/{id}/items` nhận `reviewed` cho `module_ids` và `authored_packets`
(`[{"pair_id", "content"}]`); `GET /studies/{id}/candidates/{module_id}/form?mode=author|review` trả phiếu.
Mọi bài phải được nạp trước lượt chấm đầu tiên.

Phân tích từ các CSV người chấm và các tệp giờ:

```sh
PYTHONPATH=. uv run python scripts/analyze_three_arms.py --margin 0.5 --planned-topics 12 \
  --human rater-*.csv --time bai-soan-*.json thoi-gian-duyet-*.json --out report.json
```

`--margin` và `--planned-topics` phải được chốt trước khi chấm. Chủ đề chỉ được tính khi có ít nhất
hai người đã chấm đủ cả ba bài. `--guess rater-1=doan.csv` (cột `anon_id,guess`) cho biết người chấm
đoán đúng nhóm bao nhiêu lần. Đồng thuận với mô hình chấm vẫn dùng `analyze_study.py`.

### Chuẩn bị lại gói cũ để chấm mù

Một số gói cũ chứa mã đoạn như `S1` trong câu hỏi hoặc lời giải.
Các mã đó thuộc lượt truy hồi riêng của câu, nên không chỉ đến đoạn cùng số trong tài liệu đối chiếu của gói.
Chạy các lệnh sau từ `backend/` để tạo một bản sao làm sạch và chấm lại bằng hai judge của bộ Luna nếu cần.

```sh
PYTHONPATH=. uv run python scripts/blind_study_packets.py \
  ../docs/measurements/module-study/packets-luna --out /tmp/packets-luna-blind
PYTHONPATH=. uv run python scripts/run_judge.py \
  /tmp/packets-luna-blind --judges claude-fast,gemini-flash --out /tmp/judge-v3-luna-blind.jsonl
```

Bản sao giữ tên tệp, mã cặp, khoá đáp án và các đoạn đối chiếu để người chấm và LLM judge dùng chung văn bản.
Nạp chính thư mục `/tmp/packets-luna-blind` vào một nghiên cứu mới bằng `scripts/import_study_packets.py` trước khi mời người chấm.
Mỗi bộ văn bản có tệp kết quả riêng để lệnh chấm lại không tiếp tục từ điểm của gói cũ.
Đợt chấm lại ngày 29/11 đã có [tệp kết quả](measurements/module-study/judge-v3-luna-clean.jsonl).

Mỗi lần nạp xáo lại mã `M01`, `M02`, ... của **toàn bộ** nghiên cứu draft, để
nhóm nạp sau không luôn nhận dãy mã lớn hơn. Mã trong `packet.anon_id` và
`study_items.anon_code` luôn khớp nhau. Việc nạp là một transaction và khóa
hàng nghiên cứu để các lần nạp đồng thời không trùng mã. Module RAG trùng,
packet không hợp lệ hoặc nguồn thiếu khiến cả lượt nạp bị từ chối. Không
nạp thêm nếu nghiên cứu đã rời `draft`, đã có lượt chấm của người hoặc đang
chạy judge. Lượt chấm judge không khóa việc nạp sau khi job đã xong; chạy lại
judge để chấm cả các đơn vị mới.

Các trường chấm của bảng `ratings` khớp `ModuleEvaluation` và
[rubric dùng chung](rubric.md); `examples_feedback` và `quiz_flaws` (rubric v3, migration 0052) để trống ở lượt chấm theo rubric cũ. `rater_kind`
là `human` kèm `user_id`, hoặc `llm_judge` không có `user_id`. Mỗi người có
tối đa một lượt chấm trên một đơn vị; mỗi hãng LLM có tối đa một hàng theo
unique index `(study_item_id, judge_family)`. `judge_alias` và `judge_model`
lưu alias cùng model thực sự đã phục vụ. Bảng này độc lập với
`evaluations` của pipeline.

<a id="cham-mu"></a>

## Chấm mù

Admin mời người chấm theo email, trên tab **Nghiên cứu** của trang quản trị
hoặc bằng `PUT /studies/{id}/raters`. Mỗi email phải thuộc một tài khoản đang
hoạt động (giảng viên khác, chuyên gia), nếu không cả yêu cầu bị từ chối với
422. Email được chuẩn hóa về chữ thường, bỏ trùng và lưu ở cột
`studies.rater_emails`, không thêm bảng thứ tư. Tối đa 100 người chấm mỗi
nghiên cứu.

| API | Nội dung |
| --- | --- |
| `GET /studies/mine` | Các nghiên cứu mà tài khoản hiện tại được mời, kèm tiến độ riêng `rated`/`total` |
| `GET /studies/mine/{id}/items` | Nghiên cứu, các đơn vị theo thứ tự đã xáo cho người chấm này, và lượt chấm của chính họ trên từng đơn vị |
| `PUT /studies/mine/{id}/items/{item_id}/rating` | Tạo hoặc sửa lượt chấm của mình; thân là `ModuleEvaluation` |

Người chấm chỉ nhận `id`, `anon_code`, `packet` và lượt chấm của mình trên mỗi
đơn vị; thông tin nghiên cứu chỉ gồm tên, phiên bản rubric, trạng thái và ngày
tạo. Nhóm, `module_id`, danh sách người chấm và điểm của người khác không bao
giờ có trong các phản hồi này. Tài khoản không được mời, đã bị thu hồi lời mời
hoặc hỏi một nghiên cứu không tồn tại đều nhận cùng lỗi 404; tài khoản bị vô
hiệu hóa nhận 401.

Thứ tự đơn vị được xáo bằng hạt giống `study_id:user_id`, nên mỗi người chấm
có một thứ tự riêng và tải lại trang giữ nguyên thứ tự đó. Mã `M01`, `M02`, ...
không đổi theo người chấm.

Thân `PUT .../rating` được kiểm bằng `ModuleEvaluation` của
`app/generation/evaluation.py`: chín tiêu chí của rubric v3, mỗi tiêu chí có `score` nguyên từ
1 đến 5 và `justification`, cùng `quiz_flaws` (mỗi câu quiz và bài luyện tập đúng một mục, đánh số từ 1),
`hallucination_findings` (mỗi mục có `claim`, `field`, `reason`) và `overall_notes`.
Điểm `quiz_quality` được máy chủ tính lại từ `quiz_flaws`, không lấy số gửi lên.
Nghiên cứu tạo theo rubric cũ từ chối lượt chấm mô-đun mới và lượt chạy judge với 409. `anon_id` phải bằng mã ẩn danh của đơn
vị, nếu không nhận 422. Gọi lại cùng đường dẫn sẽ sửa lượt chấm đã lưu. Lưu
lượt chấm không đổi trạng thái nghiên cứu; khi đã có lượt chấm của người thì không nạp
thêm đơn vị được nữa (409). Nghiên cứu `closed` từ chối lưu và sửa lượt chấm
với 409.

Trang **Chấm nghiên cứu** (`/studies`) liệt kê các nghiên cứu được mời cùng
tiến độ "Đã chấm n/tổng".
Trang chấm của một đơn vị hiện mã ẩn danh và chủ đề ở đầu trang, rồi mở tab mục tiêu học tập.
Tab **Đoạn nguồn** cho phép đối chiếu với các đoạn trích đi kèm và nằm cạnh các tab nội dung, slide, ví dụ, bài luyện tập, quiz và giải thích đáp án.
Biểu mẫu chín tiêu chí có danh sách lỗi để người chấm kiểm tra và xác nhận từng câu trước khi hệ thống tính điểm chất lượng quiz.
Danh sách khẳng định không có căn cứ nằm dưới các tiêu chí.
mức Bloom khai báo chỉ hiện cạnh tiêu chí `bloom_fidelity`, không hiện trong gói. Nội dung đang
nhập không được lưu nháp: khi biểu mẫu có thay đổi chưa lưu, chuyển sang gói
khác, bấm một liên kết, đăng xuất, tải lại hoặc đóng trang đều hỏi xác nhận
trước. Nút Back/Forward của trình duyệt không hỏi xác nhận.

### Phân quyền ở database

RLS trên `studies` và `study_items` vẫn chỉ cho admin: RLS lọc theo hàng nên
không ẩn riêng được cột nhóm và `module_id`. Người chấm đọc qua hai view
`blind_studies` và `blind_study_items`, chỉ gồm các cột được phép và chỉ trả
hàng của nghiên cứu mà tài khoản đang hoạt động trong `app.current_user_id`
được mời. Trên `ratings`, người chấm chỉ đọc, thêm và sửa được hàng `human`
mang `user_id` của chính mình, trên đơn vị thuộc nghiên cứu họ được mời; không
có quyền xóa. Thu hồi lời mời giữ nguyên các lượt chấm đã lưu cho admin, nhưng
người bị thu hồi không còn đọc hay sửa được chúng.

Trigger trên `ratings` khóa hàng nghiên cứu (cùng khóa với việc nạp đơn vị),
từ chối ghi vào nghiên cứu `closed` và không cho đổi đơn vị hay người chấm của
một lượt chấm đã có.

<a id="llm-judge"></a>

## LLM judge

`POST /studies/{id}/judge` xếp một job `study_judge` vào hàng đợi nền hiện có
và trả về ngay; request không chờ LLM. Job chấm lần lượt mọi đơn vị của nghiên
cứu bằng `judge_module` trong `app/generation/evaluation.py`, trên chính gói
tự chứa mà người chấm nhìn thấy, với mục tiêu hoàn tất hai alias chấm chung cho
mỗi cặp theo [rubric mục 1](rubric.md#1-thiết-kế-nghiên-cứu).
Mỗi lượt lưu một hàng `llm_judge` vào `ratings` với điểm và lý do cho [chín tiêu chí rubric v3](rubric.md), cùng `quiz_flaws`, `hallucination_findings` và `overall_notes`.
Lượt của alias bị bỏ dở giữa cặp vẫn được giữ, nên một đơn vị
có thể có thêm điểm ngoài hai alias chung đã hoàn tất.
Rubric và prompt không đổi.

- **Model chấm.** Pool, thứ tự ưu tiên và hãng ở [rubric mục 1](rubric.md#1-thiết-kế-nghiên-cứu). Mỗi đơn vị chọn hai hãng khác nhau và khác tất cả model thực sự sinh gói; dùng guard chung với CLI. Provenance lấy từ `generation_models`, rồi `generator_model`, rồi alias mặc định cho dữ liệu cũ. Gói người soạn không có hãng sinh. Gateway không trả lời nhận 503; thiếu hai hãng hợp lệ nhận 422 trước khi xếp job.
- **Ghim model.** Chạy thí nghiệm (`disable_fallbacks`); lưu `judge_alias`, `judge_model` và `judge_family`. Sai model được ghim ở bất kỳ lệnh gọi nào của lượt chấm, kể cả lần hỏi lại, thì không lưu điểm.
- **Theo cặp.** Migration 0022 thêm `study_items.pair_id` (id module RAG, chung cho hai đơn vị của cặp). Mỗi bước xử lý cả cặp theo quy tắc ở [rubric mục 1](rubric.md#1-thiết-kế-nghiên-cứu); lượt của alias bị bỏ dở được thử hoàn tất trước ở lần chạy sau. Đơn vị nạp trước 0022 không có `pair_id` được chấm riêng.
- **Chạy lại.** Giữ điểm đã hoàn tất, chỉ chấm phần thiếu. Job đang chạy ngăn xếp trùng và nạp thêm đơn vị.
- **Lỗi từng đơn vị.** JSON bị cắt hoặc sai rubric được hỏi lại tối đa hai lần trong cùng lượt gọi. Các lỗi được thay ứng viên theo [rubric mục 1](rubric.md#1-thiết-kế-nghiên-cứu). Lỗi tạm thời khác được retry có back-off trên bước hiện tại. Nếu không đủ hai alias, hoặc lỗi khác không thử lại được hay đã hết retry, đơn vị được ghi `status: pending` kèm `error` trong `results` và job chấm tiếp đơn vị sau; job kết thúc `done`. `POST /studies/{id}/judge` tạo job mới chỉ chấm phần còn thiếu.
- **Ngân sách.** Đếm toàn prompt theo `max_input_tokens` của alias; không chia hoặc cắt gói. Không có cam kết miễn phí cho toàn pool: không gọi API trả phí trong kiểm thử, mọi provider được mock.

Migration 0020 giữ trigger khóa nghiên cứu, cấm sửa danh tính lượt chấm và
cấm ghi khi `closed`. Chỉ vai trò `app_worker` được bỏ qua kiểm lời mời khi
đang ghi hàng `llm_judge`; ghi hàng `human` vẫn phải qua kiểm lời mời/admin.

`GET /studies/{id}/judge/{job_id}` trả `status`, `required_ratings_per_item`, `pending_item_ids`
(đơn vị `pending` và chưa tới lượt), `total`, `completed` (số đơn vị `done`), `results` (mỗi phần tử có `item_id`, `status`, và
`judge_models` hoặc `error`) và `last_error` của lượt thử gần nhất. Job đã xong
bị dọn theo lịch dọn job chung; điểm vẫn nằm trong `ratings`.

```sh
curl -X POST -H "Authorization: Bearer $access_token" \
  "http://localhost:8000/studies/$study_id/judge"
curl -H "Authorization: Bearer $access_token" \
  "http://localhost:8000/studies/$study_id/judge/$job_id"
```

<a id="bao-toan-nguon"></a>

Gói là snapshot: sửa module nguồn không sửa đơn vị nghiên cứu. Khóa ngoại
`RESTRICT` bảo toàn module nguồn RAG và tài khoản người chấm đang được tham
chiếu; muốn xóa nguồn phải xử lý nghiên cứu liên quan trước. Xóa module,
tài liệu hoặc môn học chứa module đang được tham chiếu trả HTTP 409 trước
khi xóa tệp tải lên; xung đột khóa ngoại lúc commit cũng rollback và trả 409.

Quy trình CLI R8 và định dạng kết quả ở [rubric mục 6](rubric.md#6-quy-trình-chạy-và-phân-tích).
Nhập trực tiếp cặp JSON xuất sẵn chưa nằm trong API này.

Khi nhập cặp AI vào nghiên cứu hoặc xuất bằng CLI, mỗi component đã sửa dùng
`ai_original` đã lưu, gồm cả các hàng câu hỏi và lời giải gốc. Component chưa có
snapshot dùng nội dung hiện tại. Các lần sửa trước khi có cơ chế giữ bản gốc
không thể khôi phục nếu chưa lưu snapshot.
