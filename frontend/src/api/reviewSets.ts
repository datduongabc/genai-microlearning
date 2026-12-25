import { api } from './client'
import type { QuestionsRequest } from './contract'

export interface ReviewQuestionEdit {
  id: string | null
  target: string
  stem: string
  choices: string[]
  correct_index: number
  explanation: string
}

export interface ReviewQuestion extends Omit<ReviewQuestionEdit, 'target' | 'id'> {
  id: string
  author: 'model' | 'lecturer'
  flag: string | null
  blocking: boolean
  sources: { chunk_id: string; locator: string; content: string }[]
}

export interface ReviewSetDetail {
  id: string
  course_id: string
  module_id: string
  module_title: string
  status: 'generating' | 'draft' | 'failed'
  error: string | null
  model_alias: string
  draft_version: number
  published_at: string | null
  created_at: string
  blocking_count: number
  concepts: { target: string; questions: ReviewQuestion[] }[]
}

export { MAX_REVIEW_QUESTIONS_PER_CONCEPT } from './contract'

export async function getModuleReviewSet(moduleId: string) {
  const { data } = await api.get<ReviewSetDetail | null>(`/modules/${moduleId}/review-set`)
  return data
}

export async function generateReviewSet(moduleId: string) {
  const { data } = await api.post<ReviewSetDetail>(`/modules/${moduleId}/review-set`)
  return data
}

export async function getReviewSet(id: string) {
  const { data } = await api.get<ReviewSetDetail>(`/review-sets/${id}`)
  return data
}

export async function saveReviewQuestions(id: string, draftVersion: number, questions: ReviewQuestionEdit[]) {
  const { data } = await api.put<ReviewSetDetail>(`/review-sets/${id}/questions`, { draft_version: draftVersion, questions } satisfies QuestionsRequest)
  return data
}

export async function publishReviewSet(id: string, published: boolean) {
  const { data } = await api.post<ReviewSetDetail>(`/review-sets/${id}/${published ? 'publish' : 'unpublish'}`)
  return data
}

export async function deleteReviewSet(id: string) {
  const { data } = await api.delete<{ deleted: true }>(`/review-sets/${id}`)
  return data
}
