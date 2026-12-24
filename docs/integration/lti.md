# LTI 1.3: mở công cụ từ Moodle

Giảng viên bấm vào một hoạt động External tool trong khóa học Moodle. Công cụ đăng nhập họ, không cần mật khẩu, và mở đúng khóa học tương ứng ở đây. Plugin `local_lms_bridge` vẫn giữ việc xuất Book và Quiz sang Moodle.

Công cụ hỗ trợ launch cho giảng viên và [sinh viên](#sinh-viên), kèm [đồng bộ danh sách lớp qua NRPS 2.0](#rời-lớp).
Các giới hạn về hoạt động Moodle và quyền truy cập nằm ở mục [Giới hạn](#giới-hạn).

## Cài đặt

`PUBLIC_URL` là địa chỉ người dùng mở ứng dụng. Trên AWS là output `url` của Terraform; trên compose là `https://localhost:8443`.

### 1. Trong Moodle

*Quản trị trang → Plugin → Mô-đun hoạt động → External tool → Quản lý công cụ → Cấu hình công cụ thủ công*:

| Trường | Giá trị |
| --- | --- |
| Phiên bản LTI | LTI 1.3 |
| Tool URL | `{PUBLIC_URL}/api/lti/launch` |
| Loại khóa công khai | Keyset URL |
| Public keyset | `{PUBLIC_URL}/api/lti/jwks` |
| Initiate login URL | `{PUBLIC_URL}/api/lti/login` |
| Redirection URI(s) | `{PUBLIC_URL}/api/lti/launch` |
| Chia sẻ tên người dùng | Luôn luôn |
| Chia sẻ email người dùng | Luôn luôn (không bắt buộc) |
| Vùng chứa mặc định khi mở | **Cửa sổ mới** |
| IMS LTI Names and Role Provisioning | **Dùng dịch vụ này để lấy thông tin thành viên** (để gỡ sinh viên đã rời lớp, xem [Rời lớp](#rời-lớp)) |

Redirection URI phải khớp từng ký tự với `{PUBLIC_URL}/api/lti/launch`. Sau khi lưu, bấm biểu tượng *Xem chi tiết cấu hình* của công cụ để lấy Platform ID, Client ID, Deployment ID và các URL dùng ở bước 2.

**Vì sao mở cửa sổ mới:** khi chạy trong iframe, trình duyệt tách riêng bộ nhớ của trang con theo trang cha, nên phiên đăng nhập trong iframe không dùng chung với tab mở trực tiếp.
Công cụ gắn lần mở với trình duyệt bằng cookie ngắn hạn `Secure; HttpOnly; SameSite=None; Partitioned` qua HTTPS.
Trong iframe, trình duyệt cần cho phép cookie đã phân vùng theo trang Moodle.
Nếu trình duyệt từ chối cookie đó, hãy mở lại hoạt động trong cửa sổ mới.
Safari và các trình duyệt chặn cả cookie đã phân vùng sẽ từ chối launch trong iframe, nên với các trình duyệt này hãy dùng cửa sổ mới.

### 2. Trong công cụ

Chạy bằng URL chủ của database (`DATABASE_URL`), vì role phục vụ request chỉ được đọc bảng platform:

```bash
PYTHONPATH=. python scripts/register_lti_platform.py \
  --issuer "<Platform ID>" \
  --client-id "<Client ID>" \
  --auth-login-url "<Authentication request URL>" \
  --jwks-url "<Public keyset URL>" \
  --token-url "<Access token URL>" \
  --deployment "<Deployment ID>" \
  --links-moodle
```

`--token-url` (với Moodle là `…/mod/lti/token.php`) và biến `LTI_PRIVATE_KEY` cùng bật việc đồng bộ thành viên; thiếu một trong hai thì sinh viên chỉ được thêm, không bao giờ bị gỡ. Trên AWS, Terraform sinh khóa (`tls_private_key.lti`) và đưa vào SSM. Trên compose, sinh khóa theo hướng dẫn trong `devops/.env.example`.

Chỉ thêm `--links-moodle` cho Moodle của dự án, tức Moodle mà plugin cũng nối tới. Khi có cờ này, launch xác nhận luôn mã người dùng và mã khóa học Moodle (xem dưới). Chạy lại lệnh với cùng issuer và client id thì URL được cập nhật và deployment được thêm.

- **Compose:** `docker compose run --rm -e PYTHONPATH=. migrate uv run python scripts/register_lti_platform.py ...`
- **AWS:** chạy task migrate với lệnh khác:

```bash
aws ecs run-task --cluster <cluster> --launch-type FARGATE \
  --task-definition microlearning-demo-migrate \
  --network-configuration "awsvpcConfiguration={subnets=[...],securityGroups=[...],assignPublicIp=ENABLED}" \
  --overrides '{"containerOverrides":[{"name":"migrate","environment":[{"name":"PYTHONPATH","value":"/app"}],"command":["/app/.venv/bin/python","scripts/register_lti_platform.py","--issuer","...","--client-id","...","--auth-login-url","...","--jwks-url","...","--deployment","..."]}]}'
```

Subnet và security group lấy từ output `migrate`.

## Luồng

```mermaid
sequenceDiagram
    participant B as Trình duyệt
    participant M as Moodle
    participant A as api
    participant F as Frontend
    B->>M: Mở hoạt động
    M->>A: /api/lti/login (iss, login_hint)
    A->>A: Lưu state và nonce, hết hạn sau 10 phút
    A->>B: Đặt cookie và chuyển hướng tới auth.php của Moodle
    B->>M: Yêu cầu xác thực
    M->>A: POST /api/lti/launch (id_token, state)
    A->>A: Kiểm cookie, xóa state, kiểm chữ ký và claim
    A->>A: Tìm hoặc tạo người dùng, khóa học
    A->>B: 303 tới /lti/launch#code=...
    B->>F: Mở trang
    F->>A: POST /api/lti/session (code)
    A->>F: Token như khi đăng nhập bằng mật khẩu
    F->>B: Mở /courses/<id>
```

Kiểm tra trên id_token:

- Chữ ký RS256 với khóa trong JWKS của platform. Bộ khóa được lưu tối đa 5 phút.
  Các khóa riêng lẻ hết hạn cùng bộ khóa, nên khóa đã rút mất hiệu lực khi bộ khóa được tải lại.
- `iss`, `aud` đúng đăng ký. Nếu có nhiều `aud` thì `azp` phải là công cụ này.
- `exp`, `iat`, cho lệch đồng hồ 60 s.
- `nonce` khớp lần đăng nhập. Trình duyệt phải gửi lại cookie đã nhận ở bước đăng nhập.
  Một lần launch có cookie khớp tiêu thụ state kể cả khi token bị từ chối.
- `deployment_id` đã đăng ký, `version` là `1.3.0`, `message_type` là `LtiResourceLinkRequest`, và có `context`.

## Người dùng và khóa học

- **Người dùng** được nhận diện bằng `(platform, sub)`. Theo chuẩn, `sub` là duy nhất trong một platform, nên khóa không cần thêm deployment. Email không dùng để nhận diện: launch không chứng minh người đó sở hữu địa chỉ ở đây. Nếu email đã có tài khoản thì người dùng LTI nhận địa chỉ `lti-…@lti.invalid`. Tài khoản do launch tạo không có mật khẩu (`NO_PASSWORD`), tức chỉ vào được qua LMS.
- **Khóa học** được nhận diện bằng `(platform, deployment, context id)`. Lần đầu mở thì tạo khóa học mang tên khóa trong LMS, thuộc giảng viên đã mở.
- **Với `--links-moodle`:** `sub` là mã người dùng Moodle và context id là mã khóa học Moodle, cả hai đều do chữ ký của Moodle bảo đảm.
  - Tài khoản đã liên kết Moodle qua plugin với cùng mã người dùng được dùng luôn, nên không có tài khoản thứ hai.
  - Khóa học của giảng viên đó đã nối với cùng mã khóa học Moodle cũng được dùng luôn.
  - Người dùng mới nhận `moodle_user_id`, khóa học mới nhận `moodle_course_id`, nên xuất bản sang Moodle và hạn mức sinh đầy đủ hoạt động như tài khoản đã liên kết.

## Sinh viên

- **Vào khóa nào:** launch với vai trò `Learner` mở khóa học mà giảng viên đã gắn với cùng `(platform, deployment, context id)`, và thêm sinh viên vào `course_members`. Nếu khóa LMS chưa được ánh xạ khi giảng viên mở công cụ hoặc đưa bộ flashcard hay video lên Moodle, launch của sinh viên sẽ bị từ chối.
- **Được làm gì:** chat với tài liệu của khóa mà giảng viên đã cho phép sinh viên dùng (các đường dẫn `/stream`, `/latest` và `/{session}/history` dưới `/courses/{id}/chat`), xem video và lật flashcard mà giảng viên đã giao.
  Frontend đưa sinh viên tới `/learn/{course}`, không có danh sách khóa, tài liệu hay module.
- **Video và flashcard:** trang `/learn/{course}` liệt kê các video ("Video: <tên> · 4:30") và bộ thẻ ("<tên> · 8 thẻ") đã giao.
  Video mở ra trình phát với danh sách cảnh có mốc thời gian, bấm một cảnh thì nhảy tới đó, và mỗi cảnh ghi đoạn nguồn ("Nguồn: trang ...").
  Bộ thẻ lật bằng cú nhấp hoặc phím Space, có "Thẻ sau" và nguồn ở mặt sau.
  Bản nháp hoặc bản đã ngừng giao trả 404 và hiện "Không tải được...".
  Sinh viên chỉ đọc: không sinh, sửa hay giao gì.
- **Tầng DB (migration 0027, 0049):** sinh viên (`role = 'learner'`) chỉ được SELECT khóa học, `documents` và `chunks`. Module, câu hỏi, job và đánh giá sinh viên không thấy. Giảng viên phụ (`role = 'teacher'`) đọc và ghi như chủ trên `documents`, `chunks`, `modules`, `flashcard_sets`, `videos` và các bảng con của chúng (câu hỏi, job, đánh giá). Bản thân khóa học (đổi tên, xóa, liên kết Moodle) chỉ chủ được sửa. Phiên chat thuộc về người đã chat: giảng viên không đọc chat của sinh viên, sinh viên không đọc chat của nhau.
- **Tài khoản:** tài khoản mà launch `Learner` tạo ra có `can_author = false`, nên không tạo được khóa học. Launch `Instructor` sau đó bật lại quyền này. Nếu người đó đã là sinh viên của chính khóa ấy thì trở thành giảng viên của khóa (migration 0049).
- **Hạn mức:** `LEARNER_DAILY_CHAT_LIMIT` (mặc định 30) tin mỗi ngày cho mỗi tài khoản sinh viên, vì mỗi tin là một lần gọi model trả tiền. Giảng viên không bị tính.

## Rời lớp

Mỗi lần mở công cụ cập nhật vai trò do Moodle cấp trong khóa học đó.
Nếu một giảng viên mở lại với vai trò `Learner`, họ mất quyền soạn nội dung do Moodle cấp cho khóa và vẫn xem được nội dung dành cho sinh viên.
Với khóa do LTI tạo, bản ghi chủ khóa vẫn dùng để bàn giao khóa, còn quyền soạn và sửa khóa theo vai trò từ Moodle.
Quyền sở hữu được cấp trong ứng dụng và quyền giảng viên được giữ khi quản trị viên bàn giao khóa có hiệu lực độc lập với Moodle.
Trước migration 0060, lịch sử bàn giao khóa không được lưu trong DB, nên không phân biệt được quyền do Moodle cấp với quyền do quản trị viên cấp.
Vì vậy migration 0060 coi mọi khóa đã có là khóa sở hữu trong ứng dụng và đổi các dòng giảng viên `course_members.source = 'lti'` đã có thành `legacy`.
Đồng bộ danh sách lớp không thu hồi các quyền này khi giảng viên bị rút khỏi khóa Moodle, và launch với vai trò `Learner` cũng không hạ quyền của chủ khóa có trước migration 0060 hay dòng giảng viên `legacy`.
Chỉ khóa và quyền giảng viên được tạo sau migration 0060 mới bị thu hồi hoặc hạ quyền tự động.

Worker dùng Names and Role Provisioning Services 2.0 (`backend/app/lti/roster.py`) để phát hiện thay đổi kể cả khi thành viên chưa mở lại công cụ.

- **Địa chỉ danh sách lớp:** lấy từ claim `namesroleservice` của launch gần nhất, lưu ở `lti_contexts.memberships_url`. Địa chỉ phải cùng origin với issuer, vì access token sẽ được gửi tới đó. Launch của giảng viên hay sinh viên đều cập nhật được nó.
- **Access token:** công cụ ký một assertion bằng `LTI_PRIVATE_KEY` và đổi ở token endpoint của LMS (OAuth 2 client credentials, scope `contextmembership.readonly`). Khóa công khai nằm ở `/api/lti/jwks`; key id là thumbprint RFC 7638, nên đổi khóa thì id cũng đổi.
- **Chu kỳ:** cứ 5 phút worker xem khóa nào có danh sách cũ hơn `LTI_ROSTER_SYNC_MINUTES` (mặc định 60) và đọc hết các trang của các lớp Moodle liên kết với khóa đó.
  Đồng bộ áp dụng vai trò `Learner` hoặc `Instructor` ở trạng thái `Active` và thu hồi quyền do Moodle cấp nếu không còn thấy ghi danh phù hợp.
  Người bị gỡ mất quyền truy cập khóa ở request tiếp theo (RLS).
  Họ giữ phiên đăng nhập để dùng các khóa khác và có thể mở lại công cụ sau khi được ghi danh lại.
- **Không gỡ ai khi chưa chắc:** lấy danh sách lỗi, token bị từ chối, trang tiếp theo nằm ngoài LMS, danh sách trống (đến giảng viên cũng không có), hoặc khóa học có một context LMS chưa có địa chỉ danh sách. Gặp các trường hợp này thì bỏ qua và thử lại ở lần kiểm tra sau.

## Kiểm chứng

- **Với Moodle thật:** `bash devops/lti-e2e/run.sh` dựng Moodle 5.2.3 của repo, cấu hình giảng viên, sinh viên, khóa học và công cụ LTI 1.3 như trong trang quản trị, rồi đi trọn luồng launch như một trình duyệt. Kết quả lần chạy 2026-11-06, sau migration 0027:
  - Sinh viên mở công cụ khi khóa học chưa được ánh xạ: bị từ chối (400).
  - Giảng viên vào được và thấy khóa học; lần mở thứ hai dùng lại đúng tài khoản và khóa học.
  - Sinh viên mở sau đó: vào đúng khóa học của giảng viên với `can_author = false`, danh sách khóa rỗng, chat trả 200, danh sách tài liệu trả 404. DB có đúng 1 dòng `course_members`.
  - `moodle_user_id` và `moodle_course_id` khớp id trong Moodle.

  Lần chạy 2026-11-07, sau migration 0029, có thêm Names and Role Provisioning (Moodle kiểm assertion bằng khóa công khai của một khóa sinh riêng cho lần chạy):
  - Khi sinh viên còn trong lớp: worker đọc được danh sách của Moodle và không gỡ ai.
  - Rút sinh viên khỏi khóa Moodle: lần kiểm tra sau gỡ đúng sinh viên đó; giảng viên vẫn là chủ khóa học.

  Lần chạy cũng xuất bản mô-đun qua API, cho sinh viên nộp Quiz trên Chromium khi vẫn còn trong lớp và kiểm tra rằng đợt đồng bộ đầu lưu đúng ba câu trả lời, còn đợt thứ hai không ghi thêm.

  Chromium cũng mở bộ flashcard và video từ Moodle trong giao diện người học, rồi kiểm tra việc đưa lại nội dung, ngừng giao bộ thẻ và tạo lại hoạt động đã xóa.

  Stack này tách riêng: DB trên tmpfs, mã nguồn Moodle mount chỉ đọc, không tạo volume, không đụng `do-an_db_data` hay `moodle/config.php`, và tự xóa khi xong. Cần khoảng 1 GB RAM và vài phút để Moodle cài đặt.
- **Các trường hợp lỗi:** `backend/tests/integration/test_lti_launch.py` dùng một LMS giả ký bằng khóa RSA thật: sai chữ ký, sai audience, hết hạn, sai nonce, deployment lạ, phát lại state, dùng lại mã, và luồng sinh viên (vào trước giảng viên, chỉ chat được, hạn mức, đổi vai trò).
- **Quyền ở tầng DB:** `backend/tests/integration/test_course_membership_rls.py` chạy SQL trực tiếp bằng role của request: thành viên đọc được gì, không sửa hay thêm được gì, và ai thấy chat của ai.
- **Đồng bộ thành viên:** `backend/tests/integration/test_lti_roster.py` dùng LMS giả, kiểm assertion bằng chính key set mà công cụ công bố: gỡ người đã rời, ghi danh bị tạm ngưng, vai trò không được phục vụ, đọc nhiều trang, mỗi chu kỳ đọc một lần, và các trường hợp không được gỡ ai.
- **Cookie bên thứ ba bị chặn (2026-12-04):** Chromium 158 headless chạy với `--test-third-party-cookie-phaseout` mở công cụ trong iframe của một LMS thử nghiệm qua HTTPS cục bộ (`lms.localhost` nhúng `tool.localhost`).
  LMS thử nghiệm ký một launch LTI hợp lệ bằng khóa của fixture, rồi trình duyệt đi qua đúng các endpoint login, launch và đổi mã phiên của công cụ.
  Trong iframe, cookie đối chứng `SameSite=None; Secure` không phân vùng bị chặn (`control_cookie=False`), nhưng launch vẫn trả 303, đổi mã phiên thành công và ảnh chụp accessibility hiện "Course session verified".
  Khi mở trực tiếp ở tab chính, launch cũng trả 303, đổi mã phiên thành công và cookie đối chứng có mặt (`control_cookie=True`).
  Lần chạy này không kiểm Safari; trình duyệt chặn cả cookie đã phân vùng phải mở công cụ trong cửa sổ mới.
- **Trình duyệt thật:** `devops/browser-e2e` (2026-11-07) cho Chromium đóng giảng viên và sinh viên, đi qua Moodle 5.2 tới tận trang của frontend.

## Giới hạn

- **Chưa có Deep Linking hoặc trả điểm qua LTI.** Điểm của Practice và Quiz xuất bản bằng plugin nằm trong Moodle.
- **Sinh viên không thấy module đã xuất bản trong công cụ.** Họ đọc Book và Quiz trên Moodle như trước.
  Khi khóa học bật theo dõi hoàn thành, Book tính là xong khi đã mở, Practice khi có điểm, Quiz khi đạt từ 5/10.
  Nhờ vậy luồng ghi danh, học, kiểm tra, cấp chứng chỉ (badge hoặc certificate của Moodle) chạy được mà giảng viên không phải sửa từng hoạt động.
  Video và flashcard thì chỉ xem được trong công cụ, không đi vào Book, Quiz hay gói SCORM.
- **Rời lớp không có hiệu lực ngay.** Khi đồng bộ danh sách lớp hoạt động, sinh viên mất quyền trong vòng khoảng `LTI_ROSTER_SYNC_MINUTES` cộng 5 phút sau khi bị rút khỏi khóa LMS.
  Khi thiếu cấu hình đồng bộ, việc rời lớp không tự gỡ thành viên và sinh viên giữ quyền đến khi phiên đăng nhập hết hạn (mặc định 14 ngày).

### Đồng bộ kết quả Practice và Quiz

Mỗi 5 phút, worker gọi `local_lms_bridge_quiz_results` để đọc các lượt làm đã hoàn tất của Practice và Quiz do plugin xuất bản. Hệ thống lưu câu trả lời theo bản câu hỏi lúc xuất bản, gồm kết quả đúng hoặc sai và phương án đã chọn khi xác định được. Chỉ đồng bộ cho người học đang hoạt động, có tài khoản Moodle đã liên kết và là thành viên với vai trò người học của khóa học tương ứng. Lần đồng bộ đầu tiên đọc cả các lượt làm trước lần mở công cụ qua LTI. Mỗi đợt kiểm tra tối đa 2.000 người học, ưu tiên người chưa từng được kiểm tra rồi đến người đã chờ lâu nhất, nên khi có nhiều hơn 2.000 người học thì kết quả có thể mất hơn 5 phút để đồng bộ.

Mô-đun đã xuất bản trước phiên bản này cần được xuất bản lại để theo dõi kết quả. Chỉ các lượt làm trên Practice và Quiz của lần xuất bản mới được đồng bộ.

### Đưa bộ flashcard và video lên Moodle

Giảng viên có thể đưa bộ flashcard đã tạo xong và có thẻ hoặc video đã dựng vào một chủ đề của khóa học Moodle đã liên kết. Quản trị viên cần đăng ký công cụ LTI 1.3, bật công cụ cho khóa học đó và tắt chế độ bắt buộc nhận điểm. Hãy để từng hoạt động tự đặt tham số tùy chỉnh `item`. Hoạt động External tool mở đúng bộ thẻ hoặc video trong giao diện người học, kể cả khi giảng viên mở.

Mỗi nội dung có một hoạt động trong mỗi khóa học Moodle. Đưa lại nội dung sẽ dùng hoạt động hiện có, kể cả khi hoạt động đã được chuyển sang chủ đề khác. Nếu hoạt động đã bị xóa trên Moodle, thao tác sẽ tạo lại. Việc đưa lên Moodle cũng giao nội dung cho sinh viên trong công cụ. Sau đó, sinh viên thấy bản thẻ đã lưu hoặc video đã dựng mới nhất mà giảng viên không cần đưa lại lên Moodle.

Khi giảng viên ngừng giao hoặc xóa nội dung trong công cụ, hoạt động vẫn còn trên Moodle. Người học mở hoạt động sẽ thấy thông báo nội dung đã được ẩn. Khi sao chép khóa học Moodle, các hoạt động sao chép vẫn trỏ đến nội dung của khóa học cũ. Khi mở từ khóa học mới, người học thấy thông báo nội dung đã được ẩn.
