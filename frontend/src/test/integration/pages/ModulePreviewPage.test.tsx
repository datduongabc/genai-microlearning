import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, createRoutesFromElements, Route, RouterProvider } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ModulePreviewPage } from '../../../pages/ModulePreviewPage'
import { AuthProvider } from '../../../auth/AuthContext'
import * as api from '../../../api'
import type { ModuleDetail } from '../../../api'

// Keep the client and error handling real; replace the other server calls.
vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api')>()
  return { chatEditModule: vi.fn(), ...Object.fromEntries(
    Object.entries(actual).map(([name, value]) => [
      name,
      typeof value === 'function' && !['api', 'apiErrorMessage', 'blobErrorMessage'].includes(name) ? vi.fn() : value,
    ]),
  ) }
})

const baseModule: ModuleDetail = {
  is_control: false,
  id: 'module-1',
  title: 'Test Module',
  learning_objective: 'Understand X',
  bloom_level: 'understand',
  course_id: 'course-1',
  moodle_course_id: null,
  components: [],
}

function renderPage(initialEntries = ['/modules/module-1']) {
  const router = createMemoryRouter(createRoutesFromElements(
    <>
      <Route path="/courses" element={<p>Danh sách môn học</p>} />
      <Route path="/courses/:courseId" element={<p>Trang môn học</p>} />
      <Route path="/modules/:moduleId" element={<ModulePreviewPage />} />
    </>,
  ), { initialEntries })
  return {
    router,
    ...render(
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>,
    ),
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.getModuleReviewSet).mockResolvedValue(null)
  vi.mocked(api.getMoodleAccount).mockResolvedValue({ email: 'teacher@example.com', status: 'linked' })
  vi.mocked(api.getLatestModuleChat).mockResolvedValue({ session_id: null, messages: [] })
  vi.mocked(api.startNewModuleChat).mockResolvedValue('session-fresh')
})

it.each(['quiz', 'review'])('scrolls to the %s section after the module loads', async (part) => {
  const scroll = vi.spyOn(Element.prototype, 'scrollIntoView')
  try {
    vi.mocked(api.getModule).mockResolvedValue({
      ...baseModule, components: [{ id: 'quiz-1', type: 'quiz', version: 1, content: {}, questions: [] }],
    })
    renderPage([`/modules/module-1#part-${part}`])
    expect(screen.getByText('Đang tải…')).toBeInTheDocument()
    expect(scroll).not.toHaveBeenCalled()
    await waitFor(() => expect(scroll.mock.contexts).toContain(document.getElementById(`part-${part}`)))
  } finally {
    scroll.mockRestore()
  }
})

it('shows citation labels and reveals the original chunk only when opened', async () => {
  const citations = [
    { claim: 'A grounded claim', locator: 'lesson.pdf · trang 9–10 · Search', chunk_content: 'Original source paragraph', resolution: 'resolved' as const },
    { claim: 'Missing claim', locator: 'lesson.pdf, trang 9', chunk_content: null, resolution: 'missing' as const },
    { claim: 'Ambiguous claim', locator: 'lesson.pdf, trang 3', chunk_content: null, resolution: 'ambiguous' as const },
  ]
  const module = {
    ...baseModule,
    claim_citations: citations,
    components: [{ id: 'content-1', type: 'content' as const, version: 1, content: { markdown: 'Lesson' }, questions: [] }],
  }
  vi.mocked(api.getModule).mockResolvedValue(module)
  const page = renderPage()
  expect(await screen.findByText('A grounded claim')).toBeInTheDocument()
  const label = screen.getByText('lesson.pdf · trang 9–10 · Search')
  const details = label.closest('details')!
  expect(details).not.toHaveAttribute('open')
  await userEvent.click(label)
  expect(details).toHaveAttribute('open')
  expect(within(details).getByText('Original source paragraph')).toBeVisible()
  expect(screen.getAllByText('không tìm thấy đoạn nguồn')).toHaveLength(1)
  expect(screen.getByText('trùng nhiều đoạn nguồn, không xác định được')).toBeInTheDocument()
  page.unmount()
  vi.mocked(api.getModule).mockResolvedValue({ ...module, claim_citations: null })
  renderPage()
  await screen.findByText('Lesson')
  expect(screen.queryByText('A grounded claim')).not.toBeInTheDocument()
})

it('exports PPTX and SCORM, shows SCORM 422 error, prompts unlinked Moodle, and hides generation_models', async () => {
  vi.mocked(api.getModule).mockResolvedValue({
    ...baseModule,
    generation_models: [{ requested_alias: 'gemini-flash', served_model: 'google/gemini-3.8-flash' }],
    components: [{ id: 'slides-1', type: 'slides', version: 1, content: { slides: [] }, questions: [] }],
  })
  const pptxBlob = new Blob(['pptx'])
  const zipBlob = new Blob(['zip'])
  const errorBody = new Blob([JSON.stringify({ detail: 'Còn 1 câu hỏi cần xem lại (quiz 1). Lý do ghi dưới từng câu; hãy sửa trước khi xuất gói SCORM.' })], { type: 'application/json' })
  const refused = new AxiosError('422', 'ERR_BAD_REQUEST', undefined, undefined, {
    status: 422, data: errorBody, statusText: '', headers: {}, config: {} as InternalAxiosRequestConfig,
  } as AxiosResponse)
  let scormAttempts = 0
  const request = vi.spyOn(api.api, 'get').mockImplementation(async (path) => {
    if (path === '/modules/module-1/slides.pptx') return { data: pptxBlob }
    if (path === '/modules/module-1/scorm.zip') {
      scormAttempts += 1
      if (scormAttempts === 1) throw refused
      return { data: zipBlob }
    }
    return { data: {} }
  })
  const createURL = vi.fn((b: Blob) => (b === pptxBlob ? 'blob:slides' : 'blob:scorm'))
  const revokeURL = vi.fn()
  vi.stubGlobal('URL', { createObjectURL: createURL, revokeObjectURL: revokeURL })
  const downloads: { href: string; download: string }[] = []
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push({ href: this.href, download: this.download })
  })
  const scheduled: { fn: () => void; ms: number }[] = []
  const origSetTimeout = window.setTimeout.bind(window)
  const setTimeoutSpy = vi.spyOn(window, 'setTimeout').mockImplementation(((fn: TimerHandler, ms?: number) => {
    if (ms === 1000 && typeof fn === 'function') {
      scheduled.push({ fn: fn as () => void, ms })
      return 0 as unknown as ReturnType<typeof setTimeout>
    }
    return origSetTimeout(fn, ms)
  }) as typeof window.setTimeout)
  try {
    renderPage()
    expect(await screen.findByText(/chưa liên kết với moodle/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^xuất bản lên moodle$/i })).not.toBeInTheDocument()
    expect(screen.queryByText(/gemini-3.8-flash/)).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Tải slide PPTX' }))
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1))
    expect(request).toHaveBeenCalledWith('/modules/module-1/slides.pptx', { responseType: 'blob' })
    expect(createURL).toHaveBeenCalledWith(pptxBlob)
    expect(revokeURL).not.toHaveBeenCalled()
    expect(scheduled).toHaveLength(1)
    scheduled[0].fn()
    expect(revokeURL).toHaveBeenCalledWith('blob:slides')
    expect(downloads[0]).toEqual({ href: 'blob:slides', download: 'Test Module.pptx' })

    await userEvent.click(screen.getByRole('button', { name: 'Tải gói SCORM (.zip)' }))
    expect(await screen.findByText('Còn 1 câu hỏi cần xem lại (quiz 1). Lý do ghi dưới từng câu; hãy sửa trước khi xuất gói SCORM.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Tải gói SCORM (.zip)' }))
    await waitFor(() => expect(click).toHaveBeenCalledTimes(2))
    expect(request).toHaveBeenCalledWith('/modules/module-1/scorm.zip', { responseType: 'blob' })
    expect(downloads[1]).toEqual({ href: 'blob:scorm', download: 'Test Module - SCORM.zip' })
    expect(scheduled).toHaveLength(2)
    scheduled[1].fn()
    expect(revokeURL).toHaveBeenCalledWith('blob:scorm')
  } finally {
    setTimeoutSpy.mockRestore()
    request.mockRestore()
    click.mockRestore()
    vi.unstubAllGlobals()
  }
})

it('labels a control module and hides SCORM, Moodle publishing, and chat edit even when linked', async () => {
  vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, is_control: true, moodle_course_id: 6 })
  vi.mocked(api.getMoodleSections).mockResolvedValue([])
  renderPage()
  expect(await screen.findByText('Bản đối chứng cho nghiên cứu, không dùng tài liệu')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Tải gói SCORM (.zip)' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^xuất bản lên moodle$/i })).not.toBeInTheDocument()
  expect(api.publishToMoodle).not.toHaveBeenCalled()
  expect(screen.queryByRole('textbox', { name: 'Yêu cầu chỉnh sửa' })).not.toBeInTheDocument()
})

describe('ModulePreviewPage - publish to Moodle', () => {
  it('says when a module already went to Moodle and publishes again only after the lecturer confirms', async () => {
    vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, moodle_course_id: 6, moodle_published_at: '2026-11-18T03:00:00Z' })
    vi.mocked(api.getMoodleSections).mockResolvedValue([{ id: 50, sectionnum: 0, name: 'General' }])
    vi.mocked(api.publishToMoodle).mockResolvedValue({ moodle_course_id: 6, book_cmid: 42 })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)

    renderPage()

    const button = await screen.findByRole('button', { name: /^xuất bản lại$/i })
    expect(screen.getByText(/đã xuất bản lên moodle lúc/i)).toBeInTheDocument()

    await userEvent.click(button)
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(api.publishToMoodle).not.toHaveBeenCalled()

    await userEvent.click(button)
    await waitFor(() => expect(api.publishToMoodle).toHaveBeenCalledWith('module-1', 50, true))
  })

  it('writes a corrected lesson over the published book once the lecturer confirms', async () => {
    const published = { ...baseModule, moodle_course_id: 6, moodle_published_at: '2026-11-18T03:00:00Z', moodle_updatable: true }
    vi.mocked(api.getModule).mockResolvedValue(published)
    vi.mocked(api.getMoodleSections).mockResolvedValue([{ id: 50, sectionnum: 0, name: 'General' }])
    const detail = 'Sách nội dung đã được sửa trực tiếp trên Moodle nên chưa cập nhật.'
    vi.mocked(api.updateOnMoodle).mockResolvedValueOnce().mockRejectedValueOnce(new AxiosError('failed', 'ERR_BAD_REQUEST', undefined, null, {
      status: 409, statusText: '', data: { detail }, headers: {}, config: {} as InternalAxiosRequestConfig,
    } as AxiosResponse))
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    renderPage()

    const button = await screen.findByRole('button', { name: 'Cập nhật sách nội dung' })
    await userEvent.click(button)
    expect(confirm.mock.calls[0][0]).toContain('quiz trên Moodle giữ nguyên')
    expect(api.updateOnMoodle).not.toHaveBeenCalled()

    await userEvent.click(button)
    expect(await screen.findByText('Đã cập nhật sách nội dung trên Moodle.')).toBeInTheDocument()
    expect(api.updateOnMoodle).toHaveBeenCalledWith('module-1')
    await userEvent.click(await screen.findByRole('button', { name: 'Cập nhật sách nội dung' }))
    expect(await screen.findByText(detail)).toBeInTheDocument()
    expect(api.publishToMoodle).not.toHaveBeenCalled()
  })

  it('offers no update for a book in another Moodle course or published before it was kept', async () => {
    vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, moodle_course_id: 6, moodle_published_at: '2026-11-18T03:00:00Z', moodle_updatable: false })
    vi.mocked(api.getMoodleSections).mockResolvedValue([{ id: 50, sectionnum: 0, name: 'General' }])
    renderPage()
    await screen.findByRole('button', { name: /^xuất bản lại$/i })
    expect(screen.queryByRole('button', { name: 'Cập nhật sách nội dung' })).not.toBeInTheDocument()
  })

  it('shows an error and hides publishing when access cannot be confirmed again after failure', async () => {
    vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, moodle_course_id: 6 })
    vi.mocked(api.getMoodleSections).mockResolvedValueOnce([]).mockRejectedValue(new Error('no access'))
    vi.mocked(api.publishToMoodle).mockRejectedValue(new Error('boom'))

    renderPage()

    const button = await screen.findByRole('button', { name: /^xuất bản lên moodle$/i })
    await userEvent.click(button)

    expect(await screen.findByText(/xuất bản lên moodle thất bại/i)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^xuất bản lên moodle$/i })).not.toBeInTheDocument()
  })
})

describe('ModulePreviewPage - publish refused by the module', () => {
  it('brings the form back once access is confirmed again, after a refusal for questions to review', async () => {
    vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, moodle_course_id: 6 })
    vi.mocked(api.getMoodleSections).mockResolvedValue([])
    const refusal = 'Còn 1 câu hỏi cần xem lại (quiz 1). Lý do ghi dưới từng câu; hãy sửa trước khi đẩy lên Moodle.'
    const config = { headers: {} } as InternalAxiosRequestConfig
    const response = { status: 422, statusText: '', data: { detail: refusal }, headers: {}, config }
    vi.mocked(api.publishToMoodle).mockRejectedValue(new AxiosError('422', 'ERR_BAD_REQUEST', config, null, response as AxiosResponse))

    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /^xuất bản lên moodle$/i }))

    expect(await screen.findByText(refusal)).toBeInTheDocument()
    expect(await screen.findByRole('button', { name: /^xuất bản lên moodle$/i })).toBeEnabled()
    expect(api.getMoodleSections).toHaveBeenCalledTimes(2)
  })
})

describe('ModulePreviewPage - module structure', () => {
  const structured: ModuleDetail = {
    ...baseModule,
    components: [
      {
        id: 'example-1',
        type: 'example', version: 1,
        content: {
          examples: [
            { context: 'BỐI-CẢNH-MỘT', analysis: 'PHÂN-TÍCH-MỘT' },
            { context: 'BỐI-CẢNH-HAI', analysis: 'PHÂN-TÍCH-HAI' },
          ],
        },
        questions: [],
      },
      {
        id: 'quiz-1',
        type: 'quiz', version: 1,
        content: { questions: [{ passed: true }, { passed: false }] },
        // Out of order on purpose: the page must follow position, not the order they arrive in.
        questions: [
          { id: 'q2', position: 1, stem: 'CÂU-HỎI-HAI', choices: { options: ['A', 'B', 'C', 'D'] }, answer_key: '2', explanation: 'GIẢI-THÍCH-HAI' },
          { id: 'q1', position: 0, stem: 'CÂU-HỎI-MỘT', choices: { options: ['A', 'B', 'C', 'D'] }, answer_key: '1', explanation: 'GIẢI-THÍCH-MỘT' },
        ],
      },
      {
        id: 'explanation-1',
        type: 'explanation', version: 1,
        content: {
          items: [
            { component: 'quiz', position: 0, reasoning: 'LẬP-LUẬN-MỘT', explanation_text: 'LỜI-GIẢI-MỘT' },
            { component: 'quiz', position: 1, reasoning: 'LẬP-LUẬN-HAI', explanation_text: 'LỜI-GIẢI-HAI' },
          ],
        },
        questions: [],
      },
    ],
  }

  it('shows examples, ordered quiz questions, hides AI reasoning, and saves edited explanation 2', async () => {
    vi.mocked(api.getModule).mockResolvedValue(structured)
    vi.mocked(api.updateComponentContent).mockResolvedValue({ id: 'explanation-1', content: {}, version: 2 })
    const user = userEvent.setup()

    renderPage()

    for (const text of ['BỐI-CẢNH-MỘT', 'PHÂN-TÍCH-MỘT', 'BỐI-CẢNH-HAI', 'PHÂN-TÍCH-HAI']) {
      expect(await screen.findByText(text)).toBeInTheDocument()
    }

    const first = screen.getByText('CÂU-HỎI-MỘT')
    const second = screen.getByText('CÂU-HỎI-HAI')
    expect(first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    const quizCard = first.closest('section') as HTMLElement
    const firstExplanation = within(quizCard).getByText('LỜI-GIẢI-MỘT')
    expect(firstExplanation).toBeVisible()
    expect(screen.queryByText('LẬP-LUẬN-MỘT')).not.toBeInTheDocument()
    expect(first.compareDocumentPosition(firstExplanation) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(firstExplanation.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    const explanationCard = screen.getByRole('heading', { name: 'Giải thích đáp án' }).closest('section') as HTMLElement
    await user.click(within(explanationCard).getByRole('button', { name: 'Sửa' }))
    const field = within(explanationCard).getByLabelText('Giải thích Câu kiểm tra 2')
    await user.clear(field)
    await user.type(field, 'LỜI-GIẢI-ĐÃ-SỬA')
    await user.click(within(explanationCard).getByRole('button', { name: 'Lưu' }))

    await waitFor(() => expect(api.updateComponentContent).toHaveBeenCalled())
    const [, componentId, content] = vi.mocked(api.updateComponentContent).mock.calls[0]
    expect(componentId).toBe('explanation-1')
    expect(content).toEqual({
      items: [
        { component: 'quiz', position: 0, reasoning: 'LẬP-LUẬN-MỘT', explanation_text: 'LỜI-GIẢI-MỘT' },
        { component: 'quiz', position: 1, reasoning: 'LẬP-LUẬN-HAI', explanation_text: 'LỜI-GIẢI-ĐÃ-SỬA' },
      ],
    })
  })
})

describe('ModulePreviewPage - reading the module', () => {
  it('renders sub-objectives, Markdown headings/lists without images, overridden explanations, and CRAG flags', async () => {
    vi.mocked(api.getModule).mockResolvedValue({
      ...baseModule,
      sub_objectives: ['MỤC-TIÊU-CON-A', 'MỤC-TIÊU-CON-B'],
      components: [
        {
          id: 'content-1',
          type: 'content', version: 1,
          content: {
            markdown: '## TIÊU-ĐỀ-PHẦN\n- ý đầu tiên\n\n## Khái niệm\n\nA.\n\n### Chi tiết\n\nB.\n\n#### Ghi chú\n\nC.\n\nBài học. ![](https://evil.example/p)',
          },
          questions: [],
        },
        {
          id: 'quiz-1',
          type: 'quiz', version: 1,
          content: {
            questions: [
              { passed: true },
              { passed: false, fail_reason: "Bloom's level fail: chỉ là nhận diện; Wording fail: Phương án 0 dài hơn; dễ đoán" },
              { passed: false, blocking: false, fail_reason: 'Distractors fail: hai phương án nhiễu cùng một ý' },
            ],
          },
          questions: [
            { id: 'q1', position: 0, stem: 'CÂU-MỘT', choices: { options: ['A', 'B', 'C', 'D'] }, answer_key: '0', explanation: 'BẢN-LÚC-SINH' },
            { id: 'q2', position: 1, stem: 'CÂU-HAI', choices: { options: ['A', 'B', 'C', 'D'] }, answer_key: '0', explanation: 'e' },
            { id: 'q3', position: 2, stem: 'CÂU-BA', choices: { options: ['A', 'B', 'C', 'D'] }, answer_key: '0', explanation: 'e' },
          ],
        },
        {
          id: 'explanation-1',
          type: 'explanation', version: 1,
          content: { items: [{ component: 'quiz', position: 0, reasoning: 'r', explanation_text: 'BẢN-ĐÃ-SỬA' }] },
          questions: [],
        },
        {
          id: 'practice-1',
          type: 'practice', version: 1,
          content: { self_checked: false, questions: [{ passed: true }] },
          questions: [
            { id: 'p1', position: 0, stem: 'CÂU-LUYỆN-TẬP', choices: { options: ['A', 'B', 'C', 'D'] }, answer_key: '0', explanation: 'e' },
          ],
        },
      ],
    })

    const { container } = renderPage()

    expect(await screen.findByText('MỤC-TIÊU-CON-A')).toBeInTheDocument()
    expect(screen.getByText('MỤC-TIÊU-CON-B')).toBeInTheDocument()
    expect(screen.getByText('Understand X')).toBeInTheDocument()
    expect(screen.queryByText(/^Bloom:/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/^understand$/i)).not.toBeInTheDocument()

    expect(screen.getByRole('heading', { name: 'TIÊU-ĐỀ-PHẦN' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Nội dung', level: 2 })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Khái niệm', level: 3 })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Chi tiết', level: 4 })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Ghi chú', level: 5 })).toBeInTheDocument()
    const content = screen.getByRole('heading', { name: 'Nội dung', level: 2 }).closest('section') as HTMLElement
    expect(within(content).getByRole('listitem')).toHaveTextContent('ý đầu tiên')
    expect(screen.queryByText(/## TIÊU-ĐỀ-PHẦN/)).not.toBeInTheDocument()
    expect(screen.getByText(/Bài học\./)).toBeInTheDocument()
    expect(container.querySelector('img')).toBeNull()

    const quizCard = screen.getByText('CÂU-MỘT').closest('section') as HTMLElement
    expect(within(quizCard).getByText('BẢN-ĐÃ-SỬA')).toBeInTheDocument()
    expect(within(quizCard).queryByText('BẢN-LÚC-SINH')).not.toBeInTheDocument()
    expect(within(quizCard).queryByText('Các câu hỏi này chưa được kiểm với tài liệu nguồn.')).not.toBeInTheDocument()
    expect(within(quizCard).getAllByText('Cần xem lại')).toHaveLength(1)
    const reasons = within(quizCard).getByRole('list', { name: 'Lý do câu 2 cần xem lại' })
    expect(within(reasons).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Chưa đúng mức Bloom: chỉ là nhận diện',
      'Cách diễn đạt: Phương án 0 dài hơn; dễ đoán',
    ])
    // A question whose answer is right but reads weakly still exports, so it is flagged as advice, not a must.
    expect(within(quizCard).getAllByText('Nên xem lại')).toHaveLength(1)
    const advice = within(quizCard).getByRole('list', { name: 'Lý do câu 3 nên xem lại' })
    expect(within(advice).getByRole('listitem')).toHaveTextContent('hai phương án nhiễu cùng một ý')

    const practiceCard = screen.getByText('CÂU-LUYỆN-TẬP').closest('section') as HTMLElement
    expect(within(practiceCard).getByText('Các câu hỏi này chưa được kiểm với tài liệu nguồn.')).toBeInTheDocument()
    expect(within(practiceCard).queryByText('Cần xem lại')).not.toBeInTheDocument()
  })

  it('renders external markdown links in module content as plain text while keeping citation markers clickable', async () => {
    vi.mocked(api.getModule).mockResolvedValue({
      ...baseModule,
      claim_citations: [
        { source_id: 'S1', claim: 'Claim', marker_start: 55, marker_end: 59, locator: 'doc.pdf · trang 1', chunk_content: 'Đoạn gốc', resolution: 'resolved' as const },
      ],
      components: [
        {
          id: 'content-1',
          type: 'content', version: 1,
          content: {
            source_map: { S1: 'chunk-1' },
            markdown: 'Đọc [liên kết giả](https://phish.example/login) và xem [S1].',
          },
          questions: [],
        },
      ],
    })

    const { container } = renderPage()

    expect(await screen.findByText('liên kết giả')).toBeInTheDocument()
    const content = screen.getByRole('heading', { name: 'Nội dung', level: 2 }).closest('section') as HTMLElement
    expect(within(content).queryByRole('link')).toBeNull()
    expect(container.querySelector('.lesson-text a')).toBeNull()
    expect(within(content).getByRole('button', { name: 'Nguồn 1' })).toBeInTheDocument()
  })
})

it.each(['quiz', 'practice'] as const)('edits and saves a %s question', async (type) => {
  const question = { id: 'q1', position: 0, stem: 'Original stem', choices: { options: ['A', 'B'] }, answer_key: '0', explanation: 'Original explanation' }
  const module = { ...baseModule, components: [{ id: 'quiz-1', type, content: {}, version: 4, questions: [question] }] }
  vi.mocked(api.getModule).mockResolvedValue(module)
  const user = userEvent.setup()
  renderPage()
  await user.click(await screen.findByRole('button', { name: 'Sửa' }))
  const stem = screen.getByRole('textbox', { name: 'Câu hỏi' })
  await user.clear(stem)
  await user.type(stem, 'Edited stem')
  const choice = screen.getByRole('textbox', { name: 'Phương án B' })
  await user.clear(choice)
  await user.type(choice, 'Edited B')
  await user.click(screen.getByRole('radio', { name: 'Đáp án B' }))
  const explanation = screen.getByRole('textbox', { name: 'Giải thích' })
  await user.clear(explanation)
  await user.type(explanation, 'Edited explanation')
  vi.mocked(api.getModule).mockResolvedValue({ ...module, components: [{ ...module.components[0], questions: [{ ...question, stem: 'Edited stem', choices: { options: ['A', 'Edited B'] }, answer_key: '1', explanation: 'Edited explanation' }] }] })
  await user.click(screen.getByRole('button', { name: 'Lưu' }))
  await waitFor(() => expect(api.updateQuestion).toHaveBeenCalledWith('module-1', 'q1', { stem: 'Edited stem', choices: ['A', 'Edited B'], answer_key: 1, explanation: 'Edited explanation' }, 4))
  expect(await screen.findByText('Edited stem')).toBeInTheDocument()
})

it('falls back to the question explanation when its Explanation item is empty', async () => {
  const question = { id: 'q1', position: 0, stem: 'Original stem', choices: { options: ['A', 'B'] }, answer_key: '0', explanation: 'Question explanation' }
  vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, components: [
    { id: 'quiz-1', type: 'quiz', version: 1, content: {}, questions: [question] },
    { id: 'exp-1', type: 'explanation', version: 1, content: { items: [{ component: 'quiz', position: 0, reasoning: 'r', explanation_text: '' }] }, questions: [] },
  ] })
  const user = userEvent.setup()
  renderPage()
  expect(await screen.findByText('Question explanation')).toBeInTheDocument()
  await user.click(screen.getAllByRole('button', { name: 'Sửa' })[0])
  const stem = screen.getByRole('textbox', { name: 'Câu hỏi' })
  await user.clear(stem)
  await user.type(stem, 'Edited stem')
  await user.click(screen.getByRole('button', { name: 'Lưu' }))
  await waitFor(() => expect(api.updateQuestion).toHaveBeenCalledWith('module-1', 'q1', { stem: 'Edited stem', choices: ['A', 'B'], answer_key: 0, explanation: 'Question explanation' }, 1))
})

it('shows the Vietnamese deleted-course error and offers relinking immediately', async () => {
  const message = 'Khóa học trên Moodle đã bị xóa hoặc không còn tồn tại. Hãy liên kết lại hoặc tạo khóa học Moodle mới.'
  vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, moodle_course_id: 6 })
  vi.mocked(api.getMoodleSections).mockResolvedValue([])
  vi.mocked(api.publishToMoodle).mockRejectedValue({ isAxiosError: true, response: { data: { detail: message } } })
  renderPage()
  const button = await screen.findByRole('button', { name: /^xuất bản lên moodle$/i })
  vi.mocked(api.getModule).mockResolvedValue(baseModule)
  await userEvent.click(button)
  expect(await screen.findByText(message)).toBeInTheDocument()
  expect(await screen.findByRole('link', { name: /liên kết ở trang môn học/i })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^xuất bản lên moodle$/i })).not.toBeInTheDocument()
})

it('asks for a reload instead of a retry when the refresh after an applied chat edit fails', async () => {
  vi.mocked(api.getModule).mockResolvedValueOnce(baseModule).mockRejectedValue(new Error('offline'))
  vi.mocked(api.chatEditModule).mockResolvedValue({ session_id: 'session-3', applied: true, reply: 'Đã sửa slide 1.', edit_count: 1 })
  renderPage()
  await userEvent.type(await screen.findByRole('textbox', { name: 'Yêu cầu chỉnh sửa' }), 'Rút gọn slide 1')
  await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
  expect(await screen.findByText('Đã áp dụng chỉnh sửa nhưng không tải lại được mô-đun. Vui lòng tải lại trang.')).toBeInTheDocument()
  expect(screen.queryByText('Chỉnh sửa thất bại. Vui lòng thử lại.')).not.toBeInTheDocument()
})

describe('ModulePreviewPage - forms', () => {
  const withComponent = (component: ModuleDetail['components'][number]): ModuleDetail => ({ ...baseModule, components: [component] })

  it('validates chat input, keeps input on failure, carries session_id, clarifies without refresh, and refreshes title & editor draft on applied edit', async () => {
    const withContent = (title: string, markdown: string): ModuleDetail => ({
      ...baseModule,
      title,
      components: [{ id: 'content-1', type: 'content', version: 1, content: { markdown }, questions: [] }],
    })
    vi.mocked(api.getModule)
      .mockResolvedValueOnce(withContent('Test Module', 'Bản gốc dài'))
      .mockResolvedValue(withContent('Updated module', 'Bản rút gọn'))
    vi.mocked(api.chatEditModule)
      .mockRejectedValueOnce(new Error('boom'))
      .mockResolvedValueOnce({ session_id: 'session-1', applied: false, reply: 'Bạn muốn sửa phần nào?', edit_count: 0 })
      .mockResolvedValueOnce({ session_id: 'session-1', applied: false, reply: 'Rõ rồi.', edit_count: 0 })
      .mockResolvedValueOnce({ session_id: 'session-1', applied: true, reply: 'Đã sửa slide 1.', edit_count: 1 })

    renderPage()
    const field = await screen.findByRole('textbox', { name: 'Yêu cầu chỉnh sửa' })

    await userEvent.type(field, '   ')
    expect(screen.getByRole('button', { name: 'Gửi yêu cầu' })).toBeDisabled()
    fireEvent.submit(field.closest('form')!)
    expect(await screen.findByText('Vui lòng nhập yêu cầu chỉnh sửa')).toBeInTheDocument()
    expect(api.chatEditModule).not.toHaveBeenCalled()

    fireEvent.change(field, { target: { value: 'a'.repeat(4001) } })
    await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
    expect(await screen.findByText('Yêu cầu tối đa 4000 ký tự')).toBeInTheDocument()
    expect(api.chatEditModule).not.toHaveBeenCalled()

    fireEvent.change(field, { target: { value: 'Sửa lại' } })
    await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
    expect(await screen.findByText('Chỉnh sửa thất bại. Vui lòng thử lại.')).toBeInTheDocument()
    expect(field).toHaveValue('Sửa lại')

    await userEvent.clear(field)
    await userEvent.type(field, '  Sửa lại ')
    await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
    expect(await screen.findByText('Bạn muốn sửa phần nào?')).toBeInTheDocument()
    expect(api.chatEditModule).toHaveBeenLastCalledWith('module-1', 'Sửa lại', undefined)
    expect(api.getModule).toHaveBeenCalledTimes(1)
    expect(field).toHaveValue('')

    await userEvent.type(field, 'Slide 3')
    await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
    expect(await screen.findByText('Rõ rồi.')).toBeInTheDocument()
    expect(api.chatEditModule).toHaveBeenLastCalledWith('module-1', 'Slide 3', 'session-1')
    expect(api.getModule).toHaveBeenCalledTimes(1)

    await userEvent.type(field, 'Rút gọn nội dung')
    await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
    expect(await screen.findByText('Đã sửa slide 1.')).toBeInTheDocument()
    expect(await screen.findByText('Mô-đun: Updated module')).toBeInTheDocument()
    expect(await screen.findByText('Bản rút gọn')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Sửa' }))
    expect(screen.getByDisplayValue('Bản rút gọn')).toBeInTheDocument()
  })

  // From the keyboard, as in CoursesPage.test: in jsdom a Radix trigger can stop opening on a mouse press.
  async function chooseRename() {
    ;(await screen.findByRole('button', { name: /^Thao tác khác với/ })).focus()
    await userEvent.keyboard('{Enter}')
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Đổi tên' }))
  }

  it('validates title length, restores on cancel, keeps open on failure, and renames heading on save', async () => {
    vi.mocked(api.getModule).mockResolvedValue(baseModule)
    vi.mocked(api.updateModuleTitle)
      .mockRejectedValueOnce(new Error('Network Error'))
      .mockResolvedValueOnce({ id: 'module-1', title: 'Tên mới' })
    renderPage()

    await chooseRename()
    const field = screen.getByRole('textbox', { name: 'Tên mô-đun' })
    expect(field).toHaveValue('Test Module')
    fireEvent.change(field, { target: { value: 'a'.repeat(201) } })
    await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
    expect(await screen.findByText('Tên mô-đun tối đa 200 ký tự')).toBeInTheDocument()
    expect(api.updateModuleTitle).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: 'Hủy' }))
    await chooseRename()
    const reopened = screen.getByRole('textbox', { name: 'Tên mô-đun' })
    expect(reopened).toHaveValue('Test Module')

    await userEvent.type(reopened, ' 2')
    await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
    expect(await screen.findByText(/không thể lưu/i)).toBeInTheDocument()
    expect(reopened).toHaveValue('Test Module 2')

    await userEvent.clear(reopened)
    await userEvent.type(reopened, 'Tên mới')
    vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, title: 'Tên mới' })
    await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
    await waitFor(() => expect(api.updateModuleTitle).toHaveBeenCalledWith('module-1', 'Tên mới'))
    expect(await screen.findByRole('heading', { name: 'Mô-đun: Tên mới' })).toBeInTheDocument()
  })

  it('discards Content edits on cancel, keeps editor open on [S99] failure, and preserves extra fields on save', async () => {
    vi.mocked(api.getModule).mockResolvedValue(withComponent({
      id: 'content-1', type: 'content', version: 1, content: { markdown: 'Bản gốc', extra: 1, source_map: {} }, questions: [],
    }))
    vi.mocked(api.updateComponentContent)
      .mockRejectedValueOnce(new Error('Content cites unknown source IDs: S99'))
      .mockResolvedValueOnce({ id: 'content-1', content: {}, version: 2 })
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Sửa' }))
    await userEvent.type(screen.getByRole('textbox', { name: 'Nội dung' }), ' thêm')
    await userEvent.click(screen.getByRole('button', { name: 'Hủy' }))
    await userEvent.click(screen.getByRole('button', { name: 'Sửa' }))
    const field = screen.getByRole('textbox', { name: 'Nội dung' })
    expect(field).toHaveValue('Bản gốc')

    fireEvent.change(field, { target: { value: 'Revised. [S99]' } })
    await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
    expect(await screen.findByText(/không thể lưu/i)).toBeInTheDocument()
    expect(field).toHaveValue('Revised. [S99]')

    await userEvent.clear(field)
    await userEvent.type(field, 'Bản sửa')
    await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
    await waitFor(() => expect(api.updateComponentContent).toHaveBeenCalledWith('module-1', 'content-1', {
      markdown: 'Bản sửa', extra: 1, source_map: {},
    }, 1))
  })

  it('keeps slides editor open on failure, clears alert on cancel, and saves edited bullets preserving notes', async () => {
    vi.mocked(api.getModule).mockResolvedValue(withComponent({
      id: 'slides-1',
      type: 'slides', version: 1,
      content: { slides: [{ title: 'Một', bullets: ['a', 'b'], notes: 'n' }, { title: 'Hai', bullets: ['c'] }] },
      questions: [],
    }))
    vi.mocked(api.updateComponentContent)
      .mockRejectedValueOnce(new Error('Network Error'))
      .mockResolvedValueOnce({ id: 'slides-1', content: {}, version: 2 })
    renderPage()

    await userEvent.click(await screen.findByRole('button', { name: 'Sửa' }))
    const title = screen.getByRole('textbox', { name: 'Tiêu đề slide 1' })
    await userEvent.type(title, ' mới')
    await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
    expect(await screen.findByText(/không thể lưu/i)).toBeInTheDocument()
    expect(title).toHaveValue('Một mới')
    await userEvent.click(screen.getByRole('button', { name: 'Hủy' }))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Sửa' }))
    const reopenedTitle = screen.getByRole('textbox', { name: 'Tiêu đề slide 1' })
    await userEvent.clear(reopenedTitle)
    await userEvent.type(reopenedTitle, 'Một mới')
    const bullets = screen.getByRole('textbox', { name: 'Nội dung slide 1' })
    expect(bullets).toHaveValue('a\nb')
    await userEvent.type(bullets, '{Enter}c')
    await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
    await waitFor(() => expect(api.updateComponentContent).toHaveBeenLastCalledWith('module-1', 'slides-1', {
      slides: [{ title: 'Một mới', bullets: ['a', 'b', 'c'], notes: 'n' }, { title: 'Hai', bullets: ['c'] }],
    }, 1))
  })

  it('saves an edited example and keeps the others', async () => {
    vi.mocked(api.getModule).mockResolvedValue(withComponent({
      id: 'example-1',
      type: 'example', version: 1,
      content: { examples: [{ context: 'C1', analysis: 'A1' }, { context: 'C2', analysis: 'A2' }] },
      questions: [],
    }))
    vi.mocked(api.updateComponentContent).mockResolvedValue({ id: 'example-1', content: {}, version: 2 })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Sửa' }))
    const field = screen.getByLabelText('Phân tích ví dụ 2')
    await userEvent.clear(field)
    await userEvent.type(field, 'A2 mới')
    await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
    await waitFor(() => expect(api.updateComponentContent).toHaveBeenCalledWith('module-1', 'example-1', {
      examples: [{ context: 'C1', analysis: 'A1' }, { context: 'C2', analysis: 'A2 mới' }],
    }, 1))
  })

  describe('editing a question', () => {
    const question = { id: 'q1', position: 0, stem: 'Original stem', choices: { options: ['A', 'B'] }, answer_key: '1', explanation: 'Original explanation' }
    const quiz = withComponent({ id: 'quiz-1', type: 'quiz', version: 1, content: {}, questions: [question] })

    it('validates stem and choices, checks the saved answer radio, and reports save failure', async () => {
      vi.mocked(api.getModule).mockResolvedValue(quiz)
      vi.mocked(api.updateQuestion).mockRejectedValue(new Error('boom'))
      renderPage()

      await userEvent.click(await screen.findByRole('button', { name: 'Sửa' }))
      expect(screen.getByRole('radio', { name: 'Đáp án B' })).toBeChecked()
      expect(screen.getByRole('radio', { name: 'Đáp án A' })).not.toBeChecked()

      const stem = screen.getByRole('textbox', { name: 'Câu hỏi' })
      await userEvent.clear(stem)
      await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
      expect(await screen.findByText('Vui lòng nhập câu hỏi')).toBeInTheDocument()
      expect(api.updateQuestion).not.toHaveBeenCalled()

      await userEvent.type(stem, 'Original stem')
      const choiceB = screen.getByRole('textbox', { name: 'Phương án B' })
      await userEvent.clear(choiceB)
      await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
      expect(await screen.findByText('Vui lòng nhập phương án')).toBeInTheDocument()
      expect(api.updateQuestion).not.toHaveBeenCalled()

      await userEvent.type(choiceB, 'B')
      await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
      expect(await screen.findByText('Lưu câu hỏi thất bại')).toBeInTheDocument()
      expect(api.updateQuestion).toHaveBeenCalledWith('module-1', 'q1', expect.objectContaining({ answer_key: 1 }), 1)

      vi.mocked(api.updateQuestion).mockResolvedValue({} as never)
      await userEvent.click(screen.getByRole('button', { name: 'Lưu' }))
      expect(await screen.findByText('Đã lưu câu hỏi.')).toBeInTheDocument()
      await waitFor(() => expect(screen.queryByText('Lưu câu hỏi thất bại')).not.toBeInTheDocument())
    })
  })

  describe('publishing to Moodle', () => {
    const linked = { ...baseModule, moodle_course_id: 6 }
    const sections = [
      { id: 50, sectionnum: 0, name: 'General' },
      { id: 81, sectionnum: 1, name: 'Tuần 1' },
      { id: 125, sectionnum: 2, name: 'Tuần 2' },
    ]
    const result = { moodle_course_id: 6, book_cmid: 1 }

    it('fetches sections once, pushes to section 2, disables against double-click, and lists created activities', async () => {
      vi.mocked(api.getModule).mockResolvedValue(linked)
      vi.mocked(api.getMoodleSections).mockResolvedValue(sections)
      vi.mocked(api.publishToMoodle).mockResolvedValue({
        moodle_course_id: 6,
        book_cmid: 42,
        practice_cmid: 43,
        quiz_cmid: 44,
      })
      renderPage()

      const button = await screen.findByRole('button', { name: /^xuất bản lên moodle$/i })
      expect(button).toBeEnabled()
      expect(api.getMoodleSections).toHaveBeenCalledOnce()

      await userEvent.selectOptions(screen.getByRole('combobox'), '125')
      await userEvent.click(button)

      await waitFor(() => expect(api.publishToMoodle).toHaveBeenCalledWith('module-1', 125, false))
      await waitFor(() => {
        expect(screen.getByRole('button', { name: /đã xuất bản lên moodle/i })).toBeDisabled()
      })
      expect(api.publishToMoodle).toHaveBeenCalledTimes(1)
      // Says what was created, in the order it was created.
      expect(screen.getByText(/sách nội dung, bài luyện tập, quiz\./i)).toBeInTheDocument()

      // Clicking again (e.g. a stray extra click before React re-renders)
      // must not fire a second request -- moodle_client.create_book/create_quiz
      // are not idempotent, a second call would create duplicate content.
      await userEvent.click(screen.getByRole('button', { name: /đã xuất bản lên moodle/i }))
      expect(api.publishToMoodle).toHaveBeenCalledTimes(1)
    })

    it('retries the new-topic request after Moodle adds a topic to the list', async () => {
      vi.mocked(api.getModule).mockResolvedValue(linked)
      vi.mocked(api.getMoodleSections)
        .mockResolvedValueOnce(sections)
        .mockResolvedValue([...sections, { id: 200, sectionnum: 3, name: 'Tuần 3' }])
      vi.mocked(api.publishToMoodle).mockRejectedValueOnce(new Error('lost response')).mockResolvedValue(result)
      renderPage()
      await screen.findByRole('combobox')
      await userEvent.click(screen.getByRole('checkbox', { name: /tạo chủ đề mới/i }))
      expect(screen.queryByRole('combobox')).not.toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: /^xuất bản lên moodle$/i }))
      await waitFor(() => expect(api.getMoodleSections).toHaveBeenCalledTimes(2))
      await userEvent.click(await screen.findByRole('button', { name: /^xuất bản lên moodle$/i }))
      await waitFor(() => expect(api.publishToMoodle).toHaveBeenCalledTimes(2))
      expect(api.publishToMoodle).toHaveBeenNthCalledWith(1, 'module-1', 0, false)
      expect(api.publishToMoodle).toHaveBeenNthCalledWith(2, 'module-1', 0, false)
    })
  })
})

it('hides Moodle publishing when live permission lookup fails', async () => {
  vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, moodle_course_id: 72 })
  vi.mocked(api.getMoodleSections).mockRejectedValue(new Error('Denied'))
  renderPage()
  expect(await screen.findByText('Không tải được danh sách phần học Moodle')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Xuất bản lên Moodle' })).not.toBeInTheDocument()
})

it('says once that Moodle cannot be reached, not again under the publish form', async () => {
  const unreachable = { isAxiosError: true, response: { data: { detail: 'Không kết nối được tới Moodle, vui lòng thử lại sau.' } } }
  vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, moodle_course_id: 72 })
  vi.mocked(api.getMoodleAccount).mockRejectedValue(unreachable)
  vi.mocked(api.getMoodleSections).mockRejectedValue(unreachable)
  renderPage()
  expect(await screen.findByText('Không kết nối được tới Moodle, vui lòng thử lại sau.')).toBeInTheDocument()
  expect(screen.getAllByText('Không kết nối được tới Moodle, vui lòng thử lại sau.')).toHaveLength(1)
  expect(api.getMoodleSections).not.toHaveBeenCalled()
})

it('does not ask Moodle for sections where this environment has no Moodle', async () => {
  vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, moodle_course_id: 72 })
  vi.mocked(api.getMoodleAccount).mockResolvedValue({ email: 'teacher@example.com', status: 'unavailable' })
  renderPage()
  expect(await screen.findByText('Chưa kết nối Moodle')).toBeInTheDocument()
  expect(api.getMoodleSections).not.toHaveBeenCalled()
})

it('renders numbered inline citations in reading order and opens the exact chunk', async () => {
  vi.mocked(api.getModule).mockResolvedValue({
    ...baseModule,
    claim_citations: [
      { claim: 'Fact.', source_id: 'S2', marker_start: 28, marker_end: 32, locator: 'page 2', chunk_content: 'Second physical chunk', resolution: 'resolved' },
      { claim: 'Fact.', source_id: 'S1', marker_start: 32, marker_end: 36, locator: 'page 1', chunk_content: 'First physical chunk', resolution: 'resolved' },
      { claim: 'Repeated source.', source_id: 'S2', marker_start: 56, marker_end: 60, locator: 'page 2', chunk_content: 'Second physical chunk', resolution: 'resolved' },
    ],
    components: [{ id: 'content-1', type: 'content', version: 1, questions: [], content: {
      markdown: '- 💡 Fact about `state[S2]`. [S2][S1]\n- Repeated source. [S2]\n- Unresolved. [S3]', source_map: {},
    } }],
  } as ModuleDetail)
  renderPage()
  const buttons = await screen.findAllByRole('button', { name: 'Nguồn 1' })
  expect(buttons).toHaveLength(2)
  expect(screen.getByText('state[S2]')).toBeInTheDocument()
  // A marker with no resolved citation stays as written instead of becoming a dead link.
  expect(screen.getByText(/Unresolved\. \[S3\]/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Nguồn 3' })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Nguồn 2' })).toHaveTextContent('[2]')
  await userEvent.click(buttons[0])
  expect(screen.getByRole('dialog')).toHaveTextContent('Second physical chunk')
  expect(screen.getByRole('dialog')).not.toHaveTextContent('First physical chunk')
  await userEvent.click(screen.getByRole('button', { name: 'Đóng nguồn' }))
  // Opening redraws the lesson, so the marker is a new element: focus goes to the one in its place.
  expect(screen.getAllByRole('button', { name: 'Nguồn 1' })[0]).toHaveFocus()
  await userEvent.click(screen.getByRole('button', { name: 'Nguồn 2' }))
  expect(screen.getByRole('dialog')).toHaveTextContent('First physical chunk')
})

describe('ModulePreviewPage - load failure', () => {
  const failure = (status: number) => {
    const config = { headers: {} } as InternalAxiosRequestConfig
    const response = { status, statusText: '', data: { detail: 'x' }, headers: {}, config }
    return new AxiosError('failed', 'ERR_BAD_REQUEST', config, null, response as AxiosResponse)
  }

  it('says a module that does not exist was not found', async () => {
    vi.mocked(api.getModule).mockRejectedValue(failure(404))
    renderPage()
    expect(await screen.findByText('Không tìm thấy mô-đun.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Thử lại' })).not.toBeInTheDocument()
  })

  it('says the module could not be loaded when the server fails, and retries', async () => {
    vi.mocked(api.getModule).mockRejectedValueOnce(failure(500)).mockResolvedValue(baseModule)
    renderPage()
    expect(await screen.findByText('Không tải được mô-đun.')).toBeInTheDocument()
    expect(screen.queryByText('Không tìm thấy mô-đun.')).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Thử lại' }))

    expect(await screen.findByText('Mô-đun: Test Module')).toBeInTheDocument()
  })
})

describe('ModulePreviewPage - keyboard focus', () => {
  it('keeps the focus in the editor when its buttons are swapped for fields and back', async () => {
    vi.mocked(api.getModule).mockResolvedValue({
      ...baseModule,
      components: [{ id: 'content-1', type: 'content', version: 1, content: { markdown: 'Lesson' }, questions: [] }],
    })
    vi.mocked(api.updateComponentContent).mockResolvedValue(undefined as never)
    const user = userEvent.setup()
    renderPage()
    await screen.findByText('Lesson')
    const part = document.getElementById('part-content')!
    within(part).getByRole('button', { name: 'Sửa' }).focus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(within(part).getByRole('textbox')).toHaveFocus())
    await user.tab()
    await user.tab()
    expect(within(part).getByRole('button', { name: 'Hủy' })).toHaveFocus()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(within(part).getByRole('button', { name: 'Sửa' })).toHaveFocus())
    within(part).getByRole('button', { name: 'Sửa' }).focus()
    await user.keyboard('{Enter}')
    await user.tab()
    await user.keyboard('{Enter}')
    await waitFor(() => expect(api.updateComponentContent).toHaveBeenCalled())
    await waitFor(() => expect(within(part).getByRole('button', { name: 'Sửa' })).toHaveFocus())
  })
})

describe('ModulePreviewPage - UX-01 chat-edit history', () => {
  it('allows drafting while history loads and sends the draft to the restored session', async () => {
    vi.mocked(api.getModule).mockResolvedValue(baseModule)
    let finishLoading!: (value: Awaited<ReturnType<typeof api.getLatestModuleChat>>) => void
    vi.mocked(api.getLatestModuleChat).mockReturnValue(new Promise((resolve) => { finishLoading = resolve }))
    vi.mocked(api.chatEditModule).mockResolvedValue({
      session_id: 'session-saved', applied: false, reply: 'Đã thêm ví dụ.', edit_count: 0,
    })
    renderPage()

    await userEvent.type(await screen.findByRole('textbox', { name: 'Yêu cầu chỉnh sửa' }), 'Thêm ví dụ')
    expect(screen.getByRole('status')).toHaveTextContent('Đang tải lịch sử chỉnh sửa…')
    const send = screen.getByRole('button', { name: 'Gửi yêu cầu' })
    expect(send).toBeDisabled()
    expect(api.chatEditModule).not.toHaveBeenCalled()

    finishLoading({ session_id: 'session-saved', messages: [] })
    await waitFor(() => expect(send).toBeEnabled())
    await userEvent.click(send)
    await waitFor(() => expect(api.chatEditModule).toHaveBeenCalledWith('module-1', 'Thêm ví dụ', 'session-saved'))
  })

  it('reports a history request failure in Vietnamese', async () => {
    vi.mocked(api.getModule).mockResolvedValue(baseModule)
    const response = { status: 500, statusText: 'Internal Server Error', headers: {}, config: {} as InternalAxiosRequestConfig, data: {} } as AxiosResponse
    vi.mocked(api.getLatestModuleChat).mockRejectedValue(new AxiosError('Request failed with status code 500', 'ERR_BAD_RESPONSE', undefined, undefined, response))
    renderPage()

    expect(await screen.findByText('Không tải được lịch sử chỉnh sửa trước.')).toBeInTheDocument()
    expect(screen.queryByText(/Request failed/)).not.toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Yêu cầu chỉnh sửa' })).toBeEnabled()
  })

  it('keeps the current conversation and draft when opening a new conversation fails', async () => {
    vi.mocked(api.getModule).mockResolvedValue(baseModule)
    vi.mocked(api.getLatestModuleChat).mockResolvedValue({
      session_id: 'session-saved',
      messages: [{ id: 'm1', role: 'user', content: 'Rút gọn slide 1' }],
    })
    vi.mocked(api.startNewModuleChat).mockRejectedValueOnce(new Error('Service unavailable'))
    vi.mocked(api.chatEditModule).mockResolvedValue({
      session_id: 'session-saved', applied: false, reply: 'Đã thêm ví dụ.', edit_count: 0,
    })
    renderPage()

    const field = await screen.findByRole('textbox', { name: 'Yêu cầu chỉnh sửa' })
    await userEvent.type(field, 'Thêm ví dụ')
    await userEvent.click(await screen.findByRole('button', { name: 'Cuộc trò chuyện mới' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Không mở được cuộc trò chuyện mới.')
    expect(screen.getByRole('log')).toHaveTextContent('Rút gọn slide 1')
    expect(field).toHaveValue('Thêm ví dụ')
    await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
    await waitFor(() => expect(api.chatEditModule).toHaveBeenCalledWith('module-1', 'Thêm ví dụ', 'session-saved'))
  })

  it('restores the latest module chat-edit session, continues it, and starts a new conversation on request', async () => {
    vi.mocked(api.getModule).mockResolvedValue(baseModule)
    vi.mocked(api.getLatestModuleChat).mockResolvedValue({
      session_id: 'session-saved',
      messages: [
        { id: 'm1', role: 'user', content: 'Rút gọn slide 1' },
        { id: 'm2', role: 'assistant', content: 'Đã rút gọn slide 1.' },
      ],
    })
    vi.mocked(api.chatEditModule)
      .mockResolvedValueOnce({ session_id: 'session-saved', applied: false, reply: 'Đã thêm ví dụ.', edit_count: 0 })
      .mockResolvedValueOnce({ session_id: 'session-fresh', applied: false, reply: 'Bắt đầu mạch mới.', edit_count: 0 })

    renderPage()

    const log = await screen.findByRole('log', { name: 'Lịch sử chỉnh sửa' })
    await waitFor(() => expect(log).toHaveTextContent('Rút gọn slide 1'))
    expect(log).toHaveTextContent('Đã rút gọn slide 1.')

    const field = screen.getByRole('textbox', { name: 'Yêu cầu chỉnh sửa' })
    await userEvent.type(field, 'Thêm ví dụ')
    await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
    await waitFor(() => expect(api.chatEditModule).toHaveBeenLastCalledWith('module-1', 'Thêm ví dụ', 'session-saved'))
    expect(log).toHaveTextContent('Đã thêm ví dụ.')

    await userEvent.click(screen.getByRole('button', { name: 'Cuộc trò chuyện mới' }))
    await waitFor(() => expect(api.startNewModuleChat).toHaveBeenCalledWith('module-1'))
    expect(log).toHaveTextContent('')
    expect(screen.queryByRole('button', { name: 'Cuộc trò chuyện mới' })).not.toBeInTheDocument()

    await userEvent.type(field, 'Đổi câu hỏi')
    await userEvent.click(screen.getByRole('button', { name: 'Gửi yêu cầu' }))
    await waitFor(() => expect(api.chatEditModule).toHaveBeenLastCalledWith('module-1', 'Đổi câu hỏi', 'session-fresh'))
    expect(log).toHaveTextContent('Bắt đầu mạch mới.')
  })
})

describe('ModulePreviewPage - audit regressions (C9, C11, C18)', () => {
  it('guards navigation while an inline editor is open and clears the guard on cancel (C9)', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    vi.mocked(api.getModule).mockResolvedValue({
      ...baseModule,
      components: [{ id: 'content-1', type: 'content', version: 1, content: { markdown: 'Bài học' }, questions: [] }],
    })
    try {
      const { router } = renderPage(['/courses', '/modules/module-1'])
      await screen.findByText('Bài học')

      await userEvent.click(screen.getByRole('button', { name: 'Sửa' }))
      await act(async () => { await router.navigate(-1) })
      expect(confirm).toHaveBeenCalledTimes(1)
      expect(screen.getByRole('textbox', { name: 'Nội dung' })).toBeInTheDocument()

      await userEvent.click(screen.getByRole('button', { name: 'Hủy' }))
      await act(async () => { await router.navigate(-1) })
      expect(confirm).toHaveBeenCalledTimes(1)
      expect(await screen.findByText('Danh sách môn học')).toBeInTheDocument()
    } finally {
      confirm.mockRestore()
    }
  })

  it('resets load failure state when navigating to another moduleId (C11)', async () => {
    vi.mocked(api.getModule)
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ ...baseModule, id: 'module-2', title: 'Module Hai' })

    const { router } = renderPage(['/modules/bad'])
    expect(await screen.findByText('Không tải được mô-đun.')).toBeInTheDocument()

    await act(async () => { await router.navigate('/modules/module-2') })
    expect(await screen.findByRole('heading', { name: 'Mô-đun: Module Hai' })).toBeInTheDocument()
    expect(screen.queryByText('Không tải được mô-đun.')).not.toBeInTheDocument()
  })

  it('preserves extra fields when saving examples and explanations, and asks Moodle to append a new section (C18)', async () => {
    vi.mocked(api.getModule).mockResolvedValue({
      ...baseModule,
      moodle_course_id: 42,
      components: [
        {
          id: 'ex-1', type: 'example', version: 2,
          content: {
            meta_tag: 'keep-example',
            examples: [{ context: 'Bối cảnh cũ', analysis: 'Phân tích cũ' }],
          },
          questions: [],
        },
        {
          id: 'exp-1', type: 'explanation', version: 3,
          content: {
            meta_tag: 'keep-explanation',
            items: [{ component: 'quiz', position: 0, reasoning: 'Lập luận', explanation_text: 'Giải thích cũ' }],
          },
          questions: [],
        },
      ],
    })
    vi.mocked(api.updateComponentContent).mockResolvedValue(undefined as never)
    vi.mocked(api.getMoodleSections).mockResolvedValue([
      { id: 101, sectionnum: 0, name: 'Chung' },
      { id: 102, sectionnum: 2, name: 'Tuần 2' },
      { id: 103, sectionnum: 3, name: 'Tuần 3' },
    ])
    vi.mocked(api.publishToMoodle).mockResolvedValue({
      moodle_course_id: 42, book_cmid: 1, practice_cmid: null, quiz_cmid: null,
    } as never)

    renderPage()
    const exSection = (await screen.findByRole('heading', { name: 'Ví dụ minh họa' })).closest('section')!
    await userEvent.click(within(exSection).getByRole('button', { name: 'Sửa' }))
    await userEvent.click(within(exSection).getByRole('button', { name: 'Lưu' }))
    await waitFor(() => expect(api.updateComponentContent).toHaveBeenCalledWith(
      'module-1', 'ex-1',
      expect.objectContaining({ meta_tag: 'keep-example', examples: [{ context: 'Bối cảnh cũ', analysis: 'Phân tích cũ' }] }),
      2,
    ))

    const expSection = screen.getByRole('heading', { name: 'Giải thích đáp án' }).closest('section')!
    await userEvent.click(within(expSection).getByRole('button', { name: 'Sửa' }))
    await userEvent.click(within(expSection).getByRole('button', { name: 'Lưu' }))
    await waitFor(() => expect(api.updateComponentContent).toHaveBeenCalledWith(
      'module-1', 'exp-1',
      expect.objectContaining({
        meta_tag: 'keep-explanation',
        items: [{ component: 'quiz', position: 0, reasoning: 'Lập luận', explanation_text: 'Giải thích cũ' }],
      }),
      3,
    ))

    await userEvent.click(await screen.findByLabelText('Tạo chủ đề mới'))
    await userEvent.click(screen.getByRole('button', { name: 'Xuất bản lên Moodle' }))
    await waitFor(() => expect(api.publishToMoodle).toHaveBeenCalledWith('module-1', 0, false))
  })
})

describe('ModulePreviewPage - content that failed the source check', () => {
  const content = { id: 'content-1', type: 'content' as const, content: { markdown: 'Lesson text' }, version: 4, questions: [] }
  const blocked = {
    ...baseModule,
    components: [content],
    content_review: 'Nội dung chưa đạt kiểm tra nguồn. Hãy đối chiếu tài liệu, rồi sửa Nội dung hoặc xác nhận giữ nguyên trước khi xuất. The timeout is absent.',
  }

  it('says why exports are blocked and lets the lecturer keep the checked text as it is', async () => {
    vi.mocked(api.getModule).mockResolvedValueOnce(blocked).mockResolvedValueOnce({ ...blocked, content_review: null })
    vi.mocked(api.confirmContentReview).mockResolvedValue({ id: 'content-1', content: content.content, version: 5 })
    renderPage()

    const notice = await screen.findByRole('region', { name: 'Nội dung cần đối chiếu nguồn' })
    expect(within(notice).getByText(/The timeout is absent\./)).toBeInTheDocument()
    await userEvent.click(within(notice).getByRole('button', { name: 'Đã đối chiếu, giữ nguyên' }))

    expect(api.confirmContentReview).toHaveBeenCalledWith('module-1', 4)
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Nội dung cần đối chiếu nguồn' })).not.toBeInTheDocument())
  })

  it('keeps the notice and says so when the confirmation fails', async () => {
    vi.mocked(api.getModule).mockResolvedValue(blocked)
    vi.mocked(api.confirmContentReview).mockRejectedValue(new Error('network'))
    renderPage()

    const notice = await screen.findByRole('region', { name: 'Nội dung cần đối chiếu nguồn' })
    await userEvent.click(within(notice).getByRole('button', { name: 'Đã đối chiếu, giữ nguyên' }))

    expect(await within(notice).findByRole('alert')).toBeInTheDocument()
    expect(within(notice).getByRole('button', { name: 'Đã đối chiếu, giữ nguyên' })).toBeEnabled()
  })

  it('shows no notice when nothing needs checking', async () => {
    vi.mocked(api.getModule).mockResolvedValue({ ...blocked, content_review: null })
    renderPage()
    expect(await screen.findByText('Lesson text')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Nội dung cần đối chiếu nguồn' })).not.toBeInTheDocument()
  })
})

describe('review set section', () => {
  const draft: api.ReviewSetDetail = {
    id: 'r1', course_id: 'course-1', module_id: 'module-1', module_title: 'Test Module',
    status: 'draft', error: null, model_alias: 'fast', draft_version: 1, published_at: '2026-01-01',
    created_at: '2026-01-01', blocking_count: 0,
    concepts: [{ target: 'Khái niệm', questions: [{
      id: 'q1', stem: 'Câu hỏi mẫu', choices: ['A', 'B', 'C', 'D'], correct_index: 0,
      explanation: '', author: 'model', flag: 'Nên xem', blocking: false, sources: [],
    }] }],
  }
  const generating = { ...draft, status: 'generating' as const }

  it('offers generation, polls, and links to the ready editor', async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(api.getModule).mockResolvedValue(baseModule)
      vi.mocked(api.generateReviewSet).mockResolvedValue(generating)
      vi.mocked(api.getReviewSet).mockResolvedValue(draft)
      await act(async () => { renderPage() })
      const toc = within(screen.getByRole('navigation', { name: 'Các phần của mô-đun' }))
      expect(toc.getByRole('link', { name: 'Câu hỏi ôn tập' })).toHaveAttribute('href', '#part-review')
      const section = within(screen.getByRole('region', { name: 'Câu hỏi ôn tập' }))
      expect(section.getByText(/Tạo tối đa 3 câu cho mỗi khái niệm/)).toBeVisible()
      await act(async () => { fireEvent.click(section.getByRole('button', { name: 'Tạo câu hỏi ôn tập' })) })
      expect(api.generateReviewSet).toHaveBeenCalledWith('module-1')
      expect(section.getByRole('status')).toHaveTextContent('Đang tạo câu hỏi ôn tập')
      await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
      expect(api.getReviewSet).toHaveBeenCalledWith('r1')
      expect(section.getByText('1 câu hỏi · 1 câu cần xem lại · Đã giao')).toBeVisible()
      expect(section.getByRole('link')).toHaveAttribute('href', '/modules/module-1/review')
    } finally {
      vi.useRealTimers()
    }
  })

  it('resumes polling a review set requeued from the course page', async () => {
    vi.useFakeTimers()
    try {
      vi.mocked(api.getModule).mockResolvedValue(baseModule)
      vi.mocked(api.getModuleReviewSet).mockResolvedValue(generating)
      vi.mocked(api.getReviewSet).mockResolvedValue(draft)

      await act(async () => { renderPage() })
      const section = within(screen.getByRole('region', { name: 'Câu hỏi ôn tập' }))
      expect(section.getByRole('status')).toHaveTextContent('Đang tạo câu hỏi ôn tập')
      await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
      expect(api.getReviewSet).toHaveBeenCalledWith('r1')
      expect(section.getByRole('link', { name: 'Xem và sửa câu hỏi ôn tập' })).toBeVisible()
      expect(api.generateReviewSet).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the failure reason and deletes the old set before generating again', async () => {
    vi.mocked(api.getModule).mockResolvedValue(baseModule)
    vi.mocked(api.getModuleReviewSet).mockResolvedValue({ ...draft, status: 'failed', error: 'Thiếu tài liệu.' })
    vi.mocked(api.deleteReviewSet).mockResolvedValue({ deleted: true })
    vi.mocked(api.generateReviewSet).mockResolvedValue(generating)
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    try {
      renderPage()
      expect(await screen.findByText('Thiếu tài liệu.')).toBeVisible()
      fireEvent.click(screen.getByRole('button', { name: 'Xóa và tạo lại' }))
      expect(await screen.findByText('Đang tạo câu hỏi ôn tập…')).toBeVisible()
      expect(api.deleteReviewSet).toHaveBeenCalledWith('r1')
      expect(api.generateReviewSet).toHaveBeenCalledAfter(vi.mocked(api.deleteReviewSet))
    } finally {
      confirm.mockRestore()
    }
  })

  it('hides the section and skips the lookup for a control module', async () => {
    vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, is_control: true })
    renderPage()
    await screen.findByRole('heading', { name: 'Mô-đun: Test Module' })
    expect(screen.queryByText('Câu hỏi ôn tập')).not.toBeInTheDocument()
    expect(api.getModuleReviewSet).not.toHaveBeenCalled()
  })
})

it('reviews the saved module on request and separates warnings from confirmed evidence', async () => {
  vi.mocked(api.getModule).mockResolvedValue(baseModule)
  vi.mocked(api.reviewModule).mockResolvedValue({
    complete: false, source_count: 2,
    items: [
      { name: 'content.1', context: '', text: 'Claim one', reason: 'No support', ok: false, source: null },
      { name: 'quiz.1.answer', context: 'Question one', text: 'Choice B', reason: 'Supported', ok: true,
        source: { label: 'lesson.pdf', text: 'Source two', number: 2 } },
    ],
  })
  renderPage()
  const button = await screen.findByRole('button', { name: 'Kiểm tra bằng AI' })
  expect(api.reviewModule).not.toHaveBeenCalled()
  await userEvent.click(button)
  expect(api.reviewModule).toHaveBeenCalledWith(baseModule)
  expect(await screen.findByText(/1\/2 mục cần xem lại.*chỉ một phần/)).toBeVisible()
  expect(screen.getByText('Claim one')).toBeVisible()
  expect(screen.getByText('AI chưa tìm được đoạn nguồn liên quan.')).toBeVisible()
  expect(screen.queryByText('Choice B')).toBeNull()
  await userEvent.click(screen.getByLabelText('Hiện cả mục AI xác nhận'))
  expect(screen.getByText('Choice B')).toBeVisible()
  await userEvent.click(screen.getByText('lesson.pdf · Đoạn 2'))
  expect(screen.getByText('Source two')).toBeVisible()
})

it('keeps the last evidence review when the next check is refused', async () => {
  const refusal = 'Mỗi ngày bạn được đối chiếu tài liệu tối đa 30 lần. Hãy quay lại vào ngày mai.'
  vi.mocked(api.getModule).mockResolvedValue(baseModule)
  vi.mocked(api.reviewModule).mockResolvedValueOnce({
    complete: true, source_count: 1,
    items: [{ name: 'content.1', context: '', text: 'Claim one', reason: 'No support', ok: false, source: null }],
  }).mockRejectedValueOnce(new Error(refusal))
  renderPage()
  await userEvent.click(await screen.findByRole('button', { name: 'Kiểm tra bằng AI' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Kiểm tra lại' }))
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(screen.getByText('Claim one')).toBeVisible()
})

it('does not offer evidence review for research controls', async () => {
  vi.mocked(api.getModule).mockResolvedValue({ ...baseModule, is_control: true })
  renderPage()
  await screen.findByText(/Bản đối chứng cho nghiên cứu/)
  expect(screen.queryByRole('button', { name: 'Kiểm tra bằng AI' })).toBeNull()
})
