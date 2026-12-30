"""Pedido: quem paga em hidroreais usa o sabiá por 24 horas (publica em cada rede, apaga, publica de
novo) e, com o anúncio no ar, tem uma semana pra presentear gente da comunidade com moedas da conta
do sabiá.

 * O navegador inventa um SEGREDO e o guarda. Do segredo sai um CÓDIGO curto (K7F3-9QXM), que vai
   escrito na mensagem de um pagamento comum do dimdim. Antes de o dinheiro chegar, o servidor não
   guarda nada.
 * O pagamento que traz o código vira o pedido: orders/<rede>/<pagamento>, criado só se ainda não
   existe. Um pagamento nunca serve a dois pedidos, e daí em diante só o segredo manda nele.
 * Cada rede (Instagram, Telegram…) tem a sua vez, anotada ANTES do passo que não tem volta:

     livre → preparing → sending → sent → deleting → deleted (→ de novo livre, enquanto couber)
               │ morreu    │ recusou → failed (livre)
               ▼           ▼ não respondeu, ou morreu
             livre       unknown → alguém confere (settle) → sent ou failed

 * O que o pedido manda da conta do sabiá mora em out: os presentes OU a devolução, nunca os dois.
   Cada posição tem um número de uso único na moeda (coin.once), então repetir não paga duas vezes.
 * until = quando acabam as 24 horas (contadas de quando o pagamento foi visto). live = a primeira
   vez no ar numa rede social; gift_until = live + uma semana. Um pedido SEM until é de antes desta
   regra e vale como valia: sem prazo, 2 publicações e 5 tentativas por rede, presentes sem fim.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
import unicodedata
from typing import List, Optional, Tuple
from urllib.parse import quote

import coin
import instagram
import state

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # base32 de Crockford: sem I, L, O, U
DEAD = 15 * 60        # uma publicação que não terminou neste tempo morreu no caminho
RESEND = 150          # segundos antes de mandar de novo um envio que ainda não apareceu na rede
WINDOW = 24 * 3600        # o que um pagamento compra, contado de quando ele é visto
GIFT_WINDOW = 7 * 86400   # pra escolher quem ganha, contado da primeira vez no ar
WINDOW_POSTS = 3          # publicações que saíram, por rede, num pedido com prazo
WINDOW_TRIES = 5          # tentativas por rede, num pedido com prazo (por que não mais: IMAGES, abaixo)
MAX_POSTS = 2         # …e num pedido sem prazo (de antes das 24 horas): publicar e corrigir
MAX_TRIES = 5         # …idem: a recusa da rede não gasta o pagamento, mas tem fim
MAX_REFUNDS = 5       # devoluções que uma pessoa pega sozinha por dia: os envios do dia são de todo mundo
IMAGES = 13           # o que uma tentativa gasta no Instagram, no máximo: 10 fotos e o carrossel, que é
#                       refeito até 2 vezes quando uma marcação ou um colaborador é recusado (main.py)
# As tentativas e as devoluções juntas também guardam a cota do Instagram (400 imagens por dia, até as
# que não saem): quem erra de propósito e pega o dinheiro de volta gasta no máximo 6 pedidos × 5
# tentativas × 13 = 390. Com 6 tentativas seriam 468: quem mudar um destes números refaz esta conta
# (test_orders.py confere, e mede o que uma tentativa gasta de verdade).
NOT_SOCIAL = ("gcal", "email")   # sozinhos não abrem os presentes: não são "o anúncio no ar"


class Refused(Exception):
    """O pedido não pode ser atendido; o texto vai pra pessoa. extra entra no JSON da resposta."""

    def __init__(self, message: str, status: int = 409, **extra):
        super().__init__(message)
        self.status, self.extra = status, extra


# ── código e segredo ─────────────────────────────────────────────────────────────────────────
def _sha(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def valid(secret: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{22,64}", secret or ""))


def code(secret: str) -> str:
    """O código do pedido. Só o servidor sabe calcular (a chave sai da carteira do sabiá), então
    ver um código na rede não ajuda ninguém a achar um segredo que dê o mesmo."""
    mac = hmac.new(coin.derive("codigo"), f"{coin.setting('chain')}:{secret}".encode(), hashlib.sha256)
    n = int.from_bytes(mac.digest()[:5], "big")
    return "".join(ALPHABET[(n >> shift) & 31] for shift in range(35, -1, -5))


def pretty(tag: str) -> str:
    return f"{tag[:4]}-{tag[4:]}"


def _plain(text: str) -> str:
    """A mensagem como quem digitou o código à mão: sem acento, espaço nem traço, O=0 e I=L=1."""
    ascii_only = unicodedata.normalize("NFKD", text).upper()
    return re.sub(r"[^0-9A-Z]", "", ascii_only).translate(str.maketrans("OIL", "011"))


def _order(pid: str) -> str:
    return f"orders/{coin.setting('chain')}/{pid}"


def _owner(sha: str) -> str:
    return f"owners/{coin.setting('chain')}/{sha}"


# ── do segredo ao pedido ─────────────────────────────────────────────────────────────────────
def _new(p: dict, owner: str, tag: str) -> dict:
    """O pedido de um pagamento. Preço e presente ficam fixados aqui, na primeira vez que a página vê
    o pagamento: mudar a configuração depois não muda este pedido."""
    now = int(time.time())
    return {"owner": owner, "code": tag, "from": p["from"], "value": p["value"], "at": now, "until": now + WINDOW,
            "account": coin.account(), "gift_each": str(coin.units(coin.setting("gift_each"))),
            "gift_people": coin.setting("gift_people"), "channels": {}, "out": []}


def _coded(tag: str, seen: dict) -> List[Tuple[str, dict]]:
    """Pagamentos cuja mensagem traz o código, do mais antigo pro mais novo."""
    got = [(pid, p) for pid, p in seen.items() if tag in _plain(p["text"])]
    return sorted(got, key=lambda x: (x[1]["block"], x[0]))


def _claim(secret: str, seen: dict) -> Optional[dict]:
    """Assume o primeiro destes pagamentos que traz o código deste segredo e o preço certo."""
    sha, tag, price = _sha(secret), code(secret), coin.units(coin.setting("price"))
    for pid, p in _coded(tag, seen):
        if int(p["value"]) != price:
            continue
        doc = state.change(_order(pid), lambda d: None if d else _new(p, sha, tag))
        if doc["owner"] == sha and not doc.get("cancelled"):
            return state.change(_owner(sha), lambda d: None if d else {"payment": pid})
    return None


def find(secret: str) -> Tuple[str, Optional[dict]]:
    """(pagamento, pedido) deste segredo. Se o pagamento acabou de chegar, assume ele. ("", None) =
    ainda não chegou. Um pedido já aberto não depende da rede da moeda nem do dimdim; e um pagamento
    que o sabiá já viu, também não: só olha a rede de novo se ele não estiver entre esses."""
    if not valid(secret):
        raise Refused("O pedido guardado neste aparelho está estragado. Comece outro.", 400)
    got = state.read(_owner(_sha(secret))) or _claim(secret, coin.payments()) or _claim(secret, coin.payments(max_age=3))
    if got is None:
        return "", None
    return got["payment"], state.read(_order(got["payment"]))


def paid(secret: str) -> str:
    """O pagamento de um pedido que pode publicar; senão explica o que falta."""
    try:
        pid, doc = find(secret)
    except coin.Trouble as exc:
        raise Refused(f"Não consegui conferir o pagamento. {exc}") from exc
    if doc is None:
        raise Refused("O pagamento deste pedido ainda não chegou.", 402, unpaid=True)
    if doc.get("cancelled"):
        raise Refused("Este pedido foi devolvido. Pra publicar, faça outro.", 402, unpaid=True)
    return pid


# ── a vez de cada rede ───────────────────────────────────────────────────────────────────────
OVER = "As 24 horas deste pedido acabaram. Pra publicar de novo, faça outro pedido."


def _timed(d: dict) -> bool:
    """O pedido tem prazo? Os de antes das 24 horas não têm, e valem como valiam."""
    return "until" in d


def _over(d: dict) -> bool:
    return _timed(d) and time.time() >= d["until"]


def _limits(d: dict) -> Tuple[int, int]:
    """(publicações, tentativas) por rede neste pedido."""
    return (WINDOW_POSTS, WINDOW_TRIES) if _timed(d) else (MAX_POSTS, MAX_TRIES)


def usable(pid: str) -> None:
    """Ainda dá pra publicar com este pedido? Pra recusar antes de receber os arquivos; quem julga
    mesmo é Ticket._begin."""
    if _over(state.read(_order(pid)) or {}):
        raise Refused(OVER, over=True)


def _first_live(d: dict, channel: str, when: int) -> None:
    """A primeira vez no ar numa rede social abre a semana dos presentes. Escrito uma vez só."""
    if _timed(d) and channel not in NOT_SOCIAL and "live" not in d:
        d["live"], d["gift_until"] = int(when), int(when) + GIFT_WINDOW


def _st(c: dict) -> str:
    """O estado de uma rede, contando que a requisição que a ocupava pode ter morrido."""
    st, late = c.get("st", "free"), time.time() - c.get("at", 0) > DEAD
    if late and st == "preparing":
        return "free"                 # não chegou no passo sem volta
    if late and st == "sending":
        return "unknown"
    if late and st == "deleting":
        return "sent"                 # apagar de novo é seguro
    return st


def _edit(pid: str, change) -> dict:
    def edit(d):
        if d is None:
            raise Refused("Não achei este pedido.", 404)
        return change(d)
    return state.change(_order(pid), edit)


class Ticket:
    """A vez de UM pedido em UMA rede. Reserva antes de publicar e anota cada passo. Sem pedido
    (modo livre, ou quem cuida do sabiá) não anota nada."""

    def __init__(self, pid: str, channel: str):
        self.pid, self.channel, self.mark = pid, channel, secrets.token_hex(6)
        self.gone = False             # já passou do ponto sem volta?
        if pid:
            _edit(pid, self._begin)

    def _begin(self, d: dict) -> Optional[dict]:
        c = d["channels"].get(self.channel) or {"posts": 0, "tries": 0}
        if c.get("mark") == self.mark:
            return None               # a gravação tinha dado certo; só a resposta se perdeu
        st = _st(c)
        if d.get("cancelled"):
            raise Refused("Este pedido foi devolvido. Pra publicar, faça outro.", 402, unpaid=True)
        if _over(d):
            raise Refused(OVER, over=True)
        timed, (posts, tries) = _timed(d), _limits(d)
        if st in ("preparing", "sending", "deleting"):
            raise Refused("Ainda estou trabalhando nesta rede. Espere terminar.", busy=True)
        if st == "unknown":
            raise Refused("Não sei se a última tentativa saiu nesta rede. Confira antes de tentar de novo.",
                          unknown=True)
        if st == "sent":
            raise Refused("Nesta rede o anúncio já está no ar. Pra corrigir, apague e publique de novo." if timed
                          else "Um pagamento vale uma publicação em cada rede, e nesta já saiu.")
        if c["posts"] >= posts:
            raise Refused("Este pedido já publicou três vezes nesta rede. Pra publicar outra vez, faça outro pedido."
                          if timed else
                          "Este pedido já publicou e corrigiu nesta rede. Pra publicar outra vez, faça outro pedido.")
        if c["tries"] >= tries:
            raise Refused("Esta rede já recusou vezes demais neste pedido. Fale com quem cuida do sabiá.")
        d["channels"][self.channel] = {"posts": c["posts"], "tries": c["tries"] + 1, "st": "preparing",
                                       "at": int(time.time()), "mark": self.mark}
        return d

    def _step(self, st: str, **info) -> None:
        """Anota o passo, se esta tentativa ainda é a dona da vez."""
        def change(d):
            c = d["channels"].get(self.channel, {})
            mine = c.get("mark") == self.mark
            if st == "sending" and (not mine or d.get("cancelled")):
                raise Refused("Esta publicação demorou demais e foi cancelada. Tente de novo.")
            if st == "sending" and mine and _timed(d) and time.time() >= d["until"] + DEAD:
                raise Refused(OVER, over=True)    # nada passa do ponto sem volta muito depois das 24 horas
            if not mine or c["st"] not in ("preparing", "sending"):
                return None           # outra tentativa assumiu, ou o resultado já está anotado
            c.update(st=st, at=int(time.time()), **info)
            c["posts"] += st == "sent"
            if st == "sent":
                _first_live(d, self.channel, c["at"])
            return d
        if self.pid:
            _edit(self.pid, change)

    def sending(self, ref: str = "") -> None:
        """Chamado logo ANTES do passo que não tem volta. Se não der pra anotar, não publica."""
        self._step("sending", ref=ref)
        self.gone = True

    def sent(self, url: str, iri: str) -> None:
        self._step("sent", url=url, iri=iri)

    def failed(self, why: str) -> None:
        """A rede recusou, ou nada chegou nela: a vez volta."""
        self._step("failed", why=why[:300])

    def unsure(self, why: str) -> None:
        self._step("unknown", why=why[:300])


def _taken(media_id) -> str:
    return "taken/" + (re.sub(r"[^0-9a-z]", "", str(media_id).lower()) or "0")


def take(media_id, owner: dict) -> bool:
    """Este post do Instagram é desta tentativa deste pedido? O primeiro que anota fica com ele, pra
    sempre: um post tem um dono só."""
    mine = {k: owner[k] for k in ("order", "channel", "mark")}
    there = state.change(_taken(media_id), lambda d: None if d else mine) or {}
    return (there.get("order"), there.get("mark")) == (mine["order"], mine["mark"])


def free(owner: dict, known=frozenset()):
    """post → ele pode ser o desta tentativa? Não, se já é de outro pedido ou de outra publicação deste
    (taken/), nem se o dataset já o conhece (known: tudo que saiu pelo sabiá, com ou sem pedido)."""
    def ok(post: dict) -> bool:
        if str(post.get("id", "")) in known:
            return False
        got = state.read(_taken(post.get("id", "")))
        return not got or (got.get("order"), got.get("mark")) == (owner["order"], owner["mark"])
    return ok


def settle(pid: str, channel: str, went_out: Optional[bool], known=frozenset()) -> None:
    """Resolve uma rede em "não sei se saiu". O Instagram responde sozinho; nas outras vale a palavra
    de quem publicou: dizer que não saiu devolve a vez, mas o pedido não pode mais ser devolvido."""
    doc = state.read(_order(pid)) or {}
    c = doc.get("channels", {}).get(channel, {})
    if _st(c) != "unknown":
        raise Refused("Não há dúvida pra resolver nesta rede.")
    url, asked = "", channel not in ("instagram", "reel")
    if not asked:
        owner = {"order": pid, "channel": channel, "mark": c.get("mark", "")}
        for _ in range(2):            # um post que outro pedido pegou neste instante: pergunta de novo
            went_out, media = instagram.went_out(c.get("ref", ""), free(owner, known))
            if not media.get("id") or take(media["id"], owner):
                break
            went_out, media = None, {}
        if went_out is None:
            raise Refused("O Instagram ainda não sabe dizer. Tente de novo em uns minutos; se continuar "
                          "assim, fale com quem cuida do sabiá.", unknown=True)
        url = media.get("permalink", "")
    if went_out is None:
        raise Refused("Diga se o anúncio saiu ou não nesta rede.", 400)

    def change(d):
        now = d["channels"][channel]
        if now.get("mark") != c.get("mark") or _st(now) != "unknown":
            return None
        left = now.get("at", 0)        # quando a tentativa ficou em dúvida: foi aí que saiu, se saiu
        now.update(st="sent" if went_out else "failed", at=int(time.time()), url=url, iri="")
        now["posts"] += bool(went_out)
        if went_out:
            _first_live(d, channel, left or now["at"])
        if asked and not went_out:
            d["doubt"] = True
        return d
    _edit(pid, change)


# ── apagar ───────────────────────────────────────────────────────────────────────────────────
def deleting(pid: str, iri: str) -> str:
    """Quem publicou vai apagar o próprio anúncio. Devolve a rede. Só antes de dar presentes."""
    found = [""]

    def change(d):
        found[0] = next((ch for ch, c in d["channels"].items() if c.get("iri") == iri), "")
        if not iri or not found[0]:
            raise Refused("Só quem publicou este anúncio, ou quem cuida do sabiá, pode apagar.", 403)
        c = d["channels"][found[0]]
        if _over(d):
            raise Refused("As 24 horas deste pedido acabaram. Pra apagar agora, fale com quem cuida do sabiá.", 403)
        if d["out"]:
            raise Refused("Depois de dar os presentes, só quem cuida do sabiá apaga o anúncio.", 403)
        if c["st"] not in ("sent", "deleting"):
            raise Refused("Este anúncio não está no ar.")
        c.update(st="deleting", at=int(time.time()))
        return d
    _edit(pid, change)
    return found[0]


def deleted(pid: str, channel: str, iri: str, ok: bool) -> None:
    """A rede respondeu ao pedido de apagar este anúncio (também quando foi quem cuida do sabiá que
    apagou). Só muda o pedido se ele ainda é o que está no ar por ele: pelo iri, ou, se o pedido não o sabe
    (veio de settle), pela tentativa que o publicou."""
    mark = author(iri).get("mark")

    def change(d):
        c = d and d["channels"].get(channel)     # sem d: um pedido de antes de a moeda mudar de rede
        if not c or c["st"] not in ("sent", "deleting") or (c.get("iri") or c["mark"]) not in (iri, mark):
            return None
        c.update(st="deleted" if ok else "sent", at=int(time.time()))
        return d
    state.change(_order(pid), change)


def remember(iri: str, author: dict) -> None:
    """Quem publicou este anúncio: {"by": "bot"} ou {"by": "order", "order": …, "channel": …}. É o que
    diz quem pode apagar, e fecha os presentes de um pedido cujo anúncio alguém tirou do ar."""
    state.change("authors/" + _sha(iri), lambda _: author)


def author(iri: str) -> dict:
    return state.read("authors/" + _sha(iri)) or {}


# ── presentes e devolução ────────────────────────────────────────────────────────────────────
OLD_ACCOUNT = "Este pedido é de uma conta antiga do sabiá. Fale com quem cuida dele."


def _why_no_gifts(d: dict) -> str:
    """Por que os presentes estão fechados. "" = pode dar."""
    if d.get("cancelled"):
        return "Este pedido foi devolvido."
    if d["account"] != coin.account():
        return OLD_ACCOUNT
    if not any(ch not in NOT_SOCIAL and _st(c) == "sent" for ch, c in d["channels"].items()):
        return "Os presentes abrem quando o anúncio estiver no ar numa rede social."
    return ""


def _gift_until(d: dict) -> Optional[int]:
    """Até quando dá pra escolher quem ganha. None = sem prazo (pedido antigo, ou ainda não foi ao ar)."""
    if not _timed(d) or "live" not in d:
        return None
    return d.get("gift_until", d["live"] + GIFT_WINDOW)


def _gifts_over(d: dict) -> bool:
    until = _gift_until(d)
    return until is not None and time.time() >= until


def _seen_as(name: str) -> str:
    """O texto como se lê de relance: sem maiúsculas, acento, espaço, traço nem caracteres invisíveis."""
    return "".join(c for c in unicodedata.normalize("NFKD", name).casefold() if unicodedata.category(c)[0] in "LNS")


def people(pid: str) -> List[dict]:
    """Quem pode ganhar: todo mundo do dimdim, menos quem pagou e o próprio sabiá."""
    doc = state.read(_order(pid)) or {}
    payer = coin.member(doc["from"])
    if payer is None:
        raise Refused("Quem pagou não está no dimdim, então não sei quem é você na lista. "
                      "Ligue a carteira que pagou à sua conta no dimdim e volte aqui.")
    out = {payer["address"], *payer["wallets"], coin.account().lower()}
    got = [m for m in coin.members() if not out & {m["address"], *m["wallets"]}]
    names = [_seen_as(m["name"]) for m in got]
    return [{"address": coin.checksum(m["address"]), "name": m["name"], "end": m["address"][-4:],
             "twin": bool(name) and names.count(name) > 1} for m, name in zip(got, names)]


def give(pid: str, to: List[str]) -> None:
    """Escolhe pessoas (de uma vez ou aos poucos) e manda o que ainda não foi. Repetir é seguro."""
    chosen = list(dict.fromkeys(a.strip().lower() for a in to if a.strip()))
    try:
        allowed = {p["address"].lower() for p in people(pid)} if chosen else set()
    except coin.Trouble as exc:
        raise Refused(str(exc)) from exc

    def change(d):
        why = _why_no_gifts(d)
        if why:
            raise Refused(why)
        new = [a for a in chosen if a not in [o["to"] for o in d["out"]]]
        if not new:
            return None
        if _gifts_over(d):
            raise Refused("O prazo pra dar os presentes deste anúncio acabou. Era de uma semana.")
        if any(a not in allowed for a in new):
            raise Refused("Escolha pessoas do dimdim, e não você.", 400)
        if len(d["out"]) + len(new) > d["gift_people"]:
            raise Refused(f"São até {d['gift_people']} pessoas por anúncio.", 400)
        d["out"] += [{"to": a, "value": d["gift_each"], "at": 0, "hash": "", "done": False} for a in new]
        return d
    if chosen:
        _edit(pid, change)
    deliver(pid)


def refund(pid: str, secret: str = "") -> None:
    """Devolve um pagamento inteiro a quem pagou. Primeiro cancela, depois manda as moedas.

    Com o segredo do pedido, só enquanto nada saiu. Sem segredo é quem cuida do sabiá, que também
    devolve pagamento sem pedido e pedido cujo anúncio já foi apagado."""
    p = coin.payments().get(pid) or coin.payments(max_age=3).get(pid)
    sha, tag = (_sha(secret), code(secret)) if secret else ("", "")

    def change(d):
        if d is None:
            if p is None:
                raise Refused("Não achei este pagamento.", 404)
            if tag not in _plain(p["text"]):
                raise Refused("Este pagamento não é deste pedido.", 403)
            d = _new(p, sha, tag)
        if sha and d["owner"] != sha:
            raise Refused("Este pagamento não é deste pedido.", 403)
        if d.get("cancelled"):
            return None
        if d["account"] != coin.account():
            raise Refused(OLD_ACCOUNT)
        states = [_st(c) for c in d["channels"].values()]
        if d["out"]:
            raise Refused("Os presentes deste pedido já foram dados.")
        if "preparing" in states or "sending" in states or "deleting" in states:
            raise Refused("Ainda estou trabalhando numa das redes. Espere terminar.")
        if sha and (d.get("doubt") or "unknown" in states or any(c["posts"] for c in d["channels"].values())):
            raise Refused("Só dá pra devolver enquanto nada saiu. Fale com quem cuida do sabiá.")
        if "sent" in states:
            raise Refused("Apague antes o que este pedido publicou.")
        d["cancelled"] = {"by": "payer" if sha else "keeper", "at": int(time.time())}
        d["out"] = [{"to": d["from"], "value": d["value"], "at": 0, "hash": "", "done": False}]
        return d
    state.change(_order(pid), change)
    deliver(pid, alone=bool(sha))


def deliver(pid: str, alone: bool = False) -> None:
    """Manda o que este pedido deve e ainda não chegou, e risca o que já chegou. alone = quem pagou
    está pegando o dinheiro de volta sozinho: conta no limite do dia dessa pessoa.

    Nada aqui roda sozinho: só quando alguém pede (give, refund). Um envio que ficou esperando (o
    limite do dia, o dimdim fora do ar) sai na próxima vez que a pessoa tocar em "Tentar de novo"."""
    doc = state.read(_order(pid)) or {"out": []}
    if doc["out"] and doc["account"] != coin.account():
        raise Refused(OLD_ACCOUNT)
    back = bool(doc.get("cancelled"))     # é a devolução: quem espera não lê sobre presente
    for i, slot in enumerate(doc["out"]):
        if slot["done"]:
            continue
        nonce = coin.once(f"{pid}:{i}")
        try:
            if coin.spent(nonce):
                _slot(pid, i, done=True)
            elif time.time() - slot["at"] > RESEND and _reserve(pid, i, slot["at"]):
                today = time.strftime("%Y-%m-%d", time.gmtime())
                # anota QUAIS, não quantas vezes: insistir na mesma, porque o dimdim recusou, não gasta outra
                if alone and pid not in state.change(f"refunds/{today}/{slot['to'][2:]}", lambda d:
                                                     None if len(d or {}) >= MAX_REFUNDS else {**(d or {}), pid: 1}):
                    _slot(pid, i, at=0)
                    raise Refused(f"A devolução está anotada, mas são até {MAX_REFUNDS} por dia pra cada pessoa. "
                                  "Peça de novo amanhã, ou fale com quem cuida do sabiá.", 429)
                # Os outros envios do pedido que ainda não chegaram, lidos DEPOIS de ficar com a vez deste:
                # outro toque (outra aba, outro aparelho) pode ter mandado um desde que este começou, e de
                # dois toques que se cruzam pelo menos um vê a vez do outro. ahead = já têm quem os mande;
                # later = ainda vão ser feitos. Qual deles já saiu da conta, quem diz é a rede (coin._spare).
                rest = [(coin.once(f"{pid}:{j}"), int(s["value"]), bool(s["at"] or s.get("hash")))
                        for j, s in enumerate((state.read(_order(pid)) or doc)["out"]) if j != i and not s["done"]]
                tx = coin.send(slot["to"], int(slot["value"]), nonce, later=[(n, v) for n, v, gone in rest if not gone],
                               ahead=[(n, v) for n, v, gone in rest if gone], back=back)
                _slot(pid, i, hash=tx)
        except coin.Trouble as exc:
            if exc.sure:              # recusa clara: não precisa esperar pra tentar de novo
                _slot(pid, i, at=0)
            raise Refused(str(exc)) from exc


def _reserve(pid: str, i: int, was: int) -> bool:
    """Fica com a vez de mandar o envio i, se ninguém mexeu nele desde was."""
    mark, mine = secrets.token_hex(6), [False]

    def change(d):
        slot = d["out"][i]
        mine[0] = slot.get("mark") == mark    # a gravação tinha dado certo; só a resposta se perdeu
        if mine[0] or slot["done"] or slot["at"] != was:
            return None
        mine[0] = True
        slot.update(at=int(time.time()), mark=mark)
        return d
    _edit(pid, change)
    return mine[0]


def _slot(pid: str, i: int, **info) -> None:
    """Anota o que se sabe de um envio."""
    def change(d):
        d["out"][i].update(info)
        return d
    _edit(pid, change)


# ── o que a página vê ────────────────────────────────────────────────────────────────────────
def _went(slot: dict) -> str:
    """Em que pé está um envio. waiting = ainda não saiu (o dimdim recusou, ou ninguém pediu)."""
    return "done" if slot["done"] else "sent" if slot["at"] else "waiting"


def view(secret: str) -> dict:
    """O pedido inteiro, do jeito que a página mostra. Nunca traz o segredo de volta."""
    trouble = ""
    try:
        pid, doc = find(secret)
    except coin.Trouble as exc:
        pid, doc, trouble = "", None, str(exc)
    tag = code(secret)
    message = f"Anúncio {pretty(tag)}"
    price = coin.text(coin.units(coin.setting("price")))
    out = {
        "code": pretty(tag), "message": message, "price": price, "account": coin.account(),
        "pay": f"{coin.setting('app')}/#/pay?to={coin.account()}&amount={price}&msg={quote(message, safe='')}",
        "paid": doc is not None, "trouble": trouble, "channels": {}, "returned": None, "refundable": False,
        "gifts": {"each": coin.text(coin.units(coin.setting("gift_each"))),
                  "people": coin.setting("gift_people"), "open": False, "why": "", "to": [], "until": None,
                  "total": coin.text(coin.units(coin.setting("gift_each")) * coin.setting("gift_people"))},
        "extras": _extras(pid, tag, _sha(secret)),
        "now": int(time.time()), "until": None, "over": False,
    }
    if doc is None:
        return out
    doc = _catch_up(pid, doc)
    sending = [{"address": coin.checksum(s["to"]), "value": coin.text(int(s["value"])), "hash": s["hash"],
                "st": _went(s)} for s in doc["out"]]
    states = {ch: _st(c) for ch, c in doc["channels"].items()}
    out["price"] = coin.text(int(doc["value"]))
    out["from"] = coin.checksum(doc["from"])
    posts, tries = _limits(doc)
    out.update(until=doc.get("until"), over=_over(doc))
    out["channels"] = {ch: {"st": states[ch], "url": c.get("url", ""), "iri": c.get("iri", ""),
                            "why": c.get("why", ""), "left": max(posts - c["posts"], 0),
                            "again": c["posts"] < posts and c["tries"] < tries and not out["over"]}
                       for ch, c in doc["channels"].items()}
    if doc.get("cancelled"):
        out["returned"] = sending[0]
    else:
        why = _why_no_gifts(doc) or ("O prazo pra dar os presentes acabou." if _gifts_over(doc) else "")
        out["gifts"].update(each=coin.text(int(doc["gift_each"])), people=doc["gift_people"],
                            total=coin.text(int(doc["gift_each"]) * doc["gift_people"]),
                            open=not why, why=why, to=sending, until=_gift_until(doc))
        out["refundable"] = not doc["out"] and not doc.get("doubt") and all(
            st in ("free", "failed") and not doc["channels"][ch]["posts"] for ch, st in states.items())
    return out


def _catch_up(pid: str, doc: dict) -> dict:
    """O pedido, com os envios que já chegaram riscados. A rede fora do ar não atrapalha a página."""
    if all(slot["done"] for slot in doc["out"]):
        return doc
    try:
        for i, slot in enumerate(doc["out"]):
            if not slot["done"] and coin.spent(coin.once(f"{pid}:{i}")):
                _slot(pid, i, done=True)
    except coin.Trouble:
        return doc
    return state.read(_order(pid)) or doc


def _extras(pid: str, tag: str, sha: str) -> List[dict]:
    """Outros pagamentos com o mesmo código: valor errado, ou pago duas vezes. Dá pra devolver."""
    got = []
    try:
        seen = coin.payments(max_age=60)
    except coin.Trouble:
        seen = coin.payments()
    for other, p in _coded(tag, seen):
        if other == pid:
            continue
        doc = state.read(_order(other))
        if doc and doc["owner"] != sha:
            continue
        doc = doc and _catch_up(other, doc)
        got.append({"payment": other, "value": coin.text(int(p["value"])),
                    "st": _went(doc["out"][0]) if doc and doc["out"] else "waiting"})
    return got


def listing(q: str = "", limit: int = 60) -> List[dict]:
    """Os pagamentos mais recentes e o que virou cada um, pra quem cuida do sabiá. q procura em todos:
    um pedaço do nome, do endereço, da mensagem ou do próprio pagamento.

    returned diz em que pé está a devolução: "" (não foi devolvido), waiting, sent ou done."""
    got = []
    recent = sorted(coin.payments(max_age=3).items(), key=lambda x: (x[1]["block"], x[0]), reverse=True)
    try:
        names = {a: m["name"] for m in coin.members() for a in (m["address"], *m["wallets"])}
    except coin.Trouble:
        names = {}
    if q:
        recent = [(pid, p) for pid, p in recent
                  if _seen_as(q) in _seen_as(f"0x{pid} {p['from']} {names.get(p['from'], '')} {p['text']}")]
    for pid, p in recent[:limit]:
        doc = state.read(_order(pid))
        if doc and doc.get("cancelled"):
            doc = _catch_up(pid, doc)        # a devolução pode ter chegado sem ninguém abrir o pedido
        got.append({"payment": pid, "from": coin.checksum(p["from"]), "name": names.get(p["from"], ""),
                    "value": coin.text(int(p["value"])), "text": p["text"], "order": bool(doc and doc["owner"]),
                    "returned": _went(doc["out"][0]) if doc and doc.get("cancelled") else "",
                    "channels": {ch: _st(c) for ch, c in doc["channels"].items()} if doc else {},
                    "until": doc.get("until") if doc else None, "gift_until": _gift_until(doc) if doc else None,
                    "gifts": 0 if not doc or doc.get("cancelled") else len(doc["out"])})
    return got


def release(pid: str, channel: str) -> None:
    """Quem cuida do sabiá devolve a vez de uma rede (travou, ou merece mais uma chance)."""
    def change(d):
        c = d["channels"].get(channel)
        if not c or _st(c) in ("preparing", "sending"):
            raise Refused("Ainda estou trabalhando nesta rede. Espere terminar.")
        if _st(c) == "unknown":
            d["doubt"] = True         # pode estar no ar: publicar de novo dá, pegar o dinheiro de volta não
        c.update(st="failed", mark="", at=int(time.time()), why="", tries=0, posts=min(c["posts"], _limits(d)[0] - 1))
        return d
    _edit(pid, change)
