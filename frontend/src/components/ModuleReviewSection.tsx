import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { apiErrorMessage, deleteReviewSet, generateReviewSet } from '../api'
import { confirmAction } from '../lib/confirm'
import { REVIEW_GENERATION_FAILED, useModuleReviewSet } from '../lib/useModuleReviewSet'

export function ModuleReviewSection({ moduleId }: { moduleId: string }) {
  const { saved, setSaved, loading, loadError, retry } = useModuleReviewSet(moduleId)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const heading = useRef<HTMLHeadingElement>(null)

  async function generate() {
    if (saved && !await confirmAction({
      title: 'Xóa bộ câu hỏi ôn tập và tạo lại?',
      description: 'Kết quả ôn tập của sinh viên (nếu có) cũng sẽ bị xóa. Không thể khôi phục bộ câu hỏi đã xóa.',
      action: 'Xóa và tạo lại',
      destructive: true,
    })) return
    setError('')
    setBusy(true)
    try {
      if (saved) {
        await deleteReviewSet(saved.id)
        setSaved(null)
      }
      setSaved(await generateReviewSet(moduleId))
      heading.current?.focus()
    } catch (err) {
      setError(apiErrorMessage(err, 'Không thực hiện được. Hãy thử lại.'))
    } finally {
      setBusy(false)
    }
  }

  const questions = saved?.concepts.flatMap((concept) => concept.questions) ?? []
  const attentionCount = questions.filter((question) => question.flag || question.blocking).length

  return (
    <section id="part-review" className="module-publish review-content" aria-labelledby="part-review-title">
      <h2 id="part-review-title" ref={heading} tabIndex={-1} className="module-part-title">Câu hỏi ôn tập</h2>
      {loading ? <p role="status" className="text-sm muted">Đang tải…</p> : loadError ? (
        <>
          <p role="alert" className="text-sm danger-text">{loadError}</p>
          <button type="button" className="ui-button mt-3" onClick={retry}>Thử lại</button>
        </>
      ) : saved?.status === 'generating' ? (
        <p role="status" className="text-sm muted">Đang tạo câu hỏi ôn tập…</p>
      ) : saved?.status === 'draft' ? (
        <>
          <p className="text-sm">
            {questions.length} câu hỏi · {attentionCount} câu cần xem lại · {saved.published_at ? 'Đã giao' : 'Chưa giao'}
          </p>
          <Link className="link-action mt-3 inline-block" to={`/modules/${moduleId}/review`}>Xem và sửa câu hỏi ôn tập</Link>
        </>
      ) : (
        <>
          {saved ? <p role="alert" className="text-sm danger-text">{saved.error || REVIEW_GENERATION_FAILED}</p> :
            <p className="text-sm">Tạo tối đa 3 câu cho mỗi khái niệm để sinh viên luyện lại phần còn yếu, không tính điểm.</p>}
          <button type="button" className="ui-button primary mt-3" onClick={generate} disabled={busy}>
            {busy ? 'Đang xử lý…' : saved ? 'Xóa và tạo lại' : 'Tạo câu hỏi ôn tập'}
          </button>
        </>
      )}
      {error && <p role="alert" className="text-sm danger-text mt-3">{error}</p>}
    </section>
  )
}
