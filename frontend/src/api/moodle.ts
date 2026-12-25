import axios from 'axios'
import { api } from './client'
import type { LinkMoodleCourse, LinkRequest, PublishRequest } from './contract'

export interface MoodleCourse {
  id: number
  fullname: string
  shortname: string
}

export interface MoodleSection {
  id: number
  sectionnum: number
  name: string
}

// Courses where the linked Moodle user can currently manage activities.
export async function listMoodleCourses() {
  const { data } = await api.get<MoodleCourse[]>('/courses/moodle/courses')
  return data
}

// unavailable: this environment has no Moodle web service address, so there is nothing to link.
export type MoodleAccountStatus = 'not_linked' | 'linked' | 'pending' | 'rejected' | 'expired' | 'unavailable'

export interface MoodleAccount {
  email: string
  status: MoodleAccountStatus
  message?: string
  confirmation_url?: string
  error?: string
}

export async function requestMoodleLink(email: string) {
  const { data } = await api.post<MoodleAccount>('/moodle/account/link-requests', { email } satisfies LinkRequest)
  return data
}

export async function getMoodleAccount() {
  const { data } = await api.get<MoodleAccount>('/moodle/account')
  return data
}

// Raised on window when the lecturer's Moodle account may have changed: the server refused a Moodle
// action (422) because the link is gone and must be made again (through account linking).
// Whatever shows the account (the "Tài khoản Moodle" section) asks the server again.
export const MOODLE_ACCOUNT_CHANGED_EVENT = 'moodle-account-changed'

export async function noticingRelink<T>(request: Promise<T>): Promise<T> {
  try {
    return await request
  } catch (err) {
    if (axios.isAxiosError(err) && err.response?.status === 422) {
      window.dispatchEvent(new Event(MOODLE_ACCOUNT_CHANGED_EVENT))
    }
    throw err
  }
}

export async function linkMoodleCourse(courseId: string, moodleCourseId: number) {
  const { data } = await noticingRelink(
    api.post<{ moodle_course_id: number }>(`/courses/${courseId}/link-moodle`, { moodle_course_id: moodleCourseId } satisfies LinkMoodleCourse),
  )
  return data
}

export async function unlinkMoodleCourse(courseId: string) {
  await api.delete(`/courses/${courseId}/link-moodle`)
}

export async function getMoodleSections(courseId: string) {
  const { data } = await api.get<MoodleSection[]>(`/courses/${courseId}/moodle-sections`)
  return data
}

export interface MediaMoodlePublication {
  moodle_course_id: number | null
  moodle: { course_id: number; cmid: number } | null
}

export interface PublishToMoodleResult {
  moodle_course_id: number
  book_cmid: number
  practice_cmid?: number
  quiz_cmid?: number
}

export async function publishToMoodle(moduleId: string, sectionId: number | null, republish = false) {
  const { data } = await noticingRelink(
    api.post<PublishToMoodleResult>(`/modules/${moduleId}/publish-to-moodle`, { section_id: sectionId, republish } satisfies PublishRequest),
  )
  return data
}

// Writes the lesson over the Book published last; the Practice and the Quiz on Moodle are left alone.
export async function updateOnMoodle(moduleId: string) {
  await noticingRelink(api.post(`/modules/${moduleId}/update-on-moodle`))
}

export async function unlinkMoodleAccount() {
  await api.delete('/moodle/account')
}
