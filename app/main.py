"""Pedal Hidrográfico — composer multi-canal de anúncios (sabiá).

Serves the composer UI (uma aba por canal), uploads images to storage,
cross-posts to Instagram / WhatsApp / Telegram / Mastodon / Reddit / e-mail /
Agenda (or dry-runs), and records each announcement in the dataset TTL in the
shape its channel expects.

Run locally:   uvicorn main:app --reload --port 8080   (from the app/ dir)
Then open:     http://localhost:8080
"""
from __future__ import annotations

import base64
import hashlib
import logging
import re
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

import access
import alt_ai
import channels
import coin
import orders
import state
import storage
import tokens
import ttl_store
from config import Config
from instagram import PublishError, Unsure, delete_media, get_metrics, publish
from orders import Refused

log = logging.getLogger("composer")
APP_DIR = Path(__file__).resolve().parent
# sem /docs nem /redoc: eles rodam script de fora no endereço do sabiá, onde moram os pedidos de cada um
app = FastAPI(title="PH Composer — anúncios multi-canal", openapi_url=None)


# ── Erros: sempre JSON e sempre 4xx. A Cloudflare troca o corpo de um 5xx pela
# página dela, e aí nem a página nem o robô do Telegram veem o motivo.
def _refused(exc: Refused) -> JSONResponse:
    return JSONResponse({"ok": False, "error": str(exc), **exc.extra}, status_code=exc.status,
                        headers={"Cache-Control": "no-store"})


@app.exception_handler(Refused)
def on_refused(_request: Request, exc: Refused) -> JSONResponse:
    return _refused(exc)


@app.exception_handler(coin.Closed)
def on_closed(_request: Request, exc: coin.Closed) -> JSONResponse:
    return _refused(Refused(str(exc), closed=True))


@app.exception_handler(coin.Trouble)
def on_trouble(_request: Request, exc: coin.Trouble) -> JSONResponse:
    return _refused(Refused(str(exc)))


@app.exception_handler(state.Unavailable)
def on_no_state(_request: Request, exc: state.Unavailable) -> JSONResponse:
    log.error("estado privado: %s", exc)
    return _refused(Refused("O sabiá não conseguiu consultar os pedidos agora. Nada foi publicado; "
                            "tente de novo em instantes."))


@app.exception_handler(Exception)
def on_crash(_request: Request, exc: Exception) -> JSONResponse:
    """Defeito nosso (o traceback vai pro log do mesmo jeito)."""
    return _refused(Refused(f"Deu um erro aqui dentro ({type(exc).__name__}). Tente de novo em instantes."))


@app.middleware("http")
async def gate(request: Request, call_next):
    """A porta. Com APP_PASSWORD, nem ler dá sem senha; e toda mudança passa por access.enter."""
    if not access.site_open(request):
        return Response("Senha necessária.", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="ph-composer"'})
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        try:
            request.state.who = access.enter(request)
        except Refused as exc:
            async for _ in request.stream():   # lê o resto do envio: respondendo no meio, o
                pass                           # navegador vê "falha de rede" em vez do motivo
            return _refused(exc)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    """HTTPS only, no content sniffing, and no other site may frame the composer
    (a framed "publicar" button is a click someone else chose for you)."""
    resp = await call_next(request)
    resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    return resp


# Serve uploaded images locally (in GCS mode they're served by the bucket).
Config.LOCAL_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(Config.LOCAL_UPLOAD_DIR)), name="uploads")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")


def _page_policy() -> str:
    """O que o navegador deixa a página fazer (Content-Security-Policy): rodar só os scripts que vieram
    com ela e conversar só com estes endereços. Um nome ou um recado com código escondido não roda, e
    o segredo de um pedido e a senha de quem cuida não têm pra onde sair."""
    page = (APP_DIR / "static" / "composer.html").read_text(encoding="utf-8")
    own = " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()}'"
                   for code in re.findall(r"<script>(.*?)</script>", page, re.S))
    return (f"default-src 'none'; script-src 'self' {own}; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' https: data: blob:; media-src 'self' https: blob:; "
            "connect-src 'self' https://atencao.pedalhidrografi.co "          # contagem de uso, créditos
            "https://amora.pedalhidrografi.co https://storage.googleapis.com; "   # a arte que vem do amora
            "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


PAGE_POLICY = _page_policy()


# O Worker da Cloudflare em sabia.pedalhidrografi.co reescreve "/" →
# "/index.html" (convenção dos subdomínios estáticos), então as DUAS rotas
# precisam existir — sem o alias, a home pública responde 404.
@app.get("/")
@app.get("/index.html")
def index() -> FileResponse:
    return FileResponse(str(APP_DIR / "static" / "composer.html"),
                        headers={"Content-Security-Policy": PAGE_POLICY})


@app.get("/api/config")
def get_config() -> dict:
    return {"dry_run": Config.DRY_RUN, "using_gcs": Config.using_gcs(),
            "ig_user": Config.IG_USER_ID,
            "channels": Config.channels_status(),
            # espec. de mídia por canal, lida das shapes (fonte da verdade)
            "media": ttl_store.media_specs(),
            # saúde do token de APAGAR (cacheada 6h) — a UI avisa quando ele
            # morreu ou não enxerga mais os posts (renovação é manual).
            "manage_token": tokens.manage_token_status_cached(),
            # sugestão de alt-text por IA — a UI só mostra o ✨ se houver chave
            "alt_ai": bool(Config.ANTHROPIC_API_KEY),
            # quem pode publicar agora, e quanto custa (access.py)
            "access": access.public()}


# ── Pedidos pagos (orders.py). O segredo do pedido vem no cabeçalho X-Order.
def _order_json(secret: str) -> JSONResponse:
    return JSONResponse({"ok": True, **orders.view(secret)}, headers={"Cache-Control": "no-store"})


@app.get("/api/whoami")
def whoami(request: Request) -> JSONResponse:
    """A página confere a senha digitada antes de guardar."""
    return JSONResponse({"who": access.who(request)}, headers={"Cache-Control": "no-store"})


@app.get("/api/order")
def order_view(request: Request) -> JSONResponse:
    """O pedido: quanto, pra quem e com que mensagem pagar; depois de pago, o que já saiu. Chamar de
    novo é como a página espera o pagamento."""
    secret = access.order(request)
    resp = orders.view(secret)
    if not resp["paid"]:
        coin.check()                  # não mostra como pagar se não der pra receber e devolver
    return JSONResponse({"ok": True, **resp}, headers={"Cache-Control": "no-store"})


@app.post("/api/order/settle")
def order_settle(request: Request, channel: str = Form(...), went_out: str = Form("")) -> JSONResponse:
    """Resolve uma rede em "não sei se saiu" (went_out: true, false, ou vazio pro Instagram)."""
    secret = access.order(request)
    known = ttl_store.media_ids(ttl_store.load_dataset()) if channel in ("instagram", "reel") else frozenset()
    orders.settle(orders.paid(secret), channel, {"true": True, "false": False}.get(went_out), known)
    return _order_json(secret)


@app.get("/api/order/people")
def order_people(request: Request) -> JSONResponse:
    pid = orders.paid(access.order(request))
    return JSONResponse(orders.people(pid), headers={"Cache-Control": "no-store"})


@app.post("/api/order/gifts")
def order_gifts(request: Request, to: List[str] = Form(default=[])) -> JSONResponse:
    """Dá os presentes a estas pessoas. Sem ninguém novo, só tenta de novo o que não chegou."""
    secret = access.order(request)
    orders.give(orders.paid(secret), to)
    return _order_json(secret)


@app.post("/api/order/refund")
def order_refund(request: Request, payment: str = Form("")) -> JSONResponse:
    """Devolve o pagamento do pedido, ou outro que veio com o mesmo código (payment)."""
    secret = access.order(request)
    pid = payment or orders.find(secret)[0]
    if not pid:
        raise Refused("O pagamento deste pedido ainda não chegou.", 402, unpaid=True)
    orders.refund(pid, secret)
    return _order_json(secret)


@app.get("/api/orders")
def order_list(request: Request, q: str = "") -> JSONResponse:
    """Os pagamentos recentes e o que virou cada um, pra quem cuida do sabiá. q procura em todos."""
    access.need(request, "keeper")
    if coin.problem():
        raise Refused(f"A cobrança não está configurada: {coin.problem()}.")
    try:
        coin.check()
        closed = ""
    except coin.Closed as exc:         # quem cuida vê a lista mesmo assim: pode precisar devolver
        closed = str(exc)
    # minter = por onde ESTE servidor cria moedas: o arquivo de quem confere pode já ser outro (scripts/cobranca.sh)
    return JSONResponse({"account": coin.account(), "balance": coin.text(coin.balance()), "closed": closed,
                         "minter": coin.minter() and coin.checksum(coin.minter()), "mintable": coin.mintable(),
                         "payments": orders.listing(q)}, headers={"Cache-Control": "no-store"})


@app.post("/api/orders/refund")
def order_list_refund(payment: str = Form(...)) -> JSONResponse:
    orders.refund(payment)
    return JSONResponse({"ok": True})


@app.post("/api/orders/release")
def order_list_release(payment: str = Form(...), channel: str = Form(...)) -> JSONResponse:
    orders.release(payment, channel)
    return JSONResponse({"ok": True})


@app.post("/api/token-refresh")
def token_refresh() -> JSONResponse:
    """Renova o IG_ACCESS_TOKEN (60 dias, renovável enquanto válido) e reporta
    a saúde do IG_MANAGE_TOKEN. O Cloud Scheduler chama toda semana (job
    ig-token-refresh, ver deploy.sh) — assim o token nunca chega perto de
    expirar. A resposta traz só metadados, nunca valores de token."""
    result = tokens.refresh_ig_token()
    result["manage"] = tokens.manage_token_status()
    return JSONResponse(result, status_code=200 if result.get("ok") else 502)


@app.get("/api/announcements")
def list_announcements(channel: str) -> JSONResponse:
    """Anúncios já gravados de um canal ≠ Instagram (a grade do IG tem rota
    própria, /api/posts, com métricas e classificação SHACL)."""
    if channel == "universal":
        return JSONResponse(ttl_store.universal_posts(ttl_store.load_dataset()))
    if channel not in ttl_store.CHANNELS:
        return JSONResponse({"error": f"Canal desconhecido: {channel}"}, status_code=400)
    return JSONResponse(ttl_store.channel_announcements(ttl_store.load_dataset(), channel))


# Os formatos que entram, e a extensão com que são guardados: nunca a do nome que veio no envio.
EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp",
       "image/heic": ".heic", "image/avif": ".avif", "video/mp4": ".mp4", "video/quicktime": ".mov",
       "video/webm": ".webm", "video/3gpp": ".3gp"}


@app.get("/api/universal/image")
def universal_image(iri: str, i: int) -> Response:
    """Bytes da i-ésima imagem de uma matriz universal — o "carregar" da aba
    reabre as imagens como arquivos locais (e o bucket não precisa de CORS).

    Só sai como imagem o que é imagem: uma página guardada aqui rodaria no endereço do sabiá, com
    acesso aos pedidos de quem a abrisse."""
    url = ttl_store.universal_image_url(ttl_store.load_dataset(), iri, i)
    got = storage.read_image(url) if url else None
    if not got:
        return JSONResponse({"error": "Imagem não encontrada."}, status_code=404)
    data, mime = got
    return Response(data, media_type=mime if mime in EXT else "application/octet-stream")


ALT_PER_DAY = 100            # ~US$1 por dia no pior caso
ALT_MAX_BYTES = 4 * 1024 * 1024


@app.post("/api/alt-suggest")
def alt_suggest(request: Request, image: UploadFile = File(...), context: str = Form("")) -> JSONResponse:
    """Sugere texto alternativo pra UMA imagem (Claude Haiku). A UI manda a
    versão reduzida (≤512px) + o texto do anúncio como contexto (ajuda a
    nomear o que aparece); a sugestão volta editável — nada é publicado."""
    if not Config.ANTHROPIC_API_KEY:
        return JSONResponse(
            {"ok": False, "error": "Sugestão de alt não configurada — defina ANTHROPIC_API_KEY."},
            status_code=503)
    data = image.file.read(ALT_MAX_BYTES + 1)
    if len(data) > ALT_MAX_BYTES:
        raise Refused("Imagem grande demais pra sugestão.", 400)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if request.state.who != "keeper" and not state.count(f"alt/{today}", ALT_PER_DAY):
        raise Refused("As sugestões de hoje acabaram. Escreva o texto alternativo à mão.", 429)
    try:
        alt = alt_ai.suggest_alt(data, image.content_type or "image/jpeg", context=context)
    except Exception as exc:  # noqa: BLE001 — erro do provedor vira 422 legível
        log.warning("alt-suggest falhou: %s", exc)
        return JSONResponse({"ok": False, "error": f"Sugestão falhou: {exc}"}, status_code=422)
    return JSONResponse({"ok": True, "alt": alt})


def _note(fn: Callable, *args) -> None:
    """Anota no estado privado uma coisa que JÁ aconteceu: se não der, o fato continua valendo."""
    try:
        fn(*args)
    except (state.Unavailable, Refused) as exc:
        log.error("não anotado (%s): %s", getattr(fn, "__name__", fn), exc)


def _may_delete(request: Request, iri: str) -> tuple:
    """(pedido, rede) do anúncio, se quem pede pode apagar. Quem cuida do sabiá apaga qualquer um; o
    robô, o que ele publicou; quem pagou, o que o pedido dele publicou, e a rede fica marcada
    "apagando" até responder."""
    me = request.state.who
    if me == "payer":
        pid = orders.paid(access.order(request))
        return pid, orders.deleting(pid, iri)
    try:
        made = orders.author(iri)
    except state.Unavailable:
        if me == "bot":
            raise
        made = {}                     # tirar do ar não pode depender do estado
    if me == "bot" and access.mode() != "livre" and made.get("by") != "bot":
        raise Refused("O robô só apaga o que ele mesmo publicou.", 403)
    return made.get("order", ""), made.get("channel", "")


def _take_down(where: tuple, iri: str, delete: Callable[[], dict]) -> dict:
    """Apaga na rede e anota no pedido (se há um) o que ela respondeu. Se anotar falhar, a pessoa fica
    sabendo e o registro não sai: apagar de novo é seguro, e um pedido preso em "apagando" não é."""
    try:
        gone = delete()
    except PublishError as exc:
        log.warning("apagar falhou: %s", exc)
        if where[0]:
            _note(orders.deleted, *where, iri, False)
        raise Refused(str(exc), 422) from exc
    if where[0]:
        _write_down(where, iri)
    return gone


def _write_down(where: tuple, iri: str) -> None:
    try:
        orders.deleted(*where, iri, True)
    except state.Unavailable as exc:
        log.error("apagado, mas não anotado: %s", exc)
        raise Refused("Apaguei na rede, mas não consegui anotar. Toque em apagar de novo daqui a pouco.") from exc


@app.post("/api/announcements/delete")
def delete_announcement(request: Request, iri: str = Form(...)) -> JSONResponse:
    """Remove um anúncio de canal ≠ Instagram. Rascunho: só o registro, sempre.
    Publicado: apaga PRIMEIRO no provedor (Telegram/Mastodon/Whapi/Agenda) e só
    então tira o registro — e apenas dentro de 24h da publicação (janela de
    arrependimento; ver ttl_store.DELETE_WINDOW_HOURS), menos pra quem cuida do
    sabiá, que tira do ar a qualquer hora. O Instagram tem fluxo próprio com
    regras de engajamento (/api/posts/delete)."""
    channel, info = ttl_store.find_announcement(ttl_store.load_dataset(), iri)
    if channel is None:
        raise Refused("Anúncio não encontrado.", 404)
    if info["posted"]:
        if channel not in ttl_store.DELETABLE_CHANNELS:
            raise Refused(f"O canal {channel} não suporta apagar por aqui.", 400)
        if request.state.who != "keeper" and not ttl_store.announcement_age_ok(info["date"]):
            raise Refused(f"Bloqueado: só dá pra apagar anúncio publicado há menos de "
                          f"{ttl_store.DELETE_WINDOW_HOURS}h.", 403, blocked=True)

    where = _may_delete(request, iri)
    provider = {"deleted": False, "dry_run": Config.DRY_RUN}
    if info["posted"]:
        provider = _take_down(where, iri, lambda: channels.delete(channel, info["provider_id"] or ""))
    ttl_store.update(lambda g: ttl_store.remove_announcement(g, iri, channel))
    return JSONResponse({"ok": True, "channel": channel, "provider": provider})


def _classified_grid(g, limit: int = 10) -> list:
    """Fetch live metrics, run the SHACL rules, and return app-owned posts
    (newest first) flagged with appOwned/deletable per the SHACL classification.
    """
    PH = ttl_store.PH
    posts = ttl_store.app_posts(g)
    for p in posts:
        m = get_metrics(p["media_id"]) if p["media_id"] else {"likes": 0, "comments": 0, "views": 0}
        p.update(m)
        ttl_store.set_metrics(g, p["iri"], m["likes"], m["comments"], m["views"])
    inferred = ttl_store.classify(g)  # AppOwned / Deletable, on a copy
    grid = []
    for p in posts:
        if not ttl_store.has_type(inferred, p["iri"], PH.AppOwnedInstagramPost):
            continue  # only posts published THROUGH this app
        grid.append({
            "iri": p["iri"], "shortcode": p["shortcode"], "permalink": p["permalink"],
            "thumb": p["thumb"], "caption": p["caption"][:120],
            "likes": p["likes"], "comments": p["comments"], "views": p["views"],
            "deletable": ttl_store.has_type(inferred, p["iri"], PH.DeletableInstagramPost),
        })
    return grid[:limit]


_grid: tuple = (0.0, [])       # (quando, grade): cada montagem são várias idas ao Graph + SHACL
_building = threading.Lock()   # uma montagem por vez; quem chega no meio leva a grade anterior


def _grid_changed() -> None:
    global _grid
    _grid = (0.0, [])


@app.get("/api/posts")
def list_posts() -> JSONResponse:
    global _grid
    old = lambda: not _grid[0] or time.monotonic() - _grid[0] > 60  # noqa: E731
    if old() and _building.acquire(blocking=not _grid[0]):
        try:
            if old():                 # quem esperou a vez já encontra pronta
                was, grid = _grid, _classified_grid(ttl_store.load_dataset())
                if _grid is not was:  # publicaram ou apagaram no meio: esta já nasceu velha
                    return JSONResponse(grid)
                _grid = (time.monotonic(), grid)
        finally:
            _building.release()
    return JSONResponse(_grid[1])


@app.post("/api/posts/delete")
def delete_post(request: Request, shortcode: str = Form(...)) -> JSONResponse:
    g = ttl_store.load_dataset()
    iri = str(ttl_store.post_iri(shortcode))

    post = next((p for p in ttl_store.app_posts(g) if p["iri"] == iri), None)
    if post is None:
        raise Refused("Post não encontrado.", 404)
    if request.state.who != "keeper":     # quem cuida tira do ar qualquer um, com ou sem curtidas
        # Re-classify with fresh metrics — deletion is gated by the SHACL rules.
        m = get_metrics(post["media_id"]) if post["media_id"] else {"likes": 0, "comments": 0, "views": 0}
        ttl_store.set_metrics(g, iri, m["likes"], m["comments"], m["views"])
        inferred = ttl_store.classify(g)  # cópia com os tipos derivados (nada persiste)
        if not ttl_store.has_type(inferred, iri, ttl_store.PH.DeletableInstagramPost):
            raise Refused(f"Bloqueado: engajamento alto demais (curtidas {m['likes']}, "
                          f"comentários {m['comments']}, views {m['views']}). "
                          "Só remove com <5 curtidas, <2 comentários e <300 views.",
                          403, blocked=True, metrics=m)
        if post["is_posted"] and not post["media_id"] and not Config.DRY_RUN:
            raise Refused("Não sei qual é este post no Instagram. Peça a quem cuida do sabiá pra apagar por lá.")

    # 1) delete on Instagram (real posts), 2) remove from dataset.
    where = _may_delete(request, iri)
    deleted = {"deleted": False, "dry_run": Config.DRY_RUN}
    if post["media_id"]:
        deleted = _take_down(where, iri, lambda: delete_media(post["media_id"]))
    elif where[0]:
        _write_down(where, iri)
    ttl_store.update(lambda g: ttl_store.remove_post(g, iri))
    _grid_changed()
    return JSONResponse({"ok": True, "instagram": deleted})


def _slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:80].strip("-") or "post"     # vira nome de arquivo, e o Cloud Storage tem limite


def _parse_handles(raw: str) -> List[str]:
    """Accept comma/space/newline separated @handles."""
    handles = [h.lstrip("@") for h in re.split(r"[\s,]+", raw or "") if h.strip()]
    for h in handles:                 # viram IRI no dataset: um nome torto quebraria a gravação
        if not re.fullmatch(r"[A-Za-z0-9._]{1,30}", h):
            raise Refused(f"“{h[:40]}” não é um nome de conta do Instagram.", 400)
    return handles


def _known_universal(iri: str) -> str:
    """O IRI da matriz de origem, se ela existe. Um valor torto não pode estragar o registro de um
    anúncio que já foi ao ar."""
    return iri if iri and ttl_store.is_universal(ttl_store.load_dataset(), iri) else ""


def _ticket(request: Request, channel: str, posted: bool) -> orders.Ticket:
    """A vez desta publicação. Quem paga tem uma em cada rede; quem cuida do sabiá, o robô e o modo
    livre publicam sem anotar nada."""
    if not posted or request.state.who != "payer":
        return orders.Ticket("", channel)
    return orders.Ticket(orders.paid(access.order(request)), channel)


def _owner(ticket: orders.Ticket) -> Optional[dict]:
    """De quem é o post do Instagram que esta tentativa publicar: do pedido dela. known = o que o
    dataset já sabe que saiu por aqui, lido uma vez."""
    if not ticket.pid or ticket.channel not in ("instagram", "reel"):
        return None
    return {"order": ticket.pid, "channel": ticket.channel, "mark": ticket.mark,
            "known": ttl_store.media_ids(ttl_store.load_dataset())}


def _go(ticket: orders.Ticket, send: Callable[[Callable[..., None]], dict]) -> dict:
    """Publica e anota no pedido o que aconteceu. send recebe o aviso a dar logo antes do passo que
    não tem volta."""
    unknown = Refused("A rede não respondeu direito, e não sei se o anúncio saiu. Confira nela antes "
                      "de tentar de novo.", unknown=True)
    try:
        return send(ticket.sending)
    except Unsure as exc:
        log.warning("%s: resultado desconhecido: %s", ticket.channel, exc)
        _note(ticket.unsure, str(exc))
        raise unknown from exc
    except PublishError as exc:
        log.warning("publish %s falhou: %s", ticket.channel, exc)
        _note(ticket.failed, str(exc))
        # 422 (não 502): a Cloudflare troca 502 da origem pela página HTML dela
        # e a UI perderia a mensagem real.
        raise Refused(str(exc), 422) from exc
    except Exception as exc:
        if isinstance(exc, Refused) or not ticket.gone:
            _note(ticket.failed, "não chegou a sair")
            raise
        log.exception("%s: caiu depois do passo sem volta", ticket.channel)
        _note(ticket.unsure, type(exc).__name__)
        raise unknown from exc


def _record(request: Request, ticket: orders.Ticket, url: str, iri: str, posted: bool,
            write: Callable[[], str]) -> dict:
    """Anota no pedido e no dataset um anúncio que JÁ saiu (ou um rascunho). O pedido vem primeiro:
    se o dataset falhar, o anúncio continua no ar e a pessoa precisa saber disso, não de um erro."""
    if ticket.pid:
        _note(ticket.sent, url, iri)
        _note(orders.remember, iri, {"by": "order", "order": ticket.pid, "channel": ticket.channel,
                                      "mark": ticket.mark})
    elif request.state.who == "bot":
        _note(orders.remember, iri, {"by": "bot"})
    try:
        ttl = write()
    except Exception:
        if not posted:
            raise
        log.exception("publicado, mas não registrado: %s", iri)
        return {"validation": UNCHECKED,
                "warning": "Publicado, mas o registro no sabiá falhou: o anúncio não vai aparecer na lista."}
    return {"validation": _validated(ttl)}


UNCHECKED = {"ran": False, "conforms": True, "violations": []}


def _validated(ttl: str) -> dict:
    """A conferência do que JÁ está gravado: se ela cair, o registro continua valendo."""
    try:
        return ttl_store.validate(ttl)
    except Exception:
        log.exception("gravado, mas não conferido")
        return UNCHECKED


LOST = {"USER_TAGGING_FAILURE": "Publicado SEM as marcações: o Instagram não as pôs. Quem cuida da conta pode marcar por lá.",
        "CAPTION_NOT_ATTACHED": "Publicado SEM a legenda: o Instagram não a pôs. Quem cuida da conta pode colar o texto por lá."}


def _lost(pub: dict) -> str:
    """O aviso, quando o Instagram pôs no ar deixando alguma coisa pra trás (o config_issue dele)."""
    what = pub.pop("dropped", "")
    return LOST.get(what, f"Publicado, mas o Instagram avisou que faltou alguma coisa: {what}.") if what else ""


def _blobs(files: List[UploadFile], slug: str, uid: str, kind: str = "image") -> List[tuple]:
    """(nome, bytes, formato) de cada arquivo enviado, só dos formatos que o sabiá conhece."""
    out = []
    for i, up in enumerate(files, start=1):
        mime = up.content_type or ""
        if mime not in EXT or not mime.startswith(kind):
            raise Refused(f"O arquivo {i} não é de um formato que eu conheça ({mime or 'sem formato'}). "
                          + ("Mande JPEG ou PNG." if kind == "image" else "Mande MP4."), 400)
        out.append((f"{slug}-{uid}-{i}{EXT[mime]}", up.file.read(), mime))
    return out


def _save_all(blobs: List[tuple], request: Request) -> List[str]:
    return [storage.save_image(data, name, mime, str(request.base_url)) for name, data, mime in blobs]


@app.post("/api/publish")
def api_publish(
    request: Request,
    channel: str = Form("instagram"),
    images: List[UploadFile] = File(default=[]),
    alts: List[str] = Form(default=[]),  # texto alternativo, alinhado com images
    caption: str = Form(""),
    text: str = Form(""),        # texto/corpo dos demais canais (caption = alias)
    title: str = Form(""),       # título (Reddit) / assunto (e-mail) / do universal
    blocks: List[str] = Form(default=[]),  # escada de blocos (só channel=universal)
    to: str = Form(""),          # destinatários (e-mail) — default do env
    subreddit: str = Form(""),   # Reddit — default do env
    event_start: str = Form(""),  # Agenda — ISO-8601 local (datetime-local)
    event_end: str = Form(""),    # Agenda — opcional (padrão: início + 3h)
    event_location: str = Form(""),  # Agenda — local do evento (texto livre)
    derived_from: str = Form(""),  # IRI do ph:UniversalPost de origem (prov)
    collaborators: str = Form(""),
    tagged: str = Form(""),
    location_name: str = Form(""),
    location_id: str = Form(""),
    location_url: str = Form(""),
    is_posted: str = Form("true"),
    confirm: str = Form("false"),
) -> JSONResponse:
    # `def` (não async): publicar espera a rede por até minutos, e no laço de
    # eventos isso travava todas as outras requisições.
    posted = is_posted.lower() in ("1", "true", "yes", "on")
    confirmed = confirm.lower() in ("1", "true", "yes", "on")
    alts = [a.strip() for a in alts]
    if any(len(a) > ttl_store.MAX_ALT_CHARS for a in alts):
        raise Refused(f"Texto alternativo com mais de {ttl_store.MAX_ALT_CHARS} "
                      "caracteres — resuma (dá pra transcrever só o essencial do cartaz).", 400)
    if request.state.who == "payer":
        if channel == "universal" or not posted:
            raise Refused("Com pedido pago dá pra publicar; rascunho e matriz ficam no seu aparelho.", 403)
        to, subreddit, derived_from = "", "", ""   # destino é sempre o do coletivo
        # antes de ler os arquivos: eles ocupam a memória de todo mundo
        orders.usable(orders.paid(access.order(request)))
    if channel == "universal":
        return _record_universal(request, images, blocks, title, alts)
    if channel != "instagram":
        return _publish_channel(request, channel, images, text or caption,
                                title, to, subreddit, posted, confirmed,
                                derived_from, event_start, event_end,
                                event_location, alts)

    if not images:
        raise Refused("Falta pelo menos uma imagem.", 400)
    if len(images) > 10:
        raise Refused("O Instagram aceita até 10 imagens.", 400)
    collab, tags = _parse_handles(collaborators), _parse_handles(tagged)
    overlap = set(collab) & set(tags)
    if overlap:
        raise Refused(f"Uma conta não pode ser marcada e colaboradora ao mesmo tempo: {sorted(overlap)}", 400)
    if location_url and not re.fullmatch(r"https?://[^\s<>\"{}|\\^`]+", location_url):
        raise Refused("O link do local não é um endereço válido.", 400)

    # Safety guard: a real LIVE publish (posted, not dry-run) must be confirmed,
    # so a stray click can't post to Instagram.
    if posted and not Config.DRY_RUN and not confirmed:
        raise Refused("Confirmação necessária para publicar AO VIVO no Instagram.", 409, needs_confirm=True)

    # 1) Publish to Instagram (skipped & faked if DRY_RUN, or if saving a draft).
    slug = _slugify(caption.splitlines()[0] if caption else "post")
    uid = uuid.uuid4().hex[:8]   # unique per post: keeps filenames from colliding
    blobs = _blobs(images, slug, uid)
    derived_from = _known_universal(derived_from)
    ticket = _ticket(request, "instagram", posted)
    image_urls: List[str] = []

    def send(before: Callable[..., None]) -> dict:
        nonlocal tags, collab, warning
        image_urls.extend(_save_all(blobs, request))
        if not posted:
            return {"id": None, "permalink": "", "dry_run": Config.DRY_RUN}
        # "Invalid user id" (code 110) com a conta OK = um @ marcado/colaborador
        # que o IG não resolve (grafia, conta apagada ou que não aceita
        # marcação). Não trava o post: tenta de novo sem as marcações (depois
        # sem colaboradores também) e AVISA a UI do que caiu.
        attempts = [(tags, collab)]
        if tags and collab:
            attempts.append(([], collab))
        if tags or collab:
            attempts.append(([], []))
        made: dict = {}
        owner = _owner(ticket)
        for n, (try_tags, try_collab) in enumerate(attempts):
            try:
                pub = publish(
                    image_urls, caption,
                    location_id=location_id or None,
                    user_tags=try_tags or None,
                    collaborators=try_collab or None,
                    before=before, made=made, owner=owner,
                )
            except Unsure:
                raise
            except PublishError as exc:
                log.warning("publish instagram falhou: %s (tags=%s collab=%s)",
                            exc, try_tags, try_collab)
                # num carrossel, uma marcação que ele não aceita pode voltar como 100
                if re.search(r"code=1[01]0\b", str(exc)) and n + 1 < len(attempts):
                    continue
                raise
            dropped = [h for h in tags if h not in try_tags] + \
                      [h for h in collab if h not in try_collab]
            if dropped:
                warning = ("Publicado SEM " + ", ".join("@" + h for h in dropped)
                           + " — o Instagram recusou marcar essa(s) conta(s) (grafia errada, "
                             "conta apagada ou que não aceita marcação). Quem cuida da conta pode marcar por lá.")
                log.warning("publish instagram: %s", warning)
            # o registro reflete o que foi ao ar
            tags = [] if pub.get("dropped") == "USER_TAGGING_FAILURE" else try_tags
            collab = try_collab
            return pub
        raise PublishError("O Instagram recusou o post.")

    warning = ""
    pub = _go(ticket, send)
    lost = _lost(pub)

    # 2) Record in the dataset TTL.
    # Real posts get their unique IG permalink shortcode. Dry-runs and drafts
    # have no real permalink, so mint a UNIQUE id — otherwise every dry-run
    # would reuse "DRYRUN" and pile onto one node (duplicate articleBody/image
    # lists → SHACL violations).
    real = posted and not pub.get("dry_run")
    permalink = pub.get("permalink") or "" if real else ""
    shortcode = permalink.rstrip("/").split("/")[-1] or f"{slug}-{uid}"
    iri = str(ttl_store.post_iri(shortcode))
    done = _record(request, ticket, permalink, iri, posted, lambda: ttl_store.add_published_post(
        shortcode=shortcode,
        caption=caption,
        image_urls=image_urls,
        image_alts=alts,
        tagged=tags,
        collaborators=collab,
        location_name=location_name or None,
        location_url=location_url or None,
        is_posted=posted,
        media_id=(pub.get("id") or None) if real else None,
        permalink=permalink or None,
        derived_from=derived_from or None,
    ))
    _grid_changed()
    return JSONResponse({
        "ok": True,
        "iri": iri,
        "instagram": pub,
        "warning": " ".join(w for w in (warning, lost, done.get("warning", "")) if w),
        "image_urls": image_urls,
        "validation": done["validation"],
    })


def _record_universal(request: Request, images: List[UploadFile],
                      blocks: List[str], title: str,
                      alts: List[str] = []) -> JSONResponse:
    """Grava a matriz do cross-post (ph:UniversalPost). NUNCA publica em rede:
    a derivação por canal acontece nas abas (a app corta texto na escada e
    recorta as imagens), e cada publicação leva prov:wasDerivedFrom pra cá."""
    def bad(msg: str) -> JSONResponse:
        return JSONResponse({"ok": False, "error": msg}, status_code=400)

    # blocos: sem vazio no meio (a escada é posicional), 1º obrigatório.
    blocks = [b.rstrip("\r") for b in blocks]
    while blocks and not blocks[-1].strip():
        blocks.pop()
    if not blocks or not blocks[0].strip():
        return bad("Bloco 1 é obrigatório (é o que entra em TODOS os canais).")
    if any(not b.strip() for b in blocks):
        return bad("Preencha os blocos em sequência, sem pular (a escada é posicional).")
    ladder = ttl_store.text_ladder()
    if len(blocks) > len(ladder):
        return bad(f"No máximo {len(ladder)} blocos — nenhum canal comporta mais.")
    for i, (b, tier) in enumerate(zip(blocks, ladder), start=1):
        if len(b) > tier["budget"]:
            return bad(f"Bloco {i} com {len(b)} caracteres — o degrau comporta {tier['budget']} "
                       f"(soma até aqui ≤ {tier['limit']}).")
    title = title.strip()
    if len(title) > 255:
        return bad(f"Título com {len(title)} caracteres — máximo é 255 (assunto de e-mail).")
    if len(images) > 20:
        return bad("No máximo 20 imagens (o teto do Reddit/e-mail).")

    slug = _slugify(title or blocks[0].splitlines()[0])
    uid = uuid.uuid4().hex[:8]
    blobs = _blobs(images, slug, uid)
    image_urls = _save_all(blobs, request)

    iri, ttl = ttl_store.add_universal_post(
        f"{slug}-{uid}",
        blocks=blocks,
        title=title or None,
        image_urls=image_urls,
        image_meta=[(len(d), m) for _, d, m in blobs],
        image_alts=alts,
    )
    if request.state.who == "bot":
        _note(orders.remember, iri, {"by": "bot"})
    return JSONResponse({
        "ok": True,
        "channel": "universal",
        "iri": iri,
        "image_urls": image_urls,
        "ladder": ladder,
        "validation": _validated(ttl),
    })


def _publish_channel(request: Request, channel: str, images: List[UploadFile],
                     text: str, title: str, to: str, subreddit: str,
                     posted: bool, confirmed: bool,
                     derived_from: str = "", event_start: str = "",
                     event_end: str = "", event_location: str = "",
                     alts: List[str] = []) -> JSONResponse:
    """Publica num canal ≠ Instagram e grava o anúncio na forma do shape dele."""
    spec = ttl_store.CHANNELS.get(channel)
    if spec is None:
        return JSONResponse({"ok": False, "error": f"Canal desconhecido: {channel}"},
                            status_code=400)

    def bad(msg: str) -> JSONResponse:
        return JSONResponse({"ok": False, "error": msg}, status_code=400)

    text, title = text.strip(), title.strip()
    if spec["needs_title"] and not title:
        return bad("Falta o título/assunto (obrigatório neste canal).")
    if spec["needs_text"] and not text:
        return bad("Falta o texto da mensagem.")
    if spec.get("needs_event"):
        # Normaliza pra ISO com segundos (o datetime-local manda "…THH:MM" e a
        # Calendar API exige RFC3339); sem fim, o evento dura 3h (pedal típico).
        if not event_start:
            return bad("Falta a data/hora de início do evento.")
        try:
            start_dt = datetime.fromisoformat(event_start)
        except ValueError:
            return bad(f"Início inválido: {event_start!r} (use AAAA-MM-DDTHH:MM).")
        end_dt = start_dt + timedelta(hours=3)
        if event_end:
            try:
                end_dt = datetime.fromisoformat(event_end)
            except ValueError:
                return bad(f"Fim inválido: {event_end!r} (use AAAA-MM-DDTHH:MM).")
            if end_dt <= start_dt:
                return bad("O fim do evento precisa ser depois do início.")
        event_start, event_end = start_dt.isoformat(), end_dt.isoformat()
    if len(text) > spec["max_text"]:
        return bad(f"Texto com {len(text)} caracteres — máximo do canal é {spec['max_text']}.")
    if title and len(title) > spec["max_title"]:
        return bad(f"Título com {len(title)} caracteres — máximo do canal é {spec['max_title']}.")
    # Alt-text: Warning em todo canal; no Mastodon é exigência do ursal.zone —
    # barra ANTES de subir imagem/publicar (espelha a Violation da shape).
    if channel == "mastodon" and images:
        filled = [a for a in alts[: len(images)] if a.strip()]
        if len(filled) < len(images):
            return bad("O Mastodon (ursal.zone) exige texto alternativo em TODAS "
                       "as imagens do toot — preencha o campo Alt de cada uma.")

    is_video = spec["images"] == "video"
    if len(images) > spec["max_images"]:
        kind = "vídeo(s)" if is_video else "imagem(ns)"
        limite = f"até {spec['max_images']} {kind}" if spec["max_images"] else f"nenhum(a) {kind}"
        return bad(f"Este canal aceita {limite}.")
    if is_video and not images:
        return bad("Falta o vídeo do Reel.")

    # Espec. de mídia do shape: formato aceito e tamanho máximo por arquivo.
    media = ttl_store.media_specs().get(channel, {})
    accepted = media.get("video_formats" if is_video else "image_formats") or []
    max_bytes = media.get("max_video_bytes" if is_video else "max_image_bytes")
    slug = _slugify(title or (text.splitlines()[0] if text else channel))
    uid = uuid.uuid4().hex[:8]
    blobs = _blobs(images, slug, uid, "video" if is_video else "image")
    for i, (_, data, mime) in enumerate(blobs, start=1):
        if accepted and mime not in accepted:
            return bad(f"Formato {mime} não aceito — o canal aceita: {', '.join(accepted)}.")
        if max_bytes and len(data) > max_bytes:
            return bad(f"Arquivo {i} tem {len(data) / 1048576:.1f} MB — "
                       f"máximo do canal é {max_bytes / 1048576:.0f} MB.")

    # Mesma trava do Instagram: publicar AO VIVO exige confirmação explícita.
    live = posted and not Config.DRY_RUN
    if live and not confirmed:
        return JSONResponse(
            {"ok": False, "needs_confirm": True,
             "error": f"Confirmação necessária para publicar AO VIVO ({channel})."},
            status_code=409,
        )
    if live and not Config.channels_status().get(channel, {}).get("configured"):
        return bad(f"Canal {channel} não configurado — defina {channels.REQUIRED_ENV[channel]} "
                   "(ou salve como rascunho / rode em DRY_RUN).")

    derived_from = _known_universal(derived_from)
    ticket = _ticket(request, channel, posted)
    image_urls: List[str] = []

    def send(before: Callable[..., None]) -> dict:
        image_urls.extend(_save_all(blobs, request))
        if not posted:
            return {"id": None, "permalink": "", "dry_run": Config.DRY_RUN}
        return channels.publish(channel, text=text, title=title,
                                image_urls=image_urls, blobs=blobs,
                                alts=alts, to=to, subreddit=subreddit,
                                event_start=event_start, event_end=event_end,
                                location=event_location, before=before, owner=_owner(ticket))

    pub = _go(ticket, send)
    lost = _lost(pub)
    real = posted and not pub.get("dry_run")
    permalink = pub.get("permalink") or "" if real else ""
    iri = str(ttl_store.channel_iri(channel, f"{slug}-{uid}"))
    done = _record(request, ticket, permalink, iri, posted, lambda: ttl_store.add_channel_announcement(
        channel, f"{slug}-{uid}",
        text=text or None,
        title=title or None,
        image_urls=image_urls,
        image_meta=[(len(d), m) for _, d, m in blobs],
        image_alts=alts,
        is_posted=posted,
        permalink=permalink or None,
        provider_id=(str(pub.get("id") or "") or None) if real else None,
        derived_from=derived_from or None,
        event_start=event_start or None,
        event_end=event_end or None,
        event_location=event_location or None,
    ))
    return JSONResponse({
        "ok": True,
        "channel": channel,
        "iri": iri,
        "result": pub,
        "warning": " ".join(w for w in (lost, done.get("warning", "")) if w),
        "image_urls": image_urls,
        "validation": done["validation"],
    })


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=Config.PORT, reload=True)
