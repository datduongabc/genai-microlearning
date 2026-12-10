import { describe, expect, it } from 'vitest'
import { checkReasons } from '../../../lib/checkReasons'

describe('checkReasons', () => {
  it('names every criterion the question check writes, the explanation check included', () => {
    // Labels as in backend QUESTION_CRITERIA; a reason may itself contain "; ".
    const reasons = checkReasons(
      'Groundedness fail: S2 chỉ liệt kê; không nêu tác dụng.; Explanation groundedness fail: giải thích nhiễu ngoài nguồn',
    )
    expect(reasons).toEqual([
      'Không có trong nguồn: S2 chỉ liệt kê; không nêu tác dụng.',
      'Lời giải thích có ý ngoài nguồn: giải thích nhiễu ngoài nguồn',
    ])
  })

  it('keeps a reason without a known label whole', () => {
    expect(checkReasons('Ở hầu hết câu hỏi của bài, đáp án đúng là phương án dài nhất')).toEqual([
      'Ở hầu hết câu hỏi của bài, đáp án đúng là phương án dài nhất',
    ])
  })
})
