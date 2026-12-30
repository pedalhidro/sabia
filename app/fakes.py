"""O sabiá inteiro sem gastar nada: a rede da moeda, o dimdim e as redes sociais, de MENTIRA.

É o mundo dos testes (test_orders.py) e serve pra ver a página funcionando no navegador, do
pagamento aos presentes, com os defeitos que se quiser:

    cd app && python fakes.py          →  http://127.0.0.1:8080

Pagar abre um dimdim de mentira; o anúncio "publicado" não sai daqui. A senha de quem cuida é
"senha-de-quem-cuida-do-sabia". Pra ensaiar um defeito:

    curl -d net=telegram -d how=timeout_after http://127.0.0.1:8080/__fake
        net: instagram, telegram, whapi, calendar · how: ok, refuse, timeout_before, timeout_after,
        500_after, refuse_after (Instagram: diz que recusou, e publicou), gone (só ao apagar, em
        telegram e calendar)
    curl -d relay=limit …   (o dimdim recusa os envios; também busy, timeout_before, timeout_after,
        error_after, slow (o envio só entra na rede no próximo bloco), ok)
    curl -d mint=cap …      (criar as moedas dos presentes: ok, off (o banco tirou o limite), cap (o
        limite do dia acabou), limit (o dimdim já fez os envios do dia), timeout_before,
        timeout_after, error_after e slow (as moedas só entram no próximo bloco))
    curl -d down=1 …        (a rede da moeda some; dimdim_down=1, o dimdim)
    curl -d mode=senha …    (livre, senha, pago) · curl -d slow=5 … (segundos por publicação)
"""
from __future__ import annotations

import io
import itertools
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
from pathlib import Path

APP = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix="sabia-fakes-"))
RULES = json.loads((APP / "hidroreais.json").read_text(encoding="utf-8"))
MINTER = "0x6666666666666666666666666666666666666666"   # o contrato que cria moedas, de mentira
RULES.update(mode="pago", start_block=1, minter=MINTER, rpc=["https://no.example", "https://outro.example"], app="https://dimdim.example",
             api="https://api.example")
(TMP / "hidroreais.json").write_text(json.dumps(RULES), encoding="utf-8")
KEY = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"   # chave pública de teste
SABIA = "0x70997970c51812dc3a010c7d01b50e0d17dc79c8"
ADMIN, BOT = "senha-de-quem-cuida-do-sabia", "senha-do-robo-do-telegram"

os.environ.update(
    GCS_BUCKET="", DRY_RUN="false", APP_PASSWORD="", ADMIN_PASSWORD=ADMIN, BOT_PASSWORD=BOT,
    SABIA_WALLET_KEY=KEY, STATE_DIR=str(TMP / "state"), STATE_BUCKET="",
    HIDROREAIS_FILE=str(TMP / "hidroreais.json"),
    IG_ACCESS_TOKEN="IGfake", IG_MANAGE_TOKEN="EAAfake", IG_USER_ID="me",
    DATA_TTL=str(TMP / "data.ttl"), LOCAL_UPLOAD_DIR=str(TMP / "uploads"),
    TELEGRAM_BOT_TOKEN="tg", TELEGRAM_CHAT_ID="@pedalhidro", WHAPI_TOKEN="wh", WHAPI_ANNOUNCE_GROUP="1@g.us",
    GCAL_CALENDAR_ID="agenda@example", ANTHROPIC_API_KEY="sk-fake",
    MASTODON_BASE_URL="", REDDIT_CLIENT_ID="", SMTP_HOST="",
)
sys.path.insert(0, str(APP))

import channels  # noqa: E402
import coin  # noqa: E402
import instagram  # noqa: E402
import tokens  # noqa: E402

COIN = coin.COIN
tokens.ENV_PATH = TMP / ".env"        # o token de mentira NUNCA vai pro .env de verdade
tokens.ENV_PATH.write_text("IG_ACCESS_TOKEN=IGfake\n", encoding="utf-8")


# ── a rede da moeda e o dimdim, de mentira ───────────────────────────────────────────────────
def person(n: int) -> str:
    return "0x" + f"{n:040x}"


ANA, BIA, CAU, DEO, EVA, FIA, GIL = (person(0xa0 + i) for i in range(7))
ANA_WALLET, STRANGER = person(0xbeef), person(0xdead)


class World:
    def __init__(self):
        self.lock = threading.RLock()
        self.head, self.logs, self.receipts, self.used = 1000, [], {}, set()
        self.coins = {SABIA: 0}
        self.members = [
            {"address": coin.checksum(SABIA), "name": "sabiá", "wallets": []},
            {"address": coin.checksum(ANA), "name": "Ana", "wallets": [coin.checksum(ANA_WALLET)]},
            *({"address": coin.checksum(a), "name": n, "wallets": []}
              for a, n in ((BIA, "Bia"), (CAU, "Cau"), (DEO, "Deo"), (EVA, "Eva"), (FIA, "Bia "), (GIL, None)))]
        self.down = self.dimdim_down = False
        self.relay = "ok"             # ok | limit | busy | timeout_before | timeout_after | error_after | slow
        self.relayed: list = []
        self.asked = self.looks = 0
        self.wrong_token = False
        self.about: dict = {}         # o que o dimdim diz de si além da rede certa
        self.hidden = 0               # blocos mais novos que o nó anuncia mas ainda não mostra
        self.quirk: dict = {}         # nó → o que ele faz com os registros antes de responder
        self.count = itertools.count(1)
        self.skew = 0.0               # quanto o relógio da rede está adiante do desta máquina
        self.moves: list = []         # (bloco, conta, quanto entrou ou saiu): o saldo num bloco passado
        self.used_at: dict = {}       # número de uso único → bloco em que foi usado
        self.mint = "ok"              # ok | off | cap | limit | timeout_before | timeout_after | error_after | slow
        self.mint_limit = 400 * COIN  # o que o banco deixa cada conta criar por dia
        self.minted: list = []        # (conta, quanto, número): as moedas criadas, na ordem
        self.mint_posts: list = []    # tudo que chegou em /relay/mint, aceito ou não
        self.mint_sent: dict = {}     # número → (corpo, transação) do que o dimdim aceitou
        self.mint_wait: list = []     # aceito, mas só entra na rede em land()
        self.mint_days: dict = {}     # dia → quanto a conta já criou nele
        self.lag: dict = {}           # nó → quantos blocos ele está atrás dos outros
        self.transfer_wait: list = [] # envios aceitos (relay = slow) que só entram na rede em land()
        self.dropped: list = []       # …e os que a moeda recusou ao entrar, por falta de saldo

    def clock(self) -> float:
        return time.time() + self.skew

    def ahead(self, seconds: float) -> None:
        """O tempo passa na rede: o relógio dela e um bloco a cada 5 s."""
        with self.lock:
            self.skew += seconds
            self.head += max(int(seconds // 5), 1)

    def at(self, tag, top=None) -> int:
        top = self.head if top is None else top
        return top if tag in ("latest", None) else min(int(tag, 16), top)

    def balance(self, who: str, block: int) -> int:
        return self.coins.get(who, 0) - sum(d for b, a, d in self.moves if a == who and b > block)

    def _today(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(self.clock()))

    def _left(self, who: str) -> int:
        if self.mint in ("off", "cap"):
            return 0
        return max(self.mint_limit - self.mint_days.get((self._today(), who), 0), 0)

    def _land(self, r: dict) -> bool:
        """O contrato cria as moedas, se o pedido ainda vale e cabe no dia."""
        who, amount, nonce = r["account"].lower(), int(r["amount"]), bytes.fromhex(r["nonce"][2:])
        if nonce in self.used_at or self.clock() >= int(r["validBefore"]) or amount > self._left(who):
            return False
        self.head += 1
        self.used_at[nonce] = self.head
        self.coins[who] = self.coins.get(who, 0) + amount
        self.moves.append((self.head, who, amount))
        self.mint_days[(self._today(), who)] = self.mint_days.get((self._today(), who), 0) + amount
        self.minted.append((who, amount, nonce))
        return True

    def land(self) -> int:
        """O próximo bloco: entra o que estava esperando (slow), ou o que alguém entregou por conta
        própria depois de o dimdim recusar (error_after)."""
        with self.lock:
            waiting, self.mint_wait = self.mint_wait, []
            landed = sum(self._land(r) for r in waiting)
            moving, self.transfer_wait = self.transfer_wait, []
            if moving:
                self.head += 1
            for nonce, a, b, value in moving:
                if self.coins.get(a, 0) < value:
                    self.used.discard(nonce)          # a moeda não deixa ficar negativo: este não entrou
                    self.dropped.append((b, value))
                    continue
                self.used_at[nonce] = self.head
                self.coins[a] -= value
                self.coins[b] = self.coins.get(b, 0) + value
                self.moves += [(self.head, a, -value), (self.head, b, value)]
                self.relayed.append((b, value))
            return landed

    def _mint(self, r):
        """O que o dimdim e o contrato SelfMinter fazem com um pedido de criar moedas."""
        from coincurve import PublicKey
        self.mint_posts.append(dict(r))
        if self.mint == "timeout_before":
            raise coin.Trouble("não respondeu")
        if self.mint == "limit":
            return {"error": "daily limit reached"}
        assert all(isinstance(r[k], str) for k in ("account", "amount", "validBefore", "nonce", "signature")), r
        nonce, seal, who = bytes.fromhex(r["nonce"][2:]), bytes.fromhex(r["signature"][2:]), r["account"].lower()
        body = tuple(sorted(r.items()))
        if nonce in self.mint_sent:
            return {"hash": self.mint_sent[nonce][1]} if self.mint_sent[nonce][0] == body \
                else {"error": "this nonce was already used for something else"}
        digest = coin.mint_digest(MINTER, who, int(r["amount"]), int(r["validBefore"]), nonce)
        signer = PublicKey.from_signature_and_message(seal[:64] + bytes([seal[64] - 27]), digest, hasher=None)
        if "0x" + coin.keccak(signer.format(compressed=False)[1:])[-20:].hex() != who:
            return {"error": "execution reverted: InvalidSignature"}
        if self.mint == "off" or not self.mint_limit:
            return {"error": "execution reverted: NotAllowed"}
        if nonce in self.used_at or self.clock() >= int(r["validBefore"]):
            return {"error": "authorization is used or expired"}
        if int(r["amount"]) > self._left(who):
            return {"error": "execution reverted: OverDailyLimit"}
        if self.mint == "error_after":
            self.mint_wait.append(dict(r))
            return {"error": "timed out"}
        tx = "0x" + coin.keccak(b"mint" + nonce).hex()
        self.mint_sent[nonce] = (body, tx)
        if self.mint == "slow":
            self.mint_wait.append(dict(r))
            return {"hash": tx}
        self._land(r)
        if self.mint == "timeout_after":
            raise coin.Trouble("não respondeu")
        return {"hash": tx}

    def pay(self, who, amount=None, text="", to=SABIA, memo_by=None, memo_to=None, memo_at=None, bury=5):
        """Um pagamento do dimdim: recado e transferência, na mesma transação."""
        with self.lock:
            self.head += 1
            tx, block = "0x" + f"{next(self.count):064x}", self.head
            pad = lambda a: "0x" + a[2:].rjust(64, "0")  # noqa: E731
            amount = RULES["price"] if amount is None else amount
            raw = text.encode()
            memo = {"address": memo_at or coin.setting("memos"), "logIndex": "0x2",
                    "topics": [coin.MEMO, pad(memo_by or who), pad(memo_to or to)],
                    "data": "0x" + ((32).to_bytes(32, "big") + len(raw).to_bytes(32, "big")
                                    + raw.ljust((len(raw) + 31) // 32 * 32, b"\0")).hex()}
            move = {"address": coin.setting("token"), "logIndex": "0x3", "transactionHash": tx,
                    "blockNumber": hex(block), "topics": [coin.TRANSFER, pad(who), pad(to)],
                    "data": hex(coin.units(amount))}
            self.receipts[tx] = {"logs": ([memo] if text else []) + [move]}
            self.logs.append(move)
            self.coins[to] = self.coins.get(to, 0) + coin.units(amount)
            self.moves.append((block, to, coin.units(amount)))
            self.head += bury
        coin._looked = float("-inf")
        return f"{tx[2:]}-0"

    def __call__(self, url, body=None, timeout=12):
        if url.endswith("/relay/transfer"):
            real_sleep(0.02)          # dá tempo de os outros toques se cruzarem com este
        with self.lock:
            if url.endswith(("/directory", "/config")):
                if self.dimdim_down:
                    raise coin.Trouble("não respondeu")
                if url.endswith("/config"):
                    return {"chainId": coin.setting("chain"), "selfMinter": MINTER, **self.about}
                return json.loads(json.dumps(self.members))
            if url.endswith("/relay/transfer"):
                return self._relay(body)
            if url.endswith("/relay/mint"):
                return self._mint(body)
            self.looks += 1
            if self.down:
                raise coin.Trouble("não respondeu")
            result = self._rpc(body["method"], body["params"], self.head - self.lag.get(url, 0))
            if body["method"] == "eth_getLogs" and url in self.quirk:
                result = self.quirk[url](result)
            return {"result": result}

    def _rpc(self, method, params, top=None):
        top = self.head if top is None else top
        if method == "eth_blockNumber":
            return hex(top)
        if method == "eth_getTransactionReceipt":
            return self.receipts.get(params[0])
        if method == "eth_getLogs":
            f = params[0]
            assert int(f["toBlock"], 16) - int(f["fromBlock"], 16) < 10_000, "o nó reserva não lê tudo isso"
            a, b = int(f["fromBlock"], 16), min(int(f["toBlock"], 16), self.head - self.hidden)
            return [e for e in self.logs if a <= int(e["blockNumber"], 16) <= b
                    and e["topics"][2] == f["topics"][2]]
        if method == "eth_getBlockByNumber":
            return {"number": hex(self.at(params[0], top)), "timestamp": hex(int(self.clock()))}
        data = bytes.fromhex(params[0]["data"][2:])
        word = lambda n: "0x" + n.to_bytes(32, "big").hex()  # noqa: E731
        name, block = data[:4], self.at(params[1] if len(params) > 1 else None, top)
        is_ = lambda f: name == coin.keccak(f)[:4]  # noqa: E731
        who = "0x" + data[16:36].hex()
        if params[0]["to"].lower() == MINTER:      # o contrato que cria moedas
            if is_(b"DOMAIN_SEPARATOR()"):
                return "0x" + coin.mint_domain(MINTER, RULES["chain"]).hex()
            if is_(b"token()"):
                return "0x" + coin._word(RULES["token"]).hex()
            if is_(b"limitOf(address)"):
                return word(0 if self.mint == "off" else self.mint_limit)
            if is_(b"leftToday(address)"):
                return word(self._left(who))
            if is_(b"authorizationState(address,bytes32)"):
                return word(int(0 < self.used_at.get(data[36:68], 0) <= block))
            raise AssertionError(name.hex())
        if is_(b"DOMAIN_SEPARATOR()"):
            return "0x" + (b"\1" * 32 if self.wrong_token else coin.domain()).hex()
        if is_(b"MAX_LENGTH()"):
            return word(140)
        if is_(b"balanceOf(address)"):
            return word(self.balance(who, block))
        if is_(b"authorizationState(address,bytes32)"):
            return word(int(0 < self.used_at.get(data[36:68], 0) <= block))
        raise AssertionError(method)

    def _relay(self, r):
        """O que a moeda faz com um EIP-3009: confere a assinatura, o prazo, o número e o saldo."""
        from coincurve import PublicKey
        self.asked += 1
        if self.relay == "timeout_before":
            raise coin.Trouble("não respondeu")
        if self.relay in ("limit", "busy"):
            return {"error": "daily limit reached" if self.relay == "limit" else "Request exceeds defined limit."}
        nonce, seal = bytes.fromhex(r["nonce"][2:]), bytes.fromhex(r["signature"][2:])
        kind = (b"TransferWithAuthorization(address from,address to,uint256 value,uint256 validAfter,"
                b"uint256 validBefore,bytes32 nonce)")
        w = lambda v: (int(v).to_bytes(32, "big") if str(v).isdigit() else bytes.fromhex(v[2:]).rjust(32, b"\0"))  # noqa: E731
        digest = coin.keccak(b"\x19\x01" + coin.domain() + coin.keccak(
            coin.keccak(kind) + b"".join(w(r[k]) for k in ("from", "to", "value", "validAfter", "validBefore")) + nonce))
        signer = PublicKey.from_signature_and_message(seal[:64] + bytes([seal[64] - 27]), digest, hasher=None)
        if "0x" + coin.keccak(signer.format(compressed=False)[1:])[-20:].hex() != r["from"].lower():
            return {"error": "invalid signature"}
        if nonce in self.used or not 0 < int(r["validBefore"]) - time.time() <= 3600:
            return {"error": "authorization is used or expired"}
        value, a, b = int(r["value"]), r["from"].lower(), r["to"].lower()
        if self.relay == "slow":      # aceito agora, na rede só no próximo bloco (land)
            self.used.add(nonce)
            self.transfer_wait.append((nonce, a, b, value))
            return {"hash": "0x" + nonce.hex()}
        assert self.coins[a] >= value, "a moeda não deixa ficar negativo"
        self.used.add(nonce)
        self.used_at[nonce] = self.head
        self.coins[a] -= value
        self.coins[b] = self.coins.get(b, 0) + value
        self.moves += [(self.head, a, -value), (self.head, b, value)]
        self.relayed.append((b, value))
        if self.relay == "timeout_after":
            raise coin.Trouble("não respondeu")
        return {"error": "timed out"} if self.relay == "error_after" else {"hash": "0x" + nonce.hex()}


world = World()
coin._json = world


def forget() -> None:
    """Outra instância: tudo que está só na memória se perde."""
    coin._seen, coin._saved, coin._looked, coin._checked = None, 0, float("-inf"), 0.0
    coin._failed = float("-inf")
    coin._people, coin._slow = (0.0, []), {}


# ── as redes sociais, de mentira ─────────────────────────────────────────────────────────────
class _Resp(io.BytesIO):
    status = 200
    def __enter__(self): return self
    def __exit__(self, *a): return False


NET = {"telegram": "ok", "instagram": "ok", "whapi": "ok", "calendar": "ok"}
OUT: list[str] = []                   # o que foi mesmo ao ar
CONTAINERS: dict[str, str] = {}
MADE: dict[str, dict] = {}            # container → o que se pediu nele
MEDIA: dict[str, dict] = {}           # post → {timestamp, caption, media_product_type}
CHAT: dict[int, str] = {}             # o canal do Telegram: mensagem → texto
IG = {"stuck": "", "late": 0, "issue": "", "blind": False, "lost_access": False, "captions": True}   # manias do Instagram
net_lock = threading.Lock()
slow = {"telegram": 0.0}
real_sleep = time.sleep


def fake_urlopen(req, *a, **kw):
    url = req if isinstance(req, str) else req.full_url
    body = urllib.parse.unquote_plus((req.data or b"").decode("utf-8", "replace")) if not isinstance(req, str) else ""
    method = "GET" if isinstance(req, str) else req.get_method()
    answer = lambda o: _Resp(json.dumps(o).encode())  # noqa: E731

    def fail(code, o):
        return urllib.error.HTTPError(url, code, "erro", {}, io.BytesIO(json.dumps(o).encode()))

    def live(net: str, what: str, ok, refusal):
        """O passo que não tem volta, com o defeito encomendado."""
        if slow.get(net):
            real_sleep(slow[net])
        if NET[net] == "refuse":
            raise fail(400, refusal)
        if NET[net] == "timeout_before":
            raise TimeoutError("timed out")
        with net_lock:
            OUT.append(what)
            done = ok()
        if NET[net] == "timeout_after":
            raise TimeoutError("timed out")
        if NET[net] == "500_after":
            raise fail(502, {"error": "bad gateway"})
        return answer(done)

    if "api.telegram.org" in url:
        sent = urllib.parse.parse_qs((req.data or b"").decode())
        if "deleteMessage" in url:
            if NET["telegram"] == "refuse":
                raise fail(400, {"ok": False, "description": "no rights"})
            ids = json.loads(sent["message_ids"][0]) if "deleteMessages" in url else [int(sent["message_id"][0])]
            if NET["telegram"] == "gone" or ("deleteMessages" not in url and ids[0] not in CHAT):
                raise fail(400, {"ok": False, "description": "Bad Request: message to delete not found"})
            for i in ids:
                CHAT.pop(i, None)
            OUT.append("apagado:telegram")
            return answer({"ok": True, "result": True})
        texts = ([m.get("caption", "") for m in json.loads(sent["media"][0])] if "sendMediaGroup" in url
                 else [sent.get("text", sent.get("caption", [""]))[0]])

        def posted():
            new = [{"message_id": 40 + len(OUT) * 10 + i} for i in range(len(texts))]
            CHAT.update({m["message_id"]: text for m, text in zip(new, texts)})
            return {"ok": True, "result": new if "sendMediaGroup" in url else new[0]}
        return live("telegram", "telegram:" + body, posted, {"ok": False, "description": "chat not found"})
    if "whapi" in url:
        return live("whapi", "whapi:" + body, lambda: {"sent": True, "message": {"id": "w1"}}, {"error": "x"})
    if "googleapis.com/calendar" in url:
        if method == "DELETE":
            if NET["calendar"] in ("refuse", "gone"):    # 404 = você não vê a agenda; 410 = já apagado
                raise fail(404 if NET["calendar"] == "refuse" else 410, {"error": "x"})
            return answer({})
        return live("calendar", "calendar:" + body, lambda: {"id": "ev1", "htmlLink": "https://cal.example/ev1"}, {"error": "x"})
    if "refresh_access_token" in url:
        return answer({"access_token": "IGnovo", "expires_in": 5184000})
    if "debug_token" in url:
        return answer({"data": {"is_valid": True}})
    node = url.split("/v21.0/", 1)[1].partition("?")[0]
    missing = {"error": {"message": "Unsupported request. Object does not exist, cannot be loaded due to missing "
                                    "permissions", "code": 100, "error_subcode": 33}}
    if node == "me/media" and method == "POST":
        cid = f"C{len(CONTAINERS) + 1}"
        if "conta_ruim" in body:
            raise fail(400, {"error": {"message": "Invalid user id", "code": 110}})
        CONTAINERS[cid] = "FINISHED"
        MADE[cid] = {k: v[0] for k, v in urllib.parse.parse_qs((req.data or b"").decode()).items()}
        return answer({"id": cid})
    if node == "me/media_publish":
        cid = re.search(r"creation_id=(\w+)", body).group(1)

        def ok():
            CONTAINERS[cid] = IG["stuck"] or "PUBLISHED"
            MEDIA[f"M{len(MEDIA) + 1}"] = {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S+0000", time.gmtime()),
                "caption": MADE[cid].get("caption", "").replace("\n", "\r\n"),    # ele devolve assim
                "media_product_type": "REELS" if MADE[cid].get("media_type") == "REELS" else "FEED"}
            if NET["instagram"] == "refuse_after":
                raise fail(400, {"error": {"message": "Application request limit reached", "code": 4,
                                           "error_subcode": 2207051}})
            return {"id": f"M{len(MEDIA)}", **({"config_issue": IG["issue"]} if IG["issue"] else {})}
        return live("instagram", "instagram:" + cid, ok, {"error": {"message": "nope", "code": 9004}})
    if node == "me/media":
        if IG["blind"]:
            return answer({"data": []})
        hide = () if IG["captions"] else ("caption",)
        limit = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("limit", ["25"])[0])
        return answer({"data": [{"id": m, "permalink": f"https://www.instagram.com/p/{m}/",
                                 **{k: v for k, v in d.items() if v and k not in hide}}
                                for m, d in reversed(MEDIA.items()) if "gone" not in d][:limit]})
    if node in CONTAINERS:
        if IG["late"] and CONTAINERS[node] == "PUBLISHED":
            IG["late"] -= 1
            return answer({"status_code": "IN_PROGRESS"})
        return answer({"status_code": CONTAINERS[node]})
    if node in MEDIA:
        if "gone" in MEDIA[node]:
            raise fail(400, missing)
        if method == "DELETE":
            if NET["instagram"] == "timeout_before":
                raise TimeoutError("timed out")
            if IG["lost_access"]:
                raise fail(400, missing)
            OUT.append("apagado:" + node)
            MEDIA[node]["gone"] = True
            return answer({"success": True})
        return answer({"id": node, "permalink": f"https://www.instagram.com/p/{node}/",
                       "like_count": MEDIA[node].get("likes", 0), "comments_count": 0})
    raise AssertionError(f"URL inesperada: {method} {url}")


for mod in (channels, instagram):
    mod.urllib.request.urlopen = fake_urlopen
instagram.time = type("T", (), {"time": staticmethod(time.time), "sleep": staticmethod(lambda s: None)})
channels._google_token = lambda: "tok"


# ── no navegador ─────────────────────────────────────────────────────────────────────────────
DIMDIM = """<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>dimdim de mentira</title><style>body{font:18px system-ui;max-width:26rem;margin:2rem auto;padding:0 1rem}
button,select{font:inherit;padding:.7rem 1rem;margin:.3rem 0;width:100%}</style>
<h1>dimdim <small>(de mentira)</small></h1><p>Pagar <b id="amount"></b> Hidroreais ao sabiá<br>Mensagem: <b id="msg"></b></p>
<select id="who"></select><button id="pay">Pagar</button><button id="less">Pagar só 5 (engano)</button><p id="said"></p>
<script>
const q = new URLSearchParams(location.hash.split("?")[1] || ""), $ = id => document.getElementById(id);
$("amount").textContent = q.get("amount"); $("msg").textContent = q.get("msg");
fetch("/__fake").then(r => r.json()).then(w => w.people.forEach(p => $("who").add(new Option(p.name || p.address, p.address))));
const pay = amount => fetch("/__dimdim/pay", {method: "POST", body: new URLSearchParams({who: $("who").value, to: q.get("to"), amount, msg: q.get("msg")})})
  .then(() => { $("said").textContent = "Pago. Volte pro sabiá."; });
$("pay").onclick = () => pay(q.get("amount")); $("less").onclick = () => pay("5");
</script>"""
NAMES = ["Aurora", "Benedito", "Clarice", "Dirceu", "Bia", "Elza", "Florisvaldo", "Graça", "bia ", "Heitor", "Iolanda",
         "Um Nome Bem Comprido Que Não Cabe Direito", "", "Jurema", "Lourival", "Zilda"]


def serve(port: int) -> None:
    import uvicorn
    from fastapi import Form
    from fastapi.responses import HTMLResponse

    import access
    import main
    from config import Config
    Config.HIDRO["app"] = f"http://127.0.0.1:{port}/__dimdim"
    world.members[1:] = [{"address": coin.checksum(person(0x1234567890abcdef * (i + 3))), "name": n, "wallets": []}
                         for i, n in enumerate(NAMES)]

    def mine():                       # um bloco a cada 2 s, como uma rede de verdade
        while True:
            time.sleep(2)
            world.head += 1
            world.land()
    threading.Thread(target=mine, daemon=True).start()
    access.ROUTES.update({p: {"keeper", "bot", "anyone"} for p in ("/__fake", "/__dimdim/pay")})

    @main.app.get("/__dimdim/")
    @main.app.get("/__dimdim")
    def dimdim():
        return HTMLResponse(DIMDIM)

    @main.app.post("/__dimdim/pay")
    def pay(who: str = Form(...), to: str = Form(...), amount: str = Form(...), msg: str = Form("")):
        return {"payment": world.pay(who.lower(), amount.replace(",", "."), msg, to=to.lower(), bury=0)}

    @main.app.get("/__fake")
    def look():
        return {"people": world.members[1:], "coins": {a: v / COIN for a, v in world.coins.items()}, "out": OUT,
                "net": NET, "relay": world.relay, "mint": world.mint,
                "minted": sum(v for _, v, _ in world.minted) / COIN, "down": world.down, "dimdim_down": world.dimdim_down,
                "mode": Config.HIDRO["mode"], "admin": ADMIN}

    @main.app.post("/__fake")
    def twist(net: str = Form(""), how: str = Form("ok"), relay: str = Form(""), mode: str = Form(""),
              mint: str = Form(""), down: str = Form(""), dimdim_down: str = Form(""), delay: str = Form("", alias="slow")):
        if net:
            NET[net] = how
        if relay:
            world.relay = relay
        if mint:
            world.mint = mint
            coin._checked = 0.0
        if mode:
            Config.HIDRO["mode"] = mode
        if down:
            world.down = down == "1"
        if dimdim_down:
            world.dimdim_down = dimdim_down == "1"
            coin._people = (0.0, [])
        if delay:
            slow.update(dict.fromkeys(NET, float(delay)))
        return look()

    print(f"http://127.0.0.1:{port}  ·  estado em {TMP}")
    uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8080)
