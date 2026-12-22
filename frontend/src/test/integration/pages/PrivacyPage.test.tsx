import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../../api'
import { PrivacyPage } from '../../../pages/PrivacyPage'

describe('PrivacyPage', () => {
  afterEach(() => { vi.restoreAllMocks() })

  it.each([
    [90, 'Tin nhắn hỏi đáp được xóa hẳn sau 90 ngày.'],
    [0, /được giữ cho đến khi môn học hoặc tài khoản bị xóa/],
  ])('says how long messages are kept when the server keeps them %i days', async (days, text) => {
    vi.spyOn(api, 'getAuthOptions').mockResolvedValue({ self_registration: false, chat_retention_days: days })
    render(<PrivacyPage />)
    expect(await screen.findByText(text)).toBeInTheDocument()
  })

  it('does not claim a time when the server gave none', async () => {
    vi.spyOn(api, 'getAuthOptions').mockRejectedValue(new Error('offline'))
    render(<PrivacyPage />)
    expect(await screen.findByText(/Chưa tải được thời hạn/)).toBeInTheDocument()
  })

  it('names every service a question is sent to', () => {
    vi.spyOn(api, 'getAuthOptions').mockReturnValue(new Promise(() => {}))
    render(<PrivacyPage />)
    for (const name of ['OpenRouter', 'TypeSafe', 'Google']) expect(screen.getByText(name)).toBeInTheDocument()
  })
})
