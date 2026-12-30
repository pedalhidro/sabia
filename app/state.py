"""Estado PRIVADO do sabiá: documentos JSON pequenos que não podem morar no bucket público
(pagamentos recebidos, o que cada pedido já publicou, contadores).

A Cloud Run pode ter mais de uma instância, então nada aqui é "lê, altera, grava" às cegas: a
gravação leva a VERSÃO que foi lida e é recusada se alguém gravou no meio; change() relê e
refaz a alteração em cima do que ficou. É o que impede dois pedidos simultâneos de usarem o
mesmo pagamento duas vezes.

Onde mora: STATE_BUCKET (bucket privado, separado do das imagens); em desenvolvimento,
STATE_DIR (uma pasta). Sem nenhum dos dois, só na memória deste processo: serve pros
contadores, mas a cobrança se recusa a ligar (durable()).
"""
from __future__ import annotations

import copy
import fcntl
import json
import random
import re
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from config import Config

ATTEMPTS = 12


class Unavailable(Exception):
    """O estado não pôde ser lido ou gravado. Quem chama RECUSA o pedido, nunca segue em frente."""


# ── onde os documentos moram: read(key) → (doc | None, versão) · write(…) → deu? ─────────────
class _Gcs:
    def __init__(self, bucket: str):
        from google.cloud import storage
        self.bucket = storage.Client().bucket(bucket)

    def read(self, key: str) -> Tuple[Optional[dict], int]:
        from google.api_core.exceptions import NotFound
        blob = self.bucket.blob(key)
        try:
            raw = blob.download_as_bytes(timeout=20)
        except NotFound:
            return None, 0
        return json.loads(raw), int(blob.generation)   # vem no cabeçalho da mesma resposta

    def write(self, key: str, doc: dict, version: int) -> bool:
        from google.api_core.exceptions import PreconditionFailed
        blob = self.bucket.blob(key)
        blob.cache_control = "no-store"
        try:                             # versão 0 = só se o documento ainda não existe
            blob.upload_from_string(json.dumps(doc, ensure_ascii=False), content_type="application/json",
                                    if_generation_match=version, timeout=20)
            return True
        except PreconditionFailed:
            return False

    def names(self, prefix: str) -> List[str]:
        return [b.name for b in self.bucket.list_blobs(prefix=prefix, timeout=20)]


class _Dir:
    def __init__(self, path: str):
        self.dir = Path(path)
        self.dir.mkdir(parents=True, exist_ok=True)

    def read(self, key: str) -> Tuple[Optional[dict], int]:
        try:
            raw = json.loads((self.dir / key).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None, 0
        return raw["doc"], raw["version"]

    def write(self, key: str, doc: dict, version: int) -> bool:
        path = self.dir / key
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.dir / ".lock", "w") as lock:   # vale também entre processos
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.read(key)[1] != version:
                return False
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": version + 1, "doc": doc}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
            return True

    def names(self, prefix: str) -> List[str]:
        return [str(p.relative_to(self.dir)) for p in self.dir.rglob("*.json")
                if str(p.relative_to(self.dir)).startswith(prefix)]


class _Memory:
    def __init__(self) -> None:
        self.docs: dict = {}
        self.lock = threading.Lock()

    def read(self, key: str) -> Tuple[Optional[dict], int]:
        with self.lock:
            return copy.deepcopy(self.docs.get(key, (None, 0)))

    def write(self, key: str, doc: dict, version: int) -> bool:
        with self.lock:
            if self.docs.get(key, (None, 0))[1] != version:
                return False
            self.docs[key] = (copy.deepcopy(doc), version + 1)
            return True

    def names(self, prefix: str) -> List[str]:
        with self.lock:
            return [k for k in self.docs if k.startswith(prefix)]


_store = None
_store_lock = threading.Lock()


def _open():
    global _store
    with _store_lock:
        if _store is None:
            _store = (_Gcs(Config.STATE_BUCKET) if Config.STATE_BUCKET
                      else _Dir(Config.STATE_DIR) if Config.STATE_DIR else _Memory())
        return _store


def durable() -> bool:
    """O estado sobrevive a este processo?"""
    return bool(Config.STATE_BUCKET or Config.STATE_DIR)


def _file(key: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]+(/[a-z0-9-]+)*", key):
        raise ValueError(f"chave inválida: {key!r}")
    return key + ".json"


def _safely(what: str, fn: Callable):
    try:
        return fn()
    except Unavailable:
        raise
    except Exception as exc:  # noqa: BLE001 — rede, permissão, JSON estragado: tudo é "não sei"
        raise Unavailable(f"não deu pra {what} o estado: {exc}") from exc


# ── o que o resto da app usa ─────────────────────────────────────────────────────────────────
def read(key: str) -> Optional[dict]:
    file = _file(key)
    return _safely("ler", lambda: _open().read(file))[0]


def names(prefix: str) -> List[str]:
    """Chaves que começam com o prefixo (sem o .json)."""
    return [n.removesuffix(".json") for n in _safely("listar", lambda: _open().names(prefix))]


def change(key: str, edit: Callable[[Optional[dict]], Optional[dict]]) -> Optional[dict]:
    """Aplica edit(documento atual, ou None se não existe) → documento novo; devolve o que ficou.

    edit pode rodar VÁRIAS vezes (uma por corrida perdida, ou porque a gravação deu certo e a
    resposta se perdeu): não pode ter efeito fora do documento e tem que reconhecer a própria
    alteração já feita. Devolver None deixa o documento como está; uma exceção dela atravessa e
    nada é gravado."""
    file = _file(key)
    for n in range(ATTEMPTS):
        doc, version = _safely("ler", lambda: _open().read(file))
        new = edit(copy.deepcopy(doc))
        if new is None:
            return doc
        if _safely("gravar", lambda: _open().write(file, new, version)):
            return new
        time.sleep(random.uniform(0.02, 0.1) * (n + 1))
    raise Unavailable("muita gente gravando ao mesmo tempo")


def count(key: str, limit: int) -> bool:
    """Soma 1 num contador e diz se ainda cabia no limite. Um contador por chave (ponha a data nela)."""
    fits = [False]

    def edit(doc):
        used = (doc or {}).get("used", 0)
        fits[0] = used < limit
        return {"used": used + 1} if fits[0] else None

    change(key, edit)
    return fits[0]
