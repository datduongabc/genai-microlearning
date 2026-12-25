import type { CaptionCue } from '../lib/captions'
import { api } from './client'
import type { Confirmation, ReviseRequest, ScenesRequest, VideoRequest, VideoSectionRequest } from './contract'
import { noticingRelink, type MediaMoodlePublication } from './moodle'
import type { FlashcardSource } from './flashcards'
import type { DownloadTarget } from './upload'

// A passage a scene cites, resolved by the server from its chunk id (the same shape a card has).
export type VideoSource = FlashcardSource

// 'text' is bullets alone; scripts made before it used 'summary' for that, mid-video too.
export type SceneKind = 'title' | 'text' | 'illustration' | 'diagram' | 'formula' | 'code' | 'table' | 'summary'

export type VideoStatus = 'generating' | 'draft' | 'drawing' | 'rendering' | 'ready' | 'failed'

export interface VideoScene {
  kind: SceneKind
  title: string
  bullets: string[]
  // bullet_citations[i] are the chunk ids bullets[i] is taken from.
  bullet_citations: string[][]
  formula: string | null
  code: string | null
  table: string[][] | null
  // Mermaid code, which the slide draws.
  diagram: string | null
  image_prompt: string | null
  // One sentence per line; narration_citations[i] belongs to line i.
  narration: string
  narration_citations: string[][]
  citations: string[]
  author: 'model' | 'lecturer'
  // "Ý n: ..." and "Câu n: ..." are about one item, "Công thức", "Code", "Bảng", "Sơ đồ" about that field,
  // "Chưa có nguồn: Ý n" is derived from empty citations, and anything else is about the scene.
  flags: string[]
  has_image: boolean
  image_outdated: boolean
  needs_image: boolean
  sources: VideoSource[]
}

export interface VideoSummary {
  id: string
  course_id: string
  document_id: string
  focus: string | null
  output_language: 'vi' | 'en'
  model_alias: string
  voice_alias: string
  image_alias: string
  status: VideoStatus
  scene_count: number
  draft_version: number
  rendered_version: number | null
  duration_seconds: number | null
  error: string | null
  published_at: string | null
  created_at: string
}

export interface VideoJob {
  id: string
  job_type: 'video_script' | 'video_images' | 'video_render'
  status: 'queued' | 'running'
}

export interface VideoDetail extends VideoSummary, MediaMoodlePublication {
  scenes: VideoScene[]
  estimated_seconds: number
  max_seconds: number
  // What stops a render, worded by the server (over 8 minutes, a missing picture…).
  render_problems: string[]
  // What a render goes ahead with but the lecturer should know (a picture drawn from an older description).
  render_warnings: string[]
  // What the server renders, or gives to learners, only once the lecturer has confirmed it.
  confirm_render: string[]
  confirm_give: string[]
  // The newest queued or running job of this video; poll while it is set.
  job: VideoJob | null
  // Of the rendered file, not the draft; empty before the first render.
  captions: CaptionCue[]
}

export interface SceneEdit {
  // The index, in the loaded draft, of the scene this one was; null for a new scene. The server
  // carries the picture, voice and flags along this index, so it is sent for every scene.
  from_index: number | null
  kind: SceneKind
  title: string
  bullets: string[]
  bullet_citations: string[][]
  formula: string | null
  code: string | null
  table: string[][] | null
  diagram: string | null
  image_prompt: string | null
  narration: string
  narration_citations: string[][]
  // The stored flags the lecturer keeps; left out for a new scene, which has none.
  flags?: string[]
}

export { CHARS_PER_SECOND, MAX_BULLETS, MAX_SCENES } from './contract'

export interface MediaChoice {
  alias: string
  label: string
  price: string
}

// The voices and image models a video can be made with (app/llm/media.py), with reference prices.
export interface MediaModels {
  voices: MediaChoice[]
  images: MediaChoice[]
  default_voice: string
  default_image: string
}

export async function getMediaModels() {
  const { data } = await api.get<MediaModels>('/media-models')
  return data
}

interface VideoGenerateOptions {
  focus?: string
  outputLanguage: 'vi' | 'en'
  modelAlias?: string | null
  // Left out, the server's default (when the list of choices could not be loaded).
  voiceAlias?: string
  imageAlias?: string
}

// An empty focus is left out so that the server sees "no focus" in one way only.
export async function generateVideo(
  documentId: string,
  { focus, outputLanguage, modelAlias, voiceAlias, imageAlias }: VideoGenerateOptions,
) {
  const { data } = await api.post<{ id: string; job_id: string }>(
    '/videos',
    {
      output_language: outputLanguage,
      ...(voiceAlias ? { voice_alias: voiceAlias } : {}),
      ...(imageAlias ? { image_alias: imageAlias } : {}),
      ...(focus?.trim() ? { focus: focus.trim() } : {}),
      ...(modelAlias ? { model_alias: modelAlias } : {}),
    } satisfies VideoRequest,
    { params: { document_id: documentId } },
  )
  return data
}

export async function listVideos(courseId: string) {
  const { data } = await api.get<VideoSummary[]>(`/courses/${courseId}/videos`)
  return data
}

export async function getVideo(id: string) {
  const { data } = await api.get<VideoDetail>(`/videos/${id}`)
  return data
}

export async function saveVideoScenes(id: string, draftVersion: number, scenes: SceneEdit[]) {
  const { data } = await api.put<VideoDetail>(`/videos/${id}/scenes`, { draft_version: draftVersion, scenes } satisfies ScenesRequest)
  return data
}

// The script rewritten as the lecturer asks in words, with what was done; `changed` is false when nothing was.
export async function reviseVideo(id: string, draftVersion: number, message: string) {
  const { data } = await api.post<VideoDetail & { reply: string; changed: boolean }>(
    `/videos/${id}/revise`, { draft_version: draftVersion, message } satisfies ReviseRequest)
  return data
}

// Without indexes, every illustration whose picture is missing or older than its description.
export async function drawIllustrations(id: string, sceneIndexes?: number[]) {
  const { data } = await api.post<{ job_id: string; scene_indexes: number[] }>(
    `/videos/${id}/illustrations`,
    sceneIndexes ? { scene_indexes: sceneIndexes } : {},
  )
  return data
}

// `confirmed`: the lecturer was asked about the video's confirm_render, or confirm_give, and went ahead.
export async function renderVideo(id: string, confirmed: boolean) {
  const { data } = await api.post<{ job_id: string }>(`/videos/${id}/render`, { confirmed } satisfies Confirmation)
  return data
}

export async function publishVideo(id: string, confirmed: boolean) {
  const { data } = await api.post<VideoDetail>(`/videos/${id}/publish`, { confirmed } satisfies Confirmation)
  return data
}

export async function unpublishVideo(id: string) {
  const { data } = await api.post<VideoDetail>(`/videos/${id}/unpublish`)
  return data
}

export async function publishVideoToMoodle(id: string, sectionId: number | null, confirmed: boolean) {
  const { data } = await noticingRelink(
    api.post<VideoDetail>(`/videos/${id}/publish-to-moodle`, { section_id: sectionId, confirmed } satisfies VideoSectionRequest),
  )
  return data
}

export async function deleteVideo(id: string) {
  await api.delete(`/videos/${id}`)
}

// A short-lived S3 link, or without S3 an API path that needs the token (see videoFileBlob).
export async function getVideoFile(id: string) {
  const { data } = await api.get<DownloadTarget>(`/videos/${id}/file`)
  return data
}

export async function videoFileBlob(path: string) {
  const { data } = await api.get<Blob>(path, { responseType: 'blob' })
  return data
}

// What a learner could not read on a slide, as the server found when it drew it.
export type SlideProblem = 'diagram' | 'formula' | 'small-text'

// The slide as the render prints it. It needs the bearer token, so it comes down as a blob. The
// browser keeps it and sends its ETag back, so an unchanged slide is a 304 rather than a new render
// (app/api/videos.py); `version` changes the URL when the slide changes, to fetch it at once.
export async function getScenePreview(id: string, index: number, version: string) {
  const { data, headers } = await api.get<Blob>(`/videos/${id}/scenes/${index}/preview.png`, {
    responseType: 'blob',
    params: { v: version },
  })
  return { image: data, problem: (headers?.['x-slide-problem'] ?? null) as SlideProblem | null }
}
