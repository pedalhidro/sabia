"""Hidroreais, a moeda do dimdim, vistos pelo sabiá: achar os pagamentos que chegaram na conta
dele e mandar moedas dela (presentes e devoluções).

A conta do sabiá é uma carteira simples; a chave (SABIA_WALLET_KEY) só assina. Quem entrega a
transferência na rede e paga o gás é o dimdim (POST /relay/transfer), então a conta não precisa
de xDAI. Cada transferência usa um número que só vale uma vez (o nonce do EIP-3009): a própria
moeda recusa a repetição, e por isso repetir um envio é sempre seguro.

O recado de um pagamento vem do contrato Memos do dimdim, que anota QUEM chamou: ninguém
consegue escrever um recado em nome de outra conta.
"""
from __future__ import annotations

import functools
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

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


def domain() -> bytes:
    """O separador de domínio (EIP-712) que a moeda certa, na rede certa, tem que ter."""
    kind = b"EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
    return keccak(keccak(kind) + keccak(NAME.encode()) + keccak(VERSION.encode())
                  + _word(setting("chain")) + _word(setting("token")))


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
    except Trouble as exc:
        raise Closed(f"Não dá pra receber pagamentos agora. {exc}") from exc
    _checked = time.monotonic()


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


def signed(to: str, value: int, nonce: bytes, until: int) -> dict:
    """A autorização de transferência (EIP-3009) assinada pela conta do sabiá."""
    kind = (b"TransferWithAuthorization(address from,address to,uint256 value,"
            b"uint256 validAfter,uint256 validBefore,bytes32 nonce)")
    words = keccak(kind) + _word(account()) + _word(to) + _word(value) + _word(0) + _word(until) + nonce
    seal = _wallet(Config.SABIA_WALLET_KEY)[0].sign_recoverable(
        keccak(b"\x19\x01" + domain() + keccak(words)), hasher=None)
    return {"from": account(), "to": checksum(to), "value": str(value), "validAfter": "0",
            "validBefore": str(until), "nonce": "0x" + nonce.hex(),
            "signature": "0x" + (seal[:64] + bytes([27 + seal[64]])).hex()}


def send(to: str, value: int, nonce: bytes) -> str:
    """Manda moedas da conta do sabiá, pelo dimdim. Devolve a transação; não espera ela entrar."""
    if balance() < value:
        raise Trouble("A conta do sabiá está sem moedas pra isso agora. Fale com quem cuida dele.", sure=True)
    try:
        answer = _json(setting("api") + "/relay/transfer",
                       signed(to, value, nonce, int(time.time()) + 1800), timeout=30)
    except Trouble as exc:
        raise Trouble("O dimdim não respondeu a tempo. Espere uns 2 minutos e tente de novo.") from exc
    if isinstance(answer, dict) and answer.get("hash"):
        return answer["hash"]
    why = str(answer.get("error") if isinstance(answer, dict) else answer)[:200]
    log.error("o dimdim recusou um envio: %s", why)
    if "daily limit" in why:              # outros "limit" são do nó dele, e passam num instante
        raise Trouble("O dimdim já fez todos os envios de hoje pro sabiá. Tente de novo amanhã.", sure=True)
    raise Trouble("O dimdim não aceitou o envio agora. Tente mais tarde ou fale com quem cuida do sabiá.", sure=True)
