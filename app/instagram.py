"""Instagram content publishing via the Graph API (Instagram Login host).

Flow (https://developers.facebook.com/docs/instagram-platform/content-publishing):
  single image:  create container → publish
  carousel:      create N item containers → create carousel container → publish

Requires the access token to have the `instagram_business_content_publish`
permission. Honors Config.DRY_RUN (skips network, returns a fake result) so the
whole app is testable locally without touching the real account.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Callable, List, Optional, Tuple

from config import Config

log = logging.getLogger("sabia.instagram")

IG_HOST = "https://graph.instagram.com/v21.0"   # Instagram-Login tokens (IG...)
FB_HOST = "https://graph.facebook.com/v21.0"    # Facebook-Login tokens (EAA...)

# Toda chamada ao IG roda dentro de um request do Cloud Run: sem timeout, uma resposta que
# trava segura o worker até o gateway desistir e devolver um 502 (HTML) — que o cliente não
# consegue interpretar. Um teto explícito transforma "trava" em erro tratável.
_HTTP_TIMEOUT = 25


class PublishError(RuntimeError):
    """A rede recusou, ou nada chegou nela: não saiu."""


class Unsure(PublishError):
    """O passo que não tem volta foi dado e a rede não respondeu: pode ter saído ou não."""


def nothing(_ref: str = "") -> None:
    """O aviso "vou publicar agora" de quem não precisa anotar nada (ver orders.Ticket.sending)."""


def _base(token: str) -> str:
    """Pick the API host that matches the token type."""
    return IG_HOST if (token or "").startswith("IG") else FB_HOST


def _post(path: str, params: dict, final: bool = False) -> dict:
    """final = este é o passo que põe no ar: sem resposta clara, o erro é Unsure."""
    base = _base(params.get("access_token", ""))
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{base}/{path}", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        raw = exc.read()
        try:
            err = json.loads(raw).get("error", {})
        except Exception:
            err = {"message": raw.decode("utf-8", "replace")[:500]}
        # 5xx, ou os códigos "erro inesperado" e "limite de uso" (1, 2, 4, -1): a Meta às vezes
        # responde isso DEPOIS de publicar.
        vague = exc.code >= 500 or err.get("is_transient") or err.get("code") in (1, 2, 4, -1)
        raise (Unsure if final and vague else PublishError)(
            f"IG API HTTP {exc.code}: {err.get('message')} "
            f"(code={err.get('code')}, subcode={err.get('error_subcode')})"
        )
    except (OSError, ValueError) as exc:   # rede, timeout, resposta que não é JSON
        raise (Unsure if final else PublishError)(f"O Instagram não respondeu direito: {exc}")


def _get(path: str, params: dict) -> dict:
    base = _base(params.get("access_token", ""))
    url = f"{base}/{path}?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=_HTTP_TIMEOUT) as resp:
        return json.load(resp)


def get_metrics(media_id: str) -> dict:
    """Best-effort engagement for a media id: {likes, comments, views}.
    Returns zeros in DRY_RUN / no token / on any error (so drafts count as 0).
    """
    zero = {"likes": 0, "comments": 0, "views": 0}
    if Config.DRY_RUN or not media_id or not Config.IG_ACCESS_TOKEN:
        return zero
    token = Config.IG_ACCESS_TOKEN
    try:
        d = _get(media_id, {
            "fields": "like_count,comments_count,media_type,media_product_type",
            "access_token": token,
        })
    except Exception:
        return zero
    out = {"likes": int(d.get("like_count") or 0),
           "comments": int(d.get("comments_count") or 0), "views": 0}
    # "views" only applies to video/reels — fetch via insights (best-effort;
    # needs instagram_manage_insights). Images stay at 0.
    if d.get("media_type") == "VIDEO" or d.get("media_product_type") == "REELS":
        try:
            ins = _get(f"{media_id}/insights", {"metric": "views", "access_token": token})
            for m in ins.get("data", []):
                if "total_value" in m:
                    out["views"] = int(m["total_value"].get("value") or 0)
                elif m.get("values"):
                    out["views"] = int(m["values"][0].get("value") or 0)
        except Exception:
            pass
    return out


def delete_media(media_id: str) -> dict:
    """Delete a published post via DELETE /{ig-media-id}. No-op in DRY_RUN.

    Só funciona no host do Facebook Login (graph.facebook.com) com um token
    EAA… que tenha `instagram_basic` + `instagram_manage_contents` — é o
    IG_MANAGE_TOKEN. O token de publicação (IG…, Instagram Login) responde
    "Unsupported delete request": graph.instagram.com não implementa DELETE.
    """
    if Config.DRY_RUN or not media_id:
        return {"deleted": False, "dry_run": True}

    token = Config.IG_MANAGE_TOKEN or Config.IG_ACCESS_TOKEN
    if not token:
        raise PublishError("IG_MANAGE_TOKEN não definido — sem token não dá pra apagar.")
    if _base(token) != FB_HOST:
        raise PublishError(
            "Apagar exige um token de Facebook Login (EAA…) em IG_MANAGE_TOKEN, com as "
            "permissões instagram_basic e instagram_manage_contents. O token atual é de "
            "Instagram Login (IG…), e graph.instagram.com não aceita DELETE."
        )

    url = f"{FB_HOST}/{media_id}?" + urllib.parse.urlencode({"access_token": token})
    req = urllib.request.Request(url, method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            err = json.load(exc).get("error", {})
        except Exception:
            err = {"message": exc.read().decode("utf-8", "replace")[:300]}
        # Se a mídia já não existe no Instagram (removida por lá), o delete NÃO é erro: o objetivo
        # — o post não estar mais no IG — já foi alcançado. Sinaliza pra quem chama limpar o
        # registro do dataset; senão o post vira um "fantasma" que aparece em /api/posts e é
        # impossível de apagar (o delete falha eternamente na mídia que não existe mais).
        if _is_missing_media(exc.code, err):
            if _still_live(media_id):
                raise PublishError("O post continua no ar, mas o token de apagar (IG_MANAGE_TOKEN) não o "
                                   "enxerga mais. Quem cuida da conta pode apagar direto no Instagram.")
            return {"deleted": False, "already_gone": True, "dry_run": False}
        # Reporta o erro REAL do IG (a mensagem dele já diz o que é). Só o caso
        # clássico — token expirado, code 190 — ganha a dica acionável.
        hint = (" — o IG_MANAGE_TOKEN expirou; gere outro e rode ./deploy.sh."
                if err.get("code") == 190 else "")
        raise PublishError(
            f"IG delete HTTP {exc.code}: {err.get('message')} (code={err.get('code')}){hint}"
        )
    except (OSError, ValueError) as exc:
        raise PublishError("O Instagram não respondeu. Tente apagar de novo.") from exc

    # 200 não basta: a API responde {"success": true}. QUALQUER outra coisa
    # (sem a chave, "false" string…) = nada foi apagado, o registro FICA.
    if body.get("success") is not True:
        raise PublishError(f"Instagram recusou o DELETE de {media_id}: {body}")
    return {"deleted": True, "dry_run": False}


def _still_live(media_id: str) -> bool:
    """O token de PUBLICAR ainda vê o post? Pro de apagar, "não existe" e "perdi o acesso" são a
    mesma resposta."""
    if not Config.IG_ACCESS_TOKEN:
        return False
    unknown = "Não consegui conferir se o post ainda está no ar. Tente de novo em instantes."
    try:
        _get(media_id, {"fields": "id", "access_token": Config.IG_ACCESS_TOKEN})
        return True
    except urllib.error.HTTPError as exc:
        try:
            err = json.load(exc).get("error", {})
        except ValueError:
            err = {}
        if _is_missing_media(exc.code, err):
            return False
        raise PublishError(unknown) from exc
    except (OSError, ValueError) as exc:
        raise PublishError(unknown) from exc


def _is_missing_media(http_code: int, err: dict) -> bool:
    """A mídia não existe mais no Instagram?

    A Graph API sinaliza "objeto não existe" com `error_subcode` 33 (ou `code` 100 + mensagem
    "does not exist"/"cannot be loaded"), sempre em HTTP 400. Restringe a ISSO de propósito: um
    400 genérico, 401/permissão ou 5xx transitório NÃO deve apagar o registro — nesses casos o
    post pode muito bem seguir vivo no IG, e perdê-lo do dataset seria pior que o fantasma.
    """
    if http_code != 400:
        return False
    if err.get("error_subcode") == 33:
        return True
    msg = (err.get("message") or "").lower()
    return err.get("code") == 100 and ("does not exist" in msg or "cannot be loaded" in msg)


def publish(
    image_urls: List[str],
    caption: str,
    *,
    location_id: Optional[str] = None,
    user_tags: Optional[List[str]] = None,      # usernames to tag on the image
    collaborators: Optional[List[str]] = None,  # usernames invited to collab
    before: Callable[[str], None] = nothing,    # chamado logo antes do passo sem volta
    made: Optional[dict] = None,                # fotos que uma tentativa anterior já preparou: servem de novo
    owner: Optional[dict] = None,               # o pedido desta tentativa: {"order", "channel", "mark", "known"}
) -> dict:
    """Publish a post. Returns {"id", "permalink", "dry_run"} e, se o Instagram publicou deixando
    alguma coisa pra trás, "dropped" (o config_issue dele)."""
    # The Instagram-Login API needs the NUMERIC id or "me" — never a username.
    # IG_USER_ID is often set to the @handle, so fall back to "me".
    user = Config.IG_USER_ID if str(Config.IG_USER_ID).isdigit() else "me"
    token = Config.IG_ACCESS_TOKEN

    if Config.DRY_RUN:
        return {
            "id": "DRYRUN",
            "permalink": "https://www.instagram.com/p/DRYRUN/",
            "dry_run": True,
        }
    if not token:
        raise PublishError("IG_ACCESS_TOKEN not set (and DRY_RUN is off).")
    if not image_urls:
        raise PublishError("At least one image is required.")

    # user_tags: IG wants [{username, x, y}] with x,y in 0..1. Center by default.
    tags_param = (
        json.dumps([{"username": u.lstrip("@"), "x": 0.5, "y": 0.5} for u in user_tags])
        if user_tags else None
    )
    collab_param = (
        json.dumps([c.lstrip("@") for c in collaborators]) if collaborators else None
    )

    if len(image_urls) == 1:
        creation_id = _create_container(
            user, token, image_urls[0], caption=caption,
            location_id=location_id, user_tags=tags_param, collaborators=collab_param,
        )
    else:
        children, made = [], {} if made is None else made
        for i, url in enumerate(image_urls):   # num carrossel, a marcação vai numa das fotos: a primeira
            photo = (url, None if i else tags_param)
            if photo not in made:              # cada uma gasta a cota do dia, mesmo que o post não saia
                made[photo] = _create_container(user, token, url, is_carousel_item=True, user_tags=photo[1])
                _wait_ready(made[photo], token)  # each child must finish before the carousel
            children.append(made[photo])
        creation_id = _create_carousel(
            user, token, children, caption=caption,
            location_id=location_id, collaborators=collab_param,
        )

    # Containers are processed asynchronously — publishing too early returns
    # 9007 "Media ID is not available". Wait until the container is FINISHED.
    _wait_ready(creation_id, token)
    return _go_live(user, token, creation_id, before, "FEED", caption, owner)


RECENT = 50        # quantos posts da conta olhar, à procura do nosso


def _mark(caption: Optional[str]) -> str:
    """O que reconhece uma legenda: só letras e números, porque o Instagram a devolve com outras
    quebras de linha e às vezes sem os @."""
    return hashlib.sha256("".join(c for c in caption or "" if c.isalnum()).encode()).hexdigest()[:16]


def _go_live(user: str, token: str, creation_id: str, before: Callable[[str], None],
             kind: str, caption: str, owner: Optional[dict] = None) -> dict:
    """O passo sem volta: põe o container no ar. Sem resposta clara, procura o post na conta antes
    de dizer que não sabe.

    owner = a tentativa de um pedido pago. Um post tem um dono só: o que já é de outro pedido, de outra
    publicação deste, ou de quem publicou sem pedido nunca conta como "o nosso", mesmo com a mesma
    legenda. Sem owner (modo livre, quem cuida, o robô) nada disso é olhado."""
    ref = f"{creation_id} {int(time.time())} {kind} {_mark(caption)}"
    before(ref)
    if owner:
        import orders                     # aqui dentro: orders.py importa este arquivo
        free = orders.free(owner, owner.get("known") or frozenset())
    try:
        said = _post(f"{user}/media_publish", {"creation_id": creation_id, "access_token": token}, final=True)
        media_id = said.get("id")
        if not media_id:
            raise Unsure("O Instagram não disse o id do que publicou.")
    except Unsure:
        live, post = False, {}
        for wait in (3, 6, 10):
            time.sleep(wait)
            now, post = went_out(ref, free) if owner else went_out(ref)
            if owner and post.get("id") and not orders.take(post["id"], owner):
                now, post = None, {}      # outro pedido ficou com ele neste instante: não é o nosso
            live = live or now is True
            if post:
                break                     # senão espera mais um pouco: saiu, mas ainda não aparece na conta
        if not live:
            raise
        return {"id": post.get("id", ""), "permalink": post.get("permalink", ""), "dry_run": False}
    if owner and not orders.take(media_id, owner):
        log.error("o Instagram disse que publicou um post que já estava anotado como de outro pedido")
    return {"id": media_id, "permalink": _get_permalink(user, token, media_id), "dry_run": False,
            "dropped": said.get("config_issue") or ""}


def went_out(ref: str, free: Optional[Callable[[dict], bool]] = None) -> Tuple[Optional[bool], dict]:
    """O que _go_live tentou publicar saiu? (True, post) / (False, {}) / (None, {}) = não dá pra saber.
    ref é o que ele anotou: container, hora, tipo e marca da legenda. O post é {id, permalink}, e falta
    se não der pra ter certeza de qual é.

    O estado do container não basta pra dizer NÃO: IN_PROGRESS é "ainda publicando", e a Meta já deixou
    FINISHED (que vence em EXPIRED) com o post no ar. Só depois de 5 minutos sem nada parecido na conta.

    free(post) diz se um post da conta ainda pode ser o nosso: o que já tem dono sai da conta antes de
    qualquer comparação, senão ficaria pra sempre como "pode ser este"."""
    token = Config.IG_ACCESS_TOKEN
    creation_id, since, kind, mark = (ref.split(" ") + ["0", "", ""])[:4]
    if Config.DRY_RUN or not creation_id or not token:
        return None, {}
    try:
        status = _get(creation_id, {"fields": "status_code", "access_token": token}).get("status_code")
    except (OSError, ValueError):
        return None, {}
    if status not in ("PUBLISHED", "FINISHED", "EXPIRED", "ERROR"):
        return None, {}
    sure = True if status == "PUBLISHED" else None
    try:
        recent = _get("me/media", {"fields": "id,caption,media_product_type,permalink,timestamp", "limit": RECENT,
                                   "access_token": token}).get("data", [])
    except (OSError, ValueError):
        return sure, {}
    new = [m for m in recent if _epoch(m.get("timestamp")) >= int(since) - 60
           and (m.get("media_product_type", kind) == "REELS") == (kind == "REELS")]
    if free is not None:
        new = [m for m in new if free(m)]
    ours = [m for m in new if _mark(m.get("caption")) == mark != _mark("")]   # sem legenda, nada diz qual é o nosso
    if ours:
        return True, ours[0] if len(ours) == 1 else {}
    # cedo demais, um post daquela hora sem a legenda à vista (ou sem letras, como a nossa), ou uma
    # lista que não chega até lá: pode ser o nosso
    blind = any(("caption" not in m or _mark(m["caption"]) == mark) and _epoch(m.get("timestamp")) <= int(since) + 3600
                for m in new) or (len(recent) >= RECENT and _epoch(recent[-1].get("timestamp")) > int(since))
    if blind or time.time() - int(since) < 300:
        return sure, {}
    return sure or False, {}


def _epoch(timestamp) -> float:
    """"2026-12-30T12:00:00+0000" (o formato da Meta) → segundos."""
    try:
        return datetime.strptime(str(timestamp), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return 0.0


def publish_reel(video_url: str, caption: str, before: Callable[[str], None] = nothing,
                 owner: Optional[dict] = None) -> dict:
    """Publish a Reel: container media_type=REELS → wait → publish.

    A legenda é o MESMO campo caption dos posts (hashtags, @menções — tudo
    igual); só a mídia muda: um vídeo. O processamento do vídeo é bem mais
    lento que o de imagem, então a espera é maior (~3 min).
    Returns {"id", "permalink", "dry_run"}.
    """
    user = Config.IG_USER_ID if str(Config.IG_USER_ID).isdigit() else "me"
    token = Config.IG_ACCESS_TOKEN

    if Config.DRY_RUN:
        return {
            "id": "DRYRUN",
            "permalink": "https://www.instagram.com/reel/DRYRUN/",
            "dry_run": True,
        }
    if not token:
        raise PublishError("IG_ACCESS_TOKEN not set (and DRY_RUN is off).")
    if not video_url:
        raise PublishError("A video is required for a Reel.")

    creation_id = _post(f"{user}/media", {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "access_token": token,
    })["id"]
    _wait_ready(creation_id, token, attempts=60, delay=3.0)
    return _go_live(user, token, creation_id, before, "REELS", caption, owner)


def _wait_ready(container_id: str, token: str, attempts: int = 20, delay: float = 2.0) -> None:
    """Poll a media container until its status_code is FINISHED."""
    for _ in range(attempts):
        url = f"{_base(token)}/{container_id}?" + urllib.parse.urlencode(
            {"fields": "status_code,status", "access_token": token}
        )
        try:
            with urllib.request.urlopen(url, timeout=_HTTP_TIMEOUT) as resp:
                status = json.load(resp).get("status_code")
        except Exception:
            status = None
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise PublishError("Instagram rejected the media container (status ERROR) — "
                               "usually an unreachable or invalid image URL.")
        time.sleep(delay)
    raise PublishError(f"Media container not ready after waiting (~{int(attempts * delay)}s). Try again.")


def _create_container(user, token, image_url, *, caption=None, is_carousel_item=False,
                      location_id=None, user_tags=None, collaborators=None) -> str:
    params = {"image_url": image_url, "access_token": token}
    if is_carousel_item:
        params["is_carousel_item"] = "true"
    if caption is not None:
        params["caption"] = caption
    if location_id:
        params["location_id"] = location_id
    if user_tags:
        params["user_tags"] = user_tags
    if collaborators:
        params["collaborators"] = collaborators
    return _post(f"{user}/media", params)["id"]


def _create_carousel(user, token, children, *, caption=None,
                     location_id=None, collaborators=None) -> str:
    params = {
        "media_type": "CAROUSEL",
        "children": ",".join(children),
        "access_token": token,
    }
    if caption is not None:
        params["caption"] = caption
    if location_id:
        params["location_id"] = location_id
    if collaborators:
        params["collaborators"] = collaborators
    return _post(f"{user}/media", params)["id"]


def _get_permalink(user, token, media_id) -> str:
    url = f"{_base(token)}/{media_id}?" + urllib.parse.urlencode(
        {"fields": "permalink", "access_token": token}
    )
    try:
        with urllib.request.urlopen(url, timeout=_HTTP_TIMEOUT) as resp:
            return json.load(resp).get("permalink", "")
    except Exception:
        return ""
