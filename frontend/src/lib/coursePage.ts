import {
  listCourses,
  listDocuments,
  listFlashcardSets,
  listModules,
  listVideos,
  type Course,
  type DocumentFailure,
  type DocumentInfo,
  type FlashcardSetSummary,
  type ModuleSummary,
  type VideoSummary,
} from "../api";
import { formatClock } from "./duration";
import type { createLimiter } from "./limiter";
import { notifyFailed } from "./notify";

export const STATUS_LABEL: Record<string, string> = {
  uploaded: "Đã tải lên",
  processing: "Đang xử lý",
  chunked: "Đang xử lý",
  embedded: "Sẵn sàng",
  failed: "Lỗi",
};

// Server-side truth for "a document is still being processed" and "a module is
// still being generated": survives a page refresh, navigation and other tabs,
// unlike component or store state.
export const UPLOAD_TOAST = "document-upload";
export const DOCUMENT_POLL_INTERVAL_MS = 3000;
export const MODULE_LOAD_CONCURRENCY = 4;

export function isPipelineActive(doc: DocumentInfo): boolean {
  return doc.status === "uploaded" || doc.status === "processing" || doc.status === "chunked";
}

// The list can be narrowed to what needs attention. "Lỗi" also catches a ready document whose
// module generation failed: that failure is on its document, not in its status.
export type StatusFilter = "all" | "processing" | "ready" | "failed";

export const FILTER_LABEL: Record<StatusFilter, string> = {
  all: "Tất cả",
  processing: "Đang xử lý",
  ready: "Sẵn sàng",
  failed: "Lỗi",
};

export function matchesFilter(doc: DocumentInfo, filter: StatusFilter): boolean {
  switch (filter) {
    case "processing":
      return isPipelineActive(doc);
    case "ready":
      return doc.status === "embedded";
    case "failed":
      return doc.status === "failed" || doc.failures.length > 0;
    default:
      return true;
  }
}

export function failureTitle(failure: DocumentFailure): string {
  if (failure.job_type === "document_pipeline") return "Xử lý tài liệu thất bại";
  if (failure.job_type === "review_generation") return "Tạo câu hỏi ôn tập thất bại";
  if (failure.job_type === "flashcard_generation") return "Tạo flashcard thất bại";
  if (failure.job_type === "video_script") return "Viết lời thoại video thất bại";
  return "Tạo mô-đun thất bại";
}

const WARNING_LABEL: Record<string, string> = {
  ocr_failed: "Không nhận dạng được chữ ở",
  formula_unverified: "Công thức có thể đọc chưa đúng ở",
};

const DEFAULT_WARNING_ADVICE = "Nội dung có thể thiếu. Hãy kiểm tra lại, hoặc tải lên bản PDF có lớp chữ.";
const WARNING_ADVICE: Record<string, string> = {
  formula_unverified: "Hãy soát lại công thức của các trang này trước khi dùng nội dung sinh ra.",
};

// Notes about the whole document carry page 0: they are said once, without pages.
const DOCUMENT_NOTE: Record<string, (count: number) => string> = {
  redacted: (count) => `Đã che ${count} thông tin nhạy cảm (khoá, mật khẩu, email, số điện thoại) trước khi lưu, `
    + "nên chat và nội dung sinh ra không lặp lại chúng.",
  same_name: () => "Môn học đã có tài liệu cùng tên. Nếu đây là bản mới, hãy xóa bản cũ để chat và nội dung mới không lấy từ bản cũ.",
};

export function extractionWarningLines(warnings: DocumentInfo["extraction_warnings"]) {
  const pagesByCode = new Map<string, number[]>();
  const notes = [];
  for (const w of warnings) {
    // Redaction is done, not a problem: said as information. A second file of the same name may need action.
    if (w.code === "audio_no_speech" && w.start_ms !== undefined && w.end_ms !== undefined) {
      const range = `${formatClock(w.start_ms / 1000)}-${formatClock(w.end_ms / 1000)}`;
      notes.push({ code: `${w.code}-${w.start_ms}`, info: false,
        text: `Không nhận dạng được lời nói trong đoạn ${range}. Hãy kiểm tra âm thanh gốc.` });
    } else if (w.page === 0) {
      notes.push({ code: w.code, info: w.code === "redacted", text: DOCUMENT_NOTE[w.code]?.(w.count ?? 0) ?? w.code });
    } else pagesByCode.set(w.code, [...(pagesByCode.get(w.code) ?? []), w.page]);
  }
  return [...[...pagesByCode].map(([code, pages]) => ({
    code,
    info: false,
    text: `${WARNING_LABEL[code] ?? code} ${pages.length > 1 ? "các trang" : "trang"} ${pages.sort((a, b) => a - b).join(", ")}. `
      + (WARNING_ADVICE[code] ?? DEFAULT_WARNING_ADVICE),
  })), ...notes];
}

// A row says only what is not settled: a job running or failed. A ready item, of any kind, is just its name.
export function flashcardStatusText(set: FlashcardSetSummary): string | null {
  if (set.status === "generating") return "Đang tạo…";
  if (set.status === "failed") return "Tạo thất bại";
  return null;
}

// The statuses a video has while one of its jobs runs in the worker.
export const VIDEO_JOB_TEXT: Partial<Record<VideoSummary["status"], string>> = {
  generating: "Đang tạo…",
  drawing: "Đang vẽ hình…",
  rendering: "Đang dựng video…",
};

export function videoStatusText(video: VideoSummary): string | null {
  const running = VIDEO_JOB_TEXT[video.status];
  if (running) return running;
  // A failed picture or render leaves the scenes to edit; only a failed script leaves nothing.
  if (video.status === "failed" && video.scene_count === 0) return "Tạo thất bại";
  if (video.status === "failed") return "Có lỗi";
  return null;
}

// What a list row's pill means: "processing" while a job runs, red when it failed.
export function mediaPillStatus(running: boolean, failed: boolean): string | undefined {
  if (failed) return "failed";
  if (running) return "processing";
  return undefined;
}

export type MediaKind = "Flashcard" | "Video";


// The creation time of each item whose title another item of its document's list also has, by id.
export function sharedTitleDates(items: { id: string; document_id: string; focus: string | null; created_at: string }[]) {
  const title = (item: (typeof items)[number]) => `${item.document_id}\n${item.focus ?? ""}`;
  const count = new Map<string, number>();
  items.forEach((item) => count.set(title(item), (count.get(title(item)) ?? 0) + 1));
  return new Map(items.filter((item) => (count.get(title(item)) ?? 0) > 1).map((item) => [item.id, item.created_at]));
}
interface CoursePageSetters {
  setCourse: (course: Course | null) => void;
  setDocuments: (documents: DocumentInfo[]) => void;
  setModulesByDoc: (modules: Record<string, ModuleSummary[]>) => void;
  setFlashcardSets: (sets: FlashcardSetSummary[]) => void;
  setVideos: (videos: VideoSummary[]) => void;
  onCoreLoaded?: () => void;
}

// Shared course-load boundary for initial load and refreshes: releases the document list as soon
// as core course data arrives, confirms idle zero-count snapshots before skipping listModules
// (closing the backend module_count/generating race), shares one concurrency limiter, and drops
// stale responses from superseded refreshes.
export async function loadCoursePage(
  courseId: string,
  limiter: ReturnType<typeof createLimiter>,
  isStale: () => boolean,
  apply: CoursePageSetters,
) {
  const [courses, initialDocs, sets, videos] = await Promise.all([
    listCourses(), listDocuments(courseId), listFlashcardSets(courseId), listVideos(courseId),
  ]);
  if (isStale()) return;

  apply.setCourse(courses.find((c) => c.id === courseId) ?? null);
  apply.setDocuments(initialDocs);
  apply.setFlashcardSets(sets);
  apply.setVideos(videos);
  apply.onCoreLoaded?.();

  let docs = initialDocs;
  if (docs.some((d) => d.status === "embedded" && d.module_count === 0 && !d.generating)) {
    try {
      const confirmed = await listDocuments(courseId);
      if (isStale()) return;
      docs = confirmed;
      apply.setDocuments(docs);
    } catch {
      if (isStale()) return;
    }
  }

  const withModules = docs.filter((d) => d.module_count > 0);
  if (withModules.length === 0) {
    if (!isStale()) apply.setModulesByDoc({});
    return;
  }
  const results = await Promise.allSettled(
    withModules.map((d) => limiter.run(async () => [d.id, await listModules(d.id)] as const, isStale)),
  );
  if (isStale()) return;
  const entries = results.flatMap((r) => (r.status === "fulfilled" && r.value ? [r.value] : []));
  apply.setModulesByDoc(Object.fromEntries(entries));
  if (results.some((r) => r.status === "rejected")) {
    notifyFailed("Không tải được danh sách mô-đun của một số tài liệu.");
  }
}
