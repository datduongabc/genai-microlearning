"""The pictures of a video's illustration scenes, drawn by an image model.

The model draws the picture only: the slide prints the title, the bullets and every word itself
(app/video/slides.py), because in the trial the image models misspelled Vietnamese and one drew
the wrong operation. Only scenes whose description changed since their picture was drawn are
drawn again, or the scenes the lecturer names, so an edit to one scene costs one picture.

When a picture cannot be drawn, the scene keeps its description and its old picture, the pictures
that were drawn are kept (they are paid for), and the job fails naming the scenes, for the
lecturer to draw again (Review Focus 2). Pictures go to scenes by description, not position, so a
reorder while the job waits or draws loses nothing; a picture whose description no scene holds any
more (edited or removed while it was drawn) is not attached, and its file is deleted.
"""

import hashlib
import io
import logging
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from PIL import Image, ImageChops, UnidentifiedImageError
from sqlalchemy.orm import Session

from app.db import WorkerSessionLocal
from app.generation.media_common import values_kept_across_commits
from app.generation.video_script import MAX_ILLUSTRATIONS, Scene
from app.jobs.queue import LostJob, hold
from app.llm.media import IMAGE_MODELS, MediaError, generate_image, wait_before_retry
from app.log_context import submit
from app.models import Job, JobStatus, MediaStatus, Video
from app.video.media_jobs import (
    SceneFailure,
    delete_files,
    delete_unnamed_files,
    refusal_reason,
    scene_failure_message,
    scene_file_keys,
    store_bytes,
)

logger = logging.getLogger(__name__)

# What the image model is asked, around the scene's description. A picture is of a concept only:
# figures, charts and schedules are diagram scenes, which the slide draws (app/generation/video_script.py).
IMAGE_PROMPT = (
    "Draw the picture described below as one clean flat vector illustration for a lecture slide, "
    "on a plain white or very light background. Draw no numbers, no charts or axes, and no text other "
    "than the short labels the description names, and no title, caption or legend: the slide prints its "
    "own text beside the picture. Leave empty space around the drawing.\n\n"
    "Picture: {description}"
)
# The slide's picture column is about 4:3 (560 x 520 px less padding).
ASPECT_RATIO = "4:3"
# A reply without an image is often a one-off; a second try within the job is cheaper for the
# lecturer than a failed job, and a third is not worth the wait.
IMAGE_ATTEMPTS = 2
# Drawn at once: a video has at most MAX_ILLUSTRATIONS, each takes 10 to 30 seconds.
PARALLEL_DRAWINGS = MAX_ILLUSTRATIONS
# Air kept around the drawing when the empty background is trimmed, in pixels of the model's image.
TRIM_MARGIN = 40
# How far from the background a pixel must be to count as drawing: JPEG noise stays under it.
TRIM_THRESHOLD = 18
# Twice the size the slide shows it at, enough for a 1920x1080 render.
MAX_SIDE = 1600
JPEG_QUALITY = 90


def image_prompt_for(scene: Scene) -> str:
    return IMAGE_PROMPT.format(description=(scene.image_prompt or "").strip())


def trim_whitespace(image: bytes) -> bytes:
    """The picture without the empty background a model leaves around a thin drawing, keeping
    TRIM_MARGIN pixels of it, as a PNG. The background is the colour of the corners; a picture
    whose corners differ has no plain background and is left whole."""
    im = Image.open(io.BytesIO(image))
    im.load()
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.getchannel("A"))
        im = flat
    im = im.convert("RGB")
    w, h = im.size
    corners = [im.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    background = tuple(sum(c[i] for c in corners) // 4 for i in range(3))
    box = None
    if all(max(abs(c[i] - background[i]) for i in range(3)) <= TRIM_THRESHOLD for c in corners):
        # The largest channel difference, not the luminance: a pale yellow differs from white in
        # blue alone, and luminance weighs blue so little that the fill would read as background.
        diff = ImageChops.difference(im, Image.new("RGB", im.size, background))
        mask = ImageChops.lighter(ImageChops.lighter(*diff.split()[:2]), diff.split()[2])
        box = mask.point(lambda v: 255 if v > TRIM_THRESHOLD else 0).getbbox()
    if box is not None:
        im = im.crop((max(box[0] - TRIM_MARGIN, 0), max(box[1] - TRIM_MARGIN, 0),
                      min(box[2] + TRIM_MARGIN, w), min(box[3] + TRIM_MARGIN, h)))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _as_jpeg(png: bytes) -> bytes:
    im = Image.open(io.BytesIO(png)).convert("RGB")
    im.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()


def image_key(video_id: uuid.UUID, index: int, data: bytes) -> str:
    """Named after its content, so a picture drawn again never takes the key of the one it replaces,
    and two runs of a job never share a file one of them might delete."""
    return f"videos/{video_id}/img-{index}-{hashlib.sha256(data).hexdigest()[:12]}.jpg"


@dataclass
class _Drawn:
    index: int
    prompt: str  # the description drawn, as the scene held it
    data: bytes
    served_model: str
    cost: float | None
    key: str | None = None


def scenes_to_draw(scenes: list[Scene], scene_indexes: Sequence[int] | None) -> list[int]:
    """The scenes a run draws. Also what the API counts against the daily limit, so the count is
    the pictures that will be paid for. Raises ValueError, with a message for the lecturer."""
    def drawable(s: Scene) -> bool:
        return s.kind == "illustration" and bool(s.image_prompt and s.image_prompt.strip())

    # Each picture is paid for, so the cap of the script holds for an edited one too.
    if sum(drawable(s) for s in scenes) > MAX_ILLUSTRATIONS:
        raise ValueError(f"Video chỉ được có tối đa {MAX_ILLUSTRATIONS} cảnh minh họa")
    if scene_indexes is None:
        return [i for i, s in enumerate(scenes)
                if drawable(s) and (s.image_key is None or s.image_prompt != s.image_prompt_used)]
    for i in scene_indexes:
        if not 0 <= i < len(scenes) or not drawable(scenes[i]):
            raise ValueError(f"Cảnh {i + 1} không phải cảnh minh họa có mô tả hình, nên không vẽ được")
    return sorted(set(scene_indexes))


def _holds(scene: Scene, prompt: str) -> bool:
    return scene.kind == "illustration" and scene.image_prompt == prompt


def _needs_picture(scene: Scene) -> bool:
    return scene.image_key is None or scene.image_prompt_used != scene.image_prompt


def holder(scenes: Sequence[Scene], prompt: str, index: int, taken: set[int]) -> int | None:
    """The scene that holds `prompt` now, for a picture of it last seen at `index`: the lecturer may
    have reordered the scenes since. The one still at `index` comes first, then one still to be
    drawn, so that two scenes with the same description each get the picture meant for them. None
    when no scene holds it any more."""
    held = [i for i, s in enumerate(scenes) if i not in taken and _holds(s, prompt)]
    if not held:
        return None
    return min(held, key=lambda i: (i != index, not _needs_picture(scenes[i]), i))


def _targets_now(scenes: list[Scene], scene_indexes: Sequence[int], prompts: Sequence[str]) -> list[int]:
    """The scenes that hold, when the job starts, the descriptions the API counted. One that no
    scene holds any more (edited or removed meanwhile) is not drawn."""
    targets: list[int] = []
    for index, prompt in zip(scene_indexes, prompts, strict=True):
        found = holder(scenes, prompt, index, set(targets))
        if found is None:
            logger.info(f"[video_images] no scene holds the description counted for scene {index} any more")
        else:
            targets.append(found)
    return sorted(targets)


def _draw(alias: str, index: int, scene: Scene) -> _Drawn | SceneFailure:
    """One scene's picture, or why there is none. Never raises: a scene that fails must not cost
    the other scenes the pictures already paid for."""
    label = IMAGE_MODELS[alias].label if alias in IMAGE_MODELS else alias
    reason = ""
    for attempt in range(1, IMAGE_ATTEMPTS + 1):
        try:
            image = generate_image(alias, image_prompt_for(scene), aspect_ratio=ASPECT_RATIO)
            data = _as_jpeg(trim_whitespace(image.data))
        except MediaError as busy:
            logger.warning(f"[video_images] scene {index}: {label} gave no image, "
                           f"attempt {attempt}/{IMAGE_ATTEMPTS}: {busy}")
            reason = f"mô hình {label} không trả về hình"
            if attempt < IMAGE_ATTEMPTS:
                wait_before_retry(busy, attempt)
            continue
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
            # What came back is not a picture Pillow can read; like an empty reply, often a one-off.
            logger.warning(f"[video_images] scene {index}: {label} returned an unreadable image", exc_info=True)
            reason = f"mô hình {label} trả về hình không đọc được"
            continue
        except ValueError as refusal:
            logger.warning(f"[video_images] scene {index}: {label} refused the prompt: {refusal}")
            # A refusal (no provider that keeps data_collection deny, a prompt it rejects) repeats
            # on every try; the lecturer needs the model and its words to choose another.
            return SceneFailure(index, refusal_reason(label, refusal, "ảnh"))
        except Exception:
            logger.exception(f"[video_images] scene {index}: drawing failed unexpectedly")
            return SceneFailure(index, f"lỗi hệ thống khi vẽ bằng mô hình {label}")
        return _Drawn(index, scene.image_prompt or "", data, image.served_model, image.cost)
    return SceneFailure(index, reason)


def _store(drawn: list[_Drawn], video_id: uuid.UUID, stored: list[str]) -> None:
    for d in drawn:
        d.key = image_key(video_id, d.index, d.data)
        store_bytes(d.data, d.key, stored)


def _delete(keys: list[str]) -> None:
    delete_files(keys, "video_images")


def draw_illustrations(
    db: Session, video_id: uuid.UUID, scene_indexes: Sequence[int] | None = None,
    *, prompts: Sequence[str] | None = None, before_save: Callable[[str | None], None] | None = None,
) -> None:
    """Draws the illustration scenes whose description differs from the one their picture was
    drawn from, or the scenes at `scene_indexes` (0-based), and saves the pictures that were drawn.
    With `prompts`, the descriptions the API counted at those indexes, each is drawn for the scene
    that holds it now, as the lecturer may have reordered the scenes while the job waited.
    Each picture is attached to the scene that holds its description when it is saved.

    `before_save(error)` runs right before the result is written, in the transaction that writes
    it, with the message the job fails with, or None: the job queue checks there that its worker
    still holds the job, and marks it done only when nothing failed (app/jobs/queue.py, hold).
    Raises ValueError with that message when a scene could not be drawn."""
    with values_kept_across_commits(db):
        video = db.get(Video, video_id)
        if video is None:
            raise ValueError(f"Video {video_id} not found")
        scenes = [Scene.model_validate(s) for s in video.scenes]
        if prompts is not None and scene_indexes is not None:
            targets = _targets_now(scenes, scene_indexes, prompts)
        else:
            targets = scenes_to_draw(scenes, scene_indexes)
        alias = video.image_alias
        # No transaction stays open while the model draws.
        db.commit()

        if targets:
            with ThreadPoolExecutor(max_workers=min(PARALLEL_DRAWINGS, len(targets))) as pool:
                results = [f.result() for f in [submit(pool, _draw, alias, i, scenes[i]) for i in targets]]
        else:
            results = []
        drawn = [r for r in results if isinstance(r, _Drawn)]
        failures = [r for r in results if isinstance(r, SceneFailure)]
        error = scene_failure_message(failures, scenes, "Không vẽ được hình cho ", "Hãy vẽ lại các cảnh này.") if failures else None

        stored: list[str] = []
        try:
            _store(drawn, video_id, stored)
            if before_save is not None:
                before_save(error)
            # Read again, locked: the lecturer may have edited the scenes, or the document may
            # have been deleted, while the model was drawing.
            current = db.get(Video, video_id, with_for_update=True, populate_existing=True)
            if current is None:
                # Nothing is left to show a failure on, so the job ends done even when a scene
                # failed: told of that failure above, it was not marked done, and would otherwise
                # stay running until the sweeper. The job row is locked first, then the video's, the
                # order the queue's error path uses too.
                if error is not None and before_save is not None:
                    before_save(None)
                db.commit()
                _delete(stored)
                return
            now = [Scene.model_validate(s) for s in current.scenes]
            replaced: list[str] = []
            unused: list[str] = []
            attached: set[int] = set()
            for d in drawn:
                # By description, not index: a scene moved while it was drawn keeps its picture.
                found = holder(now, d.prompt, d.index, attached)
                if found is None:
                    unused.append(d.key)
                    continue
                attached.add(found)
                scene = now[found]
                if scene.image_key and scene.image_key != d.key:
                    replaced.append(scene.image_key)
                scene.image_key, scene.image_prompt_used = d.key, d.prompt
            images = (current.cost or {}).get("images") or {}
            spent = [d.cost for d in drawn if d.cost is not None]
            current.scenes = [s.model_dump() for s in now]
            current.cost = {**(current.cost or {}), "images": {
                "usd": (images.get("usd") or 0.0) + sum(spent),
                "images": (images.get("images") or 0) + len(drawn),
            }}
            current.served_models = [*(current.served_models or []), *(
                {"requested_alias": alias, "served_model": d.served_model} for d in drawn)]
            current.status = MediaStatus.failed if error else MediaStatus.draft
            current.error = error
            db.commit()
        except BaseException:
            db.rollback()
            _delete(stored)
            raise
        # Only once the new keys are committed: until then the old pictures are what the scenes show.
        _delete(replaced + unused)
    if error:
        raise ValueError(error)


def run_video_images_step(job: Job) -> None:
    payload = job.payload or {}
    video_id = uuid.UUID(payload["video_id"])
    scene_indexes = payload.get("scene_indexes")
    # Jobs queued before the descriptions were carried have none; those draw by index.
    prompts = payload.get("prompts")
    db = WorkerSessionLocal()

    def finish(error: str | None) -> None:
        held = hold(db, job)
        if error is None:
            held.status = JobStatus.done

    keys_at_start: set[str] = set()
    try:
        # Marked while the worker holds the job, so a worker that lost it cannot leave the video drawing.
        hold(db, job)
        video = db.get(Video, video_id)
        if video is None:
            raise ValueError(f"Video {video_id} not found")
        video.status = MediaStatus.drawing
        # Cleared so that the error the video shows at the end is this run's (queue.mark_target_failed).
        video.error = None
        keys_at_start = scene_file_keys(video.scenes)
        db.commit()
        draw_illustrations(db, video_id, scene_indexes, prompts=prompts, before_save=finish)
    except LostJob:
        # Another worker runs the job now and may still read these files; its own end cleans up.
        keys_at_start = set()
        raise
    finally:
        if keys_at_start:
            delete_unnamed_files(db, video_id, keys_at_start, "video_images")
        db.close()
