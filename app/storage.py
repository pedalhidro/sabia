"""Storage abstraction: local filesystem for testing, Google Cloud Storage on
Cloud Run. Both return a PUBLIC https URL for an uploaded image (Instagram's
publishing API requires publicly reachable image URLs) and read/write the
dataset TTL.
"""
from __future__ import annotations

import hashlib
import io
import mimetypes
import threading
from pathlib import Path
from typing import Optional

from config import Config


# ── Images ───────────────────────────────────────────────────────────────────
def save_image(data: bytes, filename: str, content_type: str, base_url: str) -> str:
    """Persist an image and return a public URL.

    base_url is the app's own external URL (used only in local mode to build a
    /uploads/<file> link); in GCS mode the bucket's public URL is used.
    """
    if Config.using_gcs():
        return _gcs_save(data, filename, content_type)
    return _local_save(data, filename, base_url)


def _local_save(data: bytes, filename: str, base_url: str) -> str:
    Config.LOCAL_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (Config.LOCAL_UPLOAD_DIR / filename).write_bytes(data)
    return f"{base_url.rstrip('/')}/uploads/{filename}"


def _gcs_save(data: bytes, filename: str, content_type: str) -> str:
    from google.cloud import storage  # lazy import: not needed locally

    client = storage.Client()
    bucket = client.bucket(Config.GCS_BUCKET)
    blob = bucket.blob(f"posts/{filename}")
    blob.upload_from_file(io.BytesIO(data), content_type=content_type)
    # Bucket should be configured for public reads (uniform access + allUsers
    # objectViewer), which is the recommended Cloud setup. This is the public URL.
    return f"https://storage.googleapis.com/{Config.GCS_BUCKET}/posts/{filename}"


def read_image(url: str) -> Optional[tuple]:
    """Lê de volta uma imagem salva por save_image → (bytes, mime) ou None.
    Serve o "carregar" da aba universal: o navegador busca pela própria app
    (mesma origem), sem depender de CORS no bucket."""
    name = url.rsplit("/", 1)[-1]
    if not name or name in (".", ".."):
        return None
    gcs_prefix = f"https://storage.googleapis.com/{Config.GCS_BUCKET}/posts/"
    if Config.using_gcs() and url.startswith(gcs_prefix):
        from google.cloud import storage

        blob = storage.Client().bucket(Config.GCS_BUCKET).blob(f"posts/{name}")
        if not blob.exists():
            return None
        blob.reload()
        return blob.download_as_bytes(), blob.content_type or "image/jpeg"
    if "/uploads/" in url:
        p = Config.LOCAL_UPLOAD_DIR / name
        if p.is_file():
            mime = mimetypes.guess_type(name)[0] or "image/jpeg"
            return p.read_bytes(), mime
    return None


# ── Dataset TTL ──────────────────────────────────────────────────────────────
# A gravação leva a VERSÃO que foi lida: se outra requisição (ou outra instância)
# gravou no meio, write_ttl devolve False e quem chama relê e refaz — sem isso o
# segundo a gravar apagava em silêncio o anúncio do primeiro.
_local_lock = threading.Lock()


def read_ttl() -> tuple[str, int]:
    """(texto, versão). Versão 0 = ainda não existe."""
    uri = Config.DATA_TTL
    if uri.startswith("gs://"):
        return _gcs_read_text(uri)
    try:
        text = Path(uri).read_text(encoding="utf-8")
    except FileNotFoundError:
        return "", 0
    # do próprio texto: a data do arquivo, lida à parte, já podia ser a da gravação seguinte
    return text, int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def write_ttl(text: str, version: int) -> bool:
    """Grava se ninguém gravou desde a versão lida; senão devolve False."""
    uri = Config.DATA_TTL
    if uri.startswith("gs://"):
        return _gcs_write_text(uri, text, version)
    p = Path(uri)
    with _local_lock:
        if read_ttl()[1] != version:
            return False
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(p)
        return True


def _split_gs(uri: str) -> tuple[str, str]:
    rest = uri[len("gs://"):]
    bucket, _, key = rest.partition("/")
    return bucket, key


def _gcs_read_text(uri: str) -> tuple[str, int]:
    from google.api_core.exceptions import NotFound
    from google.cloud import storage

    bucket_name, key = _split_gs(uri)
    blob = storage.Client().bucket(bucket_name).blob(key)
    try:
        raw = blob.download_as_bytes()
    except NotFound:
        return "", 0
    return raw.decode("utf-8"), int(blob.generation)   # vem no cabeçalho da mesma resposta


def _gcs_write_text(uri: str, text: str, version: int) -> bool:
    from google.api_core.exceptions import PreconditionFailed
    from google.cloud import storage

    bucket_name, key = _split_gs(uri)
    blob = storage.Client().bucket(bucket_name).blob(key)
    # Bucket público ⇒ sem isso o objeto ganha "public, max-age=3600" e o GCS
    # serve leituras VELHAS por até 1h — um publish que carrega o grafo em
    # cache e regrava perderia anúncios gravados nesse meio-tempo. As imagens
    # (posts/*) podem cachear à vontade (nome único, imutável); o dataset não.
    blob.cache_control = "no-cache"
    try:
        blob.upload_from_string(text, content_type="text/turtle", if_generation_match=version)
        return True
    except PreconditionFailed:
        return False
