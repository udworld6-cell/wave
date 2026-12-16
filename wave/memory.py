"""Local memory for WAVE (Phase 11).

Everything stays on this PC in one SQLite file: data/memory.db.
No server, no cloud, no API key.

Storage:
- keyword search: SQLite FTS5 (BM25) when Python has it, else LIKE
- vector search: built-in hashing embedder (stdlib, offline) + Python cosine
  over stored vectors. sqlite-vec is used if it is installed, and skipped
  with no error when it is not.
- optional: ONNX all-MiniLM model, only after the user downloads it.

Recall is hybrid: keyword list + vector list, fused with RRF.
"""

import array
import hashlib
import importlib.util
import json
import math
import re
import sqlite3
import time
import urllib.request
from pathlib import Path

from . import config, pc

KINDS = ("note", "user", "preference", "project", "code", "bug", "session")
MAX_TEXT = 2000
RRF_K = 60
LOCAL_DIM = 256
LOCAL_NAME = "local-hash-256"
ONNX_NAME = "onnx-minilm"
ONNX_DIM = 384
TOKEN_RE = re.compile(r"[a-z0-9]+")

ONNX_URLS = {
    "model.onnx": "https://huggingface.co/sentence-transformers/"
                  "all-MiniLM-L6-v2/resolve/main/onnx/model.onnx",
    "vocab.txt": "https://huggingface.co/sentence-transformers/"
                 "all-MiniLM-L6-v2/resolve/main/vocab.txt",
}

_ONNX_SESSION = None


class MemoryStoreError(Exception):
    """Clean message plus one fix line. Never a traceback."""

    def __init__(self, message, fix=None):
        super().__init__(message)
        self.fix = fix


def _say(text=""):
    from . import console
    console.say(text)


# ------------------------------------------------------------------ paths
def db_path():
    return Path(config.DATA_DIR) / "memory.db"


def model_dir():
    return Path(config.DATA_DIR) / "memory_model"


def _clean(text):
    return " ".join(str(text or "").split())[:MAX_TEXT]


def _tokens(text):
    return TOKEN_RE.findall((text or "").lower())


# -------------------------------------------------------------- embeddings
class LocalEmbedder:
    """Offline hashing embedder. No download, no internet, stdlib only."""

    name = LOCAL_NAME
    dim = LOCAL_DIM

    def embed(self, text):
        vec = [0.0] * self.dim
        counts = {}
        for token in _tokens(text):
            counts[token] = counts.get(token, 0) + 1
        for token, count in counts.items():
            digest = hashlib.blake2b(token.encode("utf-8"),
                                     digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[index] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(value * value for value in vec))
        if norm:
            vec = [value / norm for value in vec]
        return vec

    def embed_many(self, texts):
        return [self.embed(text) for text in texts]


def _wordpiece(text, vocab, max_len=128):
    pieces = []
    for token in _tokens(text):
        if token in vocab:
            pieces.append(token)
            continue
        start = 0
        sub = []
        bad = False
        while start < len(token):
            end = len(token)
            found = None
            while start < end:
                piece = token[start:end]
                if start > 0:
                    piece = "##" + piece
                if piece in vocab:
                    found = piece
                    break
                end -= 1
            if found is None:
                bad = True
                break
            sub.append(found)
            start = end
        if bad:
            pieces.append("[UNK]")
        else:
            pieces.extend(sub)
    return pieces[:max_len - 2]


class OnnxEmbedder:
    """Optional small ONNX model (all-MiniLM). Only used after download."""

    name = ONNX_NAME
    dim = ONNX_DIM

    @staticmethod
    def available():
        try:
            if importlib.util.find_spec("onnxruntime") is None:
                return False
            if importlib.util.find_spec("numpy") is None:
                return False
        except (ImportError, ValueError):
            return False
        folder = model_dir()
        return ((folder / "model.onnx").is_file()
                and (folder / "vocab.txt").is_file())

    def _session(self):
        global _ONNX_SESSION
        if _ONNX_SESSION is not None:
            return _ONNX_SESSION
        try:
            import onnxruntime as ort
        except ImportError:
            raise MemoryStoreError(
                "ONNX embedder ke liye onnxruntime chahiye.",
                fix="python -m pip install onnxruntime numpy")
        folder = model_dir()
        try:
            _ONNX_SESSION = ort.InferenceSession(
                str(folder / "model.onnx"),
                providers=["CPUExecutionProvider"])
        except Exception as exc:
            raise MemoryStoreError(
                "ONNX model khula nahi: {0}".format(exc),
                fix="python -m wave memory embedder download")
        return _ONNX_SESSION

    def embed(self, text):
        try:
            import numpy as np
        except ImportError:
            raise MemoryStoreError(
                "ONNX embedder ke liye numpy chahiye.",
                fix="python -m pip install onnxruntime numpy")
        folder = model_dir()
        try:
            lines = (folder / "vocab.txt").read_text(
                encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            raise MemoryStoreError(
                "ONNX vocab.txt nahi mila: {0}".format(exc),
                fix="python -m wave memory embedder download")
        vocab = {}
        for index, line in enumerate(lines):
            vocab[line.strip()] = index
        tokens = (["[CLS]"] + _wordpiece(text, vocab) + ["[SEP]"])[:128]
        ids = [vocab.get(token, vocab.get("[UNK]", 0)) for token in tokens]
        mask = [1] * len(ids)
        types = [0] * len(ids)
        session = self._session()
        feeds = {
            "input_ids": np.array([ids], dtype=np.int64),
            "attention_mask": np.array([mask], dtype=np.int64),
            "token_type_ids": np.array([types], dtype=np.int64),
        }
        output = session.run(None, feeds)[0]
        hidden = np.asarray(output, dtype=np.float32)
        if hidden.ndim == 3:
            weights = np.array(mask, dtype=np.float32)[:, None]
            pooled = (hidden[0] * weights).sum(axis=0) / weights.sum()
        else:
            pooled = hidden[0]
        norm = float(np.linalg.norm(pooled))
        if norm:
            pooled = pooled / norm
        return [float(value) for value in pooled]

    def embed_many(self, texts):
        return [self.embed(text) for text in texts]


def download_model():
    """Download the optional ONNX model, only after a typed yes."""
    if importlib.util.find_spec("onnxruntime") is None or \
            importlib.util.find_spec("numpy") is None:
        raise MemoryStoreError(
            "ONNX embedder ke liye onnxruntime aur numpy chahiye.",
            fix="python -m pip install onnxruntime numpy")
    folder = model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    plan = [
        "Optional ONNX model (all-MiniLM): about 90 MB total.",
        "Internet se download hoga, sirf ek baar.",
        "Folder: {0}".format(folder),
        "Default local embedder internet ke bina chalta hai.",
    ]
    if not pc.confirm(plan):
        _say("Cancel, UD sir. Kuch download nahi hua.")
        return False
    for name, url in ONNX_URLS.items():
        target = folder / name
        temp = target.with_name(target.name + ".part")
        _say("Download: {0}".format(name))
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": "WAVE"})
            with urllib.request.urlopen(request, timeout=120) as response, \
                    open(temp, "wb") as handle:
                while True:
                    chunk = response.read(1024 * 64)
                    if not chunk:
                        break
                    handle.write(chunk)
            temp.replace(target)
        except Exception as exc:
            try:
                temp.unlink()
            except OSError:
                pass
            raise MemoryStoreError(
                "Download fail hua ({0}): {1}".format(name, exc),
                fix="Internet check karo, phir: python -m wave memory embedder download")
    _say("ONNX model ready hai. Use: python -m wave memory embedder onnx")
    return True


def get_embedder_name():
    path = db_path()
    if not path.is_file():
        return "local"
    conn = None
    try:
        conn = sqlite3.connect(str(path))
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'embedder'").fetchone()
        return row[0] if row else "local"
    except sqlite3.Error:
        return "local"
    finally:
        if conn is not None:
            conn.close()


def get_embedder():
    """The selected embedder. Falls back to the local one, always offline."""
    if get_embedder_name() == "onnx" and OnnxEmbedder.available():
        return OnnxEmbedder()
    return LocalEmbedder()


def set_embedder(name):
    name = (name or "local").strip().lower()
    if name == "onnx":
        if not OnnxEmbedder.available():
            raise MemoryStoreError(
                "ONNX model abhi ready nahi hai.",
                fix="python -m wave memory embedder download")
    elif name != "local":
        raise MemoryStoreError(
            "Sirf local ya onnx embedder hai.",
            fix="python -m wave memory embedder local")
    conn = _connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('embedder', ?)",
            (name,))
        conn.commit()
    finally:
        conn.close()
    reindex()
    return name


# ------------------------------------------------------------------- store
SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'note',
    text TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vectors (
    memory_id INTEGER PRIMARY KEY,
    dim INTEGER NOT NULL,
    vec BLOB NOT NULL,
    model TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS memories_kind ON memories(kind);
"""

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
    USING fts5(text, content='memories', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, text)
        VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, text)
        VALUES ('delete', old.id, old.text);
    INSERT INTO memories_fts(rowid, text) VALUES (new.id, new.text);
END;
"""


def _connect():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    if not _fts_present(conn):
        try:
            conn.executescript(FTS_SCHEMA)
        except sqlite3.Error:
            pass  # No FTS5 in this Python: LIKE search is used instead.
    return conn


def _fts_present(conn):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name='memories_fts'").fetchone()
    return row is not None


def _vec_ready(conn):
    """sqlite-vec is optional. False when it is not installed."""
    try:
        import sqlite_vec  # type: ignore
    except Exception:
        return False
    try:
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS vec_memories "
            "USING vec0(embedding float[{0}])".format(LOCAL_DIM))
        return True
    except Exception:
        return False


def _pack(vec):
    return array.array("f", vec).tobytes()


def _unpack(blob):
    arr = array.array("f")
    arr.frombytes(blob)
    return list(arr)


def _save_vector(conn, memory_id, vec, model):
    conn.execute(
        "INSERT OR REPLACE INTO vectors(memory_id, dim, vec, model) "
        "VALUES (?, ?, ?, ?)",
        (int(memory_id), len(vec), _pack(vec), model))
    if len(vec) == LOCAL_DIM and _vec_ready(conn):
        try:
            conn.execute("DELETE FROM vec_memories WHERE rowid = ?",
                         (int(memory_id),))
            conn.execute(
                "INSERT INTO vec_memories(rowid, embedding) VALUES (?, ?)",
                (int(memory_id), _pack(vec)))
        except sqlite3.Error:
            pass


def _drop_vectors(conn, memory_id=None):
    if memory_id is None:
        conn.execute("DELETE FROM vectors")
        sql = "DELETE FROM vec_memories"
        params = ()
    else:
        conn.execute("DELETE FROM vectors WHERE memory_id = ?", (memory_id,))
        sql = "DELETE FROM vec_memories WHERE rowid = ?"
        params = (int(memory_id),)
    if _vec_ready(conn):
        try:
            conn.execute(sql, params)
        except sqlite3.Error:
            pass


def add(text, kind="note", source=""):
    """Save one short note. Return its id. Same kind+text is not doubled."""
    text = _clean(text)
    if not text:
        raise MemoryStoreError(
            "Memory text khali nahi ho sakta.",
            fix="memory add <text>")
    kind = (kind or "note").strip().lower()
    if kind not in KINDS:
        kind = "note"
    conn = _connect()
    try:
        existing = conn.execute(
            "SELECT id FROM memories WHERE kind = ? AND text = ?",
            (kind, text)).fetchone()
        if existing:
            return int(existing["id"])
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        cursor = conn.execute(
            "INSERT INTO memories(kind, text, source, created, updated) "
            "VALUES (?, ?, ?, ?, ?)",
            (kind, text, source or "", stamp, stamp))
        memory_id = int(cursor.lastrowid)
        embedder = get_embedder()
        _save_vector(conn, memory_id, embedder.embed(text), embedder.name)
        conn.commit()
        return memory_id
    finally:
        conn.close()


def safe_add(text, kind="note", source=""):
    """Used by auto notes. A memory problem must never break a feature."""
    try:
        return add(text, kind=kind, source=source)
    except Exception:
        return None


def count():
    path = db_path()
    if not path.is_file():
        return 0
    conn = None
    try:
        conn = sqlite3.connect(str(path))
        row = conn.execute("SELECT COUNT(*) FROM memories").fetchone()
        return int(row[0])
    except sqlite3.Error:
        return 0
    finally:
        if conn is not None:
            conn.close()


def _row_to_dict(row):
    return {
        "id": int(row["id"]),
        "kind": row["kind"],
        "text": row["text"],
        "source": row["source"],
        "created": row["created"],
        "updated": row["updated"],
    }


def get(memory_id):
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT id, kind, text, source, created, updated "
            "FROM memories WHERE id = ?", (int(memory_id),)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def list_memories(limit=10):
    limit = max(1, min(int(limit or 10), 200))
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, kind, text, source, created, updated "
            "FROM memories ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [_row_to_dict(row) for row in rows]
    finally:
        conn.close()


def forget(memory_id):
    try:
        memory_id = int(memory_id)
    except (TypeError, ValueError):
        raise MemoryStoreError(
            "Memory id number hona chahiye.",
            fix="memory list")
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT id FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if row is None:
            return False
        conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        _drop_vectors(conn, memory_id)
        conn.commit()
        return True
    finally:
        conn.close()


def clear():
    """Delete every memory. Return how many were deleted."""
    conn = _connect()
    try:
        total = int(conn.execute(
            "SELECT COUNT(*) AS n FROM memories").fetchone()["n"])
        conn.execute("DELETE FROM memories")
        _drop_vectors(conn)
        conn.commit()
        return total
    finally:
        conn.close()


def reindex():
    """Re-embed every memory with the current embedder."""
    embedder = get_embedder()
    conn = _connect()
    try:
        rows = conn.execute("SELECT id, text FROM memories").fetchall()
        _drop_vectors(conn)
        for row in rows:
            _save_vector(conn, int(row["id"]),
                         embedder.embed(row["text"]), embedder.name)
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def stats():
    path = db_path()
    info = {
        "count": 0, "kinds": {}, "size": 0, "db": str(path),
        "fts": False, "vec": "python cosine", "embedder": get_embedder_name(),
    }
    if not path.is_file():
        return info
    conn = _connect()
    try:
        info["count"] = int(conn.execute(
            "SELECT COUNT(*) AS n FROM memories").fetchone()["n"])
        for row in conn.execute(
                "SELECT kind, COUNT(*) AS n FROM memories GROUP BY kind"):
            info["kinds"][row["kind"]] = int(row["n"])
        info["fts"] = _fts_present(conn)
        info["vec"] = "sqlite-vec" if _vec_ready(conn) else "python cosine"
    finally:
        conn.close()
    info["size"] = path.stat().st_size if path.is_file() else 0
    return info


def export(path=None):
    """Write every memory to one JSON file. Return (path, count)."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, kind, text, source, created, updated "
            "FROM memories ORDER BY id").fetchall()
        items = [_row_to_dict(row) for row in rows]
    finally:
        conn.close()
    if path:
        target = Path(str(path).strip().strip("'\"")).expanduser()
    else:
        target = Path(config.DATA_DIR) / (
            "memory-export-{0}.json".format(time.strftime("%Y%m%d-%H%M%S")))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "app": config.APP_NAME,
            "exported": time.strftime("%Y-%m-%d %H:%M:%S"),
            "count": len(items),
            "memories": items,
        }
        target.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
    except OSError as exc:
        raise MemoryStoreError(
            "Export likha nahi gaya: {0}".format(exc),
            fix="Doosra path do: memory export D:/memory.json")
    return str(target), len(items)


# ------------------------------------------------------------------ search
def _fetch_many(conn, ids):
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    rows = conn.execute(
        "SELECT id, kind, text, source, created, updated "
        "FROM memories WHERE id IN ({0})".format(marks),
        list(ids)).fetchall()
    return [_row_to_dict(row) for row in rows]


def _keyword_search(conn, query, limit):
    tokens = _tokens(query)
    if not tokens:
        return []
    if _fts_present(conn):
        match = " OR ".join(
            '"' + token.replace('"', "") + '"' for token in tokens[:12])
        try:
            rows = conn.execute(
                "SELECT m.id, m.kind, m.text, m.source, m.created, "
                "m.updated, bm25(memories_fts) AS rank "
                "FROM memories_fts JOIN memories m "
                "ON m.id = memories_fts.rowid "
                "WHERE memories_fts MATCH ? ORDER BY rank LIMIT ?",
                (match, limit)).fetchall()
            return [_row_to_dict(row) for row in rows]
        except sqlite3.Error:
            pass  # Bad FTS query or missing FTS5: use LIKE.
    clauses = []
    params = []
    for token in tokens[:8]:
        like = "%" + token + "%"
        clauses.append("(lower(text) LIKE ? OR lower(kind) LIKE ?)")
        params.extend([like, like])
    sql = ("SELECT id, kind, text, source, created, updated FROM memories "
           "WHERE " + " OR ".join(clauses) +
           " ORDER BY updated DESC, id DESC LIMIT ?")
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(row) for row in rows]


def _sqlite_vec_search(conn, qvec, limit):
    """Optional sqlite-vec path. None means: use the Python cosine path."""
    if len(qvec) != LOCAL_DIM or not _vec_ready(conn):
        return None
    try:
        rows = conn.execute(
            "SELECT rowid, distance FROM vec_memories "
            "WHERE embedding MATCH ? AND k = ?",
            (_pack(qvec), limit)).fetchall()
        return [(int(row["rowid"]), float(row["distance"])) for row in rows]
    except Exception:
        return None


def _vector_search(conn, query, limit, embedder=None):
    embedder = embedder or get_embedder()
    qvec = embedder.embed(query)
    if not qvec or not any(qvec):
        return []
    if embedder.dim == LOCAL_DIM:
        found = _sqlite_vec_search(conn, qvec, limit)
        if found is not None:
            ids = [mid for mid, _distance in found]
            by_id = {item["id"]: item for item in _fetch_many(conn, ids)}
            return [by_id[mid] for mid in ids if mid in by_id]

    rows = conn.execute(
        "SELECT memory_id, vec FROM vectors WHERE model = ? AND dim = ?",
        (embedder.name, embedder.dim)).fetchall()
    scored = []
    for row in rows:
        vec = _unpack(row["vec"])
        if len(vec) != len(qvec):
            continue
        score = 0.0
        for left, right in zip(qvec, vec):
            score += left * right
        scored.append((score, int(row["memory_id"])))
    if not scored:
        return []
    scored.sort(key=lambda item: (-item[0], -item[1]))
    ids = [mid for _score, mid in scored[:limit]]
    by_id = {item["id"]: item for item in _fetch_many(conn, ids)}
    return [by_id[mid] for mid in ids if mid in by_id]


def fuse_rrf(keyword, vector, limit=5, k=RRF_K):
    """Fuse two ranked lists with Reciprocal Rank Fusion."""
    fused = {}
    for name, items in (("keyword", keyword), ("vector", vector)):
        for rank, item in enumerate(items, 1):
            mid = int(item["id"])
            entry = fused.setdefault(mid, {
                "item": dict(item), "score": 0.0, "via": set()})
            entry["score"] += 1.0 / (k + rank)
            entry["via"].add(name)
    results = []
    for entry in fused.values():
        item = entry["item"]
        item["score"] = round(entry["score"], 6)
        item["via"] = ",".join(sorted(entry["via"]))
        results.append(item)
    results.sort(key=lambda item: (-item["score"], -int(item["id"])))
    return results[:limit]


def search(query, limit=5, kinds=None):
    """Hybrid recall: keyword + vector, fused with RRF."""
    query = (query or "").strip()
    if not query:
        return []
    limit = max(1, min(int(limit or 5), 50))
    conn = _connect()
    try:
        keyword = _keyword_search(conn, query, limit * 3)
        vector = _vector_search(conn, query, limit * 3)
    finally:
        conn.close()
    results = fuse_rrf(keyword, vector, limit=limit * 2)
    if kinds:
        results = [item for item in results if item.get("kind") in kinds]
    return results[:limit]


def context_for(query, budget_chars=1200, limit=5):
    """Memory block for the agent prompt, inside a small character budget."""
    try:
        results = search(query, limit=limit)
    except Exception:
        return ""
    if not results:
        return ""
    lines = ["Relevant local memory (use only if it helps):"]
    used = len(lines[0])
    for item in results:
        line = "- [{0} #{1}] {2}".format(
            item.get("kind", "note"), item.get("id"), item.get("text", ""))
        if used + len(line) + 1 > budget_chars:
            break
        lines.append(line)
        used += len(line) + 1
    if len(lines) == 1:
        return ""
    return "\n".join(lines)


# --------------------------------------------------------------- summaries
def record_session(commands, last_line=""):
    """One short line about this CLI session. Never raises."""
    commands = int(commands or 0)
    if commands <= 0:
        return None
    last = _clean(last_line)[:80]
    text = "Session {0}: {1} command(s){2}.".format(
        time.strftime("%Y-%m-%d %H:%M"), commands,
        ", last: " + last if last else "")
    return safe_add(text, kind="session", source="cli")


# ------------------------------------------------------------- agent tools
def _spec(name, description, properties, required):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOL_SPECS = [
    _spec(
        "memory_save",
        "Save one short local memory note on this PC. Use it for a project "
        "decision, a user preference, a code fact, a bug and its fix, or "
        "when UD sir says 'yaad rakho'. Keep it 1 or 2 lines.",
        {
            "text": {"type": "string", "description": "Short note."},
            "kind": {"type": "string",
                     "enum": list(KINDS),
                     "description": "Note type."},
        },
        ["text"],
    ),
    _spec(
        "memory_search",
        "Search WAVE's local memory for earlier decisions, preferences, "
        "code facts, bugs and fixes.",
        {
            "query": {"type": "string", "description": "What to look for."},
            "limit": {"type": "integer", "description": "How many results."},
        },
        ["query"],
    ),
]


def _tool_save(args, _request=""):
    text = str(args.get("text") or "").strip()
    kind = str(args.get("kind") or "note").strip().lower()
    if not text:
        return "Error: memory text khali hai."
    try:
        memory_id = add(text, kind=kind, source="agent")
    except MemoryStoreError as exc:
        return "Error: {0}".format(exc)
    return "OK: memory #{0} saved ({1}).".format(
        memory_id, kind if kind in KINDS else "note")


def _tool_search(args, _request=""):
    query = str(args.get("query") or "").strip()
    if not query:
        return "Error: search text do."
    try:
        limit = int(args.get("limit") or 5)
    except (TypeError, ValueError):
        limit = 5
    try:
        results = search(query, limit=limit)
    except MemoryStoreError as exc:
        return "Error: {0}".format(exc)
    if not results:
        return "0 memory mile."
    lines = ["Memories ({0}):".format(len(results))]
    for item in results:
        lines.append("#{0} [{1}] {2}".format(
            item["id"], item["kind"], item["text"]))
    return "\n".join(lines)


HANDLERS = {
    "memory_save": _tool_save,
    "memory_search": _tool_search,
}


def dispatch(name, arguments, _request=""):
    """Run one memory tool. Always returns text, never raises."""
    handler = HANDLERS.get((name or "").strip())
    if handler is None:
        return "Error: aisa memory tool nahi hai: {0}".format(name)
    arguments = arguments if isinstance(arguments, dict) else {}
    try:
        return handler(arguments, _request)
    except Exception as exc:
        return "Error: memory tool me problem hui: {0}".format(exc)
