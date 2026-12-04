import axios, { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, apiErrorMessage, blobErrorMessage, clearStoredAuth, fetchWithAuth, navigation } from '../../../api/client'

function failure(status: number, data: unknown = {}, requestConfig?: InternalAxiosRequestConfig) {
  const config = requestConfig ?? ({ headers: {} } as InternalAxiosRequestConfig)
  const response = { status, statusText: '', data, headers: {}, config } as AxiosResponse
  return new AxiosError(`Request failed with status code ${status}`, 'ERR_BAD_REQUEST', config, null, response)
}

describe('apiErrorMessage', () => {
  it('uses the message the server sent', () => {
    expect(apiErrorMessage(failure(409, { detail: 'Tài liệu đang xử lý' }), 'fallback')).toBe('Tài liệu đang xử lý')
  })

  it('joins the messages of a validation error and drops the technical prefix', () => {
    const error = failure(422, {
      detail: [
        { msg: 'Value error, Họ tên không được để trống', loc: ['body', 'name'] },
        { msg: 'String should have at most 100 characters', loc: ['body', 'name'] },
      ],
    })

    expect(apiErrorMessage(error, 'fallback')).toBe(
      'Họ tên không được để trống. String should have at most 100 characters',
    )
  })

  it('explains a refused request rate in words', () => {
    expect(apiErrorMessage(failure(429, { error: 'Rate limit exceeded: 10 per 1 minute' }), 'fallback')).toMatch(
      /quá nhanh/i,
    )
  })

  it('shows the wait the server states when it locks an account out', () => {
    const detail = 'Đăng nhập sai quá nhiều lần, vui lòng thử lại sau 1 phút.'

    expect(apiErrorMessage(failure(429, { detail }), 'fallback')).toBe(detail)
  })

  it('explains a body that is too large', () => {
    expect(apiErrorMessage(failure(413, { detail: 'Request body too large' }), 'fallback')).toBe(
      'Dữ liệu gửi lên quá lớn.',
    )
  })

  it.each([
    ['a network error', new Error('Network Error')],
    ['a body with no message', failure(500, { something: 'else' })],
    ['an empty message', failure(400, { detail: '' })],
    ['an empty list of messages', failure(422, { detail: [] })],
    ['nothing at all', undefined],
  ])('falls back for %s', (_name, error) => {
    expect(apiErrorMessage(error, 'fallback')).toBe('fallback')
  })
})

describe('blobErrorMessage', () => {
  it('reads JSON error details from a blob response and falls back for non-JSON blobs', async () => {
    const blobErr = failure(400, new Blob([JSON.stringify({ detail: 'Sai định dạng' })]))
    expect(await blobErrorMessage(blobErr, 'fallback')).toBe('Sai định dạng')

    const htmlBlobErr = failure(502, new Blob(['<html>bad gateway</html>']))
    expect(await blobErrorMessage(htmlBlobErr, 'fallback')).toBe('fallback')
  })
})

describe('fetchWithAuth', () => {
  beforeEach(() => {
    clearStoredAuth()
    localStorage.clear()
    vi.restoreAllMocks()
  })

  afterEach(() => {
    clearStoredAuth()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('refreshes once on 401 and signs out when no refresh token exists', async () => {
    const navSpy = vi.spyOn(navigation, 'toLogin').mockImplementation(() => {})
    localStorage.setItem('auth', JSON.stringify({ token: 'expired', refreshToken: 'rt-1' }))
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(new Response('ok', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    vi.spyOn(axios, 'post').mockResolvedValueOnce({ data: { access_token: 'fresh', refresh_token: 'rt-2' } })

    const res = await fetchWithAuth('/courses/c1/chat', { method: 'POST', headers: { 'X-Test': '1' } })
    expect(res.status).toBe(200)
    const retryHeaders = new Headers(fetchMock.mock.calls[1][1].headers)
    expect(retryHeaders.get('X-Test')).toBe('1')
    expect(retryHeaders.get('Authorization')).toBe('Bearer fresh')
    expect(navSpy).not.toHaveBeenCalled()

    localStorage.setItem('auth', JSON.stringify({ token: 'expired', refreshToken: null }))
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 401 }))
    const rejected = await fetchWithAuth('/courses/c1/chat', { method: 'POST' })
    expect(rejected.status).toBe(401)
    expect(navSpy).toHaveBeenCalledOnce()
  })

  it('keeps headers supplied as a Headers instance or tuple list alongside Authorization', async () => {
    localStorage.setItem('auth', JSON.stringify({ token: 'tok', refreshToken: 'rt' }))
    const fetchMock = vi.fn().mockResolvedValue(new Response('ok', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)

    await fetchWithAuth('/courses/c1/chat', {
      method: 'POST',
      headers: new Headers({ 'X-Trace': 'abc', 'Content-Type': 'application/json' }),
    })
    const fromHeaders = new Headers(fetchMock.mock.calls[0][1].headers)
    expect(fromHeaders.get('X-Trace')).toBe('abc')
    expect(fromHeaders.get('Content-Type')).toBe('application/json')
    expect(fromHeaders.get('Authorization')).toBe('Bearer tok')

    await fetchWithAuth('/courses/c1/chat', {
      method: 'POST',
      headers: [['X-Tuple', 'yes']],
    })
    const fromTuples = new Headers(fetchMock.mock.calls[1][1].headers)
    expect(fromTuples.get('X-Tuple')).toBe('yes')
    expect(fromTuples.get('Authorization')).toBe('Bearer tok')
  })
})

describe('the session refresh behind every request', () => {
  const originalAdapter = api.defaults.adapter
  let refresh: ReturnType<typeof vi.spyOn>
  let toLogin: ReturnType<typeof vi.spyOn>
  let seen: string[]

  function store(token: string, refreshToken: string) {
    localStorage.setItem('auth', JSON.stringify({ token, refreshToken }))
  }

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    clearStoredAuth()
    localStorage.clear()
    seen = []
    toLogin = vi.spyOn(navigation, 'toLogin').mockImplementation(() => {})
    refresh = vi.spyOn(axios, 'post')
    // The server accepts only the access token 'good'; anything else is a 401.
    api.defaults.adapter = async (config) => {
      const bearer = String(config.headers.Authorization ?? '')
      seen.push(bearer)
      if (bearer === 'Bearer good') {
        return { data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config } as AxiosResponse
      }
      throw failure(401)
    }
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    clearStoredAuth()
    api.defaults.adapter = originalAdapter
  })

  it('renews an expired access token once and repeats the request with the new one', async () => {
    store('stale', 'refresh-1')
    refresh.mockResolvedValue({ data: { access_token: 'good', refresh_token: 'refresh-2' } })

    const response = await api.get('/courses')

    expect(response.status).toBe(200)
    expect(seen).toEqual(['Bearer stale', 'Bearer good'])
    expect(JSON.parse(localStorage.getItem('auth')!)).toEqual({ token: 'good', refreshToken: 'refresh-2' })
    expect(toLogin).not.toHaveBeenCalled()
  })

  it('renews only once when several requests find the token expired together', async () => {
    store('stale', 'refresh-1')
    refresh.mockResolvedValue({ data: { access_token: 'good', refresh_token: 'refresh-2' } })

    const responses = await Promise.all([api.get('/a'), api.get('/b'), api.get('/c')])

    expect(responses.map((r) => r.status)).toEqual([200, 200, 200])
    expect(refresh).toHaveBeenCalledTimes(1)
  })

  it('signs the user out when the server says the session is over', async () => {
    store('stale', 'refresh-1')
    refresh.mockRejectedValue(failure(401))

    const request = api.get('/courses')
    const settled = request.catch((error) => error)
    await vi.advanceTimersByTimeAsync(1000)

    expect((await settled).response.status).toBe(401)
    expect(localStorage.getItem('auth')).toBeNull()
    expect(toLogin).toHaveBeenCalled()
  })

  it('keeps the session when the server cannot be reached at all', async () => {
    store('stale', 'refresh-1')
    refresh.mockRejectedValue(new AxiosError('Network Error', 'ERR_NETWORK'))

    const request = api.get('/courses')
    const settled = request.catch((error) => error)
    await vi.advanceTimersByTimeAsync(1000)

    await settled
    expect(localStorage.getItem('auth')).not.toBeNull()
    expect(toLogin).not.toHaveBeenCalled()
  })

  it('keeps the session when the server is failing rather than refusing', async () => {
    store('stale', 'refresh-1')
    refresh.mockRejectedValue(failure(503))

    const settled = api.get('/courses').catch((error) => error)
    await vi.advanceTimersByTimeAsync(1000)

    await settled
    expect(localStorage.getItem('auth')).not.toBeNull()
    expect(toLogin).not.toHaveBeenCalled()
  })

  it.each([429, 408])('keeps the session when refresh is rate-limited or times out (%i)', async (status) => {
    store('stale', 'refresh-1')
    refresh.mockRejectedValue(failure(status))

    const settled = api.get('/courses').catch((error) => error)
    await vi.advanceTimersByTimeAsync(1000)

    await settled
    expect(localStorage.getItem('auth')).not.toBeNull()
    expect(toLogin).not.toHaveBeenCalled()
  })

  it('keeps the renewed tokens in memory when localStorage.setItem throws', async () => {
    store('stale', 'refresh-1')
    refresh.mockResolvedValue({ data: { access_token: 'good', refresh_token: 'refresh-2' } })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('Quota exceeded', 'QuotaExceededError')
    })

    const first = await api.get('/courses')
    expect(first.status).toBe(200)
    expect(seen).toEqual(['Bearer stale', 'Bearer good'])
    expect(toLogin).not.toHaveBeenCalled()

    const second = await api.get('/courses')
    expect(second.status).toBe(200)
    expect(seen).toEqual(['Bearer stale', 'Bearer good', 'Bearer good'])
  })

  it('still navigates to login when localStorage.removeItem throws while ending the session', async () => {
    store('stale', 'refresh-1')
    refresh.mockRejectedValue(failure(401))
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new DOMException('Blocked', 'SecurityError')
    })

    const settled = api.get('/courses').catch((error) => error)
    await vi.advanceTimersByTimeAsync(1000)

    expect((await settled).response.status).toBe(401)
    expect(toLogin).toHaveBeenCalledOnce()
  })

  it('carries on with the tokens another tab stored when that tab spent the refresh token first', async () => {
    store('stale', 'refresh-1')
    refresh.mockImplementation(async () => {
      // The other tab won the race and stored its result while this refresh was answered with a 401.
      store('good', 'refresh-from-other-tab')
      throw failure(401)
    })

    const request = api.get('/courses')
    await vi.advanceTimersByTimeAsync(1000)

    expect((await request).status).toBe(200)
    expect(seen).toEqual(['Bearer stale', 'Bearer good'])
    expect(localStorage.getItem('auth')).toContain('refresh-from-other-tab')
    expect(toLogin).not.toHaveBeenCalled()
  })

  it('does not try to renew when there is no session to renew', async () => {
    const settled = api.get('/courses').catch((error) => error)
    await vi.advanceTimersByTimeAsync(1000)

    expect((await settled).response.status).toBe(401)
    expect(refresh).not.toHaveBeenCalled()
  })

  it('does not treat a wrong password as an expired session', async () => {
    store('stale', 'refresh-1')
    api.defaults.adapter = async (config) => {
      throw failure(401, { detail: 'Invalid email or password' }, config)
    }

    const settled = api.post('/auth/login', {}).catch((error) => error)
    await vi.advanceTimersByTimeAsync(1000)

    await settled
    expect(refresh).not.toHaveBeenCalled()
    expect(toLogin).not.toHaveBeenCalled()
    expect(localStorage.getItem('auth')).not.toBeNull()
  })

  it('does not refresh or redirect to login when /lti/session rejects an expired launch code', async () => {
    store('stale', 'refresh-1')
    api.defaults.adapter = async (config) => {
      throw failure(401, { detail: 'Phiên mở công cụ đã hết hạn.' }, config)
    }

    const settled = api.post('/lti/session', { code: 'expired' }).catch((error) => error)
    await vi.advanceTimersByTimeAsync(1000)

    expect((await settled).response.status).toBe(401)
    expect(refresh).not.toHaveBeenCalled()
    expect(toLogin).not.toHaveBeenCalled()
    expect(localStorage.getItem('auth')).not.toBeNull()
  })
})
