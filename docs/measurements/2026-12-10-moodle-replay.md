# Gửi lại yêu cầu tạo hoạt động Moodle sau khi mất phản hồi, 2026-12-10

Báo cáo ghi một vấn đề mở: nếu Moodle đã tạo hoạt động mà phản hồi bị mất, lần thử lại có thể tạo trùng.
Từ 09/12 (PR #228), mỗi lượt xuất bản có mã yêu cầu riêng; plugin ghi biên nhận (`local_lms_bridge_exports`) trong cùng giao dịch với hoạt động, và gặp lại mã đó thì trả hoạt động đã có.
Test PHPUnit của plugin kiểm điều này (`create_book_test.php`, `create_quiz_test.php`); lần này kiểm trên Moodle của stack demo.

## Cách làm

- Moodle 5.2 của `devops/scripts/compose.sh` với plugin `local_lms_bridge`, khóa học `HDH-E2E`, giảng viên `e2eteacher`.
- Trong container backend, gọi `app.moodle.client.create_book` hai lần với cùng một mã yêu cầu, như backend làm khi không nhận được phản hồi của lần đầu.
- Đếm Book của khóa học và biên nhận trong cơ sở dữ liệu Moodle, rồi xóa Book thử.

## Kết quả

- Hai lần gọi trả cùng một mã hoạt động (cmid 3).
- Khóa học có đúng 1 Book và 1 biên nhận cho mã đó.
- Không tạo trùng. Book thử và biên nhận đã được xóa sau khi kiểm.

## Giới hạn

Phản hồi bị mất được giả lập bằng cách gửi lại cùng mã, không phải bằng cách cắt kết nối thật giữa chừng; việc biên nhận và hoạt động được ghi cùng một giao dịch là điều bảo đảm cho trường hợp đó.
