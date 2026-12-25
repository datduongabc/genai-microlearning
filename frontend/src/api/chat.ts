import { fetchWithAuth } from './client'
import type { ChatRequest, OpenedRequest } from './contract'

export interface ChatCitation {
  chunk_id: string
  source_ref: string
  // The passage; absent on answers saved before it was kept.
  content?: string
}

export type ChatFeedback = 'helpful' | 'not_right' | 'wrong_citation'

export interface ChatReply {
  id: string
  role: string
  content: string
  citations: ChatCitation[]
  // The reader's own verdict, and the numbers of the citations they flagged as wrong.
  feedback?: ChatFeedback | null
  feedback_citations?: number[]
  // True when a document the answer cites was closed or deleted since: `content` then only says so.
  withheld?: boolean
}

type ChatEvent =
  | { name: 'session'; data: { session_id: string } }
  | { name: 'delta'; data: { text: string } }
  | { name: 'done'; data: ChatReply }
  | { name: 'error'; data: { detail: string } }

const STREAM_BROKE = 'Mất kết nối trước khi có đủ câu trả lời, vui lòng thử lại.'

// Splits the text received so far into finished events, and returns what is left for the
// next piece. A line starting with ":" is the server's heartbeat.
export function parseChatEvents(buffer: string): { events: ChatEvent[]; rest: string } {
  const blocks = buffer.replace(/\r\n/g, '\n').split('\n\n')
  const rest = blocks.pop() ?? ''
  const events: ChatEvent[] = []
  for (const block of blocks) {
    const lines = block.split('\n')
    const name = lines.find((line) => line.startsWith('event: '))?.slice(7)
    const data = lines.find((line) => line.startsWith('data: '))?.slice(6)
    if (!name || !data) continue
    let parsed: unknown
    // A garbled frame (a proxy cutting the stream mid-line) is a broken answer, not a SyntaxError to show.
    try { parsed = JSON.parse(data) } catch { throw new Error(STREAM_BROKE) }
    events.push({ name, data: parsed } as ChatEvent)
  }
  return { events, rest }
}

// The server's own message first: a 429 is also the learner's daily limit, which says to come back
// tomorrow. The rate limiter's 429 carries no `detail`, so it gets the general wording.
async function refusalMessage(response: Response): Promise<string> {
  const body = await response.json().catch(() => null) as { detail?: unknown } | null
  if (typeof body?.detail === 'string' && body.detail) return body.detail
  if (response.status === 429) return 'Bạn thao tác quá nhanh, vui lòng đợi một chút rồi thử lại.'
  if (response.status === 503) return 'Hệ thống đang bận, vui lòng thử lại sau ít phút.'
  return 'Không gửi được câu hỏi, vui lòng thử lại.'
}

// Resolves with the saved reply. Rejects with a message to show when the question was refused,
// the answer failed, or the connection ended before the answer did.
export async function streamCourseChat(
  courseId: string,
  message: string,
  sessionId: string | undefined,
  on: { session: (id: string) => void; delta: (text: string) => void },
  signal?: AbortSignal,
): Promise<ChatReply> {
  const response = await fetchWithAuth(`/courses/${courseId}/chat/stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, session_id: sessionId } satisfies ChatRequest),
    signal,
  })
  if (!response.ok) throw new Error(await refusalMessage(response))
  if (!response.body) throw new Error(STREAM_BROKE)

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) throw new Error(STREAM_BROKE)
    const { events, rest } = parseChatEvents(buffer + value)
    buffer = rest
    for (const event of events) {
      if (event.name === 'session') on.session(event.data.session_id)
      else if (event.name === 'delta') on.delta(event.data.text)
      else if (event.name === 'done') return event.data
      else throw new Error(event.data.detail)
    }
  }
}

interface LatestCourseChat {
  session_id: string | null
  messages: ChatReply[]
  // False while no document is open to this reader: a learner sees only those the lecturer opened.
  can_ask: boolean
}

// An empty conversation on the server, so a reload brings it back instead of the one it replaced.
export async function startNewCourseChat(courseId: string): Promise<string> {
  const response = await fetchWithAuth(`/courses/${courseId}/chat/sessions`, { method: 'POST' })
  if (!response.ok) throw new Error('Không mở được cuộc trò chuyện mới.')
  return (await response.json()).session_id
}

// The course chat used most recently, so a reload carries on with it.
export async function getLatestCourseChat(courseId: string, signal?: AbortSignal): Promise<LatestCourseChat> {
  const response = await fetchWithAuth(`/courses/${courseId}/chat/latest`, { signal })
  if (!response.ok) throw new Error('Không tải được cuộc trò chuyện trước.')
  return response.json()
}

// The reader's verdict on an answer; null takes it back. The lecturers of the course see it with the question,
// without the reader's name.
export async function giveChatFeedback(
  courseId: string, messageId: string,
  body: { feedback: ChatFeedback | null; note?: string; citations?: number[] },
): Promise<ChatReply> {
  const response = await fetchWithAuth(`/courses/${courseId}/chat/messages/${messageId}/feedback`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!response.ok) throw new Error(await refusalMessage(response))
  return response.json()
}

// That the reader opened a citation: a quiet signal about the answer. Best effort, never shown.
export function markCitationOpened(courseId: string, messageId: string, citation: number): void {
  fetchWithAuth(`/courses/${courseId}/chat/messages/${messageId}/opened`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ citation } satisfies OpenedRequest),
  }).catch(() => {})
}

export interface ChatFeedbackItem {
  message_id: string
  answered_at: string
  question: string | null
  answer: string
  citations: { chunk_id: string; source_ref: string }[]
  feedback: ChatFeedback
  note: string | null
  flagged_citations: number[]
  feedback_at: string
}

// The answers of this course that readers gave feedback on, newest first, for its lecturers.
export async function listChatFeedback(courseId: string): Promise<ChatFeedbackItem[]> {
  const response = await fetchWithAuth(`/courses/${courseId}/chat/feedback`, {})
  if (!response.ok) throw new Error('Không tải được phản hồi về chat.')
  return response.json()
}
