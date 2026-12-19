import katex from 'katex'
import { Fragment } from 'react'
import { modelKatexLimits } from '../lib/markdownMath'

// Match Moodle's question export (_MATH in backend/app/export/lesson.py).
// oxlint-disable-next-line no-control-regex -- Python re includes these separators in whitespace.
const math = /(?<!\\)(?:\$\$([\s\S]+?)\$\$|(?<!\$)\$(?![\p{White_Space}\x1c-\x1f$])((?:\\[^\n]|[^$\\\n])+?)(?<![\p{White_Space}\x1c-\x1f])\$(?![$\p{Nd}])|\\\(([^\n]+?)\\\)|\\\[([\s\S]+?)\\\])/gu

export function QuestionText({ text }: { text: string }) {
  let end = 0
  const parts = []
  for (const match of text.matchAll(math)) {
    const [source, display, inline, nativeInline, nativeDisplay] = match
    const start = match.index
    const plain = text.slice(end, start)
    end = start + source.length
    let html
    try {
      const tex = (display ?? inline ?? nativeInline ?? nativeDisplay).replaceAll('\n', ' ')
      html = katex.renderToString(tex, { ...modelKatexLimits, displayMode: !!(display ?? nativeDisplay) })
    } catch (error) {
      if (!(error instanceof katex.ParseError)) throw error
    }
    const formula = html === undefined ? source : <span dangerouslySetInnerHTML={{ __html: html }} />
    parts.push(<Fragment key={start}>{plain}{formula}</Fragment>)
  }
  return <span className="question-text">{parts}{text.slice(end)}</span>
}
