import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  answerLearnReviewQuestion, apiErrorMessage, getLearnReviewSet,
  type LearnReviewConcept, type LearnReviewQuestion, type LearnReviewSet,
} from "../api";
import { LearnerShell } from "../components/LearnerShell";
import { QuestionText } from "../components/QuestionText";
import { useDocumentTitle } from "../lib/documentTitle";

export function LearnReviewPage() {
  const { courseId = "", setId = "" } = useParams();
  return <LearnReview key={`${courseId}/${setId}`} courseId={courseId} setId={setId} />;
}

function LearnReview({ courseId, setId }: { courseId: string; setId: string }) {
  const [set, setSet] = useState<LearnReviewSet | null>(null);
  const [failed, setFailed] = useState(false);
  const [updates, setUpdates] = useState(() => new Map<string, LearnReviewConcept>());
  const title = set ? `Ôn tập: ${set.module_title}` : null;
  useDocumentTitle(title);

  useEffect(() => {
    let cancelled = false;
    getLearnReviewSet(setId).then(
      (loaded) => {
        if (cancelled) return;
        if (loaded.course_id === courseId) setSet(loaded);
        else setFailed(true);
      },
      () => !cancelled && setFailed(true),
    );
    return () => {
      cancelled = true;
    };
  }, [courseId, setId]);

  const initial = set?.concepts ?? [];
  const concepts = initial.map((concept) => updates.get(concept.target) ?? concept);
  const hasWeakConcept = initial.some((concept) => concept.state === "needs_review");
  const firstOpen = initial.findIndex((concept) => concept.state !== "mastered");

  return (
    <LearnerShell>
      <p className="learn-back"><Link to={`/learn/${courseId}`} className="link-action">Về trang học</Link></p>
      {failed ? (
        <p role="alert" className="ui-alert">Không tải được bộ câu hỏi ôn tập. Bộ câu hỏi có thể đã được ẩn.</p>
      ) : !set ? (
        <p role="status" className="muted">Đang tải…</p>
      ) : (
        <div className="learn-review">
          <h1 className="page-title">{title}</h1>
          <p className="muted">Không tính điểm. Kết quả quiz trên Moodle được cập nhật sau vài phút.</p>
          <p role="status" aria-live="polite">
            {concepts.filter((concept) => concept.state === "needs_review").length} phần cần ôn lại ·{" "}
            {concepts.filter((concept) => concept.state === "mastered").length} phần đã nắm
          </p>
          {concepts.map((concept, index) => (
            <ReviewConcept key={concept.target} concept={concept} initial={initial[index]}
              initiallyOpen={hasWeakConcept ? initial[index].state === "needs_review" : index === firstOpen}
              courseId={courseId} setId={set.id}
              onUpdate={(updated) => setUpdates((previous) => new Map(previous).set(concept.target, updated))} />
          ))}
        </div>
      )}
    </LearnerShell>
  );
}

function ReviewConcept({ concept, initial, initiallyOpen, courseId, setId, onUpdate }: {
  concept: LearnReviewConcept;
  initial: LearnReviewConcept;
  initiallyOpen: boolean;
  courseId: string;
  setId: string;
  onUpdate: (concept: LearnReviewConcept) => void;
}) {
  // One pending answer per concept keeps an older response from overwriting newer progress.
  const [pending, setPending] = useState(false);
  return (
    <details className="ui-card learn-review-concept" open={initiallyOpen}>
      <summary>
        <QuestionText text={concept.target} />
        {concept.state === "needs_review" && <span className="check-badge" data-level="advice">Cần ôn lại</span>}
        {concept.state === "mastered" && <span className="check-badge learn-review-mastered">Đã nắm</span>}
      </summary>
      <div className="learn-review-content">
        {concept.state === "needs_review" && (
          <div className="learn-review-help">
            <p>{concept.quiz === "wrong" ? "Bạn đã làm sai câu quiz về phần này."
              : `Bạn mới đúng ${concept.questions.filter((question) => question.answer?.correct).length}/${concept.questions.length} câu ở lần trả lời đầu.`}</p>
            {concept.sources.length > 0 && (
              <div>
                <h2>Xem lại trong tài liệu</h2>
                <ul className="list-disc pl-5">{concept.sources.map((source) => <li key={source}>{source}</li>)}</ul>
              </div>
            )}
            {concept.cards.length > 0 && (
              <div>
                <h2>Flashcard liên quan</h2>
                <ul className="learn-review-cards">
                  {concept.cards.map((card, index) => (
                    <li key={`${card.set_id}/${index}`}>
                      <details>
                        <summary><QuestionText text={card.front} /></summary>
                        <p><QuestionText text={card.back} /></p>
                        <Link className="link-action" to={`/learn/${courseId}/flashcards/${card.set_id}`}>Mở bộ thẻ</Link>
                      </details>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}
        {initial.questions.map((question) => (
          <ReviewQuestion key={question.id}
            question={concept.questions.find((current) => current.id === question.id) ?? question}
            pending={pending}
            onAnswer={async (choice) => {
              setPending(true);
              try {
                const response = await answerLearnReviewQuestion(setId, question.id, choice);
                onUpdate(response.concept);
                return response.question;
              } finally {
                setPending(false);
              }
            }} />
        ))}
      </div>
    </details>
  );
}

function ReviewQuestion({ question, pending, onAnswer }: {
  question: LearnReviewQuestion;
  pending: boolean;
  onAnswer: (choice: number) => Promise<LearnReviewQuestion>;
}) {
  const name = useId();
  const [choice, setChoice] = useState<number | null>(null);
  const [feedback, setFeedback] = useState<LearnReviewQuestion | null>(null);
  const [error, setError] = useState("");
  const result = useRef<HTMLDivElement>(null);
  // Preview feedback is kept on this screen even though the server does not store it.
  const shown = feedback ?? question;
  const answer = shown.answer;

  useEffect(() => {
    if (feedback) result.current?.focus();
  }, [feedback]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (choice === null || pending || answer) return;
    setError("");
    try {
      setFeedback(await onAnswer(choice));
    } catch (err) {
      setError(apiErrorMessage(err, "Bạn có thể thử gửi lại."));
    }
  }

  return (
    <form className="learn-review-question" onSubmit={submit}>
      <fieldset disabled={pending || !!answer}>
        <legend><QuestionText text={shown.stem} /></legend>
        {shown.choices.map((option, index) => (
          <label className="learn-review-option" key={index}>
            <input type="radio" name={name} checked={(answer ? answer.choice : choice) === index}
              onChange={() => setChoice(index)} />
            <span className="min-w-0">
              <QuestionText text={option} />
              {answer?.correct_index === index && <strong className="success-text">Đáp án đúng</strong>}
              {answer && !answer.correct && answer.choice === index && <strong className="danger-text">Bạn đã chọn</strong>}
            </span>
          </label>
        ))}
      </fieldset>
      {answer ? (
        <div ref={result} tabIndex={-1} className="learn-review-result">
          <p className={`font-semibold ${answer.correct ? "success-text" : "danger-text"}`}>{answer.correct ? "Đúng" : "Chưa đúng"}</p>
          <p><QuestionText text={answer.explanation} /></p>
        </div>
      ) : (
        <button type="submit" className="ui-button primary" disabled={choice === null || pending}>Trả lời</button>
      )}
      {error && <p role="alert" className="danger-text">Không gửi được câu trả lời. {error}</p>}
    </form>
  );
}
