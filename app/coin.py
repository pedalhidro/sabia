"""Hidroreais, a moeda do dimdim, vistos pelo sabiá: achar os pagamentos que chegaram na conta
dele e mandar moedas dela (presentes e devoluções).

A conta do sabiá é uma carteira simples; a chave (SABIA_WALLET_KEY) só assina. Quem entrega a
transferência na rede e paga o gás é o dimdim (POST /relay/transfer), então a conta não precisa
de xDAI. Cada transferência usa um número que só vale uma vez (o nonce do EIP-3009): a própria
moeda recusa a repetição, e por isso repetir um envio é sempre seguro.

O recado de um pagamento vem do contrato Memos do dimdim, que anota QUEM chamou: ninguém
consegue escrever um recado em nome de outra conta.

Quando a conta não tem o bastante pro que deve, o sabiá CRIA o que falta (_top_up): assina um
pedido ao contrato SelfMinter ("minter" em hidroreais.json), que o dimdim entrega (POST
/relay/mint). O banco da moeda é quem diz quanto a conta pode criar por dia. Sem "minter", os
envios dependem só do saldo.
"""
from __future__ import annotations

import functools
import json
import logging
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Sequence, Tuple

import state
from config import Config

log = logging.getLogger("coin")

COIN = 10 ** 18
NAME, VERSION = "Hidroreais", "1"
CONFIRM = 3             # blocos (5 s cada) por cima antes de acreditar num pagamento
SPAN = 9000             # blocos por pergunta: o nó reserva só lê 10 mil por vez
OVERLAP = 8000          # blocos (11 h) relidos a cada olhada: um nó às vezes responde "nada" sem avisar
ALONE = 50_000          # …e 3 dias, enquanto só um nó responde: ele pode ficar minutos dizendo "nada"
MIN_VALUE = COIN        # menos de 1 hidroreal é poeira e nem entra na lista
SAVE_EVERY = 10_000     # blocos (umas 14 h) sem pagamento novo antes de gravar até onde já olhou
LATE = 20               # blocos (100 s) atrás dos outros: daí pra trás um nó não conta
MINT_NAME = "SelfMinter"
MINT_LIFE = 600         # segundos que vale um pedido de criar moedas
MINT_GRACE = 60         # …e mais estes, pelo relógio da rede, antes de dar o pedido por vencido
MINT_WAIT = 20          # segundos esperando as moedas criadas aparecerem na conta
MINT_STEP = 2           # …olhando a cada tantos


class Trouble(Exception):
    """A rede da moeda ou o dimdim não colaboraram. sure = a recusa foi clara (nada saiu)."""

    def __init__(self, message: str, sure: bool = False):
        super().__init__(message)
        self.sure = sure


class Closed(Exception):
    """Do jeito que está configurado, não dá pra cobrar. O texto diz o que falta."""


def keccak(data: bytes) -> bytes:
    from Crypto.Hash import keccak as k
    return k.new(digest_bits=256, data=data).digest()


def _topic(signature: str) -> str:
    return "0x" + keccak(signature.encode()).hex()


# ── configuração ─────────────────────────────────────────────────────────────────────────────
def setting(name: str):
    return Config.HIDRO.get(name)


def minter() -> str:
    """O contrato por onde o sabiá cria as moedas que faltam. "" = não cria: vale o saldo."""
    got = setting("minter")
    return "" if got is None else str(got)


def units(amount) -> int:
    """"50" → 50 × 10^18. Texto de propósito no arquivo: nada de ponto flutuante com dinheiro."""
    value = Decimal(str(amount)) * COIN
    if not value.is_finite() or value != int(value):
        raise ValueError(f"valor inválido: {amount!r}")
    return int(value)


def text(value: int) -> str:
    """50 × 10^18 → "50" (e "12,5", com vírgula)."""
    return f"{(Decimal(value) / COIN).normalize():f}".replace(".", ",")


def problem() -> str:
    """O que impede de cobrar, só pela configuração (sem rede). "" = nada."""
    if not Config.SABIA_WALLET_KEY:
        return "falta a carteira do sabiá (SABIA_WALLET_KEY)"
    if not state.durable():
        return "falta o lugar privado dos pedidos (STATE_BUCKET)"
    if Config.STATE_BUCKET and Config.STATE_BUCKET == Config.GCS_BUCKET:
        return "STATE_BUCKET não pode ser o bucket das imagens, que é público"
    try:
        account()
    except ValueError:
        return "a carteira do sabiá (SABIA_WALLET_KEY) está malformada"
    for name in ("token", "memos"):
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(setting(name))):
            return f"{name} não é um endereço em hidroreais.json"
    if minter() and not re.fullmatch(r"0x[0-9a-fA-F]{40}", minter()):
        return "minter não é um endereço em hidroreais.json"
    for name in ("chain", "start_block", "gift_people"):
        if type(setting(name)) is not int or setting(name) < 0:
            return f"{name} não é um número em hidroreais.json"
    try:
        if units(setting("price")) < MIN_VALUE or units(setting("gift_each")) < 0:
            return "price ou gift_each fora do lugar em hidroreais.json"
    except (InvalidOperation, ValueError, TypeError):
        return "price ou gift_each não é um valor em hidroreais.json"
    if not (isinstance(setting("rpc"), list) and setting("rpc")):
        return "falta rpc em hidroreais.json"
    if not str(setting("app")).startswith("http") or not str(setting("api")).startswith("http"):
        return "falta app ou api em hidroreais.json"
    if setting("chain") == 100 and Config.DRY_RUN:
        return "DRY_RUN não combina com a moeda de verdade"
    return ""


@functools.lru_cache(maxsize=2)
def _wallet(key: str):
    from coincurve import PrivateKey
    raw = key.strip().removeprefix("0x")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", raw):
        raise ValueError("chave malformada")
    wallet = PrivateKey(bytes.fromhex(raw))
    return wallet, checksum("0x" + keccak(wallet.public_key.format(compressed=False)[1:])[-20:].hex())


def checksum(address: str) -> str:
    """O endereço com as maiúsculas de conferência (EIP-55), como o dimdim mostra."""
    low = address.lower().removeprefix("0x")
    seal = keccak(low.encode()).hex()
    return "0x" + "".join(c.upper() if int(seal[i], 16) > 7 else c for i, c in enumerate(low))


def account() -> str:
    return _wallet(Config.SABIA_WALLET_KEY)[1]


def derive(purpose: str) -> bytes:
    """Um segredo por assunto, tirado da chave da carteira (menos um segredo pra guardar)."""
    return keccak(b"sabia:" + purpose.encode() + b":" + _wallet(Config.SABIA_WALLET_KEY)[0].secret)


# ── conversar com a rede e com o dimdim ──────────────────────────────────────────────────────
def _json(url: str, body=None, timeout: float = 12):
    req = urllib.request.Request(
        url, data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "sabia-ph-composer/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            return json.load(exc)          # o motivo vem no corpo de um 4xx
        except ValueError:
            raise Trouble(f"respondeu HTTP {exc.code}") from exc
    except (OSError, ValueError) as exc:   # fora do ar, demorou, ou não veio JSON
        raise Trouble("não respondeu") from exc


_slow: Dict[str, float] = {}   # nó que não respondeu → até quando fica por último
SILENT = "A rede da moeda não respondeu. Tente de novo em instantes."


def rpc(method: str, *params):
    """Pergunta ao primeiro nó que souber responder."""
    return _ask(setting("rpc"), method, *params)


def _ask(nodes: List[str], method: str, *params):
    now = time.monotonic()
    said, refused = "", False
    for url in sorted(nodes, key=lambda u: _slow.get(u, 0) > now):
        try:
            answer = _json(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)})
        except Trouble as exc:
            _slow[url] = now + 60
            said = str(exc)
            continue
        if isinstance(answer, dict) and answer.get("result") is not None:
            return answer["result"]
        said, refused = str(answer.get("error") if isinstance(answer, dict) else answer)[:200], True
    log.warning("%s: nenhum nó respondeu (%s)", method, said)
    raise Trouble(SILENT, sure=refused)


def _awake() -> Tuple[int, List[str]]:
    """(último bloco da rede, nós em dia com ela). Um nó que parou responde "nada", sem avisar, sobre os
    blocos que não tem: não diz até onde a rede foi, nem que não houve pagamento."""
    heads, now = {}, time.monotonic()
    for url in sorted(setting("rpc"), key=lambda u: _slow.get(u, 0) > now):
        if not heads or _slow.get(url, 0) <= now:
            try:
                heads[url] = int(_ask([url], "eth_blockNumber"), 16)
            except Trouble:
                pass
    if not heads:
        raise Trouble(SILENT)
    top = max(heads.values())
    _slow.update({url: now + 60 for url, head in heads.items() if head < top - LATE})
    return top, [url for url, head in heads.items() if head >= top - LATE]


def _entries(nodes: List[str], where: dict) -> Tuple[List[dict], int]:
    """Os registros de uma faixa de blocos, juntando o que CADA nó diz, e quantos nós responderam.
    Junta por transação, não por registro: dois nós podem dar posições diferentes pra mesma, e
    somar as duas inventaria um pagamento."""
    got: Dict[str, List[dict]] = {}
    heard, trouble, now = 0, None, time.monotonic()
    for url in sorted(nodes, key=lambda u: _slow.get(u, 0) > now):
        if heard and _slow.get(url, 0) > now:
            continue                       # travou há pouco: ninguém precisa esperar por ele de novo
        mine: Dict[str, List[dict]] = {}
        try:
            for entry in _ask([url], "eth_getLogs", where):
                mine.setdefault(entry["transactionHash"], []).append(entry)
        except Trouble as exc:
            trouble = trouble if trouble and trouble.sure else exc
            continue
        heard += 1
        got.update({tx: found for tx, found in mine.items() if len(found) > len(got.get(tx, []))})
    if not heard:
        raise trouble
    return [entry for found in got.values() for entry in found], heard


def _dimdim(path: str):
    try:
        return _json(setting("api") + path)
    except Trouble as exc:
        raise Trouble("O dimdim não respondeu. Tente de novo em instantes.") from exc


def _word(value) -> bytes:
    """Um campo de 32 bytes, do jeito dos contratos."""
    if isinstance(value, int):
        return value.to_bytes(32, "big")
    return bytes.fromhex(value.removeprefix("0x")).rjust(32, b"\0")


def _call(to: str, function: str, *args) -> bytes:
    data = keccak(function.encode())[:4] + b"".join(_word(a) for a in args)
    return bytes.fromhex(rpc("eth_call", {"to": to, "data": "0x" + data.hex()}, "latest").removeprefix("0x"))


def _read(node: str, tag: str, to: str, function: str, *args) -> int:
    """A mesma pergunta, mas a UM nó e num bloco certo: várias respostas assim formam um retrato só."""
    data = keccak(function.encode())[:4] + b"".join(_word(a) for a in args)
    return int(_ask([node], "eth_call", {"to": to, "data": "0x" + data.hex()}, tag).removeprefix("0x") or "0", 16)


DOMAIN = b"EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"


def domain() -> bytes:
    """O separador de domínio (EIP-712) que a moeda certa, na rede certa, tem que ter."""
    return keccak(keccak(DOMAIN) + keccak(NAME.encode()) + keccak(VERSION.encode())
                  + _word(setting("chain")) + _word(setting("token")))


def mint_domain(where: str = "", chain: Optional[int] = None) -> bytes:
    """O separador de domínio do contrato que cria moedas (SelfMinter, versão 1)."""
    return keccak(keccak(DOMAIN) + keccak(MINT_NAME.encode()) + keccak(b"1")
                  + _word(setting("chain") if chain is None else chain) + _word(where or minter()))


_checked = 0.0


def check() -> None:
    """Dá pra cobrar AGORA? Confere na rede e no dimdim; levanta Closed com o motivo.

    O separador de domínio prova de uma vez o endereço, a rede, o nome e a versão da moeda. O
    dimdim tem que ser o da mesma rede, e a conta do sabiá tem que estar nele: sem isso ele não
    entrega as moedas dela, e receber sem poder devolver não vale."""
    global _checked, _people
    missing = problem()
    if missing:
        raise Closed(f"Publicar está fechado: {missing}.")
    if _checked and time.monotonic() - _checked < 600:
        return
    try:
        if _call(setting("token"), "DOMAIN_SEPARATOR()") != domain():
            raise Closed("Publicar está fechado: a moeda configurada não confere com a da rede.")
        if int(rpc("eth_blockNumber"), 16) < setting("start_block"):
            raise Closed("Publicar está fechado: start_block está depois do último bloco da rede.")
        if int.from_bytes(_call(setting("memos"), "MAX_LENGTH()"), "big") < 40:
            raise Closed("Publicar está fechado: o contrato de recados não é o configurado.")
        about = _dimdim("/config")
        if not isinstance(about, dict) or about.get("chainId") != setting("chain"):
            raise Closed("Publicar está fechado: o dimdim configurado (api) é de outra rede.")
        if str(about.get("token") or setting("token")).lower() != setting("token").lower():
            raise Closed("Publicar está fechado: a moeda configurada não é a que o dimdim usa.")
        _people = (0.0, [])                # a lista de agora: podem ter acabado de cadastrar
        if not member(account()):
            raise Closed("Publicar está fechado: a conta do sabiá ainda não está no dimdim.")
        if minter():
            _check_minter(about)
    except Trouble as exc:
        raise Closed(f"Não dá pra receber pagamentos agora. {exc}") from exc
    _checked = time.monotonic()


def _check_minter(about: dict) -> None:
    """Os presentes custam mais que o pagamento: sem poder criar a diferença, receber seria ficar
    devendo. O dimdim tem que entregar pelo mesmo contrato, que tem que ser desta moeda e desta rede,
    e o banco tem que ter dado um limite à conta do sabiá."""
    if str(about.get("selfMinter") or "").lower() != minter().lower():
        raise Closed("Publicar está fechado: o dimdim configurado não cria moedas pelo contrato de hidroreais.json (minter).")
    if _call(minter(), "token()")[-20:] != _word(setting("token"))[-20:]:
        raise Closed("Publicar está fechado: o contrato que cria moedas (minter) não é o desta moeda.")
    if _call(minter(), "DOMAIN_SEPARATOR()") != mint_domain():
        raise Closed("Publicar está fechado: o contrato que cria moedas (minter) não confere com o da rede.")
    if not int.from_bytes(_call(minter(), "limitOf(address)", account()), "big"):
        raise Closed("Publicar está fechado: o banco ainda não deu à conta do sabiá um limite pra criar as moedas dos presentes.")


def mintable() -> Optional[str]:
    """Quanto o sabiá ainda pode criar hoje, como texto. None = não há por onde criar."""
    if not minter():
        return None
    return text(int.from_bytes(_call(minter(), "leftToday(address)", account()), "big"))


# ── pessoas ──────────────────────────────────────────────────────────────────────────────────
_people: tuple = (0.0, [])


def members() -> List[dict]:
    """Quem está no dimdim: [{address, name, wallets}], relido a cada minuto."""
    global _people
    if time.monotonic() - _people[0] > 60 or not _people[1]:
        got = _dimdim("/directory")
        if not isinstance(got, list):
            raise Trouble("O dimdim não mostrou a lista de pessoas. Tente de novo em instantes.")
        _people = (time.monotonic(), [
            {"address": m["address"].lower(), "name": m.get("name") or "",
             "wallets": [w.lower() for w in m.get("wallets") or []]} for m in got])
    return _people[1]


def member(address: str) -> Optional[dict]:
    """A pessoa dona deste endereço (a conta dela ou uma carteira ligada a ela), ou None."""
    low = address.lower()
    return next((m for m in members() if low == m["address"] or low in m["wallets"]), None)


# ── pagamentos que chegaram ──────────────────────────────────────────────────────────────────
TRANSFER = _topic("Transfer(address,address,uint256)")
MEMO = _topic("Memo(address,address,string)")

_seen: Optional[dict] = None    # {"next": bloco, "last": bloco, "payments": {id: pagamento}}
_saved = 0                      # até onde o estado gravado já sabe
_looked = float("-inf")         # quando olhou a rede por último
_failed = float("-inf")         # …e quando ela não respondeu
_seen_lock = threading.Lock()


def _key() -> str:
    return f"payments/{setting('chain')}/{account().lower()}"


def payments(max_age: float = float("inf")) -> Dict[str, dict]:
    """{id: {from, value, text, block}} do que já chegou na conta do sabiá, olhando a rede antes se
    a última olhada tem mais que max_age segundos. O id é "<transação>-<n>", n contando só os
    pagamentos pro sabiá dentro dela: não muda nem se a rede trocar o bloco em que ela entrou."""
    global _seen, _saved, _looked, _failed
    with _seen_lock:
        if _seen is None:
            _seen = state.read(_key()) or {"next": setting("start_block"), "payments": {}}
            _saved = _seen["next"]
        if time.monotonic() - _looked > max_age:
            if time.monotonic() - _failed < 10:   # quem esperava a vez não espera tudo de novo
                raise Trouble(SILENT)
            try:
                new = _look(_seen)
            except Trouble:
                _failed = time.monotonic()
                raise
            _looked = time.monotonic()
            if new or _seen["next"] - _saved > SAVE_EVERY:
                _save(_seen)
        return dict(_seen["payments"])


def _save(seen: dict) -> None:
    """Grava até onde olhou, pra próxima instância não começar do zero. Falhar aqui não perde
    nada: ela só relê mais blocos."""
    global _saved

    def merge(doc):
        doc = doc or {"next": 0, "payments": {}}
        return {"next": max(doc["next"], seen["next"]), "payments": {**doc["payments"], **seen["payments"]}}

    try:
        state.change(_key(), merge)
        _saved = seen["next"]
    except state.Unavailable as exc:
        log.warning("lista de pagamentos não gravada: %s", exc)


def _look(seen: dict) -> bool:
    """Lê os blocos novos e acrescenta os pagamentos em seen. Diz se achou algum.

    Depois de seen["next"] ninguém volta muito atrás, e um pagamento que ficasse lá estaria perdido.
    Por isso um bloco só conta como lido quando DOIS nós o mostraram, ou um só em duas olhadas."""
    top, nodes = _awake()
    head = top - CONFIRM
    start = seen.pop("cut", 0) or max(seen["next"] - OVERLAP, setting("start_block"))
    span, until, found = SPAN, time.monotonic() + 25, False
    before = seen.get("last", 0)            # até onde a olhada anterior chegou
    while start <= head and time.monotonic() < until:
        end = min(start + span - 1, head)
        try:
            entries, heard = _entries(nodes, {
                "address": setting("token"), "fromBlock": hex(start), "toBlock": hex(end),
                "topics": [TRANSFER, None, "0x" + _word(account()).hex()]})
        except Trouble as exc:
            if not exc.sure or span <= 1000:
                raise
            span //= 2
            continue
        count: Dict[str, int] = {}
        for entry in sorted(entries, key=lambda e: (int(e["blockNumber"], 16), int(e["logIndex"], 16))):
            tx = entry["transactionHash"]
            n = count[tx] = count.get(tx, -1) + 1
            pid = f"{tx[2:]}-{n}"
            if pid not in seen["payments"] and int(entry["data"], 16) >= MIN_VALUE:
                seen["payments"][pid] = _payment(entry, n)
                found = True
        read = end + 1 if heard > 1 else min(end + 1, before, head - ALONE)
        if start <= max(seen["next"], setting("start_block")) < read:   # ele pode ter subido no arquivo
            seen["next"] = read
        start = seen["last"] = end + 1
    if start <= head:
        seen["cut"] = start                 # faltou tempo (nós lentos): a próxima olhada continua daqui
    return found


def _payment(entry: dict, n: int) -> dict:
    """O n-ésimo pagamento de uma transação e o recado que veio com ele: o último recado de quem
    pagou pro sabiá antes da transferência (é a ordem em que o dimdim manda)."""
    payer, me = entry["topics"][1], entry["topics"][2]
    said = ""
    logs = rpc("eth_getTransactionReceipt", entry["transactionHash"])["logs"]
    for e in sorted(logs, key=lambda e: int(e["logIndex"], 16)):
        topics, where = [t.lower() for t in e["topics"]], e["address"].lower()
        if where == setting("memos").lower() and topics == [MEMO, payer.lower(), me.lower()]:
            raw = bytes.fromhex(e["data"][2:])
            size = int.from_bytes(raw[32:64], "big")
            said = raw[64:64 + size].decode("utf-8", "replace")
        if where == setting("token").lower() and topics[:1] == [TRANSFER] and topics[-1] == me.lower():
            if n == 0:
                break
            n, said = n - 1, ""        # os recados até aqui eram dos pagamentos anteriores
    return {"from": "0x" + payer[-40:].lower(), "value": str(int(entry["data"], 16)),
            "text": said[:300], "block": int(entry["blockNumber"], 16)}


# ── mandar moedas da conta do sabiá ──────────────────────────────────────────────────────────
def once(label: str) -> bytes:
    """O número de uso único de um envio. Mesmo rótulo = mesmo número = só sai uma vez."""
    return keccak(f"sabia:{setting('chain')}:{label}".encode())


def spent(nonce: bytes) -> bool:
    """O envio com este número já aconteceu?"""
    return _call(setting("token"), "authorizationState(address,bytes32)", account(), "0x" + nonce.hex())[-1] == 1


def balance() -> int:
    return int.from_bytes(_call(setting("token"), "balanceOf(address)", account()), "big")


def _seal(digest: bytes) -> str:
    """A assinatura da conta do sabiá: 65 bytes, r ‖ s ‖ v (27 ou 28)."""
    seal = _wallet(Config.SABIA_WALLET_KEY)[0].sign_recoverable(digest, hasher=None)
    return "0x" + (seal[:64] + bytes([27 + seal[64]])).hex()


def signed(to: str, value: int, nonce: bytes, until: int) -> dict:
    """A autorização de transferência (EIP-3009) assinada pela conta do sabiá."""
    kind = (b"TransferWithAuthorization(address from,address to,uint256 value,"
            b"uint256 validAfter,uint256 validBefore,bytes32 nonce)")
    words = keccak(kind) + _word(account()) + _word(to) + _word(value) + _word(0) + _word(until) + nonce
    return {"from": account(), "to": checksum(to), "value": str(value), "validAfter": "0",
            "validBefore": str(until), "nonce": "0x" + nonce.hex(),
            "signature": _seal(keccak(b"\x19\x01" + domain() + keccak(words)))}


BROKE = "A conta do sabiá está sem moedas pra isso agora. Fale com quem cuida dele."
# O que se diz a quem espera as moedas que o sabiá cria. Nada sai sozinho depois: quem manda de novo é a
# pessoa, quando volta. E quem pediu o dinheiro de volta não lê sobre presente (back).
TOMORROW = "O sabiá já deu todos os presentes que podia hoje. Este está anotado: volte amanhã e toque em Tentar de novo."
COMING = "As moedas deste presente estão a caminho. Volte em um minuto."
NOT_YET = "As moedas deste presente ainda não estão prontas. Volte em um minuto."
TOMORROW_BACK = "O sabiá não consegue devolver hoje. A devolução está anotada: volte amanhã e tente de novo."
COMING_BACK = "As moedas da devolução estão a caminho. Volte em um minuto."
NOT_YET_BACK = "As moedas da devolução ainda não estão prontas. Volte em um minuto."
_BACK = {TOMORROW: TOMORROW_BACK, COMING: COMING_BACK, NOT_YET: NOT_YET_BACK}
LATE_DIMDIM = "O dimdim não respondeu a tempo. Espere uns 2 minutos e tente de novo."
DAY_OVER = "O dimdim já fez todos os envios de hoje pro sabiá. Tente de novo amanhã."
NOT_NOW = "O dimdim não aceitou o envio agora. Tente mais tarde ou fale com quem cuida do sabiá."


def send(to: str, value: int, nonce: bytes, later: Sequence[Tuple[bytes, int]] = (),
         ahead: Sequence[Tuple[bytes, int]] = (), back: bool = False) -> str:
    """Manda moedas da conta do sabiá, pelo dimdim. Devolve a transação; não espera ela entrar.

    later e ahead = (número de uso único, valor) dos outros envios do mesmo pedido que ainda não
    chegaram. later: os que ainda vão ser feitos; se faltar, o que se cria é o que falta pro pedido
    inteiro, de uma vez. ahead: os que já têm quem os mande (entregues ao dimdim, ou na vez de outro
    toque) e podem não ter entrado na rede: o saldo ainda mostra moedas que já têm dono. Quem diz
    quais deles já saíram da conta é a rede, no mesmo bloco em que o saldo é lido (_spare): o que
    quem chama sabe pode estar velho. back = é uma devolução (muda só o que se diz a quem espera)."""
    if balance() < value or (minter() and ahead):
        _top_up(value, later, ahead, back)
    try:
        answer = _json(setting("api") + "/relay/transfer",
                       signed(to, value, nonce, int(time.time()) + 1800), timeout=30)
    except Trouble as exc:
        raise Trouble(LATE_DIMDIM) from exc
    if isinstance(answer, dict) and answer.get("hash"):
        return answer["hash"]
    why = str(answer.get("error") if isinstance(answer, dict) else answer)[:200]
    log.error("o dimdim recusou um envio: %s", why)
    if "daily limit" in why:              # outros "limit" são do nó dele, e passam num instante
        raise Trouble(DAY_OVER, sure=True)
    raise Trouble(NOT_NOW, sure=True)


# ── criar as moedas que faltam ───────────────────────────────────────────────────────────────
MINT = b"Mint(address account,uint256 amount,uint256 validBefore,bytes32 nonce)"
_nap = time.sleep      # os testes trocam, pra não esperar de verdade


def mint_digest(where: str, who: str, amount: int, until: int, nonce: bytes, chain: Optional[int] = None) -> bytes:
    """O que a conta assina pra criar moedas pra si mesma (EIP-712, contrato SelfMinter)."""
    words = keccak(MINT) + _word(who) + _word(amount) + _word(until) + nonce
    return keccak(b"\x19\x01" + mint_domain(where, chain) + keccak(words))


def _mint_key() -> str:
    """Um pedido de criar moedas por rede e por conta: o que foi assinado pra outra não chega nesta."""
    return f"mint/{setting('chain')}/{account().lower()[2:]}"


def _picture(node: str = "") -> Tuple[str, str, int]:
    """(nó, bloco, relógio da rede): tudo que _top_up lê vem deste nó, neste bloco. Perguntas soltas
    podem cair em nós diferentes, em blocos diferentes, e somar o que não se soma."""
    node = node or _awake()[1][0]
    block = _ask([node], "eth_getBlockByNumber", "latest", False)
    return node, block["number"], int(block["timestamp"], 16)


def _spare(node: str, tag: str, value: int, later: Sequence[Tuple[bytes, int]] = (),
           ahead: Sequence[Tuple[bytes, int]] = ()) -> Tuple[int, int]:
    """(o que a conta tem livre neste bloco, o que ela precisa ter pra este envio e pros later).

    Livre = o saldo menos o que já tem quem mande (ahead) e ainda vai sair. Dos dois grupos só conta
    o que a rede, NESTE bloco, diz que ainda não saiu: um envio que outro toque fez nesse meio tempo
    já não está no saldo, e contá-lo de novo como "falta" criaria moedas a mais."""
    def out(nonce: bytes) -> int:
        return _read(node, tag, setting("token"), "authorizationState(address,bytes32)", account(), "0x" + nonce.hex())

    have = _read(node, tag, setting("token"), "balanceOf(address)", account())
    return (have - sum(v for n, v in ahead if not out(n)),
            value + sum(v for n, v in later if not out(n)))


def _mint_answer(rec: dict, back: bool = False) -> str:
    """Entrega ao dimdim um pedido de criar moedas, tal como foi guardado. Devolve a transação.
    Nenhuma resposta apaga nem troca o pedido guardado: ele foi assinado, quem o viu pode entregá-lo
    ao contrato, e só a rede diz quando ele não vale mais."""
    body = {"account": rec["account"], "amount": rec["amount"], "validBefore": str(rec["validBefore"]),
            "nonce": rec["nonce"], "signature": rec["signature"]}
    try:
        answer = _json(setting("api") + "/relay/mint", body, timeout=30)
    except Trouble as exc:
        raise Trouble(LATE_DIMDIM) from exc
    if isinstance(answer, dict) and answer.get("hash"):
        return str(answer["hash"])
    why = str(answer.get("error") if isinstance(answer, dict) else answer)[:200]
    if "daily limit" in why:
        raise Trouble(DAY_OVER, sure=True)
    if "OverDailyLimit" in why:
        raise Trouble(_BACK[TOMORROW] if back else TOMORROW, sure=True)
    log.error("o dimdim recusou criar moedas: %s", why)
    raise Trouble(BROKE if "NotAllowed" in why else NOT_NOW, sure=True)


def _top_up(value: int, later: Sequence[Tuple[bytes, int]] = (), ahead: Sequence[Tuple[bytes, int]] = (),
            back: bool = False) -> None:
    """Deixa na conta o bastante pra um envio de value, criando o que falta pro pedido (later, ahead:
    ver send).

    Só existe UM pedido de criar moedas vivo por vez, guardado no estado privado ANTES de sair daqui.
    Um novo só é assinado quando a rede diz que o anterior já foi usado (três blocos atrás, e então as
    moedas dele já estão no saldo que se lê) ou venceu (pelo relógio dela, e então nunca vai criar
    nada). Por isso cinco toques juntos, cinco pedidos ou dois servidores nunca criam mais do que
    falta: todos entregam o mesmo pedido e esperam. O preço é tempo, não moedas.

    Cada volta é um retrato novo da rede (_picture). Quando o pedido guardado já foi usado e as
    moedas dele foram pra outro envio, espera aqui mesmo ele ficar três blocos fundo e assina o
    seguinte: quem dá presentes em dois toques seguidos não fica esperando por moedas que não vêm."""
    where = minter()
    if not where:
        raise Trouble(BROKE, sure=True)
    say = (lambda text: _BACK[text]) if back else (lambda text: text)
    me, key = account(), _mint_key()
    node, posted, waited = "", set(), 0
    while True:
        node, tag, clock = _picture(node)
        have, need = _spare(node, tag, value, later, ahead)
        if have >= value:
            return
        rec = state.read(key)
        used = lambda at: bool(_read(  # noqa: E731
            node, at, rec["minter"], "authorizationState(address,bytes32)", rec["account"], rec["nonce"]))
        # morto = não cria mais nada: usado três blocos atrás (um bloco trocado não o devolve), ou vencido
        dead = not rec or used(hex(max(int(tag, 16) - CONFIRM, 0))) or clock >= int(rec["validBefore"]) + MINT_GRACE
        landed = not dead and used(tag)     # entrou há pouco: as moedas dele já estão no saldo lido acima
        if dead:
            left = _read(node, tag, where, "leftToday(address)", me)
            if left < value - have:
                # sem limite nenhum não é "amanhã": o banco tirou, e só quem cuida resolve
                allowed = _read(node, tag, where, "limitOf(address)", me)
                raise Trouble(say(TOMORROW) if allowed else BROKE, sure=True)
            amount, nonce, until = min(need - have, left), secrets.token_bytes(32), clock + MINT_LIFE
            new = {"account": me, "minter": checksum(where), "nonce": "0x" + nonce.hex(), "amount": str(amount),
                   "validBefore": until, "signature": _seal(mint_digest(where, me, amount, until, nonce)),
                   "at": int(time.time()), "hash": ""}
            old = (rec or {}).get("nonce")
            # quem chegou junto e gravou primeiro fica: a assinatura só sai daqui depois de gravada
            there = state.change(key, lambda d: new if (d or {}).get("nonce") in (old, new["nonce"]) else None)
            rec = new if (there or {}).get("nonce") == new["nonce"] else None    # None: outro gravou; a próxima volta o lê
        elif landed or rec["nonce"] in posted:
            rec = None                      # nada pra entregar: só esperar
        elif clock >= int(rec["validBefore"]) or rec["minter"].lower() != where.lower():
            raise Trouble(say(COMING), sure=True)   # no último minuto, ou de um contrato que foi trocado
        if rec:
            mine = rec                      # o lambda abaixo roda já, mas rec muda na volta seguinte
            tx = _mint_answer(mine, back)
            posted.add(mine["nonce"])
            if tx != mine.get("hash"):
                state.change(key, lambda d: {**d, "hash": tx} if (d or {}).get("nonce") == mine["nonce"] else None)
            continue                        # entregue: olha de novo já, antes de esperar
        if waited >= MINT_WAIT:
            # a caminho = há um pedido entregue que ainda pode entrar; senão, falta só a rede andar
            raise Trouble(say(NOT_YET if landed else COMING), sure=True)
        _nap(MINT_STEP)
        waited += MINT_STEP
