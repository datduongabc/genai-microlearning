import axios from 'axios'
import { useEffect, useState } from 'react'
import { getModuleReviewSet, getReviewSet, type ReviewSetDetail } from '../api'
import { usePolling } from './usePolling'

// Both views follow the same worker job. Once it finishes, the saved set can be edited.
export function useModuleReviewSet(moduleId: string) {
  const [saved, setSaved] = useState<ReviewSetDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let cancelled = false
    getModuleReviewSet(moduleId).then(
      (set) => { if (!cancelled) setSaved(set) },
      (err) => {
        if (!cancelled) setLoadError(axios.isAxiosError(err) && err.response?.status === 404
          ? 'Không tìm thấy mô-đun.'
          : 'Không tải được bộ câu hỏi ôn tập.')
      },
    ).finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [moduleId, attempt])

  usePolling(saved?.status === 'generating', () => getReviewSet(saved!.id), setSaved)

  function retry() {
    setLoadError('')
    setLoading(true)
    setAttempt((n) => n + 1)
  }

  return { saved, setSaved, loading, loadError, retry }
}

export const REVIEW_GENERATION_FAILED = 'Tạo câu hỏi ôn tập thất bại.'
