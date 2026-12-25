import { api } from './client'
import type { CourseCreate } from './contract'

export interface Course {
  id: string
  name: string
  created_at: string
  moodle_course_id: number | null
  is_owner?: boolean
}

export interface ClassResultStats {
  students: number
  wrong: number
  top_wrong: { text: string; count: number } | null
}

interface MasteryStats {
  students: number
  mastered: number
}

export interface ClassResultConcept {
  target: string
  weak: boolean
  quiz: { stem: string; stats: ClassResultStats | null } | null
  review: {
    finished: MasteryStats | null
    recovered: MasteryStats | null
    questions: { id: string; stem: string; weak: boolean; stats: ClassResultStats | null }[]
  } | null
}

export interface ClassResults {
  min_students: number
  modules: {
    id: string
    title: string
    document: { id: string; filename: string }
    has_review_set: boolean
    weak_count: number
    concepts: ClassResultConcept[]
  }[]
}

export async function getClassResults(courseId: string, signal?: AbortSignal) {
  const { data } = await api.get<ClassResults>(`/courses/${courseId}/class-results`, { signal })
  return data
}

export async function listCourses() {
  const { data } = await api.get<Course[]>('/courses')
  return data
}

export async function createCourse(name: string) {
  const { data } = await api.post<Course>('/courses', { name } satisfies CourseCreate)
  return data
}

export async function renameCourse(courseId: string, name: string) {
  const { data } = await api.patch<Course>(`/courses/${courseId}`, { name } satisfies CourseCreate)
  return data
}

export async function deleteCourse(courseId: string) {
  await api.delete(`/courses/${courseId}`)
}
