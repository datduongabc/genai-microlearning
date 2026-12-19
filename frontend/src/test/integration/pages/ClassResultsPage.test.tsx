import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { AxiosError, type AxiosResponse } from 'axios'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '../../../api/client'
import type { ClassResults } from '../../../api/courses'
import { AuthProvider } from '../../../auth/AuthContext'
import { ClassResultsPage } from '../../../pages/ClassResultsPage'

const stats = { students: 12, wrong: 7, top_wrong: { text: 'Phương án $x^2$', count: 5 } }
const results: ClassResults = {
  min_students: 5,
  modules: [
    {
      id: 'module-1', title: 'Cây nhị phân', document: { id: 'doc-1', filename: 'Cây.pdf' },
      weak_count: 2, has_review_set: true,
      concepts: [
        {
          target: 'Chiều cao $h$', weak: true, quiz: { stem: 'Tính $h$ của cây.', stats },
          review: {
            finished: { students: 9, mastered: 6 }, recovered: { students: 6, mastered: 4 },
            questions: [
              { id: 'q1', stem: 'Tìm chiều cao $h_1$.', weak: true, stats },
              { id: 'q2', stem: 'Tìm chiều cao $h_2$.', weak: false, stats: null },
            ],
          },
        },
        {
          target: 'Nút gốc', weak: true, quiz: null,
          review: {
            finished: { students: 5, mastered: 1 }, recovered: null,
            questions: [{ id: 'q3', stem: 'Nút nào là nút gốc?', weak: false, stats: null }],
          },
        },
      ],
    },
    {
      id: 'module-2', title: 'Đồ thị', document: { id: 'doc-2', filename: 'Đồ thị.pdf' },
      weak_count: 1, has_review_set: false,
      concepts: [
        { target: 'Cạnh có hướng', weak: true, quiz: { stem: 'Hướng nào đúng?', stats }, review: null },
        {
          target: 'Đỉnh', weak: false,
          quiz: { stem: 'Đỉnh nào đúng?', stats: { students: 5, wrong: 0, top_wrong: null } }, review: null,
        },
      ],
    },
  ],
}

const endpoint = '/courses/course-1/class-results'
const course = { id: 'course-1', name: 'Cấu trúc dữ liệu' }

function renderPage() {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={['/courses/course-1/results']}>
        <Routes><Route path="/courses/:courseId/results" element={<ClassResultsPage />} /></Routes>
      </MemoryRouter>
    </AuthProvider>,
  )
}

function mockResponse(data: ClassResults) {
  return vi.spyOn(api, 'get').mockImplementation(async (path) => ({ data: path === '/courses' ? [course] : data }))
}

beforeEach(() => localStorage.clear())
afterEach(() => vi.restoreAllMocks())

it('shows the class results in API order with readable questions, maths, and links to edit', async () => {
  const request = mockResponse(results)
  renderPage()

  expect(screen.getByText('Đang tải…')).toBeInTheDocument()
  expect(await screen.findByText('3 khái niệm cả lớp còn yếu')).toBeInTheDocument()
  expect(request).toHaveBeenCalledWith(endpoint, { signal: expect.any(AbortSignal) })
  expect(screen.getByRole('heading', { name: 'Kết quả lớp', level: 1 })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: course.name })).toHaveAttribute('href', '/courses/course-1')
  expect(screen.getByText('Số liệu tính theo lần trả lời đầu tiên của mỗi sinh viên và chỉ hiện khi có từ 5 sinh viên. Không hiện tên sinh viên.')).toBeInTheDocument()

  const [treeCard, graphCard] = screen.getAllByRole('article')
  const tree = within(treeCard!)
  const graph = within(graphCard!)
  const targets = Array.from(treeCard!.querySelectorAll('h3'))
  expect(tree.getByRole('link', { name: 'Cây nhị phân' })).toHaveAttribute('href', '/modules/module-1')
  expect(tree.getByText('Cây.pdf')).toBeInTheDocument()
  expect(targets.map((h) => h.textContent)).toEqual([expect.stringContaining('Chiều cao'), 'Nút gốc'])
  expect(tree.getAllByText('Cả lớp còn yếu')).toHaveLength(2)
  expect(tree.getByText('Quiz trên Moodle:').parentElement).toHaveTextContent('Quiz trên Moodle: 7/12 sinh viên làm sai')
  expect(tree.getByText('Quiz trên Moodle:').parentElement?.nextElementSibling).toHaveAttribute('aria-hidden', 'true')
  expect(tree.getByText('Quiz trên Moodle:').parentElement?.nextElementSibling?.firstElementChild).toHaveStyle({ width: `${7 / 12 * 100}%` })
  expect(tree.getAllByText(/Chọn nhầm nhiều nhất/)[0]).toHaveTextContent('(5 sinh viên)')
  expect(tree.getAllByText('Phương án', { exact: false })[0]?.querySelector('.katex')).toBeInTheDocument()
  expect(tree.getByText(/^Tính/).querySelector('.katex')).toBeInTheDocument()
  expect(targets[0]?.querySelector('.katex')).toBeInTheDocument()
  expect(tree.getAllByText('Sau khi ôn tập:')[0]?.parentElement).toHaveTextContent('6/9 sinh viên đã nắm')
  expect(tree.getByText('Trong số làm sai quiz, 4/6 đã nắm sau khi ôn')).toBeInTheDocument()

  const details = tree.getAllByText('Từng câu ôn tập')[0]!.closest('details')!
  expect(details).not.toHaveAttribute('open')
  await userEvent.click(within(details).getByText('Từng câu ôn tập'))
  expect(details).toHaveAttribute('open')
  expect(within(details).getAllByText(/^Tìm chiều cao/, { selector: 'span.question-text' })[0]).toBeVisible()
  expect(within(details).getByText('Nên xem lại câu này')).toBeVisible()
  expect(within(details).getByText('7/12 sinh viên làm sai')).toBeVisible()
  expect(within(details).getByText('Chưa đủ dữ liệu')).toBeVisible()

  expect(tree.getAllByRole('link', { name: 'Sửa bài giảng và quiz' })[0]).toHaveAttribute('href', '/modules/module-1#part-quiz')
  expect(tree.getAllByRole('link', { name: 'Sửa câu hỏi ôn tập' })[0]).toHaveAttribute('href', '/modules/module-1/review')
  expect(tree.queryByRole('link', { name: 'Tạo câu hỏi ôn tập' })).not.toBeInTheDocument()
  expect(graph.getByRole('link', { name: 'Tạo câu hỏi ôn tập' })).toHaveAttribute('href', '/modules/module-2#part-review')
  expect(graph.queryByText('Sau khi ôn tập:')).not.toBeInTheDocument()
  expect(graph.getByText('0/5 sinh viên làm sai')).toBeInTheDocument()
  expect(graph.getAllByText(/Chọn nhầm nhiều nhất/)).toHaveLength(1)
  expect(screen.getAllByText(/hãy xuất bản lại mô-đun lên Moodle/)).toHaveLength(1)
})

it.each([
  [false, 'Chưa đủ dữ liệu để biết khái niệm nào cả lớp còn yếu.'],
  [true, 'Trong số các khái niệm đã có đủ dữ liệu, cả lớp chưa có khái niệm nào còn yếu.'],
])('distinguishes zero weak concepts from insufficient data when data is available: %s', async (hasData, summary) => {
  const module = results.modules[0]!
  const [concept] = module.concepts
  mockResponse({ min_students: 6, modules: [{
    ...module,
    weak_count: 0,
    concepts: [{
      ...concept!,
      weak: false,
      quiz: { stem: 'Tính chiều cao của cây.', stats: hasData ? { students: 6, wrong: 1, top_wrong: null } : null },
      review: { finished: null, recovered: null, questions: [] },
    }],
  }] })
  renderPage()
  expect(await screen.findByText(summary)).toBeInTheDocument()
  expect(screen.getByText(/chỉ hiện khi có từ 6 sinh viên/)).toBeInTheDocument()
  expect(screen.queryByText('Cả lớp còn yếu')).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Sửa bài giảng và quiz' })).not.toBeInTheDocument()
  expect(screen.getAllByText('Chưa đủ dữ liệu')).toHaveLength(hasData ? 2 : 3)
})

it('explains how to get results when no module has quiz or review questions', async () => {
  mockResponse({ min_students: 5, modules: [] })
  renderPage()
  expect(await screen.findByRole('heading', { name: 'Chưa có kết quả lớp' })).toBeInTheDocument()
  expect(screen.getByText('Chưa có mô-đun nào được xuất bản lên Moodle và chưa có bộ câu hỏi ôn tập.')).toBeInTheDocument()
  expect(screen.getByText('Mở một mô-đun để xuất bản lên Moodle hoặc tạo câu hỏi ôn tập.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Về môn học' })).toHaveAttribute('href', '/courses/course-1')
})

it('shows a private or missing course as not found', async () => {
  vi.spyOn(api, 'get').mockImplementation(async (path) => {
    if (path === '/courses') return { data: [] }
    throw new AxiosError('404', undefined, undefined, undefined, { status: 404 } as AxiosResponse)
  })
  renderPage()
  expect(await screen.findByRole('alert')).toHaveTextContent('Không tìm thấy môn học.')
  expect(screen.queryByRole('button', { name: 'Thử lại' })).not.toBeInTheDocument()
})

it('can retry when results fail to load', async () => {
  const empty = { min_students: 5, modules: [] }
  let failed = false
  const request = vi.spyOn(api, 'get').mockImplementation(async (path) => {
    if (path === '/courses') return { data: [course] }
    if (!failed) {
      failed = true
      throw new Error('offline')
    }
    return { data: empty }
  })
  renderPage()
  expect(await screen.findByRole('alert')).toHaveTextContent('Không tải được kết quả lớp.')
  await userEvent.click(screen.getByRole('button', { name: 'Thử lại' }))
  expect(await screen.findByRole('heading', { name: 'Chưa có kết quả lớp' })).toBeInTheDocument()
  expect(request.mock.calls.filter(([path]) => path === endpoint)).toHaveLength(2)
})
