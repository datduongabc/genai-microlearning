import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../api'
import type { VideoDetail } from '../../api'

vi.mock('../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api')>()
  return Object.fromEntries(
    Object.entries(actual).map(([name, value]) => [
      name,
      typeof value === 'function' && !['apiErrorMessage', 'api'].includes(name) ? vi.fn() : value,
    ]),
  )
})

const video = {
  moodle: null, moodle_course_id: null,
  id: 'video-1', course_id: 'course-1', document_id: 'doc-1', focus: 'FCFS', output_language: 'vi',
  model_alias: 'gemini-flash', voice_alias: 'voice-heygen', image_alias: 'image-nano-banana', status: 'draft',
  scene_count: 1, draft_version: 1, rendered_version: null, duration_seconds: null, error: null,
  published_at: null, created_at: '2026-11-12T00:00:00Z', estimated_seconds: 60, max_seconds: 480,
  render_problems: [], render_warnings: [], confirm_render: [], confirm_give: [], job: null, cost: null, captions: [],
  scenes: [{
    kind: 'summary', title: 'Cảnh 1', bullets: ['Ý một'], bullet_citations: [[]], formula: null, code: null,
    table: null, diagram: null, image_prompt: null, narration: 'Câu một.', narration_citations: [[]], citations: [],
    author: 'model', flags: [], has_image: false, image_outdated: false, needs_image: false, sources: [],
  }],
} as VideoDetail

beforeEach(() => {
  localStorage.setItem('auth', JSON.stringify({
    token: 't', refreshToken: 'r', user: { id: 'u1', email: 'lan@x.edu', name: 'Lan', can_author: true, is_admin: false },
  }))
  URL.createObjectURL = vi.fn(() => 'blob:preview')
  URL.revokeObjectURL = vi.fn()
  vi.mocked(api.getVideo).mockResolvedValue(video)
  vi.mocked(api.getScenePreview).mockResolvedValue({ image: new Blob(['png'], { type: 'image/png' }), problem: null })
  vi.mocked(api.getMediaModels).mockResolvedValue({ voices: [], images: [], default_voice: '', default_image: '' })
})

afterEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
  vi.resetModules()
})

describe('App', () => {
  // The editors' leave guard (useBlocker) throws outside a data router, so this fails if App goes
  // back to <BrowserRouter>. The router is built when the module loads, hence the late import.
  it('serves the video editor on the data router the leave guard needs', async () => {
    window.history.pushState(null, '', '/videos/video-1')
    const { default: App } = await import('../../App')

    render(<App />)

    expect(await screen.findByRole('button', { name: 'Sửa cảnh 1' })).toBeInTheDocument()
  })

  // A data router catches render errors in its own default screen; this fails if the route errors
  // stop reaching ErrorBoundary and its reload wording.
  it('shows the reload screen when a page fails to render', async () => {
    vi.doMock('../../pages/CoursesPage', () => ({
      CoursesPage: () => {
        throw new TypeError('Failed to fetch dynamically imported module: /assets/x.js')
      },
    }))
    vi.spyOn(console, 'error').mockImplementation(() => {})
    window.history.pushState(null, '', '/courses')
    const { default: App } = await import('../../App')

    render(<App />)

    expect(await screen.findByText('Đã có phiên bản mới, tải lại trang.')).toBeInTheDocument()
    vi.doUnmock('../../pages/CoursesPage')
  })

  it('redirects a learner away from class results', async () => {
    localStorage.setItem('auth', JSON.stringify({
      token: 't', user: { id: 's1', email: 'sv@x.edu', name: 'SV', can_author: false, is_admin: false },
    }))
    vi.doMock('../../pages/LearnerChatPage', () => ({ LearnerChatPage: () => <p>Học cùng trợ lý</p> }))
    window.history.pushState(null, '', '/courses/course-1/results')
    const { default: App } = await import('../../App')

    try {
      render(<App />)
      expect(await screen.findByText('Học cùng trợ lý')).toBeInTheDocument()
      expect(window.location.pathname).toBe('/learn')
      expect(screen.queryByRole('heading', { name: 'Kết quả lớp' })).not.toBeInTheDocument()
    } finally {
      vi.doUnmock('../../pages/LearnerChatPage')
    }
  })

  it('prefetches off-route chunks strictly by role and never on /login even with an active session (C14)', async () => {
    vi.useFakeTimers()
    const adminLoaded = vi.fn()
    const coursesLoaded = vi.fn()
    const classResultsLoaded = vi.fn()
    const learnFlashcardsLoaded = vi.fn()
    const learnReviewLoaded = vi.fn()
    const installMocks = () => {
      vi.resetModules()
      vi.doMock('../../pages/AdminPage', () => { adminLoaded(); return { AdminPage: () => <p>Admin</p> } })
      vi.doMock('../../pages/CoursesPage', () => { coursesLoaded(); return { CoursesPage: () => <p>Courses</p> } })
      vi.doMock('../../pages/ClassResultsPage', () => { classResultsLoaded(); return { ClassResultsPage: () => <p>Kết quả lớp</p> } })
      vi.doMock('../../pages/LearnFlashcardsPage', () => { learnFlashcardsLoaded(); return { LearnFlashcardsPage: () => <p>LearnFC</p> } })
      vi.doMock('../../pages/LearnReviewPage', () => { learnReviewLoaded(); return { LearnReviewPage: () => <p>LearnReview</p> } })
      vi.doMock('../../pages/StudiesPage', () => ({ StudiesPage: () => <p>Studies</p>, BlindRatingPage: () => <p>Blind</p> }))
      vi.doMock('../../pages/LearnerChatPage', () => ({ LearnerChatPage: () => <p>Learn</p> }))
    }
    vi.mocked(api.getAuthOptions).mockResolvedValue({ self_registration: false, chat_retention_days: 0 })
    try {
      // Unauthenticated on /login: nothing prefetched.
      installMocks()
      localStorage.clear()
      window.history.pushState(null, '', '/login')
      const { default: AppUnauth } = await import('../../App')
      const unauthView = render(<AppUnauth />)
      await act(async () => { await Promise.resolve() })
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(adminLoaded).not.toHaveBeenCalled()
      expect(coursesLoaded).not.toHaveBeenCalled()
      expect(classResultsLoaded).not.toHaveBeenCalled()
      expect(learnFlashcardsLoaded).not.toHaveBeenCalled()
      expect(learnReviewLoaded).not.toHaveBeenCalled()
      unauthView.unmount()

      // Signed-in lecturer on /login (e.g., pressed Back right after login): still no prefetch.
      installMocks()
      localStorage.setItem('auth', JSON.stringify({
        token: 't', refreshToken: 'r', user: { id: 'u1', email: 'lan@x.edu', name: 'Lan', can_author: true, is_admin: true },
      }))
      window.history.pushState(null, '', '/login')
      const { default: AppSignedInLogin } = await import('../../App')
      const signedInLoginView = render(<AppSignedInLogin />)
      await act(async () => { await Promise.resolve() })
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(adminLoaded).not.toHaveBeenCalled()
      expect(coursesLoaded).not.toHaveBeenCalled()
      expect(classResultsLoaded).not.toHaveBeenCalled()
      expect(learnFlashcardsLoaded).not.toHaveBeenCalled()
      expect(learnReviewLoaded).not.toHaveBeenCalled()
      signedInLoginView.unmount()

      // Learner (can_author: false) on /learn: prefetches off-route learner chunk, never courses or admin.
      installMocks()
      localStorage.setItem('auth', JSON.stringify({
        token: 't', refreshToken: 'r', user: { id: 's1', email: 'sv@x.edu', name: 'SV', can_author: false, is_admin: false },
      }))
      window.history.pushState(null, '', '/learn')
      const { default: AppLearner } = await import('../../App')
      const learnerView = render(<AppLearner />)
      await act(async () => { await vi.advanceTimersByTimeAsync(100) })
      expect(screen.getByText('Learn')).toBeInTheDocument()
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(learnFlashcardsLoaded).toHaveBeenCalledTimes(1)
      expect(learnReviewLoaded).toHaveBeenCalledTimes(1)
      expect(coursesLoaded).not.toHaveBeenCalled()
      expect(classResultsLoaded).not.toHaveBeenCalled()
      expect(adminLoaded).not.toHaveBeenCalled()
      learnerView.unmount()

      // Lecturer (can_author: true, is_admin: false) on /studies: prefetches off-route CoursesPage, never AdminPage.
      installMocks()
      coursesLoaded.mockClear()
      adminLoaded.mockClear()
      localStorage.setItem('auth', JSON.stringify({
        token: 't', refreshToken: 'r', user: { id: 'u1', email: 'lan@x.edu', name: 'Lan', can_author: true, is_admin: false },
      }))
      window.history.pushState(null, '', '/studies')
      const { default: AppLecturer } = await import('../../App')
      const lecturerView = render(<AppLecturer />)
      await act(async () => { await vi.advanceTimersByTimeAsync(100) })
      expect(screen.getByText('Studies')).toBeInTheDocument()
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(coursesLoaded).toHaveBeenCalledTimes(1)
      expect(classResultsLoaded).toHaveBeenCalledTimes(1)
      expect(adminLoaded).not.toHaveBeenCalled()
      lecturerView.unmount()

      // Admin (can_author: true, is_admin: true) on /studies: prefetches off-route CoursesPage AND AdminPage.
      installMocks()
      coursesLoaded.mockClear()
      adminLoaded.mockClear()
      localStorage.setItem('auth', JSON.stringify({
        token: 't', refreshToken: 'r', user: { id: 'a1', email: 'admin@x.edu', name: 'Admin', can_author: true, is_admin: true },
      }))
      window.history.pushState(null, '', '/studies')
      const { default: AppAdmin } = await import('../../App')
      const adminView = render(<AppAdmin />)
      await act(async () => { await vi.advanceTimersByTimeAsync(100) })
      expect(screen.getByText('Studies')).toBeInTheDocument()
      await act(async () => { await vi.advanceTimersByTimeAsync(2000) })
      expect(coursesLoaded).toHaveBeenCalledTimes(1)
      expect(adminLoaded).toHaveBeenCalledTimes(1)
      adminView.unmount()
    } finally {
      vi.doUnmock('../../pages/AdminPage')
      vi.doUnmock('../../pages/CoursesPage')
      vi.doUnmock('../../pages/ClassResultsPage')
      vi.doUnmock('../../pages/LearnFlashcardsPage')
      vi.doUnmock('../../pages/LearnReviewPage')
      vi.doUnmock('../../pages/StudiesPage')
      vi.doUnmock('../../pages/LearnerChatPage')
      vi.useRealTimers()
    }
  })
})
