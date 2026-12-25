import { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as adminApi from '../../../api/admin'
import { api } from '../../../api/client'
import * as flashcardsApi from '../../../api/flashcards'
import { retryJob } from '../../../api/jobs'
import * as learnApi from '../../../api/learn'
import { listModels, setDefaultModel } from '../../../api/models'
import { chatEditModule, deleteModule, generateModule, getLatestModuleChat, startNewModuleChat } from '../../../api/modules'
import { linkMoodleCourse, MOODLE_ACCOUNT_CHANGED_EVENT, publishToMoodle, updateOnMoodle } from '../../../api/moodle'
import * as reviewApi from '../../../api/reviewSets'
import * as studiesApi from '../../../api/studies'
import * as videosApi from '../../../api/videos'

function failure(status: number) {
  const config = { headers: {} } as InternalAxiosRequestConfig
  const response = { status, statusText: '', data: { detail: 'x' }, headers: {}, config } as AxiosResponse
  return new AxiosError('failed', 'ERR_BAD_REQUEST', config, null, response)
}

function listen() {
  const heard = vi.fn()
  window.addEventListener(MOODLE_ACCOUNT_CHANGED_EVENT, heard)
  return { heard, stop: () => window.removeEventListener(MOODLE_ACCOUNT_CHANGED_EVENT, heard) }
}

describe('API wrappers and endpoints', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('dispatches review set reads, generation, versioned edits, publishing and deletion', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValueOnce({ data: null }).mockResolvedValueOnce({ data: { id: 'r1' } })
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { id: 'r1' } })
    const put = vi.spyOn(api, 'put').mockResolvedValue({ data: { draft_version: 5 } })
    const remove = vi.spyOn(api, 'delete').mockResolvedValue({ data: { deleted: true } })

    expect(await reviewApi.getModuleReviewSet('m1')).toBeNull()
    expect(await reviewApi.getReviewSet('r1')).toEqual({ id: 'r1' })
    await reviewApi.generateReviewSet('m1')
    expect(await reviewApi.saveReviewQuestions('r1', 4, [])).toEqual({ draft_version: 5 })
    await reviewApi.publishReviewSet('r1', true)
    await reviewApi.publishReviewSet('r1', false)
    expect(await reviewApi.deleteReviewSet('r1')).toEqual({ deleted: true })

    expect(get.mock.calls).toEqual([['/modules/m1/review-set'], ['/review-sets/r1']])
    expect(post.mock.calls).toEqual([['/modules/m1/review-set'], ['/review-sets/r1/publish'], ['/review-sets/r1/unpublish']])
    expect(put).toHaveBeenCalledWith('/review-sets/r1/questions', { draft_version: 4, questions: [] })
    expect(remove).toHaveBeenCalledWith('/review-sets/r1')
  })

  it('dispatches admin, studies, flashcards, videos, models, jobs, and learn requests', async () => {
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({ data: { items: [], emails: [], upload: { method: 'PUT', url: '/u', fields: {} } }, status: 200 })
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({ data: { retried: [], skipped: [], reasons: {}, file_id: 'f1', upload: { method: 'PUT', url: '/u', fields: {} } }, status: 201 })
    const putSpy = vi.spyOn(api, 'put').mockResolvedValue({ data: {} })
    const delSpy = vi.spyOn(api, 'delete').mockResolvedValue({ data: {} })

    await adminApi.getAdminCounts()
    await adminApi.listUsers(false)
    await adminApi.setUserActive('u1', true)
    await adminApi.listFailedJobs(['video_render', 'module_generation'])
    await adminApi.retryFailedJobs(['j1'])
    await adminApi.createUser('An', 'an@example.com', 'pw')
    await adminApi.resetUserPassword('u1', 'pw2')
    await adminApi.unlinkUserMoodleAccount('u1')
    await adminApi.eraseUser('u1')
    await adminApi.listUserCourses('u1')
    await adminApi.transferCourse('c1', 'u2', true)

    await flashcardsApi.generateFlashcards('d1', { focus: '  Heap  ', outputLanguage: 'vi', modelAlias: 'fast' })
    await flashcardsApi.listFlashcardSets('c1')
    await flashcardsApi.getFlashcardSet('fs1')
    await flashcardsApi.saveFlashcards('fs1', 2, [])
    await flashcardsApi.reviseFlashcardSet('fs1', 2, 'rút gọn')
    await flashcardsApi.publishFlashcardSet('fs1', false)
    await flashcardsApi.deleteFlashcardSet('fs1')

    await videosApi.getMediaModels()
    await videosApi.generateVideo('d1', { focus: ' ', outputLanguage: 'en', voiceAlias: 'v1', imageAlias: 'img1' })
    await videosApi.listVideos('c1')
    await videosApi.getVideo('v1')
    await videosApi.saveVideoScenes('v1', 1, [])
    await videosApi.reviseVideo('v1', 1, 'thêm ví dụ')
    await videosApi.drawIllustrations('v1', [0, 2])
    await videosApi.renderVideo('v1', false)
    await videosApi.publishVideo('v1', true)
    await videosApi.unpublishVideo('v1')
    await videosApi.deleteVideo('v1')
    await videosApi.getVideoFile('v1')
    await videosApi.videoFileBlob('/videos/v1/blob')
    await videosApi.getScenePreview('v1', 1, 'v2')

    expect(await studiesApi.addPair('s1', 'm1', false, false)).toBe('added')
    postSpy.mockResolvedValueOnce({ data: {}, status: 202 })
    expect(await studiesApi.addPair('s1', 'm2', false, true)).toBe('generating')
    await studiesApi.downloadLecturerForm('s1', 'm1', 'author')
    await studiesApi.addAuthoredModule('s1', { mode: 'author', pair_id: 'm1', content: {} })
    await studiesApi.listPairCandidates('s1')
    await studiesApi.setRaters('s1', ['a@b.com'], { 'a@b.com': ['p1'] })
    await studiesApi.myStudies()
    await studiesApi.getStudyResults('s1')
    await studiesApi.downloadStudyFile('s1', 'items.csv')
    await studiesApi.getStudyItems('s1')
    await studiesApi.removeStudyItem('s1', 'i1')
    await studiesApi.listStudyFiles('s1')
    await studiesApi.deleteStudyFile('s1', 'f1')
    await studiesApi.setItemReference('s1', 'i1', 'f1')
    await studiesApi.uploadStudyFile('s1', new File(['x'], 'ref.pdf'))

    await retryJob('j9')
    await listModels()
    await setDefaultModel('fast')
    await learnApi.listLearnItems('c1')
    await learnApi.getLearnFlashcardSet('fs1')
    await learnApi.getLearnVideo('v1')
    await learnApi.getLearnReviewSet('rs1')
    await learnApi.answerLearnReviewQuestion('rs1', 'q1', 0)

    expect(getSpy).toHaveBeenCalledWith('/learn/review-sets/rs1')
    expect(postSpy).toHaveBeenCalledWith('/learn/review-sets/rs1/answers', { question_id: 'q1', choice: 0 })

    expect(getSpy).toHaveBeenCalledWith('/admin/jobs/failed', { params: expect.any(URLSearchParams) })
    expect(postSpy).toHaveBeenCalledWith('/flashcard-sets', { output_language: 'vi', focus: 'Heap', model_alias: 'fast' }, { params: { document_id: 'd1' } })
    expect(postSpy).toHaveBeenCalledWith('/videos', { output_language: 'en', voice_alias: 'v1', image_alias: 'img1' }, { params: { document_id: 'd1' } })
    expect(putSpy).toHaveBeenCalledWith('/models/default', { alias: 'fast' })
    expect(delSpy).toHaveBeenCalledWith('/videos/v1')
  })

  it('sends the selected output language for whole documents', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
    await generateModule('doc', null, 'en')
    expect(post).toHaveBeenLastCalledWith('/modules/generate', { output_language: 'en' }, { params: { document_id: 'doc' } })
    await generateModule('doc')
    expect(post).toHaveBeenLastCalledWith('/modules/generate', { output_language: 'vi' }, { params: { document_id: 'doc' } })
  })

  it('sends trimmed guidance with the selected language for documents', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: {} })
    await generateModule('doc', null, 'en', '  Explain IDS  ')
    expect(post).toHaveBeenLastCalledWith('/modules/generate', { output_language: 'en', custom_instructions: 'Explain IDS' }, { params: { document_id: 'doc' } })
  })

  it('deletes a module by id and loads or resets module chat-edit sessions', async () => {
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ data: { status: 'deleted', deleted_module_ids: ['m'] } })
    const get = vi.spyOn(api, 'get').mockResolvedValue({ data: { session_id: 's1', messages: [] } })
    const post = vi.spyOn(api, 'post').mockResolvedValue({ data: { session_id: 's2', reply: 'ok', applied: false, edit_count: 0 } })
    await deleteModule('m')
    expect(del).toHaveBeenCalledWith('/modules/m')
    await getLatestModuleChat('m')
    expect(get).toHaveBeenCalledWith('/modules/m/chat-edit/latest', { signal: undefined })
    expect(await startNewModuleChat('m')).toBe('s2')
    expect(post).toHaveBeenCalledWith('/modules/m/chat-edit/sessions')
    await chatEditModule('m', 'rút gọn', 's2')
    expect(post).toHaveBeenLastCalledWith('/modules/m/chat-edit', { message: 'rút gọn', session_id: 's2' })
  })

  it.each([
    ['publishing', () => publishToMoodle('m', 0)],
    ['updating the book', () => updateOnMoodle('m')],
    ['linking a course', () => linkMoodleCourse('c', 6)],
  ])('a 422 answer to %s says the Moodle account may have changed, and the error still reaches the caller', async (_name, send) => {
    vi.spyOn(api, 'post').mockRejectedValue(failure(422))
    const { heard, stop } = listen()

    await expect(send()).rejects.toBeInstanceOf(AxiosError)

    expect(heard).toHaveBeenCalledOnce()
    stop()
  })

  it('other failures and successes of Moodle calls leave the account alone', async () => {
    const { heard, stop } = listen()
    vi.spyOn(api, 'post').mockRejectedValueOnce(failure(502)).mockResolvedValueOnce({ data: { moodle_course_id: 6 } })

    await expect(publishToMoodle('m', 0)).rejects.toBeInstanceOf(AxiosError)
    await linkMoodleCourse('c', 6)

    expect(heard).not.toHaveBeenCalled()
    stop()
  })
})
