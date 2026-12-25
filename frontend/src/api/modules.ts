import { api } from './client'
import type { ChatRequest, ComponentUpdate, ContentReview, ModulesGenerateRequest, QuestionUpdate } from './contract'

export interface ModuleSummary {
  is_control: boolean
  id: string
  title: string
  learning_objective: string | null
  bloom_level: string | null
  component_count: number
}

export interface QuestionInfo {
  id: string
  // Order inside its quiz or practice; explanations are matched to questions by it.
  position: number
  stem: string
  choices: { options: string[] }
  answer_key: string
  explanation: string | null
}

export interface ExampleItem {
  context: string
  analysis: string
}

export interface ExplanationItem {
  component: 'quiz' | 'practice'
  position: number
  reasoning: string
  explanation_text: string
}

export interface QuestionCheck {
  target?: string
  passed?: boolean
  // false when only the wording failed: the module still exports, so the flag is advice.
  blocking?: boolean
  fail_reason?: string | null
}

export interface ModuleComponentInfo {
  id: string
  type: 'content' | 'slides' | 'example' | 'quiz' | 'practice' | 'explanation'
  content: Record<string, unknown>
  // Moved on by every save; a save names the one it was made from and is refused (409) when it is stale.
  version: number
  questions: QuestionInfo[]
}

export interface ModuleDetail {
  is_control: boolean
  id: string
  title: string
  learning_objective: string | null
  bloom_level: string | null
  sub_objectives?: string[] | null
  generation_models?: { requested_alias: string; served_model: string }[] | null
  course_id: string
  moodle_course_id: number | null
  // Set once the module has gone to Moodle: publishing again adds a second copy there.
  moodle_published_at?: string | null
  // The Book published last is in the linked Moodle course, so the lesson can be written over it.
  moodle_updatable?: boolean
  components: ModuleComponentInfo[]
  chat_edit_count?: number
  // Why exports stay blocked until the lecturer checks the content against its sources; null when they are not.
  content_review?: string | null
  claim_citations?: {
    claim: string
    source_id?: string | null
    start?: number | null
    end?: number | null
    marker_start?: number | null
    marker_end?: number | null
    locator: string
    chunk_content: string | null
    resolution: 'resolved' | 'missing' | 'ambiguous'
  }[] | null
}

export async function listModules(documentId: string) {
  const { data } = await api.get<ModuleSummary[]>('/modules', { params: { document_id: documentId } })
  return data
}

// modelAlias bỏ trống thì KHÔNG gửi khóa model_alias, để backend tự lấy mặc định của giảng
// viên rồi tới cấu hình hệ thống. Gửi null tường minh cũng được, nhưng bỏ hẳn giữ đúng
// nghĩa "chưa chọn gì" và không phụ thuộc vào việc backend coi null với vắng mặt là một.
function modelBody(modelAlias?: string | null) {
  return modelAlias ? { model_alias: modelAlias } : {}
}

// A concept the planner found in a document, which a module can be built on.
export interface ModuleConcept {
  name: string
  summary: string
}

// Most important first. The first call for a document and language waits for the planner.
export async function listModuleConcepts(documentId: string, outputLanguage: "vi" | "en") {
  const { data } = await api.get<ModuleConcept[]>('/modules/concepts', {
    params: { document_id: documentId, output_language: outputLanguage },
  })
  return data
}

// Without a concept the worker builds the module on the planner's first, as before the lecturer could pick.
export async function generateModule(documentId: string, modelAlias?: string | null, outputLanguage: "vi" | "en" = "vi", customInstructions = "", concept?: ModuleConcept | null) {
  const { data } = await api.post('/modules/generate', { ...modelBody(modelAlias), output_language: outputLanguage, ...(customInstructions.trim() ? { custom_instructions: customInstructions.trim() } : {}), ...(concept ? { concept } : {}) } satisfies ModulesGenerateRequest, {
    params: { document_id: documentId },
  })
  return data as { job_id: string; status: string }
}

export async function getModule(moduleId: string) {
  const { data } = await api.get<ModuleDetail>(`/modules/${moduleId}`)
  return data
}

// Cũng xóa bản đối chứng không RAG đi cặp (nếu có); Book/Quiz đã đẩy lên Moodle thì giữ nguyên.
export async function deleteModule(moduleId: string) {
  const { data } = await api.delete<{ status: string; deleted_module_ids: string[] }>(`/modules/${moduleId}`)
  return data
}

export async function updateModuleTitle(moduleId: string, title: string) {
  const { data } = await api.patch(`/modules/${moduleId}`, null, { params: { title } })
  return data
}

// The lecturer checked the content against its sources and keeps it as it is.
export async function confirmContentReview(moduleId: string, version: number) {
  const { data } = await api.post(`/modules/${moduleId}/content-review`, { version } satisfies ContentReview)
  return data as { id: string; content: Record<string, unknown>; version: number }
}

export async function updateComponentContent(
  moduleId: string,
  componentId: string,
  content: Record<string, unknown>,
  version: number,
) {
  const { data } = await api.patch(`/modules/${moduleId}/components/${componentId}`, { content, version } satisfies ComponentUpdate)
  return data as { id: string; content: Record<string, unknown>; version: number }
}

export async function updateQuestion(
  moduleId: string,
  questionId: string,
  question: { stem: string; choices: string[]; answer_key: number; explanation: string },
  version: number,
) {
  const { data } = await api.patch(`/modules/${moduleId}/questions/${questionId}`, { ...question, version } satisfies QuestionUpdate)
  return data as Omit<QuestionInfo, 'position'> & { version: number }
}

export interface ModuleChatMessage {
  id: string
  role: string
  content: string
}

export interface LatestModuleChat {
  session_id: string | null
  messages: ModuleChatMessage[]
}

export async function getLatestModuleChat(moduleId: string, signal?: AbortSignal) {
  const { data } = await api.get<LatestModuleChat>(`/modules/${moduleId}/chat-edit/latest`, { signal })
  return data
}

export async function startNewModuleChat(moduleId: string) {
  const { data } = await api.post<{ session_id: string }>(`/modules/${moduleId}/chat-edit/sessions`)
  return data.session_id
}

export async function chatEditModule(moduleId: string, message: string, sessionId?: string) {
  const { data } = await api.post<{ session_id: string; reply: string; applied: boolean; edit_count: number }>(
    `/modules/${moduleId}/chat-edit`, { message, session_id: sessionId } satisfies ChatRequest,
  )
  return data
}

export interface EvidenceReview {
  complete: boolean
  source_count: number
  items: {
    name: string
    text: string
    context: string
    reason: string
    ok: boolean
    source: { label: string; number: number; text: string } | null
  }[]
}

export async function reviewModule(module: ModuleDetail) {
  const versions = Object.fromEntries(module.components.map(c => [c.id, c.version]))
  const { data } = await api.post<EvidenceReview>(`/modules/${module.id}/review`, versions)
  return data
}
