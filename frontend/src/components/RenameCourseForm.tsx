import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { apiErrorMessage, renameCourse, type Course } from "../api";
import { createCourseSchema, type CreateCourseFormValues } from "../lib/formSchemas";
import { notifyDone, notifyFailed } from "../lib/notify";

export function RenameCourseForm({
  course,
  onDone,
  className,
}: {
  course: Course;
  onDone: (renamed: boolean) => void;
  className?: string;
}) {
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<CreateCourseFormValues>({
    resolver: zodResolver(createCourseSchema),
    defaultValues: { name: course.name },
  });

  async function save({ name }: CreateCourseFormValues) {
    if (name === course.name) return onDone(false);
    try {
      await renameCourse(course.id, name);
    } catch (err) {
      notifyFailed(apiErrorMessage(err, "Đổi tên môn học thất bại"));
      return;
    }
    notifyDone(`Đã đổi tên thành "${name}".`);
    onDone(true);
  }

  return (
    <form
      onSubmit={handleSubmit(save)}
      noValidate
      className={className ? `course-create course-rename ${className}` : "course-create course-rename"}
      onKeyDown={(e) => {
        if (e.key === "Escape") onDone(false);
      }}
    >
      <input {...register("name")} aria-label="Tên môn học" autoFocus className="ui-input min-w-0 flex-1" />
      <button disabled={isSubmitting} className="ui-button primary">
        {isSubmitting ? "Đang lưu…" : "Lưu"}
      </button>
      <button type="button" onClick={() => onDone(false)} className="ui-button">
        Hủy
      </button>
      {errors.name && <p className="basis-full text-sm danger-text">{errors.name.message}</p>}
    </form>
  );
}
