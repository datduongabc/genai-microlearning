import { useEffect, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { apiErrorMessage, getMoodleAccount, requestMoodleLink, MOODLE_ACCOUNT_CHANGED_EVENT,
  type MoodleAccount, type MoodleAccountStatus } from "../api";

export type MoodleAccountState = MoodleAccountStatus | "unknown";
const emailSchema = z.object({ email: z.string().trim().email("Email không hợp lệ.") });
const LABEL: Record<MoodleAccountState, string> = {
  linked: "Đã liên kết", not_linked: "Chưa liên kết", unknown: "Không kiểm tra được Moodle",
  pending: "Chờ xác nhận trong Moodle", rejected: "Yêu cầu đã bị từ chối", expired: "Yêu cầu đã hết hạn",
  unavailable: "Chưa kết nối Moodle",
};

export function MoodleAccountSection({ initialAccount, onStatus }: {
  initialAccount?: MoodleAccount;
  onStatus?: (status: MoodleAccountState) => void;
}) {
  const [answer, setAnswer] = useState<MoodleAccount | null>(initialAccount ?? null);
  const [reloads, setReloads] = useState(0);
  const [error, setError] = useState<string | null>(initialAccount?.error ?? null);
  const requestVersion = useRef(0);
  const skipNextReload = useRef(false);
  const status = answer?.status ?? "unknown";
  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<z.infer<typeof emailSchema>>({
    resolver: zodResolver(emailSchema),
  });

  useEffect(() => {
    if (initialAccount && reloads === 0) return;
    let cancelled = false;
    const version = requestVersion.current;
    Promise.resolve(getMoodleAccount()).then(
      (result) => {
        if (cancelled || version !== requestVersion.current) return;
        setAnswer(result);
        setError(result.error ?? null);
      },
      (err) => {
        if (cancelled || version !== requestVersion.current) return;
        setAnswer((previous) => previous?.status === "pending" ? previous : null);
        setError(apiErrorMessage(err, "Không kiểm tra được tài khoản Moodle."));
      },
    );
    return () => { cancelled = true; };
  }, [initialAccount, reloads]);

  useEffect(() => {
    const reload = () => {
      if (skipNextReload.current) {
        skipNextReload.current = false;
        return;
      }
      setReloads((n) => n + 1);
    };
    window.addEventListener(MOODLE_ACCOUNT_CHANGED_EVENT, reload);
    return () => window.removeEventListener(MOODLE_ACCOUNT_CHANGED_EVENT, reload);
  }, []);

  useEffect(() => {
    if (status !== "pending") return;
    const timer = window.setInterval(() => setReloads((n) => n + 1), 5000);
    return () => window.clearInterval(timer);
  }, [status]);

  useEffect(() => { onStatus?.(status); }, [status, onStatus]);

  async function submit(values: z.infer<typeof emailSchema>) {
    requestVersion.current += 1;
    setError(null);
    try {
      setAnswer(await requestMoodleLink(values.email));
      skipNextReload.current = true;
      window.dispatchEvent(new Event(MOODLE_ACCOUNT_CHANGED_EVENT));
    } catch (err) { setError(apiErrorMessage(err, "Không gửi được yêu cầu liên kết Moodle.")); }
  }

  return (
    <section aria-label="Tài khoản Moodle" className="moodle-account">
      <p className="text-sm">
        <span className="moodle-key">Tài khoản Moodle:</span>{" "}
        <span className={status === "linked" ? "success-text" : "muted"}>{LABEL[status]}</span>
      </p>
      {answer?.email && status !== "unavailable" && <p className="mt-1 text-sm muted">{answer.email}</p>}
      {status === "pending" && answer?.confirmation_url && (
        <a href={answer.confirmation_url} target="_blank" rel="noopener noreferrer" className="mt-2 inline-block text-sm text-accent underline">
          Mở Moodle để xác nhận
        </a>
      )}
      {status !== "linked" && status !== "unknown" && status !== "unavailable" && (
        <form onSubmit={(event) => { void handleSubmit(submit)(event); }} noValidate className="mt-3 flex flex-col gap-2">
          {/* gap instead of a margin on the input, so a narrow place (the account menu) wraps it flush left. */}
          <label className="text-sm flex flex-wrap items-center gap-x-2 gap-y-1">Email Moodle
            <input type="email" autoComplete="email" {...register("email")} className="ui-input" />
          </label>
          {errors.email && <p className="text-sm danger-text">{errors.email.message}</p>}
          <button disabled={isSubmitting} className="ui-button primary self-start">
            {isSubmitting ? "Đang gửi…" : "Yêu cầu liên kết"}
          </button>
        </form>
      )}
      {error && <p className="mt-2 text-sm danger-text">{error}</p>}
    </section>
  );
}
