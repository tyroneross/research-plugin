"""Optional offline retrieval using the local MLX mxbai-embed-large-v1 snapshot."""
import hashlib
import os
import re
from pathlib import Path
import tempfile
from zipfile import BadZipFile


def _model_path():
    root = Path(os.environ.get('HF_HOME', '~/.cache/huggingface')).expanduser()
    repo = root / 'hub/models--mlx-community--mxbai-embed-large-v1'
    if 'RESEARCH_MXBAI_DIR' in os.environ:
        return Path(os.environ['RESEARCH_MXBAI_DIR']).expanduser().resolve()
    ref = (repo / 'refs/main').read_text().strip()
    if not ref.isalnum():
        raise ValueError('invalid local model revision')
    return repo / 'snapshots' / ref


class Encoder:
    """Read local weights directly. Never use a network-capable model resolver."""
    def __init__(self):
        self.path = _model_path()
        from mlx_embeddings.utils import load_model
        from tokenizers import Tokenizer
        self.tokenizer = Tokenizer.from_file(str(self.path / 'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding()
        self.model = load_model(self.path)
        self.tokens = 0

    def encode(self, texts):
        import mlx.core as mx
        import numpy as np
        vectors = []
        for i in range(0, len(texts), 8):
            batch = self.tokenizer.encode_batch(texts[i:i + 8])
            self.tokens += sum(sum(item.attention_mask) for item in batch)
            mask = mx.array([item.attention_mask for item in batch])
            result = self.model(mx.array([item.ids for item in batch]), attention_mask=mask)
            cls = np.asarray(result.last_hidden_state[:, 0, :].astype(mx.float32))
            vectors.append(cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12))
        return np.concatenate(vectors)

    def queries(self, texts):
        return self.encode(['Represent this sentence for searching relevant passages: ' + q for q in texts])


def documents(conn):
    return conn.execute("""
        SELECT 'entry', id, title, substr(coalesce(nullif(tldr,''), nullif(notes,''),raw),1,768)
        FROM entries
        UNION ALL
        SELECT 'linked', id, title, substr(coalesce(nullif(summary,''),body),1,768)
        FROM linked_files
        ORDER BY 1,2
    """).fetchall()


def vectors(encoder, rows, cache):
    """Content-keyed snapshot. Reuse unchanged rows even after renames or ID changes."""
    import numpy as np
    version = 'mxbai-cls-128-v1:' + str(encoder.path)
    for name in ('config.json', 'model.safetensors', 'tokenizer.json'):
        stat = (encoder.path / name).stat()
        version += f':{stat.st_size}:{stat.st_mtime_ns}'
    texts = [f'{title or ""}\n{summary or ""}' for _, _, title, summary in rows]
    keys = [hashlib.sha256((version + '\0' + text).encode()).hexdigest() for text in texts]
    saved = {}
    try:
        with np.load(cache, allow_pickle=False) as data:
            old, matrix = data['keys'].tolist(), data['matrix']
            if (isinstance(old, list) and all(isinstance(k, str) for k in old)
                    and matrix.shape == (len(old), 1024) and np.isfinite(matrix).all()):
                if keys == old:
                    return matrix
                saved = dict(zip(old, matrix))
    except (OSError, ValueError, KeyError, EOFError, BadZipFile, TypeError):
        pass
    missing = {k: t for k, t in zip(keys, texts) if k not in saved}
    if missing:
        saved.update(zip(missing, encoder.encode(list(missing.values()))))
    matrix = np.stack([saved[k] for k in keys])
    with tempfile.NamedTemporaryFile(dir=cache.parent, delete=False) as f:
        try:
            np.savez(f, keys=keys, matrix=matrix)
            f.close()
            os.replace(f.name, cache)
        finally:
            Path(f.name).unlink(missing_ok=True)
    return matrix


def _terms(text):
    return set(re.findall(r"\w+", (text or "").casefold()))


def rank(rows, scores, exact, limit, query=""):
    """Prefer complete title matches and preserve unique full-text evidence."""
    terms = _terms(query)
    candidates = []
    for row, similarity in zip(rows, scores):
        if similarity < 0:  # filtered out before ranking
            continue
        key = (row[0], row[1])
        title_match = len(terms) >= 2 and terms <= _terms(row[2])
        unique = len(exact) == 1 and key in exact
        if similarity < 0.65 and not (title_match or unique):
            continue
        score = float(similarity)
        bonus = 0.025 if key in exact else 0
        if title_match:
            bonus += 0.15
        elif unique:
            bonus += 0.07
        candidates.append((score + bonus, score, key))
    candidates.sort(key=lambda item: -item[0])
    if not candidates:
        return []
    best = candidates[0][0]
    # A title bonus should not displace an exceptionally close semantic result.
    # Without any lexical anchors, retain the wider paraphrase window.
    window = 0.025 if exact else 0.045
    return [(score, key) for adjusted, score, key in candidates
            if adjusted >= best - window or score >= 0.80][:limit]
