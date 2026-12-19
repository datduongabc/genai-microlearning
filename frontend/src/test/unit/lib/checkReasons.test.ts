import { describe, expect, it } from 'vitest'
import { checkReasons } from '../../../lib/checkReasons'

describe('checkReasons', () => {
  it('names every criterion the question check writes, the explanation check included', () => {
    // Labels as in backend QUESTION_CRITERIA; a reason may itself contain "; ".
    const reasons = checkReasons(
      'Groundedness fail: S2 chỉ liệt kê; không nêu tác dụng.; Explanation groundedness fail: giải thích nhiễu ngoài nguồn; Distractor truth fail: «Dùng chung tài nguyên»: phù hợp với câu hỏi; Key truth fail: «Sao chép toàn bộ»: các luồng chia sẻ bộ nhớ',
    )
    expect(reasons).toEqual([
      'Không có trong nguồn: S2 chỉ liệt kê; không nêu tác dụng.',
      'Lời giải thích có ý ngoài nguồn: giải thích nhiễu ngoài nguồn',
      'Phương án sai nhưng thực tế đúng: «Dùng chung tài nguyên»: phù hợp với câu hỏi',
      'Đáp án đúng nhưng thực tế sai: «Sao chép toàn bộ»: các luồng chia sẻ bộ nhớ',
    ])
  })

  it('keeps a reason without a known label whole', () => {
    expect(checkReasons('Ở hầu hết câu hỏi của bài, đáp án đúng là phương án dài nhất')).toEqual([
      'Ở hầu hết câu hỏi của bài, đáp án đúng là phương án dài nhất',
    ])
  })
})
