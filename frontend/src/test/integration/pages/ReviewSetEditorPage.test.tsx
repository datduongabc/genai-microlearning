import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { AxiosError, type AxiosResponse } from 'axios'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import * as api from '../../../api'
import { ModuleReviewSection } from '../../../components/ModuleReviewSection'
import { AuthProvider } from '../../../auth/AuthContext'
import { ReviewSetEditorPage } from '../../../pages/ReviewSetEditorPage'

vi.mock('../../../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api')>()
  return {
    ...actual, getModuleReviewSet: vi.fn(), getReviewSet: vi.fn(), saveReviewQuestions: vi.fn(),
    publishReviewSet: vi.fn(), deleteReviewSet: vi.fn(),
  }
})
vi.mock('../../../api/courses', () => ({ listCourses: async () => [] }))

const question: api.ReviewQuestion = {
  id: 'q1', stem: '__init__(self) và a*b*c\n$O(n^2)$ và $x+y$', choices: ['- 5', '2. Round Robin', '#include <stdio.h>', '$5 và $10'], correct_index: 1,
  explanation: 'Công thức lỗi $x^{$.', author: 'model', flag: 'Cần đối chiếu nguồn.', blocking: true,
  sources: [{ chunk_id: 'p1', locator: 'Trang 2', content: 'Nguồn để đối chiếu.' }],
}
const edited = { ...question, id: 'q2', stem: 'Tính lại.', flag: null, blocking: false, author: 'lecturer' as const }
const target = 'Phép cộng __init__(self)'

function draft(questions = [question], extra: Partial<api.ReviewSetDetail> = {}): api.ReviewSetDetail {
  return {
    id: 'rs1', course_id: 'c1', module_id: 'm1', module_title: 'Số học', status: 'draft',
    error: null, model_alias: 'fast', draft_version: 3, published_at: null, created_at: '2026-01-01',
    blocking_count: questions.filter((q) => q.blocking).length,
    concepts: [{ target, questions }, { target: 'Phép trừ', questions: [] }], ...extra,
  }
}

function renderPage() {
  const router = createMemoryRouter([
    { path: '/modules/:moduleId/review', element: <ReviewSetEditorPage /> },
    { path: '/modules/:moduleId', element: <p>Trang mô-đun</p> },
  ], { initialEntries: ['/modules/m1/review'] })
  return render(<AuthProvider><RouterProvider router={router} /></AuthProvider>)
}

const button = (name: string) => screen.getByRole('button', { name })

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.getModuleReviewSet).mockResolvedValue(draft())
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it('renders grouped questions, math, sources and warnings, and refuses to give a blocking set', async () => {
  const advisory = { ...question, id: 'q3', blocking: false }
  vi.mocked(api.getModuleReviewSet).mockResolvedValue(draft([question, advisory]))
  const { container } = renderPage()
  expect(await screen.findByRole('heading', { name: target })).toBeVisible()
  expect(screen.getByRole('region', { name: 'Phép trừ' })).toHaveTextContent('Chưa có câu hỏi')
  expect(screen.getAllByText('__init__(self) và a*b*c', { exact: false })[0]).toHaveTextContent('__init__(self) và a*b*c')
  expect(container.querySelector('.question-stem .question-text')?.firstChild?.textContent)
    .toBe('__init__(self) và a*b*c\n')
  for (const text of [...question.choices, question.explanation]) {
    expect(screen.getAllByText(text, { exact: false })[0]).toBeVisible()
  }
  expect(container.querySelectorAll('.question-stem .katex')).toHaveLength(4)
  expect(container.querySelector('.choice-list .katex')).toBeNull()
  expect(screen.getAllByRole('img', { name: 'Đáp án đúng' })).toHaveLength(2)
  expect(screen.getByText('Cần xem lại')).toHaveAttribute('data-level', 'must')
  expect(screen.getByText('Nên xem lại')).toHaveAttribute('data-level', 'advice')
  fireEvent.click(within(screen.getByRole('group', { name: 'Nguồn của câu 1' })).getByRole('button'))
  expect(screen.getByText('Nguồn để đối chiếu.')).toBeVisible()
  expect(button('Giao cho sinh viên')).toBeDisabled()
  expect(button('Giao cho sinh viên')).toHaveAccessibleDescription(/Hãy sửa hoặc xóa/)
})

it('renders native and display formulas in concept headings', async () => {
  const mathTarget = String.raw`Độ phức tạp \(n\) và \[n^2\]` + ' hoặc $$n^3\n+1$$'
  vi.mocked(api.getModuleReviewSet).mockResolvedValue(draft([], { concepts: [{ target: mathTarget, questions: [] }] }))
  renderPage()

  // Not by role and name: jsdom throws once for each MathML element while computing a name, so the
  // lookup needs a retry per element and runs out of time on a busy machine.
  const formulas = () => Array.from(document.querySelectorAll('h2 annotation'), (node) => node.textContent)
  await waitFor(() => expect(formulas()).toEqual(['n', 'n^2', 'n^3 +1']))
  expect(document.querySelectorAll('h2 .katex-display')).toHaveLength(2)
})

it('retains edits on a 409, guards navigation, and saves with the original version and id', async () => {
  const detail = 'Bộ câu hỏi ôn tập đã được lưu ở nơi khác. Hãy tải lại trang rồi sửa tiếp.'
  vi.mocked(api.saveReviewQuestions)
    .mockRejectedValueOnce(new AxiosError('Conflict', undefined, undefined, undefined, { status: 409, data: { detail } } as AxiosResponse))
    .mockResolvedValueOnce(draft([edited], { draft_version: 4 }))
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  renderPage()
  const edit = await screen.findByRole('button', { name: 'Sửa câu 1' })
  edit.focus()
  fireEvent.click(edit)
  const stem = screen.getByRole('textbox', { name: 'Câu hỏi' })
  await waitFor(() => expect(stem).toHaveFocus())
  fireEvent.change(stem, { target: { value: 'Tính lại.' } })
  fireEvent.click(screen.getByRole('link', { name: 'Về trang mô-đun' }))
  expect(confirm).toHaveBeenCalled()
  fireEvent.click(button('Lưu'))
  expect(await screen.findByRole('alert')).toHaveTextContent(detail)
  expect(stem).toHaveValue('Tính lại.')
  fireEvent.click(button('Lưu'))
  expect(await screen.findByText('Tính lại.')).toBeVisible()
  expect(api.saveReviewQuestions).toHaveBeenLastCalledWith('rs1', 3, [{
    id: 'q1', target, stem: 'Tính lại.', choices: question.choices, correct_index: 1, explanation: question.explanation,
  }])
})

it('adds to an empty concept, rejects duplicate choices, and deletes a question and the set with confirmation', async () => {
  vi.mocked(api.getModuleReviewSet).mockResolvedValue(draft([]))
  const added = { ...edited, stem: 'Hiệu là bao nhiêu?' }
  const empty = draft([], { draft_version: 5 })
  vi.mocked(api.saveReviewQuestions)
    .mockResolvedValueOnce({ ...empty, draft_version: 4, concepts: [{ target, questions: [] }, { target: 'Phép trừ', questions: [added] }] })
    .mockResolvedValueOnce(empty)
  vi.mocked(api.deleteReviewSet).mockResolvedValue({ deleted: true })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  renderPage()
  const group = within(await screen.findByRole('region', { name: 'Phép trừ' }))
  fireEvent.click(group.getByRole('button', { name: 'Thêm câu hỏi' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Câu hỏi' }), { target: { value: added.stem } })
  for (const letter of 'ABCD') fireEvent.change(screen.getByRole('textbox', { name: `Phương án ${letter}` }), { target: { value: '2' } })
  fireEvent.click(button('Lưu'))
  expect(await screen.findAllByText('Phương án này trùng với phương án khác')).toHaveLength(3)
  expect(api.saveReviewQuestions).not.toHaveBeenCalled()
  for (const [i, letter] of [...'BCD'].entries()) fireEvent.change(screen.getByRole('textbox', { name: `Phương án ${letter}` }), { target: { value: String(i + 3) } })
  fireEvent.click(button('Lưu'))
  expect(await group.findByText(added.stem)).toBeVisible()
  expect(api.saveReviewQuestions).toHaveBeenCalledWith('rs1', 3, [expect.objectContaining({ id: null, target: 'Phép trừ' })])
  fireEvent.click(group.getByRole('button', { name: 'Xóa câu 1' }))
  await waitFor(() => expect(api.saveReviewQuestions).toHaveBeenLastCalledWith('rs1', 4, []))
  fireEvent.click(button('Xóa bộ câu hỏi'))
  expect(await screen.findByText('Trang mô-đun')).toBeVisible()
  expect(api.deleteReviewSet).toHaveBeenCalledWith('rs1')
  expect(confirm).toHaveBeenCalledTimes(2)
  expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining('Kết quả ôn tập của sinh viên (nếu có) cũng sẽ bị xóa.'))
})

it('gives and stops giving, and prevents deleting the last published question', async () => {
  vi.mocked(api.getModuleReviewSet).mockResolvedValue(draft([edited]))
  vi.mocked(api.publishReviewSet)
    .mockResolvedValueOnce(draft([edited], { published_at: '2026-01-01' }))
    .mockResolvedValueOnce(draft([edited]))
  renderPage()
  fireEvent.click(await screen.findByRole('button', { name: 'Giao cho sinh viên' }))
  const stop = await screen.findByRole('button', { name: 'Ngừng giao' })
  expect(button('Xóa câu 1')).toBeDisabled()
  fireEvent.click(stop)
  expect(await screen.findByRole('button', { name: 'Giao cho sinh viên' })).toBeEnabled()
  expect(vi.mocked(api.publishReviewSet).mock.calls).toEqual([['rs1', true], ['rs1', false]])
})

it('polls the generating set and shows the failure reason', async () => {
  vi.useFakeTimers()
  vi.mocked(api.getModuleReviewSet).mockResolvedValue(draft([], { status: 'generating' }))
  vi.mocked(api.getReviewSet).mockResolvedValue(draft([], { status: 'failed', error: 'Tài liệu không còn.' }))
  await act(async () => { renderPage() })
  expect(screen.getByRole('status')).toHaveTextContent('Đang tạo câu hỏi ôn tập')
  expect(screen.queryByRole('button', { name: 'Xóa bộ câu hỏi' })).not.toBeInTheDocument()
  await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
  expect(api.getReviewSet).toHaveBeenCalledWith('rs1')
  expect(screen.getByRole('alert')).toHaveTextContent('Tài liệu không còn.')
  expect(button('Xóa bộ câu hỏi')).toBeEnabled()
})

it('allows retrying a failed load and shows the empty state', async () => {
  vi.mocked(api.getModuleReviewSet).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(null)
  renderPage()
  expect(await screen.findByRole('alert')).toHaveTextContent('Không tải được bộ câu hỏi ôn tập.')
  fireEvent.click(button('Thử lại'))
  expect(await screen.findByText('Mô-đun chưa có bộ câu hỏi ôn tập.')).toBeVisible()
})

it('warns about learner results before replacing a failed set from the module', async () => {
  vi.mocked(api.getModuleReviewSet).mockResolvedValue(draft([], { status: 'failed' }))
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  render(<ModuleReviewSection moduleId="m1" />)
  fireEvent.click(await screen.findByRole('button', { name: 'Xóa và tạo lại' }))
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining('Kết quả ôn tập của sinh viên (nếu có) cũng sẽ bị xóa.'))
  expect(api.deleteReviewSet).not.toHaveBeenCalled()
})
