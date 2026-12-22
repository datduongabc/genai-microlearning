import { useEffect, useState } from "react";
import { getAuthOptions } from "../api";
import { Brand } from "../components/AuthLayout";
import { useDocumentTitle } from "../lib/documentTitle";

// Open to anyone, signed in or not: a student should be able to read it before asking a first question.
// It describes what the backend does; whoever adds a provider or changes what is sent updates it here.
export function PrivacyPage() {
  useDocumentTitle("Dữ liệu của bạn");
  // undefined until the server answers, null when it did not.
  const [days, setDays] = useState<number | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    getAuthOptions().then(
      (options) => { if (live) setDays(options.chat_retention_days ?? null); },
      () => { if (live) setDays(null); },
    );
    return () => { live = false; };
  }, []);

  return <main className="privacy-page">
    <Brand />
    <h1>Dữ liệu của bạn</h1>

    <section>
      <h2>Khi bạn hỏi đáp với AI</h2>
      <p>Để trả lời, hệ thống gửi câu hỏi, vài câu ngay trước đó và các đoạn tài liệu liên quan cho dịch vụ AI bên ngoài. Tên, email và điểm trong hồ sơ của bạn không được gửi kèm.</p>
      <ul>
        <li><strong>OpenRouter</strong> chuyển câu hỏi tới mô hình viết câu trả lời. Hệ thống yêu cầu chỉ dùng nơi không thu thập nội dung.</li>
        <li><strong>TypeSafe</strong> nhận câu hỏi và các đoạn tài liệu để chọn đoạn phù hợp nhất.</li>
        <li><strong>Google</strong> có thể nhận trực tiếp khi OpenRouter gặp sự cố. Lúc đó Google có thể dùng nội dung để cải thiện sản phẩm của họ.</li>
      </ul>
      <p>Hệ thống tự che số điện thoại, email, mật khẩu và khóa truy cập mà nó nhận ra trong câu hỏi, nhưng có thể bỏ sót. Đừng viết thông tin riêng tư vào ô chat.</p>
    </section>

    <section>
      <h2>Ai đọc được</h2>
      <p>Trong ứng dụng, các cuộc hỏi đáp chỉ hiện trong tài khoản của bạn. Nếu bạn đánh giá một câu trả lời, giảng viên của môn sẽ thấy câu hỏi, câu trả lời và ghi chú đó, không kèm tên bạn.</p>
      <p>Nhóm phát triển có thể xem lại nội dung hỏi đáp để đánh giá và cải thiện hệ thống. Khi phân tích, tên và email của bạn được bỏ ra.</p>
    </section>

    <section>
      <h2>Giữ trong bao lâu</h2>
      <p aria-live="polite">
        {days === undefined ? "Đang tải thời hạn…"
          : days === null ? "Chưa tải được thời hạn đang áp dụng. Hãy tải lại trang."
            : days > 0 ? `Tin nhắn hỏi đáp được xóa hẳn sau ${days} ngày.`
              : "Tin nhắn hỏi đáp được giữ cho đến khi môn học hoặc tài khoản bị xóa."}
      </p>
      <p>Bạn có thể nhờ quản trị viên xóa dữ liệu của mình bất cứ lúc nào.</p>
    </section>
  </main>;
}
