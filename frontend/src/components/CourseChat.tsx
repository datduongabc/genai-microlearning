import { useEffect, useRef, useState } from 'react'
import type { Components } from 'react-markdown'
import { useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import Markdown from 'react-markdown'
import {
  getLatestCourseChat, markCitationOpened, startNewCourseChat, streamCourseChat,
  type ChatCitation, type ChatFeedback as Verdict, type ChatReply,
} from '../api'
import { MAX } from '../api/contract'
import { courseChatSchema, type CourseChatFormValues } from '../lib/formSchemas'
import { sourceLabel } from '../lib/sourceLabel'
import { modelMarkdownProps } from '../lib/markdownMath'
import { CitationMarkers } from './CitationMarkers'
import { ChatFeedback } from './ChatFeedback'

interface Turn {
  question: string
  answer: string
  citations: ChatCitation[]
  error?: string
  // The saved answer, once it is saved: feedback is given on it.
  id?: string
  feedback?: Verdict | null
  feedbackCitations?: number[]
  withheld?: boolean
}

function answered(message: ChatReply): Pick<Turn, 'answer' | 'citations' | 'id' | 'feedback' | 'feedbackCitations' | 'withheld'> {
  return { answer: message.content, citations: message.citations, id: message.id, feedback: message.feedback ?? null,
    feedbackCitations: message.feedback_citations ?? [], withheld: message.withheld ?? false }
}

// Saved messages back into turns: a question, then the answer to it. A question whose answer
// failed keeps an empty answer.
function turnsFrom(messages: ChatReply[]): Turn[] {
  const turns: Turn[] = []
  for (const message of messages) {
    if (message.role === 'user') turns.push({ question: message.content, answer: '', citations: [] })
    else if (turns.length && !turns[turns.length - 1].answer) {
      turns[turns.length - 1] = { ...turns[turns.length - 1], ...answered(message) }
    } else turns.push({ question: '', ...answered(message) })
  }
  return turns
}

// An answer with its sources as numbered markers where they are cited, as in the module preview: [Sn] in the text
// is citation n. An answer saved before the numbers were kept in the text shows them in a row under it.
function AnswerText({ turn, courseId }: { turn: Turn; courseId: string }) {
  const [open, setOpen] = useState<number | null>(null)
  const inline = /\[S[0-9]+\]/.test(turn.answer)
  const text = turn.answer.replace(/\[S([0-9]+)\]/g, (_, n: string) => turn.citations[Number(n) - 1] ? `[${n}](#source-${n})` : '')
  const components: Components = {
    a: ({ href, children }) => {
      const number = Number((href ?? '').replace(/^#source-/, ''))
      return href?.startsWith('#source-') && turn.citations[number - 1] ? (
        <button type="button" className="citation-marker" aria-label={`Nguồn ${number}`} aria-pressed={open === number}
          onClick={() => {
            if (open !== number && turn.id) markCitationOpened(courseId, turn.id, number)
            setOpen(open === number ? null : number)
          }}>[{number}]</button>
      ) : <span>{children}</span>
    },
  }
  const shown = open ? turn.citations[open - 1] : undefined
  return <>
    <div className="chat-answer"><Markdown {...modelMarkdownProps} components={components}>{text}</Markdown></div>
    {shown && <div className="citation-passage">
      <p className="module-source-place">{sourceLabel(shown.source_ref)}</p>
      {shown.content && <p className="module-source-passage">{shown.content}</p>}
    </div>}
    {!inline && turn.citations.length > 0 && <CitationMarkers label="Nguồn"
      sources={turn.citations.map((c) => ({ chunk_id: c.chunk_id, locator: sourceLabel(c.source_ref), content: c.content ?? '' }))}
      citations={turn.citations.map((c) => c.chunk_id)} />}
  </>
}

// Questions about the course's documents, with the answer appearing as it is written. Opens on
// the conversation used last, so reloading the page does not lose it.
export function CourseChat({ courseId }: { courseId: string }) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  // Until the server says otherwise; a failed load leaves the box, since sending still works then.
  const [canAsk, setCanAsk] = useState(true)
  const sessionId = useRef<string | undefined>(undefined)
  const leaving = useRef<AbortController | null>(null)
  useEffect(() => () => leaving.current?.abort(), [])
  useEffect(() => {
    // Another course is a new mount (key={courseId} on the page), so the state starts fresh.
    const controller = new AbortController()
    getLatestCourseChat(courseId, controller.signal)
      .then((latest) => {
        sessionId.current = latest.session_id ?? undefined
        setTurns(turnsFrom(latest.messages))
        setCanAsk(latest.can_ask)
      })
      .catch((err) => {
        // Sending still works: the next question starts a new conversation.
        if (!controller.signal.aborted) setLoadError(err instanceof Error && !(err instanceof TypeError)
          ? err.message : 'Không tải được cuộc trò chuyện trước.')
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [courseId])
  const {
    register,
    handleSubmit,
    setValue,
    control,
    formState: { errors, isSubmitting: sending },
  } = useForm<CourseChatFormValues>({ resolver: zodResolver(courseChatSchema), defaultValues: { message: '' } })
  const blank = !useWatch({ control, name: 'message' }).trim()

  // On the course page the log scrolls inside its column, so it follows the answer being written,
  // unless the reader has scrolled up to read something earlier.
  const log = useRef<HTMLDivElement>(null)
  const following = useRef(true)
  useEffect(() => {
    const el = log.current
    if (el && following.current) el.scrollTop = el.scrollHeight
  }, [turns])

  const updateLast = (change: (turn: Turn) => Turn) =>
    setTurns((previous) => [...previous.slice(0, -1), change(previous[previous.length - 1])])

  async function send({ message }: CourseChatFormValues) {
    following.current = true
    setTurns((previous) => [...previous, { question: message, answer: '', citations: [] }])
    // Not reset(): it would also end isSubmitting while the answer is still arriving.
    setValue('message', '')
    const controller = new AbortController()
    leaving.current = controller
    try {
      const reply = await streamCourseChat(courseId, message, sessionId.current, {
        session: (id) => { sessionId.current = id },
        delta: (text) => updateLast((turn) => ({ ...turn, answer: turn.answer + text })),
      }, controller.signal)
      updateLast((turn) => ({ ...turn, ...answered(reply) }))
    } catch (err) {
      if (controller.signal.aborted) return
      const detail = err instanceof Error && !(err instanceof TypeError)
        ? err.message
        : 'Không kết nối được máy chủ, vui lòng thử lại.'
      updateLast((turn) => ({ ...turn, error: detail }))
    }
  }

  function startOver() {
    sessionId.current = undefined
    setTurns([])
    setLoadError('')
    // Failing, the next question still opens a new conversation; only a reload would show the old one.
    startNewCourseChat(courseId).then((id) => { if (sessionId.current === undefined) sessionId.current = id }, () => {})
  }

  return <section className="chat-panel" aria-labelledby="course-chat-title">
    <div className="chat-head">
      <h2 id="course-chat-title" className="course-section-title">Hỏi đáp về tài liệu</h2>
      {turns.length > 0 && canAsk && <button type="button" onClick={startOver} disabled={sending}
        className="link-action small-action">Cuộc trò chuyện mới</button>}
    </div>
    {loading && <p className="chat-note">Đang tải cuộc trò chuyện…</p>}
    {loadError && <p className="chat-note">{loadError}</p>}
    <div role="log" aria-label="Hội thoại" className="chat-log" ref={log}
      onScroll={(e) => { const el = e.currentTarget; following.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48 }}>
      {turns.map((turn, index) => {
        const writing = sending && index === turns.length - 1
        return <div key={index} className="chat-turn" aria-busy={writing}>
          {turn.question && <p className="chat-question">{turn.question}</p>}
          {turn.answer && (turn.withheld ? <p className="chat-note">{turn.answer}</p>
            : <AnswerText turn={turn} courseId={courseId} />)}
          {turn.id && !writing && !turn.withheld && <ChatFeedback courseId={courseId} messageId={turn.id}
            citationCount={turn.citations.length} given={turn.feedback ?? null} givenCitations={turn.feedbackCitations ?? []}
            onSaved={(reply) => setTurns((previous) => previous.map((t) => (t.id === reply.id ? { ...t, ...answered(reply) } : t)))} />}
          {writing && !turn.answer && <p className="chat-note">Đang tìm trong tài liệu…</p>}
          {/* Left by a page closed or reloaded before the answer came: without a word it looks like a broken chat. */}
          {!writing && !turn.answer && !turn.error && <p className="chat-note">Câu hỏi này chưa được trả lời. Hãy hỏi lại.</p>}
          {turn.error && <p role="alert" className="danger-text">{turn.error}</p>}
        </div>
      })}
    </div>
    {/* A question here could only be answered "not covered", and the student cannot add a document. */}
    {!canAsk && <p className="chat-note">Giảng viên chưa mở tài liệu nào để hỏi đáp.</p>}
    {/* oxlint-disable-next-line react/refs -- handleSubmit is react-hook-form's submit wrapper, not a ref read during render */}
    {canAsk && <form onSubmit={handleSubmit(send)} noValidate className="chat-form">
      <label htmlFor="course-chat-message" className="chat-label">Câu hỏi của bạn</label>
      <p id="course-chat-ai-note" className="muted small">Câu trả lời do AI viết và có thể sai. Hãy mở nguồn trích dẫn để kiểm tra lại. <a href="/privacy" target="_blank" rel="noreferrer" className="text-accent underline underline-offset-2">Câu hỏi của bạn được gửi đi đâu?</a></p>
      <textarea id="course-chat-message" maxLength={MAX.ChatRequest.message} rows={3} disabled={sending || loading}
        aria-describedby="course-chat-ai-note" {...register('message')} className="ui-input w-full" />
      {errors.message && <p className="danger-text text-sm">{errors.message.message}</p>}
      <button type="submit" disabled={sending || loading || blank}
        className="ui-button primary w-fit">
        {sending ? 'Đang trả lời…' : 'Gửi câu hỏi'}
      </button>
    </form>}
  </section>
}
