import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, type AxiosResponse } from 'axios'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import * as api from '../../../api'
import { LearnReviewPage } from '../../../pages/LearnReviewPage'

vi.mock('../../../auth/useAuth', () => ({
  useAuth: () => ({ user: { name: 'Sinh Viên A' }, logout: vi.fn() }),
}))
vi.mock('../../../api', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../../api')>(),
  getLearnReviewSet: vi.fn(),
  answerLearnReviewQuestion: vi.fn(),
}))

const question: api.LearnReviewQuestion = {
  id: 'q1', stem: 'Tính $x+1$ với **x** bằng 2.', choices: ['2', '3', '4', '5'], answer: null,
}
const wrong: api.LearnReviewQuestion = {
  ...question, answer: { choice: 0, correct: false, correct_index: 1, explanation: 'Thay x bằng 2.' },
}
const correct: api.LearnReviewQuestion = {
  ...wrong, answer: { ...wrong.answer!, choice: 1, correct: true },
}
const weak: api.LearnReviewConcept = {
  target: 'Phép cộng', state: 'needs_review', quiz: 'wrong', questions: [question],
  sources: ['Trang 4'], cards: [{ set_id: 'fc1', front: 'Cộng 1', back: 'Số liền sau' }],
}
const open: api.LearnReviewConcept = {
  ...weak, target: 'Phép trừ', state: 'open', quiz: null,
  questions: [{ ...question, id: 'q2', stem: 'Tính hiệu.' }], sources: [], cards: [],
}
const mastered: api.LearnReviewConcept = {
  ...open, target: 'Phép chia', state: 'mastered', questions: [{ ...correct, id: 'q3', stem: 'Tính thương.' }],
}
const set = { id: 'rs1', course_id: 'c1', module_title: 'Số học', concepts: [weak, open, mastered] }

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/learn/c1/review/rs1']}>
      <Routes>
        <Route path="/learn/:courseId/review/:setId" element={<LearnReviewPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.getLearnReviewSet).mockResolvedValue(set)
})

it('opens weak concepts and shows their source and revealable card before answering', async () => {
  const { container } = renderPage()
  expect(await screen.findByRole('heading', { name: 'Ôn tập: Số học' })).toBeVisible()
  expect(screen.getByText('Không tính điểm. Kết quả quiz trên Moodle được cập nhật sau vài phút.')).toBeVisible()
  expect(screen.getByRole('link', { name: 'Về trang học' })).toHaveAttribute('href', '/learn/c1')
  expect(screen.getByRole('status')).toHaveTextContent('1 phần cần ôn lại · 1 phần đã nắm')
  expect(screen.getByText('Phép cộng').closest('details')).toHaveAttribute('open')
  expect(screen.getByText('Phép trừ').closest('details')).not.toHaveAttribute('open')
  expect(screen.getByText('Đã nắm')).toBeVisible()
  expect(screen.getByText('Bạn đã làm sai câu quiz về phần này.')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Xem lại trong tài liệu' })).toBeVisible()
  expect(screen.getByText('Trang 4')).toBeVisible()
  expect(screen.getByRole('heading', { name: 'Flashcard liên quan' })).toBeVisible()
  expect(screen.getByText('Số liền sau').closest('details')).not.toHaveAttribute('open')
  await userEvent.click(screen.getByText('Cộng 1'))
  expect(screen.getByText('Số liền sau')).toBeVisible()
  expect(screen.getByRole('link', { name: 'Mở bộ thẻ' })).toHaveAttribute('href', '/learn/c1/flashcards/fc1')
  const group = container.querySelector('.learn-review-concept[open] fieldset') as HTMLFieldSetElement
  expect(group.querySelector('legend')).toHaveTextContent('với **x** bằng 2.')
  expect(within(group).getAllByRole('radio')).toHaveLength(4)
  expect(group.querySelector('annotation')).toHaveTextContent('x+1')
  expect(group).not.toHaveTextContent('Đáp án đúng')
  expect(within(group.closest('form')!).getByRole('button', { name: 'Trả lời' })).toBeDisabled()
})

it('opens the first unmastered concept if none is weak, preserves the choice on error, and focuses feedback', async () => {
  vi.mocked(api.getLearnReviewSet).mockResolvedValue({ ...set, concepts: [mastered, open] })
  const detail = 'Giảng viên đã sửa câu hỏi. Hãy tải lại trang.'
  type Response = Awaited<ReturnType<typeof api.answerLearnReviewQuestion>>
  let resolveAnswer!: (value: Response) => void
  const response = new Promise<Response>((resolve) => { resolveAnswer = resolve })
  const submitted = { ...open.questions[0], answer: wrong.answer }
  vi.mocked(api.answerLearnReviewQuestion)
    .mockRejectedValueOnce(new AxiosError('Not found', undefined, undefined, undefined, { status: 404, data: { detail } } as AxiosResponse))
    .mockReturnValueOnce(response)
  renderPage()
  const concept = (await screen.findByText('Phép trừ')).closest('details')!
  expect(concept).toHaveAttribute('open')
  const section = within(concept)
  const radio = section.getByRole('radio', { name: '2' })
  const submit = screen.getByRole('button', { name: 'Trả lời' })
  await userEvent.click(radio)
  await userEvent.click(submit)
  expect(await screen.findByRole('alert')).toHaveTextContent(detail)
  expect(radio).toBeChecked()
  await userEvent.click(submit)
  expect(submit).toBeDisabled()
  expect(api.answerLearnReviewQuestion).toHaveBeenLastCalledWith('rs1', 'q2', 0)
  await act(async () => resolveAnswer({ question: submitted, concept: { ...open, state: 'needs_review', questions: [submitted] } }))
  expect(screen.getByText('Chưa đúng').parentElement).toHaveFocus()
  expect(section.getByText('Thay x bằng 2.')).toBeVisible()
  expect(radio).toBeChecked()
  expect(radio.closest('label')).toHaveTextContent('Bạn đã chọn')
  const correctLabel = section.getByText('Đáp án đúng').closest('label')!
  expect(correctLabel).toHaveTextContent('3')
  expect(within(correctLabel).getByRole('radio')).toBeDisabled()
  expect(section.queryByRole('button', { name: 'Trả lời' })).not.toBeInTheDocument()
  expect(screen.getByText('Bạn mới đúng 0/1 câu ở lần trả lời đầu.')).toBeVisible()
  expect(screen.getByRole('status')).toHaveTextContent('1 phần cần ôn lại · 1 phần đã nắm')
  expect(screen.queryByRole('heading', { name: 'Xem lại trong tài liệu' })).not.toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Flashcard liên quan' })).not.toBeInTheDocument()
})

it('keeps the concept order and manual disclosures when mastery changes, and renders preview feedback', async () => {
  const { container } = renderPage()
  vi.mocked(api.answerLearnReviewQuestion).mockResolvedValue({
    question: correct, concept: { ...weak, state: 'mastered', questions: [correct] },
  })
  fireEvent.click((await screen.findByText('Phép trừ')).closest('summary')!)
  await userEvent.click(screen.getAllByRole('radio', { name: '3' })[0])
  await userEvent.click(screen.getAllByRole('button', { name: 'Trả lời' })[0])
  const first = within(container.querySelector('.learn-review-concept') as HTMLElement)
  expect(await first.findByText('Đúng', { exact: true })).toBeVisible()
  const details = [...container.querySelectorAll('.learn-review-concept')]
  expect(details.map((detail) => detail.querySelector('summary')?.textContent))
    .toEqual(['Phép cộngĐã nắm', 'Phép trừ', 'Phép chiaĐã nắm'])
  expect(details.map((detail) => detail.hasAttribute('open'))).toEqual([true, true, false])
  expect(screen.getByRole('status')).toHaveTextContent('0 phần cần ôn lại · 2 phần đã nắm')
  expect(screen.queryByText('Trang 4')).not.toBeInTheDocument()
})

it('shows the hidden-set message on failure and leaves a link back', async () => {
  vi.mocked(api.getLearnReviewSet).mockRejectedValue(new Error('Not found'))
  renderPage()
  expect(await screen.findByRole('alert')).toHaveTextContent('Bộ câu hỏi có thể đã được ẩn.')
  expect(screen.getByRole('link', { name: 'Về trang học' })).toHaveAttribute('href', '/learn/c1')
})
