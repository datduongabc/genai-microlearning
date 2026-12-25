import { useEffect, useState, type ReactNode } from "react";
import { useForm, useWatch } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { apiErrorMessage, linkMoodleCourse, listMoodleCourses, type Course, type MoodleCourse } from "../api";
import { openAccountMenu } from "../lib/accountMenu";
import { linkMoodleCourseSchema, type LinkMoodleCourseFormValues } from "../lib/formSchemas";
import { notifyDone, notifyFailed } from "../lib/notify";
import { useMoodleAccount } from "../lib/useMoodleAccount";

export function MoodleLinkSection({ course, onLinked }: { course: Course; onLinked: () => void }) {
  // The account is linked from the account menu; here we reflect all 4 lecturer states so it stays
  // obvious why courses cannot be picked yet or which Moodle course is linked.
  const { account: accountInfo, status: account } = useMoodleAccount();

  const [courses, setCourses] = useState<MoodleCourse[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const linked = course.moodle_course_id !== null;
  const { register, handleSubmit, control } = useForm<LinkMoodleCourseFormValues>({
    resolver: zodResolver(linkMoodleCourseSchema),
    defaultValues: { moodleCourseId: "" },
  });
  const chosen = useWatch({ control, name: "moodleCourseId" });

  // The courses to pick from, once the account is linked. Sets state only from promise
  // callbacks, and drops an answer that arrives after the effect was cleaned up.
  useEffect(() => {
    if (linked || account !== "linked") return;
    let cancelled = false;
    listMoodleCourses().then(
      (list) => {
        if (!cancelled) {
          setCourses(list);
          setError(null);
        }
      },
      (err) => {
        if (!cancelled) setError(apiErrorMessage(err, "Không tải được danh sách khóa học Moodle"));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [linked, account]);

  async function handleLink({ moodleCourseId }: LinkMoodleCourseFormValues) {
    setBusy(true);
    try {
      await linkMoodleCourse(course.id, Number(moodleCourseId));
      onLinked();
      notifyDone(`Đã liên kết với khóa học Moodle #${moodleCourseId}.`);
    } catch (err) {
      notifyFailed(apiErrorMessage(err, "Liên kết khóa học thất bại"));
    } finally {
      setBusy(false);
    }
  }

  // Linked courses show their target in the page header subtitle + "⋯ -> Hủy liên kết Moodle";
  // unavailable deployments without Moodle keep the page clean.
  if (linked || account === "unknown" || account === "unavailable") return null;

  const panel = (row: ReactNode) => (
    <div className="moodle-panel">
      <div className="moodle-course">{row}</div>
      {error && <p className="moodle-error danger-text">{error}</p>}
    </div>
  );

  if (account === "not_linked" || account === "rejected" || account === "expired") {
    return panel(
      <>
        <p>
          <span className="moodle-key">Khóa học Moodle:</span>{" "}
          <span className="muted">
            {account === "rejected"
              ? "Yêu cầu liên kết tài khoản Moodle đã bị từ chối."
              : account === "expired"
                ? "Yêu cầu liên kết tài khoản Moodle đã hết hạn."
                : "Chưa liên kết tài khoản Moodle."}
          </span>
        </p>
        <button type="button" className="link-action" onClick={openAccountMenu}>
          Liên kết trong menu Tài khoản
        </button>
      </>,
    );
  }

  if (account === "pending") {
    return panel(
      <>
        <p>
          <span className="moodle-key">Tài khoản Moodle:</span>{" "}
          <span className="muted">
            Chờ xác nhận trong Moodle{accountInfo?.email ? ` (${accountInfo.email})` : ""}
          </span>
        </p>
        {accountInfo?.confirmation_url ? (
          <a href={accountInfo.confirmation_url} target="_blank" rel="noopener noreferrer" className="link-action">
            Mở Moodle để xác nhận
          </a>
        ) : (
          <button type="button" className="link-action" onClick={openAccountMenu}>
            Xem trong menu Tài khoản
          </button>
        )}
      </>,
    );
  }

  return panel(
    <form
      onSubmit={handleSubmit(handleLink, (errors) => setError(errors.moodleCourseId?.message ?? null))}
      noValidate
      className="moodle-link-form"
    >
      <span className="moodle-key">Khóa học Moodle:</span>{" "}
        <>
          <select
            aria-label="Khóa học Moodle"
            {...register("moodleCourseId")}
            className="ui-select min-w-0 flex-1 basis-56"
          >
            <option value="">Chọn khóa học Moodle</option>
            {courses.map((c) => (
              <option key={c.id} value={c.id}>
                {c.fullname} ({c.shortname})
              </option>
            ))}
          </select>
          <button type="submit" disabled={busy || !chosen} className="ui-button">
            Liên kết
          </button>
        </>
    </form>,
  );
}
