import { toast } from 'sonner'

// Every result of an action or a job is a toast, in one corner of the screen; only a field's own
// mistake or a page that could not load is written on the page. A failure stays until closed,
// since it often needs reading twice and the lecturer may be looking elsewhere when a job ends.
// The same `id` on both: doing the action again takes its old failure away, so that a mistake the
// lecturer has put right is not still on the screen next to the result.
export function notifyDone(text: string, id?: string) {
  if (id) clearFailure(id)
  toast.success(text)
}

export function clearFailure(id: string) {
  toast.dismiss(id)
}

export function notifyFailed(text: string, id?: string) {
  toast.error(text, { duration: Infinity, id })
}
