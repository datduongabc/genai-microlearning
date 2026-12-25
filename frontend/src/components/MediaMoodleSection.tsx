import { type MediaMoodlePublication } from '../api'
import { PublishToMoodleSection } from './PublishToMoodleSection'

export function MediaMoodleSection({ item, disabled, beforePublish, onPublish }: {
  item: MediaMoodlePublication & { course_id: string; published_at: string | null }
  disabled: boolean
  beforePublish?: () => Promise<boolean>
  onPublish: (sectionId: number | null) => Promise<void>
}) {
  const onMoodle = item.moodle !== null
  return (
    <PublishToMoodleSection
      title="Moodle"
      courseId={item.course_id}
      moodleCourseId={item.moodle_course_id}
      beforePublish={beforePublish}
      onPublish={onPublish}
      disabled={disabled}
      inlineError
      quiet={onMoodle}
      action={onMoodle ? 'Tạo lại nếu đã xóa trên Moodle' : 'Đưa lên Moodle'}
      pendingAction="Đang xử lý…"
      description={onMoodle ? undefined : 'Đưa lên Moodle cũng giao nội dung này cho sinh viên.'}
      status={onMoodle && (
        <div className="mb-3 space-y-1 text-sm" role="status">
          <p>Đã có trên Moodle.</p>
          <p className="muted">Các chỉnh sửa ở đây tự cập nhật trên Moodle.</p>
          <p className="muted">
            {item.published_at
              ? 'Nếu ngừng giao, hoạt động vẫn ở trên Moodle và sinh viên sẽ thấy thông báo nội dung đã được ẩn.'
              : 'Hoạt động vẫn ở trên Moodle. Sinh viên sẽ thấy thông báo nội dung đã được ẩn.'}
          </p>
        </div>
      )}
    />
  )
}
