import axios from 'axios'
import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { getClassResults, type ClassResultConcept, type ClassResults, type ClassResultStats } from '../api/courses'
import { AppShell } from '../components/AppShell'
import { QuestionText } from '../components/QuestionText'
import { useCourseCrumbs } from '../lib/useCourseCrumbs'

const NOT_ENOUGH = 'Chưa đủ dữ liệu'

function WrongAnswers({ stats, quiz = false }: { stats: ClassResultStats | null; quiz?: boolean }) {
  return (
    <div className="space-y-1">
      <p>{quiz && <strong>Quiz trên Moodle: </strong>}{stats
        ? `${stats.wrong}/${stats.students} sinh viên làm sai`
        : <span className="muted">{NOT_ENOUGH}</span>}</p>
      {quiz && stats && (
        <div className="h-1.5 max-w-64 overflow-hidden rounded-full bg-gray-100" aria-hidden="true">
          <div className="h-full rounded-full bg-accent" style={{ width: `${stats.wrong / stats.students * 100}%` }} />
        </div>
      )}
      {stats?.top_wrong && (
        <p className="secondary">Chọn nhầm nhiều nhất: "<QuestionText text={stats.top_wrong.text} />" ({stats.top_wrong.count} sinh viên)</p>
      )}
    </div>
  )
}

function ConceptResult({ concept, modulePath, hasReviewSet, showPublishNote }: {
  concept: ClassResultConcept; modulePath: string; hasReviewSet: boolean; showPublishNote: boolean
}) {
  const { target, weak, quiz, review } = concept
  return (
    <li className="space-y-3 px-4 py-4 text-sm sm:px-6">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="min-w-0 text-base font-semibold"><QuestionText text={target} /></h3>
        {weak && <span className="rounded-full bg-red-100 px-2.5 py-0.5 text-xs font-semibold text-red-800">Cả lớp còn yếu</span>}
      </div>
      {quiz && (
        <div className="space-y-2">
          <p className="secondary">Câu hỏi: <QuestionText text={quiz.stem} /></p>
          <WrongAnswers stats={quiz.stats} quiz />
        </div>
      )}
      {review && (
        <div className="space-y-1">
          <p><strong>Sau khi ôn tập: </strong>{review.finished
            ? `${review.finished.mastered}/${review.finished.students} sinh viên đã nắm`
            : <span className="muted">{NOT_ENOUGH}</span>}</p>
          {quiz && <p>{review.recovered
            ? `Trong số làm sai quiz, ${review.recovered.mastered}/${review.recovered.students} đã nắm sau khi ôn`
            : <>Trong số làm sai quiz: <span className="muted">{NOT_ENOUGH}</span></>}</p>}
          <details className="pt-1">
            <summary className="link-action cursor-pointer">Từng câu ôn tập</summary>
            <ol className="mt-2 space-y-3 border-l pl-3">
              {review.questions.map((question) => (
                <li key={question.id} className="space-y-1">
                  <p><QuestionText text={question.stem} /></p>
                  {question.weak && <p className="font-semibold danger-text">Nên xem lại câu này</p>}
                  <WrongAnswers stats={question.stats} />
                </li>
              ))}
            </ol>
          </details>
        </div>
      )}
      {weak && (
        <div className="space-y-1">
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            <Link className="link-action underline underline-offset-2" to={`${modulePath}#part-quiz`}>Sửa bài giảng và quiz</Link>
            {review
              ? <Link className="link-action underline underline-offset-2" to={`${modulePath}/review`}>Sửa câu hỏi ôn tập</Link>
              : !hasReviewSet && <Link className="link-action underline underline-offset-2" to={`${modulePath}#part-review`}>Tạo câu hỏi ôn tập</Link>}
          </div>
          {showPublishNote && <p className="muted">Sau khi sửa câu quiz, hãy xuất bản lại mô-đun lên Moodle. Số liệu của câu đã sửa sẽ được tính lại từ đầu.</p>}
        </div>
      )}
    </li>
  )
}

function Results({ results, courseId }: { results: ClassResults; courseId: string }) {
  const { modules, min_students } = results
  const weakCount = modules.reduce((count, module) => count + module.weak_count, 0)
  const concepts = modules.flatMap((module) => module.concepts)
  const firstWeak = concepts.find((concept) => concept.weak)
  const hasData = concepts.some(({ quiz, review }) => quiz?.stats || review?.finished)

  return (
    <div className="class-results space-y-5 [overflow-wrap:anywhere]">
      <p className="text-sm secondary">Số liệu tính theo lần trả lời đầu tiên của mỗi sinh viên và chỉ hiện khi có từ {min_students} sinh viên. Không hiện tên sinh viên.</p>
      {modules.length === 0 ? (
        <section className="space-y-2 rounded-xl border bg-background p-4 sm:p-6">
          <h2 className="font-semibold">Chưa có kết quả lớp</h2>
          <p className="text-sm">Chưa có mô-đun nào được xuất bản lên Moodle và chưa có bộ câu hỏi ôn tập.</p>
          <p className="text-sm">Mở một mô-đun để xuất bản lên Moodle hoặc tạo câu hỏi ôn tập.</p>
          <Link className="link-action underline underline-offset-2" to={`/courses/${courseId}`}>Về môn học</Link>
        </section>
      ) : (
        <>
          <p className="font-semibold" role="status">{weakCount > 0
            ? `${weakCount} khái niệm cả lớp còn yếu`
            : hasData
              ? 'Trong số các khái niệm đã có đủ dữ liệu, cả lớp chưa có khái niệm nào còn yếu.'
              : 'Chưa đủ dữ liệu để biết khái niệm nào cả lớp còn yếu.'}</p>
          {modules.map((module) => {
            const modulePath = `/modules/${module.id}`
            return (
              <article key={module.id} className="rounded-xl border bg-background">
                <header className="space-y-1 rounded-t-xl bg-gray-50 px-4 py-4 sm:px-6">
                  <h2 className="text-lg font-semibold">
                    <Link to={modulePath} className="text-accent underline underline-offset-2">{module.title}</Link>
                  </h2>
                  <p className="text-sm secondary">{module.document.filename}</p>
                </header>
                <ul className="divide-y border-t">
                  {module.concepts.map((concept) => (
                    <ConceptResult key={concept.target} concept={concept} modulePath={modulePath}
                      hasReviewSet={module.has_review_set} showPublishNote={concept === firstWeak} />
                  ))}
                </ul>
              </article>
            )
          })}
        </>
      )}
    </div>
  )
}

export function ClassResultsPage() {
  const { courseId } = useParams<{ courseId: string }>()
  return <CourseResults key={courseId} courseId={courseId!} />
}

function CourseResults({ courseId }: { courseId: string }) {
  const crumbs = useCourseCrumbs(courseId)
  const [state, setState] = useState<ClassResults | 'not-found' | 'failed' | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    getClassResults(courseId, controller.signal).then(
      (results) => { if (!controller.signal.aborted) setState(results) },
      (error) => {
        if (controller.signal.aborted) return
        setState(axios.isAxiosError(error) && error.response?.status === 404 ? 'not-found' : 'failed')
      },
    )
    return () => controller.abort()
  }, [courseId, attempt])

  return (
    <AppShell title="Kết quả lớp" crumbs={crumbs}>
      {state === null ? <p role="status" className="text-sm muted">Đang tải…</p>
        : state === 'not-found' ? <p role="alert" className="text-sm danger-text">Không tìm thấy môn học.</p>
        : state === 'failed' ? (
          <>
            <p role="alert" className="text-sm danger-text">Không tải được kết quả lớp.</p>
            <button type="button" className="ui-button mt-3" onClick={() => {
              setState(null)
              setAttempt((n) => n + 1)
            }}>Thử lại</button>
          </>
        ) : <Results results={state} courseId={courseId} />}
    </AppShell>
  )
}
