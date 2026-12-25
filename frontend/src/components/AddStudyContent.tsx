import { Plus } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { addMedia, addPair, downloadLecturerForm, listMediaCandidates, listPairCandidates, type MediaCandidate, type PairCandidate } from "../api/studies";
import { apiErrorMessage, blobErrorMessage } from "../api/client";
import { saveBlob } from "../api/upload";
import { confirmAction } from "../lib/confirm";
import { notifyDone, notifyFailed } from "../lib/notify";
import { usePolling } from "../lib/usePolling";
import { Tabs } from "./Tabs";
import { Dialog, DialogContent, DialogTitle } from "./ui/dialog";

const POLL_MS = 5000;
type Kind = "module" | "flashcards" | "video";
const TABS: { id: Kind; label: string }[] = [
  { id: "module", label: "Mô-đun" }, { id: "flashcards", label: "Flashcard" }, { id: "video", label: "Video" },
];

// The button and dialog that put the admin's own modules, flashcard sets and videos into the study.
// The module state lives here, not in the dialog, so a pair whose control is still being made is
// still added once it is done after the dialog is closed.
export function AddStudyContent({ studyId, version, onAdded }: { studyId: string; version: number; onAdded: () => void }) {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<Kind>("module");
  const [modules, setModules] = useState<PairCandidate[] | null>(null);
  const [media, setMedia] = useState<MediaCandidate[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  // Comparing with what lecturers write: modules go in as their lecturer edited them.
  const [withLecturers, setWithLecturers] = useState(false);
  // Asked for here and still being made: added by itself once its control is ready.
  const waiting = useRef(new Set<string>());
  const inFlightAdds = useRef(new Set<string>());
  const readSeq = useRef(0);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const addModuleRef = useRef<(row: PairCandidate) => Promise<void>>(async () => {});

  const reconcileCandidates = useCallback((seq: number, data: PairCandidate[]) => {
    if (!mounted.current || seq !== readSeq.current) return;
    setModules(data);
    for (const row of data) {
      if (row.state === "ready" && waiting.current.has(row.id) && !inFlightAdds.current.has(row.id)) {
        waiting.current.delete(row.id);
        void addModuleRef.current(row);
      }
    }
  }, []);

  const addModule = useCallback(async (row: PairCandidate) => {
    if (inFlightAdds.current.has(row.id)) return;
    inFlightAdds.current.add(row.id);
    waiting.current.delete(row.id);
    setBusy(row.id);
    let snapshot: { seq: number; data: PairCandidate[] } | null = null;
    try {
      let status: "added" | "generating";
      try {
        status = await addPair(studyId, row.id, withLecturers, row.state !== "ready");
      } finally {
        inFlightAdds.current.delete(row.id);
      }
      if (status === "added") {
        notifyDone(`Đã thêm "${row.title}".`);
        onAdded();
      } else {
        waiting.current.add(row.id);
      }
      const seq = ++readSeq.current;
      snapshot = { seq, data: await listPairCandidates(studyId) };
    } catch (e) {
      waiting.current.delete(row.id);
      notifyFailed(apiErrorMessage(e, `Không thêm được "${row.title}".`));
    } finally {
      setBusy((current) => (current === row.id ? null : current));
    }
    if (snapshot) reconcileCandidates(snapshot.seq, snapshot.data);
  }, [studyId, onAdded, reconcileCandidates, withLecturers]);

  useEffect(() => {
    addModuleRef.current = addModule;
  }, [addModule]);

  useEffect(() => {
    let active = true;
    const seq = ++readSeq.current;
    Promise.all([listPairCandidates(studyId), listMediaCandidates(studyId)])
      .then(([m, f]) => {
        if (!active) return;
        reconcileCandidates(seq, m);
        setMedia(f);
      })
      .catch((e) => { if (active) setError(apiErrorMessage(e, "Không tải được nội dung có thể thêm.")); });
    return () => { active = false; };
  }, [studyId, version, reconcileCandidates]);

  const generating = modules?.filter((r) => r.state === "generating") ?? [];
  usePolling(
    generating.length > 0,
    async () => {
      const seq = ++readSeq.current;
      return { seq, data: await listPairCandidates(studyId) };
    },
    ({ seq, data }) => reconcileCandidates(seq, data),
    POLL_MS,
  );

  async function askModule(row: PairCandidate) {
    // Making the control is a paid generation, like generating a module.
    if (row.state !== "ready" && !await confirmAction({
      title: `Tạo bản đối chứng cho "${row.title}"?`,
      description: "Hệ thống sẽ tạo thêm bản NO RAG với cùng mục tiêu học tập để so sánh.",
      action: "Tạo và thêm",
    })) return;
    await addModule(row);
  }

  async function saveForm(row: { id: string; title: string }, mode: "author" | "review") {
    try { saveBlob(await downloadLecturerForm(studyId, row.id, mode), `${mode === "author" ? "phieu-soan" : "phieu-duyet"}-${row.id.slice(0, 8)}.html`); }
    catch (e) { notifyFailed(await blobErrorMessage(e, `Không tải được phiếu của "${row.title}".`)); }
  }

  async function addOne(row: MediaCandidate) {
    setBusy(row.id);
    try {
      await addMedia(studyId, row.kind, row.id);
      setMedia((current) => current?.map((r) => r.id === row.id ? { ...r, state: "in_study" } : r) ?? null);
      notifyDone(`Đã thêm "${row.title}".`);
      onAdded();
    } catch (e) { notifyFailed(apiErrorMessage(e, `Không thêm được "${row.title}".`)); }
    finally { setBusy(null); }
  }

  const detail = (r: PairCandidate | MediaCandidate) => ["topic" in r ? r.topic : null, r.course_name].filter(Boolean) as string[];
  const rows: { id: string; title: string; detail: string[]; state: string; add: () => void }[] = tab === "module"
    ? (modules ?? []).map((r) => ({ id: r.id, title: r.title, detail: detail(r), state: r.state, add: () => void askModule(r) }))
    : (media ?? []).filter((r) => r.kind === tab)
      .map((r) => ({ id: r.id, title: r.title, detail: detail(r), state: r.state, add: () => void addOne(r) }));
  const loaded = tab === "module" ? modules : media;
  const label = TABS.find((t) => t.id === tab)!.label;

  return <>
    <button type="button" className="ui-button primary" onClick={() => setOpen(true)}>
      <Plus aria-hidden="true" className="size-4" />Thêm nội dung
    </button>
    {generating.map((r) => <p key={r.id} className="status-pill" data-status="processing">Đang tạo bản đối chứng cho "{r.title}"…</p>)}
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="ui-dialog add-content-dialog" aria-describedby={undefined}>
        <DialogTitle className="ui-dialog-title">Thêm nội dung</DialogTitle>
        <Tabs tabs={TABS} selected={tab} onSelect={(id) => setTab(id as Kind)} label="Loại nội dung">
          {tab === "module" && <label className="add-content-option">
            <input type="checkbox" checked={withLecturers} onChange={(e) => setWithLecturers(e.target.checked)} />
            <span>So sánh với bài giảng viên tự soạn
              <span className="block small muted">Mô-đun được thêm theo bản giảng viên đã sửa. Chỉ thêm sau khi giảng viên duyệt xong.</span></span>
          </label>}
          {error ? <p role="alert">{error}</p> : !loaded ? <p className="muted">Đang tải…</p> : rows.length === 0
            ? <p className="small muted add-content-note">Chưa có {label.toLowerCase()} nào.</p>
            : <ul className="reference-files add-content-list" aria-label={`${label} có thể thêm`}>
              {rows.map((row) => <li key={row.id}>
                <div className="min-w-0">
                  <div className="font-semibold [overflow-wrap:anywhere]">{row.title}</div>
                  {row.detail.map((line) => <div key={line} className="small muted [overflow-wrap:anywhere]">{line}</div>)}
                  {tab === "module" && withLecturers && <div className="add-content-forms">
                    <button type="button" className="link-action" aria-label={`Tải phiếu soạn ${row.title}`} onClick={() => void saveForm(row, "author")}>Phiếu soạn</button>
                    <button type="button" className="link-action" aria-label={`Tải phiếu duyệt ${row.title}`} onClick={() => void saveForm(row, "review")}>Phiếu duyệt</button>
                  </div>}
                </div>
                {row.state === "in_study" ? <span className="small muted">Đã thêm</span>
                  : row.state === "generating" ? <span className="status-pill" data-status="processing">Đang tạo…</span>
                  : <button type="button" className="ui-button" disabled={busy !== null} onClick={row.add}>
                    {busy === row.id ? "Đang thêm…" : row.state === "failed" ? "Thử lại" : "Thêm"}
                  </button>}
              </li>)}
            </ul>}
        </Tabs>
      </DialogContent>
    </Dialog>
  </>;
}
