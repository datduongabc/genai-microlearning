// N07 accessibility run: axe-core (WCAG 2.0/2.1/2.2 A and AA) on each page, then the keyboard steps on a
// module page. Usage, from a folder where `npm i playwright axe-core@4.10.2` was run:
//   node run_axe.mjs --base https://localhost:8443 --sessions sessions.json --pages pages.json \
//        [--keyboard-module /modules/ID] --out axe-and-keyboard.json
// pages.json: [{"path": "/login", "role": null}, {"path": "/courses", "role": "lecturer"}, ...]
// sessions.json: from mint_sessions.py, one stored login per role.
import { readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
// Both packages come from the folder it is run in, so the script needs no install beside it.
const require = createRequire(`${process.cwd()}/`)
const { chromium } = require('playwright')
const axeSource = readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8')
const arg = (name) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : undefined }
const base = arg('base')
const sessions = JSON.parse(readFileSync(arg('sessions'), 'utf8'))
const pages = JSON.parse(readFileSync(arg('pages'), 'utf8'))
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22a', 'wcag22aa']

const browser = await chromium.launch()

async function pageAs(role) {
  const context = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1366, height: 900 } })
  if (role) {
    const stored = JSON.stringify(sessions[role])
    await context.addInitScript((value) => { if (!localStorage.getItem('auth')) localStorage.setItem('auth', value) }, stored)
  }
  return [context, await context.newPage()]
}

// The element that has the focus, as tag|class|text, so a lost focus shows as BODY.
const focused = (page) => page.evaluate(() => {
  const el = document.activeElement
  return el ? `${el.tagName}|${el.className}|${(el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 40)}` : null
})

const results = { pages: [] }
for (const { path, role } of pages) {
  const [context, page] = await pageAs(role)
  await page.goto(base + path, { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)
  await page.addScriptTag({ content: axeSource })
  const axe = await page.evaluate((tags) => window.axe.run(document, { runOnly: { type: 'tag', values: tags } }), TAGS)
  results.pages.push({
    path, role, landed: new URL(page.url()).pathname, title: await page.title(),
    violations: axe.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })),
    incomplete: axe.incomplete.map((v) => v.id),
  })
  await context.close()
}

const modulePath = arg('keyboard-module')
if (modulePath) {
  const [context, page] = await pageAs('lecturer')
  await page.goto(base + modulePath, { waitUntil: 'networkidle' })
  const markers = page.locator('button.citation-marker')
  const keyboard = { markers: await markers.count() }
  if (keyboard.markers > 0) {
    await markers.first().focus()
    await page.keyboard.press('Enter')
    await page.waitForTimeout(500)
    keyboard.focus_after_open = await focused(page)
    await page.getByRole('button', { name: 'Đóng nguồn' }).first().focus()
    await page.keyboard.press('Enter')
    await page.waitForTimeout(500)
    keyboard.focus_after_close = await focused(page)
  }
  const edit = page.getByRole('button', { name: 'Sửa', exact: true }).first()
  await edit.focus()
  await page.keyboard.press('Enter')
  await page.waitForTimeout(500)
  keyboard.focus_after_edit_opens = await focused(page)
  await page.getByRole('button', { name: 'Hủy', exact: true }).first().focus()
  await page.keyboard.press('Enter')
  await page.waitForTimeout(500)
  keyboard.focus_after_cancel = await focused(page)
  results.keyboard = keyboard
  await context.close()
}

await browser.close()
writeFileSync(arg('out'), JSON.stringify(results, null, 1))
for (const p of results.pages) console.log(p.path, p.role ?? '-', p.title, 'violations:', p.violations.length, 'incomplete:', p.incomplete.join(',') || '-')
if (results.keyboard) console.log(JSON.stringify(results.keyboard))
