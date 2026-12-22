"""Embeds the chunks whose vector is missing or was made by another model: after settings.embedding_space
changed, after a migration cleared the vectors (as 0005 did), or after a job stopped half way.
It works in batches and commits each one, and leaves a chunk with a current vector alone, so it can be
stopped and started again. The job workers run it on their own (app/jobs/queue.py, _reembed_loop), so
after such a migration nothing needs to be run by hand."""

from litellm.exceptions import RateLimitError
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.ingestion.embeddings import BATCH_SIZE, embed_texts
from app.models import Chunk


def reembed_missing(db: Session, batch_size: int = BATCH_SIZE, wait: bool = True) -> int:
    """Returns how many chunks got a vector. wait=False (the workers' background pass) stops at the first
    refusal instead of waiting out the provider's limit: the batch is locked meanwhile, and deleting its
    document would wait as long. The next pass takes up where this one stopped."""
    done = 0
    while True:
        rows = (
            db.query(Chunk)
            # "<" and ">" rather than "!=", which no index serves: every worker asks this every few minutes.
            .filter(or_(Chunk.embedding.is_(None), Chunk.embedding_model.is_(None),
                        Chunk.embedding_model < settings.embedding_space,
                        Chunk.embedding_model > settings.embedding_space))
            .order_by(Chunk.document_id, Chunk.chunk_index)
            .limit(batch_size)
            # Several workers run this at once (app/jobs/queue.py): each takes its own batch.
            .with_for_update(skip_locked=True)
            .all()
        )
        if not rows:
            return done
        try:
            vectors = embed_texts([row.content for row in rows], **({} if wait else {"rate_limit_retries": 0}))
        except RateLimitError:
            if wait:
                raise
            db.rollback()
            return done
        for row, vector in zip(rows, vectors, strict=True):
            row.embedding = vector
        db.commit()
        done += len(rows)
