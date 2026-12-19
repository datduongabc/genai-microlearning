import { useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  apiErrorMessage, deleteReviewSet, MAX_REVIEW_QUESTIONS_PER_CONCEPT, publishReviewSet, saveReviewQuestions,
  type ReviewQuestionEdit,
} from '../api'
import { AppShell } from '../components/AppShell'
import { CitationMarkers } from '../components/CitationMarkers'
import { QuestionText } from '../components/QuestionText'
import { QuestionCheckNotice, QuestionDisplay, QuestionForm } from '../components/QuestionFields'
import { confirmAction } from '../lib/confirm'
import { editorTitle } from '../lib/editorTitle'
import type { QuestionEditFormValues } from '../lib/formSchemas'
import { notifyDone, notifyFailed } from '../lib/notify'
import { useCourseCrumbs } from '../lib/useCourseCrumbs'
import { useEditorFocus } from '../lib/useEditorFocus'
import { useLeaveGuard } from '../lib/useLeaveGuard'
import { REVIEW_GENERATION_FAILED, useModuleReviewSet } from '../lib/useModuleReviewSet'

type Editing = { target: string; id: string | null }

export function ReviewSetEditorPage() {
  const { moduleId = '' } = useParams<{ moduleId: string }>()
  return <ReviewSetEditor key={moduleId} moduleId={moduleId} />
}

function ReviewSetEditor({ moduleId }: { moduleId: string }) {
  const { saved, setSaved, loading, loadError, retry } = useModuleReviewSet(moduleId)
  const [editing, setEditing] = useState<Editing | null>(null)
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState<'save' | 'publish' | 'delete' | null>(null)
  const [formError, setFormError] = useState('')
  const navigate = useNavigate()
  const crumbs = useCourseCrumbs(saved?.course_id)
  const backPath = `/modules/${moduleId}`
  const backLink = <Link to={backPath} className="link-action">Về trang mô-đun</Link>
  const allowLeave = useLeaveGuard(dirty)
  const publishStatus = useRef<HTMLParagraphElement>(null)
  useEditorFocus()

  function closeForm() {
    setEditing(null)
    setDirty(false)
    setFormError('')
  }

  if (!saved) {
    return <AppShell title="Câu hỏi ôn tập" crumbs={crumbs}>
      {backLink}
      {loading ? <p role="status" className="course-empty">Đang tải…</p> :
        loadError ? <>
          <p role="alert" className="mt-3 text-sm danger-text">{loadError}</p>
          <button type="button" onClick={retry} className="ui-button mt-3">Thử lại</button>
        </> : <p className="course-empty">Mô-đun chưa có bộ câu hỏi ôn tập.</p>}
    </AppShell>
  }

  const { id, draft_version: draftVersion, concepts, status } = saved
  const questions = concepts.flatMap(({ target, questions }) => questions.map(
    ({ id, stem, choices, correct_index, explanation }) => ({ id, target, stem, choices, correct_index, explanation }),
  ))
  const given = saved.published_at !== null
  const locked = busy !== null || editing !== null
  const giveReason = saved.blocking_count > 0 ? 'Hãy sửa hoặc xóa các câu cần xem lại trước khi giao.' :
    questions.length === 0 ? 'Hãy thêm ít nhất một câu hỏi trước khi giao.' : ''

  async function store(list: ReviewQuestionEdit[], message: string) {
    setBusy('save')
    try {
      setSaved(await saveReviewQuestions(id, draftVersion, list))
      closeForm()
      notifyDone(message)
      return true
    } catch (err) {
      const message = apiErrorMessage(err, 'Lưu câu hỏi thất bại')
      if (editing) setFormError(message)
      else notifyFailed(message)
      return false
    } finally {
      setBusy(null)
    }
  }

  async function saveQuestion(open: Editing, values: QuestionEditFormValues) {
    const stem = values.stem.trim()
    const choices = values.choices.map((choice) => choice.trim())
    if (!stem || choices.some((choice) => !choice) || new Set(choices).size !== choices.length) {
      setFormError('Hãy nhập câu hỏi và bốn phương án khác nhau.')
      return
    }
    setFormError('')
    const question = { ...open, stem: values.stem, choices: values.choices, correct_index: values.answer_key, explanation: values.explanation }
    const list = open.id ? questions.map((item) => item.id === open.id ? question : item) : [...questions, question]
    await store(list, open.id ? 'Đã lưu câu hỏi.' : 'Đã thêm câu hỏi.')
  }

  async function removeQuestion(questionId: string, number: number, headingId: string) {
    if (!await confirmAction({ title: `Xóa câu ${number}?`, description: 'Không thể khôi phục.', action: 'Xóa câu hỏi', destructive: true })) return
    if (await store(questions.filter((item) => item.id !== questionId), 'Đã xóa câu hỏi.')) {
      document.getElementById(headingId)?.focus()
    }
  }

  async function togglePublished() {
    setBusy('publish')
    try {
      setSaved(await publishReviewSet(id, !given))
      publishStatus.current?.focus()
      notifyDone(given ? 'Đã ngừng giao bộ câu hỏi ôn tập.' : 'Đã giao bộ câu hỏi ôn tập cho sinh viên.')
    } catch (err) {
      notifyFailed(apiErrorMessage(err, given ? 'Ngừng giao thất bại' : 'Giao bộ câu hỏi thất bại'))
    } finally {
      setBusy(null)
    }
  }

  async function removeSet() {
    if (!await confirmAction({
      title: 'Xóa bộ câu hỏi ôn tập?',
      description: 'Kết quả ôn tập của sinh viên (nếu có) cũng sẽ bị xóa. Không thể khôi phục.',
      action: 'Xóa bộ câu hỏi',
      destructive: true,
    })) return
    setBusy('delete')
    try {
      await deleteReviewSet(id)
      allowLeave()
      notifyDone('Đã xóa bộ câu hỏi ôn tập.')
      navigate(backPath)
    } catch (err) {
      notifyFailed(apiErrorMessage(err, 'Xóa bộ câu hỏi thất bại'))
      setBusy(null)
    }
  }

  const deleteButton = <button type="button" className="ui-button danger" onClick={removeSet} disabled={locked}>
    {busy === 'delete' ? 'Đang xóa…' : 'Xóa bộ câu hỏi'}
  </button>

  return <AppShell {...editorTitle('Câu hỏi ôn tập', saved.module_title)} crumbs={crumbs}>
    <div className="flashcard-editor review-editor review-content">
      {backLink}
      {status === 'generating' ? <p role="status" className="course-empty">Đang tạo câu hỏi ôn tập…</p> :
        status === 'failed' ? <>
          <p role="alert" className="text-sm danger-text">{saved.error || REVIEW_GENERATION_FAILED}</p>
          {deleteButton}
        </> : <>
          <p ref={publishStatus} tabIndex={-1} className="flashcard-count">
            {questions.length} câu hỏi · {given ? 'Đã giao cho sinh viên' : 'Chưa giao cho sinh viên'}
          </p>
          {concepts.map(({ target, questions: items }, index) => {
            const headingId = `review-concept-${index}`
            const adding = editing?.target === target && editing.id === null
            return <section key={target} className="flashcard-list" aria-labelledby={headingId}>
              <h2 className="module-part-title" id={headingId} tabIndex={-1}><QuestionText text={target} /></h2>
              {items.length === 0 && !adding && <p className="text-sm muted">Chưa có câu hỏi cho khái niệm này.</p>}
              {items.length > 0 && <ol className="flashcard-list">
                {items.map((question, i) => {
                  const number = i + 1
                  const open = editing?.id === question.id ? editing : null
                  return <li key={i} className="flashcard-item" data-edit-scope>
                    <div className="flashcard-head">
                      <h3 className="part-subtitle">Câu {number}</h3>
                      {!open && <div className="flashcard-item-actions">
                        <button type="button" data-edit-trigger className="link-action small-action" disabled={locked}
                          aria-label={`Sửa câu ${number}`} onClick={() => setEditing({ target, id: question.id })}>Sửa</button>
                        <button type="button" className="link-action danger small-action" disabled={locked || (given && questions.length === 1)}
                          aria-label={`Xóa câu ${number}`} onClick={() => removeQuestion(question.id, number, headingId)}>Xóa</button>
                      </div>}
                    </div>
                    {(question.flag || question.blocking) && <QuestionCheckNotice number={number} blocking={question.blocking} reason={question.flag} />}
                    {open ? <>
                      <QuestionForm initial={{ ...question, answer_key: String(question.correct_index) }}
                        onDirtyChange={setDirty} onCancel={closeForm} onSave={(values) => saveQuestion(open, values)} />
                      {formError && <p role="alert" className="text-sm danger-text">{formError}</p>}
                    </> : <QuestionDisplay stem={question.stem} choices={question.choices}
                      correctIndex={question.correct_index} explanation={question.explanation} />}
                    <CitationMarkers key={question.id} sources={question.sources} citations={question.sources.map((source) => source.chunk_id)}
                      label={`Nguồn của câu ${number}`} />
                  </li>
                })}
              </ol>}
              <div data-edit-scope>
                {adding ? <div className="flashcard-item">
                  <h3 className="part-subtitle">Câu hỏi mới</h3>
                  <QuestionForm initial={{ stem: '', choices: ['', '', '', ''], answer_key: '0', explanation: '' }}
                    onDirtyChange={setDirty} onCancel={closeForm} onSave={(values) => saveQuestion(editing, values)} />
                  {formError && <p role="alert" className="text-sm danger-text">{formError}</p>}
                </div> : <button type="button" data-edit-trigger className="ui-button"
                  disabled={locked || items.length >= MAX_REVIEW_QUESTIONS_PER_CONCEPT} onClick={() => setEditing({ target, id: null })}>
                  Thêm câu hỏi
                </button>}
                {items.length >= MAX_REVIEW_QUESTIONS_PER_CONCEPT && <p className="text-sm muted mt-2">Mỗi khái niệm có tối đa 10 câu hỏi.</p>}
              </div>
            </section>
          })}
          {given && questions.length === 1 && <p className="text-sm muted">Muốn xóa câu cuối cùng, hãy ngừng giao bộ câu hỏi trước.</p>}
          <div className="flashcard-actions flashcard-final">
            {!given && giveReason && <p id="review-give-reason" className="text-sm muted w-full">{giveReason}</p>}
            <button type="button" className="ui-button primary" onClick={togglePublished}
              aria-describedby={!given && giveReason ? 'review-give-reason' : undefined} disabled={locked || (!given && !!giveReason)}>
              {busy === 'publish' ? 'Đang xử lý…' : given ? 'Ngừng giao' : 'Giao cho sinh viên'}
            </button>
            {deleteButton}
          </div>
        </>}
    </div>
  </AppShell>
}
