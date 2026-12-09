import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { usePolling } from '../../../lib/usePolling'

describe('usePolling', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('never applies an older answer after a newer one when the server is slow', async () => {
    // The first read takes longer than the interval; a second one started meanwhile would answer
    // first, and the first would then put the older status back.
    const answers: Array<(value: string) => void> = []
    const load = vi.fn(() => new Promise<string>((resolve) => { answers.push(resolve) }))
    const applied: string[] = []
    renderHook(() => usePolling(true, load, (value: string) => { applied.push(value) }, 1000))

    await act(async () => { vi.advanceTimersByTime(1000) })
    await act(async () => { vi.advanceTimersByTime(1000) })
    expect(load).toHaveBeenCalledTimes(1)

    await act(async () => { answers[0]('processing') })
    await act(async () => { vi.advanceTimersByTime(1000) })
    await act(async () => { answers[1]('embedded') })
    expect(applied).toEqual(['processing', 'embedded'])
  })

  it('stops reading once it is no longer active', async () => {
    const load = vi.fn(async () => 'x')
    const { rerender } = renderHook(({ active }) => usePolling(active, load, () => {}, 1000),
      { initialProps: { active: true } })
    await act(async () => { vi.advanceTimersByTime(1000) })
    rerender({ active: false })
    await act(async () => { vi.advanceTimersByTime(5000) })
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('drops an in-flight result if polling turns off or unmounts before it arrives', async () => {
    let resolveFirst!: (value: string) => void
    let resolveSecond!: (value: string) => void
    const load = vi.fn()
      .mockReturnValueOnce(new Promise<string>((r) => { resolveFirst = r }))
      .mockReturnValueOnce(new Promise<string>((r) => { resolveSecond = r }))
    const applied: string[] = []
    const { rerender, unmount } = renderHook(
      ({ active }) => usePolling(active, load, (value: string) => { applied.push(value) }, 1000),
      { initialProps: { active: true } },
    )

    await act(async () => { vi.advanceTimersByTime(1000) })
    rerender({ active: false })
    await act(async () => { resolveFirst('stale-after-inactive') })
    expect(applied).toEqual([])

    rerender({ active: true })
    await act(async () => { vi.advanceTimersByTime(1000) })
    unmount()
    await act(async () => { resolveSecond('stale-after-unmount') })
    expect(applied).toEqual([])
  })
})
