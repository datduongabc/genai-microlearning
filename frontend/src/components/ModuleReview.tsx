import { useState } from 'react'
import Markdown from 'react-markdown'
import { apiErrorMessage, reviewModule, type EvidenceReview, type ModuleDetail } from '../api'
import { modelMarkdownProps } from '../lib/markdownMath'
import { COMPONENT_LABEL } from '../lib/moduleParts'

function itemLabel(name: string) {
  const [part, number, sub] = name.split('.')
  const detail = sub === 'answer' ? 'Đáp án' : sub === 'explanation' ? 'Lời giải' : `Bước ${sub}`
  return `${COMPONENT_LABEL[part]} ${number}${sub ? ' · ' + detail : ''}`
}

export function ModuleReview({ module }: { module: ModuleDetail }) {
  const [result, setResult] = useState<EvidenceReview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [showAll, setShowAll] = useState(false)
  async function check() {
    setBusy(true)
    // The last result stays until a new one arrives: a refused check (daily limit) must not cost it.
    setError('')
    try {
      const review = await reviewModule(module)
      setResult(review)
      setShowAll(false)
    } catch (err) {
      setError(apiErrorMessage(err, 'Chưa kiểm tra được học liệu. Vui lòng thử lại.'))
    } finally {
      setBusy(false)
    }
  }
  const warnings = result?.items.filter(item => !item.ok) ?? []
  return (
    <section id="part-evidence" className="module-sheet p-5 sm:p-7" aria-labelledby="review-title">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="review-title" className="text-xl font-semibold">Đối chiếu tài liệu</h2>
        <button type="button" className="ui-button" onClick={check} disabled={busy}>
          {busy ? 'Đang đối chiếu…' : result ? 'Kiểm tra lại' : 'Kiểm tra bằng AI'}
        </button>
      </div>
      <p className="muted small mt-2" aria-live="polite">
        {result
          ? `${warnings.length}/${result.items.length} mục cần xem lại · ${result.source_count} đoạn nguồn${result.complete ? '' : ' (chỉ một phần tài liệu)'}`
          : 'AI kiểm tra nội dung, ví dụ, đáp án và lời giải đã lưu. Kết quả sẽ mất khi sửa hoặc tải lại trang.'}
      </p>
      {error && <p role="alert" className="danger-text mt-2">{error}</p>}
      {result && <>
        <p className="my-3 text-sm">Thiếu bằng chứng có thể do đoạn nguồn chưa đầy đủ. Hãy đối chiếu trước khi sửa.</p>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={showAll} onChange={e => setShowAll(e.target.checked)} />
          Hiện cả mục AI xác nhận
        </label>
        {(showAll ? result.items : warnings).map(item => (
          <article key={item.name} className="mt-4 border-t pt-4 [overflow-wrap:anywhere]">
            <a className="link-button" href={'#part-' + item.name.split('.')[0]}>{itemLabel(item.name)}</a>
            {item.context && <p className="muted mt-2 whitespace-pre-wrap text-sm">{item.context}</p>}
            <div className="my-2 overflow-x-auto"><Markdown {...modelMarkdownProps}>{item.text}</Markdown></div>
            <p className={item.ok ? 'muted small' : 'text-sm text-amber-800'}>
              <strong>{item.ok ? 'AI xác nhận' : 'Cần xem lại'}</strong> · {item.reason}
            </p>
            {item.source ? (
              <details className="mt-2">
                <summary className="cursor-pointer text-sm font-medium">
                  {item.source.label} · Đoạn {item.source.number}
                </summary>
                <p className="module-source-passage mt-2">{item.source.text}</p>
              </details>
            ) : <p className="muted small mt-2">AI chưa tìm được đoạn nguồn liên quan.</p>}
          </article>
        ))}
      </>}
    </section>
  )
}
