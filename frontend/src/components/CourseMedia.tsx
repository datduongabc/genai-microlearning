import { Link } from "react-router-dom";
import type { MediaKind } from "../lib/coursePage";

// When an item was made, as "tạo 00:20 16/11" in the lecturer's time: enough to tell two items of one
// focus apart, which live run 2's page could only do by their card or scene counts.
function createdText(iso: string): string {
  const at = new Date(iso);
  const two = (n: number) => String(n).padStart(2, "0");
  return `Tạo lúc ${two(at.getHours())}:${two(at.getMinutes())}, ${two(at.getDate())}/${two(at.getMonth() + 1)}`;
}

// The kind is written out because a set and a video made from the same focus carry the same title.
export function MediaListItem({ kind, to, focus, status, statusText, created, busy, deleting, onDelete }: {
  kind: MediaKind; to: string; focus: string | null; status?: string; statusText: string | null; created?: string;
  // A job is writing it: as for a module being made, it can be deleted once that is done (the
  // server refuses before then).
  busy: boolean; deleting: boolean; onDelete: () => void;
}) {
  const name = focus ?? "Toàn bộ tài liệu";
  return (
    <li className="module-item media-item">
      <span className="media-kind">{kind}</span>
      <Link to={to} className="module-link flashcard-link">
        {name}
      </Link>
      {!busy && <button onClick={onDelete} disabled={deleting} aria-label={`Xóa ${kind.toLowerCase()} ${name}`}
        className="link-action danger small-action media-delete">
        {deleting ? "Đang xóa…" : "Xóa"}
      </button>}
      {(statusText || created) && (
        <span className="media-meta">
          {statusText && <span className="status-pill" data-status={status}>{statusText}</span>}
          {created && <time className="media-created" dateTime={created}>{createdText(created)}</time>}
        </span>
      )}
    </li>
  );
}

// A request the server has not answered yet. It can take seconds (live run 2: 8 s), and until it
// answered the page showed nothing, so the lecturer could not tell the click was taken.
export interface PendingMedia {
  key: number;
  documentId: string;
  kind: MediaKind;
  focus: string | null;
}

export function PendingMediaItem({ item }: { item: PendingMedia }) {
  return (
    <li className="module-item media-item" aria-busy="true">
      <span className="media-kind">{item.kind}</span>
      <span className="module-link">{item.focus ?? "Toàn bộ tài liệu"}</span>
      <span className="media-meta"><span className="status-pill" data-status="processing">Đang gửi yêu cầu…</span></span>
    </li>
  );
}

// A module being generated has no title yet, but it takes a row like a set or a video does.
export function PendingModuleItem() {
  return (
    <li className="module-item media-item" aria-busy="true">
      <span className="media-kind">Mô-đun</span>
      <span className="module-link">Mô-đun mới</span>
      <span className="media-meta"><span className="status-pill" data-status="processing">Đang tạo…</span></span>
    </li>
  );
}
