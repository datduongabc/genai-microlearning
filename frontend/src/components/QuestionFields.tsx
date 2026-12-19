import { Check } from 'lucide-react'
import { useEffect } from 'react'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { checkReasons } from '../lib/checkReasons'
import { questionEditSchema, type QuestionEditFormValues, type QuestionEditInput } from '../lib/formSchemas'
import { QuestionText } from './QuestionText'

export function QuestionCheckNotice({ number, blocking, reason }: { number: number; blocking: boolean; reason?: string | null }) {
  const verdict = blocking ? 'Cần xem lại' : 'Nên xem lại'
  return <>
    <span className="check-badge" data-level={blocking ? 'must' : 'advice'}>{verdict}</span>
    {reason && (
      <ul className="check-reasons" aria-label={`Lý do câu ${number} ${verdict.toLowerCase()}`}>
        {checkReasons(reason).map((item, i) => <li key={i}>{item}</li>)}
      </ul>
    )}
  </>
}

export function QuestionDisplay({ stem, choices, correctIndex, explanation }: {
  stem: string; choices: string[]; correctIndex: number; explanation: string
}) {
  return <>
    <div className="question-stem"><QuestionText text={stem} /></div>
    <ul className="choice-list">{choices.map((choice, i) => (
      <li key={i} className={`question-option ${i === correctIndex ? 'choice-key' : ''}`}>
        <span>{String.fromCharCode(65 + i)}.</span>
        <QuestionText text={choice} />
        {i === correctIndex && <Check role="img" aria-label="Đáp án đúng" className="size-4 shrink-0 mt-1" />}
      </li>
    ))}</ul>
    {explanation && <div className="text-sm muted">
      <span className="font-semibold">Giải thích</span>
      <div><QuestionText text={explanation} /></div>
    </div>}
  </>
}

export function QuestionForm({ initial, onSave, onCancel, onDirtyChange }: {
  initial: QuestionEditInput
  onSave: (values: QuestionEditFormValues) => Promise<void>
  onCancel: () => void
  onDirtyChange?: (dirty: boolean) => void
}) {
  const { register, handleSubmit, formState: { errors, isDirty, isSubmitting: saving } } = useForm<QuestionEditInput, unknown, QuestionEditFormValues>({
    resolver: zodResolver(questionEditSchema),
    defaultValues: initial,
  })

  useEffect(() => { onDirtyChange?.(isDirty) }, [isDirty, onDirtyChange])

  return <form onSubmit={handleSubmit(onSave)} noValidate className="flex flex-col gap-3">
    <fieldset disabled={saving} className="flex min-w-0 flex-col gap-3">
      <label>Câu hỏi<textarea aria-label="Câu hỏi" {...register('stem')} className="ui-input question-textarea w-full" /></label>
      {errors.stem && <p className="text-sm danger-text">{errors.stem.message}</p>}
      {initial.choices.map((_, i) => <div key={i} className="flex flex-wrap items-center gap-2">
        <input type="radio" value={String(i)} aria-label={`Đáp án ${String.fromCharCode(65 + i)}`} {...register('answer_key')} />
        <input aria-label={`Phương án ${String.fromCharCode(65 + i)}`} {...register(`choices.${i}`)} className="ui-input min-w-0 flex-1" />
        {errors.choices?.[i] && <p className="basis-full text-sm danger-text">{errors.choices[i].message}</p>}
      </div>)}
      <label>Giải thích<textarea aria-label="Giải thích" {...register('explanation')} className="ui-input question-textarea w-full" /></label>
    </fieldset>
    <div className="flashcard-actions">
      <button type="submit" disabled={saving} className="ui-button primary">{saving ? 'Đang lưu…' : 'Lưu'}</button>
      <button type="button" disabled={saving} onClick={onCancel} className="ui-button">Hủy</button>
    </div>
  </form>
}
