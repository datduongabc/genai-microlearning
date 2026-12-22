import { useEffect, useId, useState } from 'react'
import { useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { Link } from 'react-router-dom'
import { apiErrorMessage, getMoodleSections, type MoodleSection } from '../api'
import { publishToMoodleSchema, type PublishToMoodleFormValues } from '../lib/formSchemas'
import { clearFailure, notifyFailed } from '../lib/notify'
import { MoodleAccountSection, type MoodleAccountState } from './MoodleAccountSection'

export function PublishToMoodleSection({
  title,
  action,
  pendingAction,
  onPublish,
  beforePublish,
  disabled = false,
  completed = false,
  quiet = false,
  status,
  footer,
  description,
  inlineError = false,
  courseId,
  moodleCourseId,
  onRefresh,
  alternative,
}: {
  title: string
  action: string
  pendingAction: string
  onPublish: (sectionId: number | null) => Promise<void>
  beforePublish?: () => Promise<boolean>
  disabled?: boolean
  completed?: boolean
  quiet?: boolean
  status?: React.ReactNode
  footer?: React.ReactNode
  description?: string
  inlineError?: boolean
  courseId: string
  moodleCourseId: number | null
  onRefresh?: () => Promise<void>
  // The other way out, for an LMS the system is not linked to: on the right of the publish action.
  alternative?: React.ReactNode
}) {
  const titleId = useId()
  const sectionId = useId()
  const [publishError, setPublishError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [sections, setSections] = useState<MoodleSection[]>([])
  const [authorizedCourse, setAuthorizedCourse] = useState<string | null>(null)
  // After a refusal, check access again so the form only comes back if publishing is still allowed.
  const [accessCheck, setAccessCheck] = useState(0)
  const courseScope = `${courseId}:${moodleCourseId}`
  const canPublish = authorizedCourse === courseScope
  const {
    register,
    handleSubmit,
    control,
    getValues,
    setValue,
    formState: { isSubmitting: publishing },
  } = useForm<PublishToMoodleFormValues>({
    resolver: zodResolver(publishToMoodleSchema),
    defaultValues: { sectionId: 0, addNewSection: false },
  })
  const addNewSection = useWatch({ control, name: 'addNewSection' })
  // When Moodle itself cannot be reached, the account section above already says so; the failed
  // section list is the same failure and would repeat the message under it.
  const [account, setAccount] = useState<MoodleAccountState>('unknown')
  const accountFailed = account === 'unknown' || account === 'unavailable'

  useEffect(() => {
    // Sections come from Moodle through the lecturer's linked account: until the account answers,
    // or when this environment has no Moodle at all (AWS, LTI only), asking would only fail, and
    // every page view would count a server error against the API's 5xx alarm.
    if (moodleCourseId === null || accountFailed) return
    let cancelled = false
    getMoodleSections(courseId).then(
      (list) => {
        if (cancelled) return
        setSections(list)
        if (!list.some((section) => section.id === getValues('sectionId'))) {
          setValue('sectionId', list[0]?.id ?? 0)
        }
        setAuthorizedCourse(courseScope)
      },
      (err) => {
        if (cancelled) return
        setAuthorizedCourse(null)
        setSections([])
        setError(apiErrorMessage(err, 'Không tải được danh sách phần học Moodle'))
        void onRefresh?.().catch(() => {})
      },
    )
    return () => { cancelled = true }
  }, [courseId, moodleCourseId, courseScope, onRefresh, accountFailed, accessCheck, getValues, setValue])

  // Asked before the form submits, so the button does not read "Đang xuất bản…" while the question is open.
  async function confirmThenPublish(event: React.FormEvent) {
    event.preventDefault()
    if (disabled || completed || (beforePublish && !await beforePublish())) return
    await handleSubmit(handlePublish)()
  }

  async function handlePublish({ sectionId, addNewSection }: PublishToMoodleFormValues) {
    setPublishError(null)
    clearFailure(titleId)
    try {
      await onPublish(addNewSection ? 0 : sectionId || null)
    } catch (err) {
      setAuthorizedCourse(null)
      setAccessCheck((n) => n + 1)
      const message = apiErrorMessage(err, 'Xuất bản lên Moodle thất bại')
      if (inlineError) setPublishError(message)
      else notifyFailed(message, titleId)
      await onRefresh?.().catch(() => {})
    }
  }

  if (moodleCourseId === null) {
    return (
      <section className="module-publish" aria-labelledby={titleId}>
        <h2 id={titleId} className="module-part-title">{title}</h2>
        <div className="publish-actions">
          <p className="text-sm muted">
            Môn học này chưa liên kết với Moodle.{' '}
            <Link to={`/courses/${courseId}`} className="link-action">
              Liên kết ở trang môn học
            </Link>
          </p>
          {alternative}
        </div>
        {error && <p role="alert" className="mt-3 text-sm danger-text">{error}</p>}
      </section>
    )
  }

  return (
    <section className="module-publish" aria-labelledby={titleId}>
      <h2 id={titleId} className="module-part-title">{title}</h2>
      {status}
      <MoodleAccountSection onStatus={setAccount} />
      {canPublish ? <form onSubmit={confirmThenPublish} noValidate>
      {!addNewSection && sections.length > 0 && (
        <div className="moodle-publish-topic mt-4 mb-3 flex items-center gap-2 text-sm muted">
          <label htmlFor={sectionId}>Chủ đề trên Moodle:</label>
          <select
            id={sectionId}
            {...register('sectionId', { valueAsNumber: true })}
            disabled={completed}
            className="ui-select"
          >
            {sections.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name || `Chủ đề ${s.sectionnum}`}
              </option>
            ))}
          </select>
        </div>
      )}
      <label className="mb-4 flex items-center gap-2 text-sm muted">
        <input
          type="checkbox"
          {...register('addNewSection')}
          disabled={completed}
        />
        Tạo chủ đề mới
      </label>

      {description && <p className="mb-3 text-sm muted">{description}</p>}
      <div className="publish-actions">
        <button
          type="submit"
          disabled={disabled || publishing || completed}
          className={quiet ? "ui-button" : "ui-button primary"}
        >
          {publishing ? pendingAction : action}
        </button>
        {alternative}
      </div>
      </form> : alternative && <div className="publish-actions mt-4"><span />{alternative}</div>}

      {footer}
      {publishError && <p role="alert" className="mt-3 text-sm danger-text">{publishError}</p>}
      {error && !(accountFailed && !canPublish) && <p className="mt-3 text-sm danger-text">{error}</p>}
    </section>
  )
}
