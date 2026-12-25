import type { CaptionCue } from '../lib/captions'
import { api } from './client'
import type { AnswerRequest } from './contract'

interface LearnDocument {
  id: string
  filename: string
}

export interface LearnFlashcardSetItem {
  id: string
  focus: string | null
  card_count: number
  published_at: string
  document: LearnDocument
}

export interface LearnVideoItem {
  id: string
  focus: string | null
  duration_seconds: number | null
  published_at: string
  document: LearnDocument
}

export interface LearnItems {
  review_sets: LearnReviewSetItem[]
  flashcard_sets: LearnFlashcardSetItem[]
  videos: LearnVideoItem[]
}

export interface LearnReviewSetItem {
  id: string
  module_title: string
  question_count: number
  answered_count: number
  needs_review_count: number
  published_at: string
  document: LearnDocument
}

export interface LearnReviewQuestion {
  id: string
  stem: string
  choices: string[]
  answer: {
    choice: number
    correct: boolean
    correct_index: number
    explanation: string
  } | null
}

export interface LearnReviewConcept {
  target: string
  state: 'open' | 'needs_review' | 'mastered'
  quiz: 'right' | 'wrong' | null
  questions: LearnReviewQuestion[]
  sources: string[]
  cards: { set_id: string; front: string; back: string }[]
}

export interface LearnReviewSet {
  id: string
  course_id: string
  module_title: string
  concepts: LearnReviewConcept[]
}

export async function getLearnReviewSet(id: string) {
  const { data } = await api.get<LearnReviewSet>(`/learn/review-sets/${id}`)
  return data
}

export async function answerLearnReviewQuestion(id: string, questionId: string, choice: number) {
  const { data } = await api.post<{ question: LearnReviewQuestion; concept: LearnReviewConcept }>(
    `/learn/review-sets/${id}/answers`, { question_id: questionId, choice } satisfies AnswerRequest,
  )
  return data
}

// What a learner sees of a card: no review flag, no author, and a source is only its label.
export interface LearnCard {
  front: string
  back: string
  sources: string[]
}

export interface LearnFlashcardSet {
  id: string
  course_id: string
  focus: string | null
  cards: LearnCard[]
}

export async function listLearnItems(courseId: string) {
  const { data } = await api.get<LearnItems>(`/learn/courses/${courseId}/items`)
  return data
}

export async function getLearnFlashcardSet(id: string) {
  const { data } = await api.get<LearnFlashcardSet>(`/learn/flashcard-sets/${id}`)
  return data
}

export interface LearnVideoScene {
  title: string
  start_seconds: number
  sources: string[]
}

// file_url is a short-lived S3 link, or without S3 an API path that needs the token (see videoFileBlob).
export interface LearnVideo {
  id: string
  course_id: string
  title: string | null
  duration_seconds: number | null
  // The render the scenes and the file belong to; a new link can come with a newer one.
  rendered_version: number
  file_url: string
  via_api: boolean
  // The file every scene's sources are in, named once; a scene's sources say only where in it.
  source_document: string | null
  scenes: LearnVideoScene[]
  language: string
  captions: CaptionCue[]
}

export async function getLearnVideo(id: string) {
  const { data } = await api.get<LearnVideo>(`/learn/videos/${id}`)
  return data
}
