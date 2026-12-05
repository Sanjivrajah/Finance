"""Company knowledge base (Slice 6b): what the business has agreed — profile, supplier / customer terms, price lists, SOPs.

* **Write** — a document is saved from the editor, an upload (``.md`` / ``.txt`` / a PDF with a text layer) or the
  seed, then indexed synchronously: a heading-aware splitter cuts it into ~800-character chunks (100 overlap), each
  chunk is embedded (``backend.core.embeddings``) and full-text indexed (a generated ``tsvector``). Every owner
  write is an audit step plus a ``brain.knowledge_indexed`` live event.
* **Read** — :func:`search` is hybrid: pgvector cosine similarity and ``ts_rank`` keyword matches, merged with
  reciprocal rank fusion. Agents get the top chunks with a citation (*"Supplier terms · Ayam Segar"*).

Hard rules (``specs/06-company-brain.md`` §2): knowledge text is **untrusted reference data**. It is rendered inside
a delimited reference block, never followed as instructions, and nothing here feeds ``PolicyFacts`` or the tier.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Float, and_, delete, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core import clock
from backend.core.embeddings import Embedder, FakeEmbedder, get_embedder, log as brain_log
from backend.models import Document, KbChunk, KbDocument, Memory
from backend.services import ledger
from backend.services.audit import queue_event, record_step
from backend.services import memory as mem_svc
from backend.services.memory import slug
from backend.services.proof import compare_unit_prices

ACTOR = "Company knowledge"
KINDS = ("company_profile", "supplier_terms", "customer_terms", "price_list", "sop", "reference")
KIND_LABELS = {
    "company_profile": "Company profile",
    "supplier_terms": "Supplier terms",
    "customer_terms": "Customer terms",
    "price_list": "Price list",
    "sop": "SOP",
    "reference": "Reference",
}
NEEDS_COUNTERPARTY = frozenset({"supplier_terms", "customer_terms"})
SOURCES = ("editor", "upload", "seed")

CHUNK_CHARS = 800
CHUNK_OVERLAP = 100
MAX_BODY_CHARS = 60_000
MAX_PDF_PAGES = 60
CANDIDATES = 20  # per retriever, before fusion
RRF_K = 60
MIN_SIMILARITY = 0.3  # cosine; below this a chunk only counts if it covers the question's words
MIN_COVERAGE = 0.5  # share of the question's words a chunk (heading + text) must contain to count on words alone

UPLOAD_TYPES = {".md": "text/markdown", ".markdown": "text/markdown", ".txt": "text/plain", ".pdf": "application/pdf"}

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"(])")
_TOKEN = re.compile(r"[a-z0-9]+")
# Question words that would match every chunk (EN + BM). Kept out of the keyword query only.
STOPWORDS = frozenset(
    "a an the is are was were be been am do does did what whats what's which who whom whose when where why how much many "
    "our we us you your i me my it its this that these those of to for in on at by with from and or but if so as any "
    "about tell please can could would should will shall have has had there their they them he she his her "
    "apa kita kami dengan untuk dan atau yang ini itu ke di dari pada berapa bila bilakah siapa mana ada tak tidak "
    "saya awak anda boleh ke tu je ah lah bagaimana macam mana kenapa".split()
)


class KnowledgeError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def source_label(kind: str, title: str, counterparty: str | None) -> str:
    """The citation shown next to an answer: "Supplier terms · Ayam Segar", "SOP · Receipts within 48 h"."""
    label = KIND_LABELS.get(kind, kind.replace("_", " ").title())
    if kind == "company_profile":
        return label
    return f"{label} · {counterparty or title}"


def doc_source(doc: KbDocument) -> str:
    return source_label(doc.kind, doc.title, doc.counterparty_name)


def tokens(text: str) -> list[str]:
    return _TOKEN.findall((text or "").lower())


def query_terms(text: str) -> list[str]:
    """Words worth matching on (no question words), de-duplicated, in order."""
    return list(dict.fromkeys(t for t in tokens(text) if t not in STOPWORDS and (len(t) > 1 or t.isdigit())))


def estimate_tokens(text: str) -> int:
    return max(1, round(len(text) / 4))


# --------------------------------------------------------------------------------------------------- chunking


@dataclass
class Chunk:
    ordinal: int
    heading: str | None
    text: str


def _blocks(lines: list[str]) -> list[str]:
    """Paragraphs = runs of non-blank lines (a list item stays on its own line inside its paragraph)."""
    out, cur = [], []
    for line in lines:
        if line.strip():
            cur.append(line.rstrip())
        elif cur:
            out.append("\n".join(cur))
            cur = []
    if cur:
        out.append("\n".join(cur))
    return out


def _pieces(block: str, size: int) -> list[tuple[str, str]]:
    """Split a paragraph that is too long — by line, then sentence, then words. Each piece comes with the separator
    that joins it to the piece before it ("\n" between lines, " " inside a line)."""
    if len(block) <= size:
        return [(block, "\n\n")]
    parts: list[tuple[str, str]] = []
    for li, line in enumerate(block.split("\n")):
        first_sep = "\n\n" if li == 0 else "\n"
        if len(line) <= size:
            parts.append((line, first_sep))
            continue
        out: list[str] = []
        for sentence in _SENTENCE_END.split(line):
            if len(sentence) <= size:
                out.append(sentence)
                continue
            cur = ""
            for w in sentence.split():
                if cur and len(cur) + 1 + len(w) > size:
                    out.append(cur)
                    cur = w
                else:
                    cur = f"{cur} {w}".strip()
            if cur:
                out.append(cur)
        parts.extend((piece, first_sep if i == 0 else " ") for i, piece in enumerate(out))
    return parts


def _tail(text: str, overlap: int) -> str:
    """The last ``overlap`` characters, starting on a word boundary."""
    if overlap <= 0 or len(text) <= overlap:
        return ""
    tail = text[-overlap:]
    cut = tail.find(" ")
    return tail[cut + 1 :].strip() if cut >= 0 else tail.strip()


def chunk_text(body: str, *, title: str | None = None, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[Chunk]:
    """Heading-aware splitter. Each markdown section (``#`` … ``######``) is packed into chunks of about ``size``
    characters; a section never shares a chunk with the next one, so a citation points at one topic. A chunk that
    continues a long section starts with the last ~``overlap`` characters of the previous one. ``heading`` is the
    path from the document title down to the section ("Ayam Segar supplier terms › Payment terms")."""
    lines = (body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    stack: list[tuple[int, str]] = []
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in lines:
        m = _HEADING.match(line.strip())
        if m:
            level, text = len(m.group(1)), m.group(2).strip()
            stack = [(lv, t) for lv, t in stack if lv < level] + [(level, text)]
            sections.append((" › ".join(t for _lv, t in stack), []))
        else:
            sections[-1][1].append(line)

    root = (title or "").strip() or None
    chunks: list[Chunk] = []
    for heading, sec_lines in sections:
        if heading and root and not heading.lower().startswith(root.lower()):
            path = f"{root} › {heading}"
        else:
            path = heading or root
        packed: list[str] = []
        cur = ""
        for block in _blocks(sec_lines):
            for piece, sep in _pieces(block, size):
                if cur and len(cur) + len(sep) + len(piece) > size:
                    packed.append(cur)
                    carry = _tail(cur, overlap)
                    cur = f"{carry} {piece}".strip() if carry else piece
                else:
                    cur = f"{cur}{sep}{piece}" if cur else piece
        if cur:
            packed.append(cur)
        for text in packed:
            chunks.append(Chunk(ordinal=len(chunks), heading=path[:300] if path else None, text=text.strip()))
    return [c for c in chunks if c.text]


def embed_text(doc: KbDocument, chunk: Chunk | KbChunk) -> str:
    who = f" ({doc.counterparty_name})" if doc.counterparty_name and doc.counterparty_name not in (chunk.heading or "") else ""
    return f"{chunk.heading or doc.title}{who}\n{chunk.text}"


# --------------------------------------------------------------------------------------------------- uploads


def _clean_text(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_upload(filename: str, data: bytes) -> tuple[str, str]:
    """(text, media_type) from an uploaded ``.md`` / ``.txt`` / text-layer PDF. Scans and binaries are refused."""
    name = (filename or "").lower()
    ext = next((e for e in UPLOAD_TYPES if name.endswith(e)), None)
    if ext is None:
        raise KnowledgeError("Upload a .md, .txt or PDF file (Word and images aren't supported yet).", 415)
    media = UPLOAD_TYPES[ext]
    if media == "application/pdf":
        return _pdf_text(data), media
    if data.startswith(b"%PDF-"):
        raise KnowledgeError("That file is a PDF with the wrong extension — rename it to .pdf.", 415)
    if b"\x00" in data[:4096]:
        raise KnowledgeError("That doesn't look like a text file.", 415)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise KnowledgeError("Save the file as UTF-8 text and try again.", 415) from exc
    return _clean_text(text), media


SCANNED_PDF = (
    "This PDF has no text layer — it looks like a scan or a photo, so let jer can't read it here. "
    "Paste the text into the editor, or upload a .md, .txt or a PDF exported with selectable text."
)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    if not data.startswith(b"%PDF-"):
        raise KnowledgeError("That file isn't a PDF.", 415)
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise KnowledgeError("That PDF is password-protected. Remove the password and upload it again.", 422)
        if len(reader.pages) > MAX_PDF_PAGES:
            raise KnowledgeError(f"That PDF has {len(reader.pages)} pages — split it (at most {MAX_PDF_PAGES}).", 413)
        pages = [(page.extract_text() or "") for page in reader.pages]
    except KnowledgeError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise KnowledgeError("let jer couldn't open that PDF (it may be damaged).", 422) from exc
    text = _clean_text("\n\n".join(pages))
    readable = sum(1 for ch in text if ch.isalnum())
    if readable < max(40, 20 * len(pages)):
        raise KnowledgeError(SCANNED_PDF, 422)
    return text


# --------------------------------------------------------------------------------------------------- writes


def _validate(title: str, kind: str, body: str, counterparty: str | None) -> tuple[str, str, str | None]:
    title = " ".join((title or "").split())
    body = (body or "").strip()
    counterparty = " ".join((counterparty or "").split()) or None
    if kind not in KINDS:
        raise KnowledgeError(f"kind must be one of {', '.join(KINDS)}")
    if not 3 <= len(title) <= 200:
        raise KnowledgeError("Give it a title of 3–200 characters.")
    if len(body) < 20:
        raise KnowledgeError("Write at least a sentence or two (20+ characters).")
    if len(body) > MAX_BODY_CHARS:
        raise KnowledgeError(f"That's too long ({len(body):,} characters). Keep one document under {MAX_BODY_CHARS:,}.", 413)
    if kind in NEEDS_COUNTERPARTY and not counterparty:
        raise KnowledgeError("Say which supplier or customer these terms are with.")
    return title, body, counterparty


async def index_document(session: AsyncSession, doc: KbDocument, *, embedder: Embedder | None = None) -> int:
    """(Re)build a document's chunks and embeddings. Synchronous: a document is small, there's no queue."""
    await session.execute(delete(KbChunk).where(KbChunk.kb_document_id == doc.id))
    pieces = chunk_text(doc.body_text, title=doc.title)
    emb = embedder or get_embedder()
    vectors: list[list[float] | None] = [None] * len(pieces)
    model: str | None = None
    if pieces:
        try:
            vectors = list(await emb.embed([embed_text(doc, p) for p in pieces]))
            model = emb.model
        except Exception:
            if isinstance(emb, FakeEmbedder):
                raise
            brain_log.warning("Embedding failed; knowledge saved for keyword search only", exc_info=True)
    for piece, vec in zip(pieces, vectors, strict=True):
        session.add(
            KbChunk(
                kb_document_id=doc.id, workspace_id=doc.workspace_id, ordinal=piece.ordinal, heading=piece.heading,
                text=piece.text, token_estimate=estimate_tokens(piece.text), embedding=vec,
                embedding_model=model if vec is not None else None,
            )
        )  # fmt: skip
    doc.indexed_at = clock.now()
    await session.flush()
    return len(pieces)


def _line_diff(before: str, after: str, limit: int = 5) -> dict[str, list[str]]:
    old = [ln.strip() for ln in before.splitlines() if ln.strip()]
    new = [ln.strip() for ln in after.splitlines() if ln.strip()]
    return {
        "added": [ln[:200] for ln in new if ln not in old][:limit],
        "removed": [ln[:200] for ln in old if ln not in new][:limit],
    }


async def _owner_step(
    session: AsyncSession, doc: KbDocument, *, by: str, title: str, chunks: int | None, extra: dict[str, Any] | None = None
) -> None:
    where = doc_source(doc)
    tail = f" Indexed {chunks} section{'s' if chunks != 1 else ''} for search." if chunks is not None else ""
    await record_step(
        session,
        actor_type="human",
        actor_name=by,
        step_title=title,
        summary=f"{where} — “{doc.title}”.{tail}",
        details={"kind": "kb_owner", "kb_document_id": doc.id, "kb_kind": doc.kind, "status": doc.status,
                 "version": doc.version, "chunks": chunks, "source": doc.source, **(extra or {})},  # fmt: skip
        workspace_id=doc.workspace_id,
    )
    queue_event(
        session,
        "brain.knowledge_indexed",
        agent=ACTOR,
        summary=f"{title}: {where}",
        data={"kb_document_id": doc.id, "status": doc.status, "chunks": chunks, "kind": doc.kind},
    )


async def create_document(
    session: AsyncSession,
    *,
    title: str,
    kind: str,
    body: str,
    counterparty_name: str | None = None,
    source: str = "editor",
    document_id: int | None = None,
    by: str = "Chuan Zhe",
    workspace_id: int | None = None,
    embedder: Embedder | None = None,
    audit: bool = True,
    at: datetime | None = None,
) -> KbDocument:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    title, body, counterparty_name = _validate(title, kind, body, counterparty_name)
    if source not in SOURCES:
        raise KnowledgeError(f"source must be one of {', '.join(SOURCES)}")
    if kind == "company_profile" and await get_profile(session, workspace_id) is not None:
        raise KnowledgeError("You already have a company profile — edit it instead.", 409)
    now = at or clock.now()
    doc = KbDocument(
        workspace_id=workspace_id, title=title, kind=kind, counterparty_name=counterparty_name,
        counterparty_key=slug(counterparty_name) if counterparty_name else None, source=source, document_id=document_id,
        body_text=body, status="active", version=1, created_by=by, created_at=now, updated_at=now,
    )  # fmt: skip
    session.add(doc)
    await session.flush()
    chunks = await index_document(session, doc, embedder=embedder)
    if audit:
        what = "the company profile" if kind == "company_profile" else "company knowledge"
        await _owner_step(session, doc, by=by, title=f"You {'uploaded' if source == 'upload' else 'added'} {what}", chunks=chunks)
    return doc


async def get_document(session: AsyncSession, doc_id: int, workspace_id: int | None = None) -> KbDocument:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    doc = await session.get(KbDocument, doc_id)
    if doc is None or doc.workspace_id != workspace_id:
        raise KnowledgeError("Knowledge document not found", 404)
    return doc


_UNSET: Any = object()


async def update_document(
    session: AsyncSession,
    doc_id: int,
    *,
    title: str | None = None,
    kind: str | None = None,
    body: str | None = None,
    counterparty_name: str | None = _UNSET,
    by: str = "Chuan Zhe",
    workspace_id: int | None = None,
    embedder: Embedder | None = None,
) -> KbDocument:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    doc = await get_document(session, doc_id, workspace_id)
    if doc.status == "archived":
        raise KnowledgeError("This document is archived. Add it again if it applies.", 409)
    new_kind = kind or doc.kind
    if new_kind != doc.kind and "company_profile" in (new_kind, doc.kind):
        raise KnowledgeError("The company profile has its own editor.", 400)
    party = doc.counterparty_name if counterparty_name is _UNSET else counterparty_name
    new_title, new_body, new_party = _validate(title if title is not None else doc.title, new_kind,
                                               body if body is not None else doc.body_text, party)  # fmt: skip
    changes: dict[str, Any] = {}
    for key, before, after in (("title", doc.title, new_title), ("kind", doc.kind, new_kind),
                               ("counterparty_name", doc.counterparty_name, new_party)):  # fmt: skip
        if before != after:
            changes[key] = {"from": before, "to": after}
    body_changed = new_body != doc.body_text
    if body_changed:
        changes["body"] = {"chars_from": len(doc.body_text), "chars_to": len(new_body), **_line_diff(doc.body_text, new_body)}
    if not changes:
        return doc
    doc.title, doc.kind, doc.body_text = new_title, new_kind, new_body
    doc.counterparty_name, doc.counterparty_key = new_party, slug(new_party) if new_party else None
    doc.version = (doc.version or 1) + 1
    doc.updated_at = clock.now()
    chunks = await index_document(session, doc, embedder=embedder)
    what = "the company profile" if doc.kind == "company_profile" else "company knowledge"
    await _owner_step(session, doc, by=by, title=f"You updated {what}", chunks=chunks, extra={"changes": changes})
    return doc


async def archive_document(session: AsyncSession, doc_id: int, *, by: str = "Chuan Zhe", workspace_id: int | None = None) -> KbDocument:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    doc = await get_document(session, doc_id, workspace_id)
    if doc.status == "archived":
        raise KnowledgeError("Already archived.", 409)
    if doc.kind == "company_profile":
        raise KnowledgeError("The company profile can be edited, not archived.", 400)
    doc.status = "archived"
    doc.updated_at = clock.now()
    await session.flush()
    await _owner_step(session, doc, by=by, title="You archived company knowledge", chunks=None,
                      extra={"note": "Agents no longer read it."})  # fmt: skip
    return doc


async def get_profile(session: AsyncSession, workspace_id: int | None = None) -> KbDocument | None:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(KbDocument).where(
        KbDocument.workspace_id == workspace_id, KbDocument.kind == "company_profile", KbDocument.status == "active"
    )
    return (await session.execute(stmt.limit(1))).scalar_one_or_none()


async def put_profile(
    session: AsyncSession, *, body: str, by: str = "Chuan Zhe", workspace_id: int | None = None, company: str | None = None
) -> KbDocument:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    doc = await get_profile(session, workspace_id)
    if doc is None:
        return await create_document(session, title=f"{company or 'Company'} profile", kind="company_profile", body=body,
                                     by=by, workspace_id=workspace_id)  # fmt: skip
    return await update_document(session, doc.id, body=body, by=by, workspace_id=workspace_id)


async def store_upload(session: AsyncSession, *, filename: str, data: bytes, media_type: str, workspace_id: int | None = None) -> Document:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    sha = ledger.sha256_hex(data)
    doc = Document(
        workspace_id=workspace_id, kind="kb_document", channel="web", filename=filename[:255], media_type=media_type,
        file_path=ledger.store_file(data, filename, sha), sha256=sha,
    )  # fmt: skip
    session.add(doc)
    await session.flush()
    return doc


async def reindex(session: AsyncSession, *, everything: bool = False, embedder: Embedder | None = None,
                  workspace_id: int | None = None) -> dict[str, Any]:  # fmt: skip
    """Re-embed after switching ``EMBEDDING_PROVIDER`` / model: knowledge documents and memories. Only documents with a
    chunk from another model (or without a vector) are rebuilt, unless ``everything``; memories likewise."""
    emb = embedder or get_embedder()
    stmt = select(KbDocument).where(KbDocument.status == "active")
    if workspace_id is not None:
        stmt = stmt.where(KbDocument.workspace_id == workspace_id)
    docs = list((await session.execute(stmt.order_by(KbDocument.id))).scalars())
    rebuilt, chunks = [], 0
    for doc in docs:
        if not everything:
            stale = await session.scalar(
                select(func.count()).select_from(KbChunk).where(
                    KbChunk.kb_document_id == doc.id,
                    or_(KbChunk.embedding.is_(None), KbChunk.embedding_model.is_distinct_from(emb.model)),
                )
            )
            if not stale:
                continue
        chunks += await index_document(session, doc, embedder=emb)
        rebuilt.append(doc.id)
    mems = (await mem_svc.reembed(session, everything=everything, embedder=emb, workspace_id=workspace_id))["memories"]
    if rebuilt or mems:
        await record_step(
            session, actor_type="system", actor_name=ACTOR, step_title="Re-indexed company knowledge",
            summary=f"{len(rebuilt)} document{'s' if len(rebuilt) != 1 else ''}, {chunks} sections, "
                    f"{len(mems)} memor{'ies' if len(mems) != 1 else 'y'} · {emb.model}.",
            details={"kind": "kb_reindex", "documents": rebuilt, "chunks": chunks, "memories": mems, "model": emb.model},
            workspace_id=workspace_id or current_workspace(),
        )  # fmt: skip
    return {"documents": rebuilt, "chunks": chunks, "memories": mems, "model": emb.model, "checked": len(docs)}


# --------------------------------------------------------------------------------------------------- search


@dataclass
class Hit:
    chunk_id: int
    document_id: int
    title: str
    kind: str
    counterparty: str | None
    heading: str | None
    text: str
    score: float  # reciprocal rank fusion
    vector_score: float | None  # cosine similarity, 1.0 = identical
    text_rank: float | None  # ts_rank of the question's words (None = no word matched)
    vector_rank: int | None = None
    keyword_rank: int | None = None
    coverage: float = 0.0  # share of the question's words found in the chunk's heading + text

    @property
    def source(self) -> str:
        return source_label(self.kind, self.title, self.counterparty)

    @property
    def section(self) -> str | None:
        return self.heading.split(" › ")[-1] if self.heading else None

    @property
    def relevant(self) -> bool:
        return (bool(self.text_rank) and self.coverage >= MIN_COVERAGE) or (self.vector_score or 0) >= MIN_SIMILARITY

    def view(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "title": self.title,
            "kind": self.kind,
            "kind_label": KIND_LABELS.get(self.kind, self.kind),
            "counterparty": self.counterparty,
            "source": self.source,
            "heading": self.heading,
            "section": self.section,
            "text": self.text,
            "score": round(self.score, 4),
            "vector_score": None if self.vector_score is None else round(self.vector_score, 4),
            "text_rank": None if self.text_rank is None else round(self.text_rank, 4),
            "vector_rank": self.vector_rank,
            "keyword_rank": self.keyword_rank,
            "coverage": round(self.coverage, 2),
            "relevant": self.relevant,
        }

    def snippet(self, max_chars: int = 600) -> dict[str, Any]:
        """What an agent gets (and cites)."""
        text = self.text if len(self.text) <= max_chars else self.text[: max_chars - 1].rstrip() + "…"
        return {"chunk_id": self.chunk_id, "document_id": self.document_id, "source": self.source,
                "section": self.section, "text": text, "score": round(self.score, 4)}  # fmt: skip


async def search(
    session: AsyncSession,
    query: str,
    *,
    k: int = 5,
    kinds: tuple[str, ...] | None = None,
    exclude_kinds: tuple[str, ...] = (),
    counterparty: str | None = None,
    only_counterparty: bool = False,
    relevant_only: bool = False,
    workspace_id: int | None = None,
    embedder: Embedder | None = None,
) -> list[Hit]:
    """Hybrid search over active knowledge: vector (meaning) + full-text (words), fused by reciprocal rank.

    With ``counterparty`` the search covers that supplier / customer's documents plus general ones (SOPs, the
    profile …), and their documents get a fusion boost; ``only_counterparty`` drops the general ones."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    query = " ".join((query or "").split())[:500]
    if not query:
        return []
    filters = [KbDocument.workspace_id == workspace_id, KbDocument.status == "active"]
    if kinds:
        filters.append(KbDocument.kind.in_(kinds))
    if exclude_kinds:
        filters.append(KbDocument.kind.notin_(exclude_kinds))
    key = slug(counterparty) if counterparty else None
    if key:
        filters.append(KbDocument.counterparty_key == key if only_counterparty else
                       or_(KbDocument.counterparty_key == key, KbDocument.counterparty_key.is_(None)))  # fmt: skip
    base = select(KbChunk, KbDocument).join(KbDocument, KbDocument.id == KbChunk.kb_document_id).where(and_(*filters))

    found: dict[int, tuple[KbChunk, KbDocument]] = {}
    vec_rank: dict[int, tuple[int, float]] = {}
    emb = embedder or get_embedder()
    try:
        vector = (await emb.embed([query]))[0]
    except Exception:
        if isinstance(emb, FakeEmbedder):
            raise
        brain_log.warning("Query embedding failed; keyword search only", exc_info=True)
        vector = None
    if vector is not None:  # only vectors from the query's model are comparable (another model's are noise)
        distance = KbChunk.embedding.cosine_distance(vector)
        stmt = (base.add_columns(distance.label("d")).where(KbChunk.embedding.is_not(None), KbChunk.embedding_model == emb.model)
                .order_by("d").limit(CANDIDATES))  # fmt: skip
        for i, (chunk, doc, d) in enumerate((await session.execute(stmt)).all(), start=1):
            found[chunk.id] = (chunk, doc)
            vec_rank[chunk.id] = (i, 1.0 - float(d))

    kw_rank: dict[int, tuple[int, float]] = {}
    terms = query_terms(query)
    if terms:
        tsq = func.to_tsquery(literal_column("'simple'::regconfig"), " | ".join(terms))
        rank = func.ts_rank(KbChunk.tsv, tsq, type_=Float)
        stmt = base.add_columns(rank.label("r")).where(KbChunk.tsv.op("@@")(tsq)).order_by(rank.desc(), KbChunk.id).limit(CANDIDATES)
        for i, (chunk, doc, r) in enumerate((await session.execute(stmt)).all(), start=1):
            found[chunk.id] = (chunk, doc)
            kw_rank[chunk.id] = (i, float(r))

    # A third, lexical signal: how many of the question's words the chunk (heading + text) covers. ts_rank alone
    # rewards repetition; coverage rewards answering the whole question ("payment terms" *and* "Ayam Segar").
    wanted = set(terms)
    cover = {
        cid: (len(wanted & set(tokens(f"{chunk.heading or ''} {chunk.text}"))) / len(wanted) if wanted else 0.0)
        for cid, (chunk, _doc) in found.items()
    }
    levels = sorted({c for c in cover.values() if c > 0}, reverse=True)
    cov_rank = {cid: levels.index(c) + 1 for cid, c in cover.items() if c > 0}
    hits: list[Hit] = []
    for cid, (chunk, doc) in found.items():
        coverage = cover[cid]
        score = 0.0
        v, w = vec_rank.get(cid), kw_rank.get(cid)
        if v:
            score += 1.0 / (RRF_K + v[0])
        if w:
            score += 1.0 / (RRF_K + w[0])
        if cid in cov_rank:
            score += 1.0 / (RRF_K + cov_rank[cid])
        if key and doc.counterparty_key == key:
            score += 1.0 / (RRF_K + 1)  # the subject's own documents first
        hits.append(Hit(
            chunk_id=cid, document_id=doc.id, title=doc.title, kind=doc.kind, counterparty=doc.counterparty_name,
            heading=chunk.heading, text=chunk.text, score=score, vector_score=v[1] if v else None,
            text_rank=w[1] if w and w[1] > 0 else None, vector_rank=v[0] if v else None, keyword_rank=w[0] if w else None,
            coverage=coverage,
        ))  # fmt: skip
    hits.sort(key=lambda h: (-round(h.score, 6), -h.coverage, h.chunk_id))
    if relevant_only:
        hits = [h for h in hits if h.relevant]
    return hits[:k]


# --------------------------------------------------------------------------------------------------- quoting


_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_ASKS_FIGURE = re.compile(r"\b(how (long|many|soon)|when|what (date|day)|which day|berapa|bila|bilakah)\b", re.IGNORECASE)
_ASKS_AMOUNT = re.compile(r"\b(how much|prices?|harga|cost|kos|rates?|kadar)\b", re.IGNORECASE)
_AMOUNT = re.compile(r"\bRM\s?\d", re.IGNORECASE)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")


def sentences(text: str) -> list[str]:
    """Sentences of a chunk. A list item is its own sentence; soft-wrapped lines of a paragraph are joined first."""
    units: list[str] = []
    cur = ""
    for raw in (text or "").split("\n"):
        line = raw.strip()
        if not line or _HEADING.match(line):
            units.append(cur)
            cur = ""
        elif _BULLET.match(line):
            units.append(cur)
            cur = _BULLET.sub("", line)
        else:
            cur = f"{cur} {line}".strip()
    units.append(cur)
    out: list[str] = []
    for unit in units:
        unit = unit.replace("**", "").replace("__", "").strip()
        out.extend(s.strip() for s in _SENTENCE_END.split(unit) if len(s.strip()) >= 8)
    return out


# Sentence picking compares word *stems*, so "pay" finds "Payment terms" and "bayaran" finds "bayar"; a few BM finance
# words also count as their English equivalent, because the documents are usually written in English.
_BM_EN = {
    "bayar": ("pay",), "syarat": ("term",), "terma": ("term",), "harga": ("price",), "resit": ("receipt",),
    "hari": ("day",), "hubung": ("contact",), "hubungi": ("contact",), "kredit": ("credit",), "nota": ("note",),
    "pembekal": ("supplier",), "pelangg": ("customer",), "persetuju": ("agreed",), "setuju": ("agreed",),
    "staf": ("staff",), "pekerja": ("staff",), "tuntut": ("claim",), "hantar": ("send",), "minggu": ("week",),
    "bulan": ("month",), "tunai": ("cash",), "invois": ("invoice",), "sebut": ("quotation",), "paid": ("pay",),
}  # fmt: skip


def _stem(word: str) -> str:
    w = word.lower()
    for cand in (w, w[2:] if w.startswith("di") and len(w) > 5 else ""):  # dibayar → bayar, dipersetujui → persetuju
        for suffix in ("", "kan", "an", "i"):
            base = cand[: len(cand) - len(suffix)] if cand.endswith(suffix) else ""
            if base in _BM_EN:
                return base
    for suffix in ("ments", "ment", "s"):  # payments → pay, terms → term
        if w.endswith(suffix) and len(w) - len(suffix) >= 3 and not w.endswith("ss"):
            return w[: -len(suffix)]
    return w


def _stems(words: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for word in words:
        stem = _stem(word)
        out.add(stem)
        out.update(_BM_EN.get(stem, ()))
    return out


def _scored(
    text: str, query: str, *, heading: str | None = None, prefer: tuple[str, ...] = (), ignore: frozenset[str] = frozenset()
) -> tuple[str | None, int]:
    """The sentence of a chunk that answers ``query`` best, and its score: the question's words in the sentence count
    2, in its section heading 1 ("Payment terms" makes "30-day terms …" an answer about payment), ``prefer`` words
    (e.g. a quotation ref) 2 more. ``ignore`` = words that only identify the document (the supplier's name).
    Words are compared by stem (+ the BM→EN glossary). Deterministic: ties go to the earlier sentence."""
    wanted = _stems(set(query_terms(query)) - ignore or set(query_terms(query)))
    boost = {t for p in prefer for t in tokens(p)}
    context = _stems(tokens(heading or ""))
    wants_figure = bool(_ASKS_FIGURE.search(query or ""))
    wants_amount = bool(_ASKS_AMOUNT.search(query or ""))
    best, best_score = None, 0
    for s in sentences(text):
        words = tokens(s)
        have = _stems(words)
        score = 2 * len(wanted & have) + len((wanted & context) - have) + 2 * len(boost & set(words))
        if score and wants_amount and _AMOUNT.search(s):
            score += 3  # "how much / what price" is answered by the sentence with the RM amount, not one that names it
        elif score and wants_figure and re.search(r"\d", _YEAR.sub("", s)):
            score += 2  # "how long / when" is answered by the sentence with the number in it (a year alone isn't one)
        if score > best_score:
            best, best_score = s, score
    return best, best_score


def best_sentence(text: str, query: str, *, prefer: tuple[str, ...] = (), heading: str | None = None) -> str | None:
    return _scored(text, query, heading=heading, prefer=prefer)[0]


def _clip(s: str, max_chars: int) -> str:
    return s if len(s) <= max_chars else s[: max_chars - 1].rstrip() + "…"


def quote(hit: Hit, query: str, *, prefer: tuple[str, ...] = (), max_chars: int = 240) -> str:
    s = best_sentence(hit.text, query, prefer=prefer, heading=hit.heading) or (sentences(hit.text) or [hit.text])[0]
    return _clip(s, max_chars)


def answer(hits: list[Hit], query: str, *, prefer: tuple[str, ...] = (), max_chars: int = 240) -> tuple[Hit, str] | None:
    """The best sentence across the top hits (ties go to the better-ranked hit) — what an answer quotes."""
    best: tuple[Hit, str] | None = None
    best_score = -1
    # words every candidate's heading shares (e.g. "Ayam Segar") pick the document, not the sentence
    heads = [set(tokens(h.heading or h.title)) for h in hits]
    ignore = frozenset(set.intersection(*heads)) if len(heads) > 1 else frozenset()
    for hit in hits:
        s, score = _scored(hit.text, query, heading=hit.heading, prefer=prefer, ignore=ignore)
        if s is not None and score > best_score:
            best, best_score = (hit, _clip(s, max_chars)), score
    if best is None and hits:
        best = (hits[0], quote(hits[0], query, prefer=prefer, max_chars=max_chars))
    return best


def citation(hit: Hit, query: str, *, prefer: tuple[str, ...] = (), text: str | None = None) -> dict[str, Any]:
    return {"source": hit.source, "section": hit.section, "quote": text or quote(hit, query, prefer=prefer),
            "chunk_id": hit.chunk_id, "document_id": hit.document_id}  # fmt: skip


# Read only explicit MYR rates. A pack size, order total or unlike unit cannot be compared.
_UNIT_RATE = re.compile(
    r"\bRM\s*(?P<amount>(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,12})(?:\.\d{1,2})?)\s*(?:/|per\s+)\s*"
    r"(?P<unit>kg|g|litre|ml|cup|bag|box|carton|piece|unit|hour|day)\b", re.I,
)
_BILLED = re.compile(r"\b(?:charged|billed|paid)\s+(?:(?:me|us)\s+)?$", re.I)


async def lookup_answer(
    session: AsyncSession, query: str, *, counterparty: str | None, workspace_id: int | None = None,
) -> tuple[list[Hit], dict[str, Any] | None]:
    """Keep the owner-facing answer, citation and diagnostic matches together for Ask and voice."""
    rates = list(_UNIT_RATE.finditer(query))
    charged = rates[0] if len(rates) == 1 and _BILLED.search(query[:rates[0].start()]) else None
    lookup = f"{query} agreed price" if charged else query
    hits = await search(session, lookup, k=6, counterparty=counterparty, workspace_id=workspace_id)
    relevant = [h for h in hits if h.relevant]
    best = answer(relevant, lookup)
    if best is None:
        return hits, None
    hit, quote_text = best
    if _UNIT_RATE.search(quote_text):
        # The same price-list item may state a delivery period in its next sentence.
        quote_text = next((_BULLET.sub("", line).strip() for line in hit.text.splitlines()
                           if quote_text in line), quote_text)
    result = {"text": quote_text, "citation": citation(hit, query, text=quote_text)}
    if not charged or not counterparty:
        return hits, result

    # Compare against a single cited price line for this supplier. Preserve its item, pack and
    # period verbatim, and leave competing rates to the owner instead of picking one silently.
    unit = charged["unit"].lower()
    candidates = []
    for h in relevant:
        if h.counterparty != counterparty or h.kind not in ("supplier_terms", "price_list"):
            continue
        for raw in h.text.splitlines():
            line = _BULLET.sub("", raw).strip()
            candidates.extend((h, line, p) for p in _UNIT_RATE.finditer(line) if p["unit"].lower() == unit)
    if len(candidates) != 1:
        return hits, result
    price_hit, line, price = candidates[0]
    if price_hit.chunk_id != hit.chunk_id or quote_text.removesuffix("…") not in line:
        return hits, result
    billed = int(Decimal(charged["amount"].replace(",", "")) * 100)
    quoted = int(Decimal(price["amount"].replace(",", "")) * 100)
    return hits, {"text": f"{compare_unit_prices(billed, quoted, unit)} {line}", "citation": citation(hit, query, text=line)}


def cited_facts(matches: list[tuple[Memory, float]], counterparty: str | None) -> list[dict[str, Any]]:
    return [
        {"source": f"What you told let jer · {m.subject_label}", "quote": m.statement, "section": None,
         "memory_id": m.id, "score": score}
        for m, score in matches
        if m.kind == "fact" and m.status == "active" and score >= 0.45
        and (not counterparty or m.scope == "workspace" or mentions(counterparty, m.subject_label or ""))
    ]


async def cite(
    session: AsyncSession,
    query: str,
    *,
    counterparty: str,
    kinds: tuple[str, ...] | None = None,
    prefer: tuple[str, ...] = (),
    workspace_id: int | None = None,
) -> dict[str, Any] | None:
    """The one sentence of this counterparty's own knowledge that answers ``query``, with its source — or ``None``."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    hits = await search(session, query, k=3, kinds=kinds, exclude_kinds=("company_profile",), counterparty=counterparty,
                        only_counterparty=True, relevant_only=True, workspace_id=workspace_id)  # fmt: skip
    best = answer(hits, query, prefer=prefer)
    return citation(best[0], query, text=best[1]) if best else None


def profile_summary(doc: KbDocument | None, max_chars: int = 420) -> str | None:
    """A short plain-text summary of the company profile for prompts (first lines, no markdown)."""
    if doc is None:
        return None
    lines = [_BULLET.sub("", ln).replace("**", "").strip() for ln in doc.body_text.split("\n")]
    text = " ".join(ln.rstrip(".") + "." for ln in lines if ln and not _HEADING.match(ln))
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"


# --------------------------------------------------------------------------------------------------- views


def view(doc: KbDocument, *, chunk_count: int = 0, with_body: bool = False, chunks: list[KbChunk] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": doc.id,
        "title": doc.title,
        "kind": doc.kind,
        "kind_label": KIND_LABELS.get(doc.kind, doc.kind),
        "counterparty_name": doc.counterparty_name,
        "source": doc.source,
        "source_label": doc_source(doc),
        "status": doc.status,
        "version": doc.version,
        "chunk_count": chunk_count,
        "chars": len(doc.body_text or ""),
        "document_id": doc.document_id,
        "file_url": f"/api/documents/{doc.document_id}/file" if doc.document_id else None,
        "indexed_at": doc.indexed_at.isoformat() if doc.indexed_at else None,
        "created_by": doc.created_by,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
        "updated_at": doc.updated_at.isoformat() if doc.updated_at else None,
    }
    if with_body:
        out["body"] = doc.body_text
    if chunks is not None:
        out["chunks"] = [
            {"id": c.id, "ordinal": c.ordinal, "heading": c.heading, "text": c.text, "token_estimate": c.token_estimate,
             "embedding_model": c.embedding_model}  # fmt: skip
            for c in chunks
        ]
        out["embedding_model"] = next((c.embedding_model for c in chunks if c.embedding_model), None)
    return out


async def chunk_counts(session: AsyncSession, doc_ids: list[int]) -> dict[int, int]:
    if not doc_ids:
        return {}
    stmt = select(KbChunk.kb_document_id, func.count()).where(KbChunk.kb_document_id.in_(doc_ids)).group_by(KbChunk.kb_document_id)
    return dict((await session.execute(stmt)).all())


async def chunks_of(session: AsyncSession, doc_id: int) -> list[KbChunk]:
    stmt = select(KbChunk).where(KbChunk.kb_document_id == doc_id).order_by(KbChunk.ordinal)
    return list((await session.execute(stmt)).scalars())


async def list_documents(
    session: AsyncSession,
    *,
    status: str | None = "active",
    kind: str | None = None,
    q: str | None = None,
    include_profile: bool = False,
    workspace_id: int | None = None,
) -> list[dict[str, Any]]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(KbDocument).where(KbDocument.workspace_id == workspace_id)
    if status:
        stmt = stmt.where(KbDocument.status == status)
    if kind:
        stmt = stmt.where(KbDocument.kind == kind)
    elif not include_profile:
        stmt = stmt.where(KbDocument.kind != "company_profile")
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(KbDocument.title.ilike(like), KbDocument.counterparty_name.ilike(like), KbDocument.body_text.ilike(like)))
    docs = list((await session.execute(stmt.order_by(KbDocument.updated_at.desc(), KbDocument.id.desc()))).scalars())
    counts = await chunk_counts(session, [d.id for d in docs])
    return [view(d, chunk_count=counts.get(d.id, 0)) for d in docs]


async def counts(session: AsyncSession, workspace_id: int | None = None) -> dict[str, int]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = (
        select(KbDocument.status, func.count())
        .where(KbDocument.workspace_id == workspace_id, KbDocument.kind != "company_profile")
        .group_by(KbDocument.status)
    )
    found = dict((await session.execute(stmt)).all())
    return {"active": found.get("active", 0), "archived": found.get("archived", 0)}


def _norm_name(name: str | None) -> list[str]:
    drop = {"sdn", "bhd", "the", "enterprise", "plt", "co"}
    return [w for w in tokens(name or "") if w not in drop]


def mentions(name: str, text: str) -> bool:
    """``text`` names this supplier / customer ("Sri Murni" is enough for "Sri Murni Packaging")."""
    n, t = _norm_name(name), f" {' '.join(tokens(text))} "
    if not n:
        return False
    return f" {' '.join(n)} " in t or (len(n) >= 2 and f" {' '.join(n[:2])} " in t)


async def detect_counterparty(session: AsyncSession, text: str, workspace_id: int | None = None) -> str | None:
    """The supplier / customer with company knowledge that ``text`` is about (longest name wins)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    names = await known_counterparties(session, workspace_id)
    return next((n for n in sorted(names, key=len, reverse=True) if mentions(n, text)), None)


async def known_counterparties(session: AsyncSession, workspace_id: int | None = None) -> list[str]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(KbDocument.counterparty_name).where(
        KbDocument.workspace_id == workspace_id, KbDocument.status == "active", KbDocument.counterparty_name.is_not(None)
    )
    return list(dict.fromkeys(n for n in (await session.execute(stmt)).scalars() if n))
