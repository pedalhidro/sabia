"""Quem pode fazer o quê no sabiá.

Ler é livre. TODA rota que muda alguma coisa está em ROUTES, com quem pode usá-la; uma rota que
não está lá é recusada (test_orders.py confere a lista contra a app). O modo mora em
hidroreais.json:

  livre   qualquer pessoa publica e apaga (como o sabiá nasceu)
  senha   só quem cuida do sabiá e o robô do Telegram
  pago    os dois acima, e quem paga em hidroreais (orders.py)

Quem é quem: "keeper" (cuida do sabiá) e "bot" mandam a senha em Authorization: Basic; "payer"
manda o segredo do pedido em X-Order; o resto é "anyone". Um modo escrito errado ou uma senha
faltando fecham a porta, nunca abrem.
"""
from __future__ import annotations

import base64
import secrets
from typing import Optional

from fastapi import Request

import coin
import orders
from config import Config
from orders import Refused

ROUTES = {
    "/api/publish": {"keeper", "bot", "payer"},
    "/api/announcements/delete": {"keeper", "bot", "payer"},   # cada um só o que publicou;
    "/api/posts/delete": {"keeper", "bot", "payer"},           # quem cuida, qualquer um
    "/api/alt-suggest": {"keeper", "bot", "anyone"},           # tem teto por dia
    "/api/token-refresh": {"keeper", "bot", "anyone"},         # job semanal; repetir não faz nada
    "/api/order/settle": {"payer"},
    "/api/order/gifts": {"payer"},
    "/api/order/refund": {"payer"},
    "/api/orders/refund": {"keeper"},
    "/api/orders/release": {"keeper"},
}
# O que já existia antes dos pedidos: no modo livre, segue aberto.
OPEN = {"/api/publish", "/api/announcements/delete", "/api/posts/delete", "/api/alt-suggest", "/api/token-refresh"}
MODES = ("livre", "senha", "pago")
MIN_PASSWORD = 16


def mode() -> str:
    got = Config.HIDRO.get("mode")
    return got if got in MODES else "senha"


def closed() -> str:
    """Por que ninguém consegue pagar pra publicar agora (sem olhar a rede). "" = dá."""
    if Config.HIDRO.get("mode") not in MODES:
        return f"Publicar está fechado: modo desconhecido em hidroreais.json ({Config.HIDRO.get('mode')!r})."
    if mode() == "senha":
        return "Publicar está fechado: por enquanto, só quem cuida do sabiá publica."
    missing = coin.problem() if mode() == "pago" else ""
    return f"Publicar está fechado: {missing}." if missing else ""


def _same(supplied: str, password: str) -> bool:
    return len(password) >= MIN_PASSWORD and secrets.compare_digest(supplied.encode(), password.encode())


def password(request: Request) -> Optional[str]:
    """A senha do Authorization: Basic (o usuário não importa), ou None."""
    kind, _, value = request.headers.get("authorization", "").partition(" ")
    if kind.lower() != "basic":
        return None
    try:
        return base64.b64decode(value).decode("utf-8").partition(":")[2]
    except ValueError:
        return ""


def who(request: Request) -> str:
    supplied = password(request)
    if supplied is not None:
        if _same(supplied, Config.ADMIN_PASSWORD):
            return "keeper"
        if _same(supplied, Config.BOT_PASSWORD):
            return "bot"
        if not (Config.APP_PASSWORD and secrets.compare_digest(supplied.encode(), Config.APP_PASSWORD.encode())):
            raise Refused("A senha não confere.", 403)
    return "payer" if request.headers.get("x-order") else "anyone"


def site_open(request: Request) -> bool:
    """APP_PASSWORD fecha o site inteiro, até pra ler. Qualquer das senhas abre."""
    if not Config.APP_PASSWORD:
        return True
    supplied = password(request)
    return bool(supplied) and (secrets.compare_digest(supplied.encode(), Config.APP_PASSWORD.encode())
                               or _same(supplied, Config.ADMIN_PASSWORD) or _same(supplied, Config.BOT_PASSWORD))


def enter(request: Request) -> str:
    """Quem está pedindo uma mudança, se pode; senão Refused, com o que fazer."""
    path = request.url.path
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise Refused("Este pedido veio de outro site.", 403)
    if path not in ROUTES:
        raise Refused("O sabiá não faz isso.", 403)
    allowed = {"keeper", "bot", "anyone"} if mode() == "livre" and path in OPEN else ROUTES[path]
    try:
        me = who(request)
    except Refused:
        if "anyone" not in allowed:
            raise
        me = "anyone"     # numa porta aberta, uma senha velha (do robô, do job semanal) não atrapalha
    if "anyone" in allowed and me == "payer":
        me = "anyone"
    if me in allowed:
        if me == "payer" and closed():
            raise Refused(closed())
        return me
    if "keeper" not in ROUTES[path] or ROUTES[path] == {"keeper"}:
        raise Refused("Isto não é pra você.", 403)
    if closed():
        raise Refused(closed(), 403)
    raise Refused(f"Publicar no sabiá custa {coin.text(coin.units(coin.setting('price')))} hidroreais por 24 horas, "
                  f"pagos no dimdim. Comece em {Config.PUBLIC_URL}", 402, unpaid=True)


def need(request: Request, role: str) -> None:
    """Pras leituras que não são de todo mundo."""
    if who(request) != role:
        raise Refused("Isto é só pra quem cuida do sabiá." if role == "keeper" else "Falta o pedido.", 403)


def order(request: Request) -> str:
    """O segredo do pedido que veio na requisição."""
    if mode() != "pago" or closed():
        raise Refused(closed() or "Publicar no sabiá não custa nada agora.", closed=True)
    secret = request.headers.get("x-order", "")
    if not orders.valid(secret):
        raise Refused("O pedido guardado neste aparelho está estragado. Comece outro.", 400)
    return secret


def public() -> dict:
    """O que a página precisa saber pra se desenhar."""
    out = {"mode": mode(), "closed": closed()}
    if mode() == "pago" and not out["closed"]:
        out.update(price=coin.text(coin.units(coin.setting("price"))),
                   gift_each=coin.text(coin.units(coin.setting("gift_each"))),
                   gift_people=coin.setting("gift_people"), app=coin.setting("app"),
                   test_coins=coin.setting("chain") != 100, hours=24, gift_days=7,
                   gift_total=coin.text(coin.units(coin.setting("gift_each")) * coin.setting("gift_people")))
    return out
