// Keyboard check for N07: after saving an edit, focus must return to the "Sửa" button.
// The server is simulated, so no running stack or account is needed.
// Build the frontend, then: CH=<chromium binary> DIST=<frontend/dist> node check_save_focus.mjs (needs playwright).
import fs from 'node:fs'
import { chromium } from 'playwright'

const DIST = process.env.DIST
const TYPES = { js: 'text/javascript', css: 'text/css', html: 'text/html', woff2: 'font/woff2', svg: 'image/svg+xml' }
const USER = { id: 'u1', email: 'lecturer@example.com', name: 'GV', is_admin: false, can_author: true }
const isApi = (url) => url.pathname.startsWith('/api/')

const browser = await chromium.launch({ executablePath: process.env.CH })
let failed = false
// The slow reply matters: the focused button is disabled while the save is pending.
for (const delay of [0, 600]) {
  const page = await (await browser.newContext()).newPage()
  const module = {
    id: 'm1', title: 'T', is_control: false, learning_objective: 'LO', bloom_level: 'understand',
    course_id: 'c1', moodle_course_id: null,
    components: [{ id: 's1', type: 'content', version: 1, content: { markdown: 'Bản gốc', source_map: {} }, questions: [] }],
  }
  let saves = 0
  await page.addInitScript((user) => {
    localStorage.setItem('auth', JSON.stringify({ token: 'x', refreshToken: 'y', user }))
  }, USER)
  await page.route((url) => !isApi(url), (route) => {
    const path = DIST + new URL(route.request().url()).pathname
    const file = fs.existsSync(path) && fs.statSync(path).isFile() ? path : `${DIST}/index.html`
    return route.fulfill({ contentType: TYPES[file.split('.').pop()] ?? 'application/octet-stream', body: fs.readFileSync(file) })
  })
  await page.route(isApi, async (route) => {
    const { pathname } = new URL(route.request().url())
    if (route.request().method() === 'PATCH') {
      saves += 1
      await new Promise((done) => setTimeout(done, delay))
      Object.assign(module.components[0], { version: 2, content: { markdown: 'Bản sửa', source_map: {} } })
      return route.fulfill({ json: module.components[0] })
    }
    if (pathname.endsWith('/modules/m1')) return route.fulfill({ json: module })
    if (pathname.includes('moodle')) return route.fulfill({ json: { email: null, status: 'unlinked' } })
    if (pathname.includes('chat')) return route.fulfill({ json: { session_id: null, messages: [] } })
    return route.fulfill({ json: [] })
  })
  const focused = () => page.evaluate(() => {
    const el = document.activeElement
    return `${el.tagName} ${(el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 40)}`
  })

  await page.goto('http://app.test/modules/m1')
  const edit = page.getByRole('button', { name: 'Sửa', exact: true }).first()
  await edit.waitFor()
  await edit.focus()
  await page.keyboard.press('Enter')
  await page.waitForTimeout(400)
  const opened = await focused()
  await page.keyboard.type(' x')
  for (let i = 0; i < 12 && (await focused()) !== 'BUTTON Lưu'; i += 1) await page.keyboard.press('Tab')
  await page.keyboard.press('Enter')
  await page.waitForTimeout(delay + 900)
  const after = await focused()
  if (opened !== 'TEXTAREA Nội dung' || after !== 'BUTTON Sửa' || saves !== 1) failed = true
  console.log(JSON.stringify({ delay, opened, after, saves }))
}
await browser.close()
process.exit(failed ? 1 : 0)
