import { useEffect } from 'react'

export function useEditorFocus() {
  // Each editor swaps its "Sửa" button for fields and back, and the browser drops the keyboard focus
  // on the page body when the focused button goes. Focus is put back in the same editor instead.
  useEffect(() => {
    // Taken while the element is still in the page: a removed node no longer has its ancestors.
    let last: { element: HTMLElement; scope: Element | null } | null = null
    const remember = (e: FocusEvent) => {
      const element = e.target as HTMLElement
      last = { element, scope: element.closest('[data-edit-scope]') }
    }
    const observer = new MutationObserver(() => {
      if (!last?.scope?.isConnected || last.element.isConnected || document.activeElement !== document.body) return
      const { scope } = last
      last = null
      ;(scope.querySelector<HTMLElement>('textarea, input, select') ?? scope.querySelector<HTMLElement>('[data-edit-trigger]'))?.focus()
    })
    document.addEventListener('focusin', remember)
    observer.observe(document.body, { childList: true, subtree: true })
    return () => { document.removeEventListener('focusin', remember); observer.disconnect() }
  }, [])
}
