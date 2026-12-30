"""Testa quem pode publicar (access.py) e os pedidos pagos em hidroreais (orders.py, coin.py,
state.py), contra uma rede da moeda, um dimdim e redes sociais FALSOS (fakes.py).

    cd app && python test_orders.py

O que importa aqui é dinheiro e permissão: um pagamento nunca vale duas vezes, ninguém recebe
duas vezes, nada sai sem estar pago, e na dúvida a porta fica fechada.
"""
from __future__ import annotations

import base64
import hashlib
import io
import itertools
import json
import re
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fakes import (ADMIN, ANA, ANA_WALLET, BIA, BOT, CAU, CHAT, CONTAINERS, DEO, EVA, FIA, GIL, IG, KEY, MADE, MEDIA, MINTER,
                   NET, OUT, SABIA, STRANGER, TMP, channels, coin, forget, instagram, person, real_sleep, slow, tokens, world)

import access
import main
import orders
import state
import ttl_store
from config import Config
from fastapi.testclient import TestClient

COIN = coin.COIN
FAILURES: list[str] = []


def check(name: str, ok, detail="") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   [{str(detail)[:200]}]" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


real_validate = ttl_store.validate
ttl_store.validate = lambda ttl: {"ran": False, "conforms": True, "violations": []}   # conferido nos outros testes
client = TestClient(main.app, raise_server_exceptions=False)
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154"
                    "78da6364f8cf000000030101002718e3660000000049454e44ae426082")
numbers = itertools.count(1)


def secret() -> str:
    return f"segredo-de-teste-{next(numbers):08d}-xyz"


def basic(password: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"x:{password}".encode()).decode()}


def look(s: str) -> dict:
    return client.get("/api/order", headers={"X-Order": s}).json()


def publish(headers=None, channel="telegram", images=0, confirm=True, posted=True, file=("f.jpg", PNG, "image/jpeg"), **fields):
    if isinstance(headers, str):
        headers = {"X-Order": headers}
    data = {"channel": channel, "text": "Pedal domingo", "is_posted": str(posted).lower(),
            "confirm": str(confirm).lower(), **fields}
    return client.post("/api/publish", data=data, headers=headers or {},
                       files=[("images", file) for _ in range(images)])


def bought(who=ANA, **kw) -> str:
    """Um pedido novo, já pago."""
    s = secret()
    world.pay(who, text=look(s)["message"], **kw)
    assert look(s)["paid"], look(s)
    return s


def post(path, s, **data):
    return client.post("/api/order/" + path, data=data, headers={"X-Order": s})


def files() -> list[str]:
    return sorted(str(p.relative_to(TMP / "state")) for p in (TMP / "state").rglob("*.json"))


def edit_channel(s: str, ch: str, **info) -> None:
    pid = orders.find(s)[0]

    def change(d):
        d["channels"][ch].update(info)
        return d
    state.change(orders._order(pid), change)


def together(n: int, fn) -> list:
    barrier = threading.Barrier(n)

    def run(i):
        barrier.wait()
        return fn(i)
    with ThreadPoolExecutor(n) as ex:
        return list(ex.map(run, range(n)))


def sent_count(text: str) -> int:
    return sum(text in o for o in OUT)


def on_air(s: str, channel: str) -> dict:
    return look(s)["channels"][channel]


def age(s: str, seconds: int) -> None:
    """Como se a tentativa no Instagram tivesse sido há tantos segundos."""
    box, _, kind, mark = orders.find(s)[1]["channels"]["instagram"]["ref"].split(" ")
    edit_channel(s, "instagram", ref=f"{box} {int(time.time()) - seconds} {kind} {mark}")


# ═════════════════════════════════════════════════════════════════════════════════════════════
print("1) a porta: quem pode o quê")
changing = {r.path for r in main.app.routes if set(getattr(r, "methods", None) or ()) - {"GET", "HEAD", "OPTIONS"}}
check("toda rota que muda algo está em access.ROUTES", changing == set(access.ROUTES), changing ^ set(access.ROUTES))
main.app.post("/api/esqueci-de-listar")(lambda: {"ok": True})
check("rota fora da lista é recusada, até pra quem cuida",
      client.post("/api/esqueci-de-listar", headers=basic(ADMIN)).status_code == 403)

BODY = {"/api/publish": {"channel": "telegram", "text": "oi", "confirm": "true"},
        "/api/announcements/delete": {"iri": "https://x.example/nada"}, "/api/posts/delete": {"shortcode": "nada"},
        "/api/orders/refund": {"payment": "0" * 64 + "-1"},
        "/api/orders/release": {"payment": "0" * 64 + "-1", "channel": "telegram"},
        "/api/order/settle": {"channel": "telegram"}, "/api/order/gifts": {}, "/api/order/refund": {}}


def allowed(path, headers) -> bool:
    """Passou da porta? (404/402 "não chegou" já é resposta de dentro.)"""
    r = client.post(path, data=BODY[path], headers=headers)
    return not (r.status_code in (402, 403) and any(
        t in r.text for t in ("Isto não é pra você", "está fechado", "Publicar no sabiá custa", "A senha não confere")))


WHO = {"ninguém": {}, "quem cuida": basic(ADMIN), "robô": basic(BOT), "senha errada": basic("x" * 20)}
WANT = {"livre": {"ninguém": 3, "quem cuida": 5, "robô": 3, "senha errada": 3},   # o robô já manda uma senha hoje
        "senha": {"ninguém": 0, "quem cuida": 5, "robô": 3, "senha errada": 0},
        "pago": {"ninguém": 0, "quem cuida": 5, "robô": 3, "senha errada": 0},
        "Pago ": {"ninguém": 0, "quem cuida": 5, "robô": 3, "senha errada": 0}}
staff_paths = [p for p in BODY if not p.startswith("/api/order/")]
for mode, rows in WANT.items():
    Config.HIDRO["mode"] = mode
    got = {name: sum(allowed(p, h) for p in staff_paths) for name, h in WHO.items()}
    check(f"modo {mode!r}: cada um só onde pode", got == rows, got)
from starlette.requests import Request as _Req  # noqa: E402
try:
    Config.HIDRO["mode"] = "senha"
    access.enter(_Req({"type": "http", "method": "POST", "path": "/api/publish", "headers": [(b"x-order", b"x" * 22)],
                       "scheme": "http", "server": ("x", 80), "query_string": b"", "root_path": ""}))
    check("modo senha: a porta para quem traz um pedido", False)
except orders.Refused:
    check("modo senha: a porta para quem traz um pedido", True)
check("o job semanal do token passa em qualquer modo, mesmo com uma senha velha", all(
    [Config.HIDRO.update(mode=m), client.post("/api/token-refresh", headers=basic("senha-de-antigamente")).status_code != 403][1]
    for m in access.MODES))
Config.HIDRO["mode"] = "livre"
check("modo livre: quem ficou com um pedido no navegador passa como todo mundo",
      all(allowed(p, {"X-Order": secret()}) for p in access.OPEN & set(BODY)))
Config.HIDRO["mode"] = "pago"
check("senha errada: diz que não confere, em vez de falar de preço", all(
    r.status_code == 403 and "senha não confere" in r.json()["error"]
    for r in (publish(basic("x" * 20)), client.get("/api/whoami", headers=basic("x" * 20)))))
r = publish()
check("sem pagar: 402 que diz o preço e onde pagar", r.status_code == 402 and "20 hidroreais por 24 horas" in r.json()["error"]
      and "sabia.pedalhidrografi.co" in r.json()["error"], r.text)
check("segredo nas rotas de quem cuida: 403", client.post(
    "/api/orders/refund", data=BODY["/api/orders/refund"], headers={"X-Order": secret()}).status_code == 403)
check("lista de pagamentos só pra quem cuida", client.get("/api/orders").status_code == 403
      and client.get("/api/orders", headers=basic(BOT)).status_code == 403
      and client.get("/api/orders", headers=basic(ADMIN)).status_code == 200)
for name, value in (("ADMIN_PASSWORD", "curta"), ("ADMIN_PASSWORD", "")):
    setattr(Config, name, value)
    check(f"senha {value!r} não abre nada", client.get("/api/whoami", headers=basic(value)).json().get("who") != "keeper"
          and publish(basic(value)).status_code in (402, 403))
Config.ADMIN_PASSWORD = ADMIN
check("outro site não publica usando o navegador de quem cuida", client.post(
    "/api/publish", data=BODY["/api/publish"], headers={**basic(ADMIN), "Sec-Fetch-Site": "cross-site"}).status_code == 403)
Config.APP_PASSWORD = "a-senha-do-site-inteiro"
check("APP_PASSWORD fecha até a leitura", client.get("/api/config").status_code == 401)
check("…e a senha de quem cuida também abre", client.get("/api/config", headers=basic(ADMIN)).status_code == 200
      and client.get("/api/config", headers=basic("a-senha-do-site-inteiro")).status_code == 200)
Config.APP_PASSWORD = ""
cfg = client.get("/api/config").json()["access"]
check("a página sabe o preço e os presentes", (cfg["mode"], cfg["price"], cfg["gift_each"], cfg["gift_people"], cfg["closed"])
      == ("pago", "20", "20", 5, ""), cfg)
check("…as 24 horas, a semana e o total dos presentes", (cfg["hours"], cfg["gift_days"], cfg["gift_total"]) == (24, 7, "100"), cfg)

print("\n2) configuração que não fecha a conta fecha a porta")
for what, name, value in (("sem carteira", "SABIA_WALLET_KEY", ""), ("carteira torta", "SABIA_WALLET_KEY", "0x12"),
                          ("sem lugar pro estado", "STATE_DIR", "")):
    old = getattr(Config, name)
    setattr(Config, name, value)
    r = client.get("/api/order", headers={"X-Order": secret()})
    check(f"{what}: fechado, sem mostrar como pagar", r.status_code == 409 and r.json().get("closed") and "pay" not in r.json(), r.text)
    check(f"{what}: publicar segue fechado", publish().status_code == 403)
    setattr(Config, name, old)
for what, change in (("token torto", {"token": "0x12"}), ("preço torto", {"price": "muito"}), ("preço zero", {"price": "0"}),
                     ("presente a decidir", {"gift_each": None}), ("sem nó", {"rpc": []})):
    old = {k: Config.HIDRO[k] for k in change}
    Config.HIDRO.update(change)
    check(f"{what}: fechado", client.get("/api/order", headers={"X-Order": secret()}).json().get("closed")
          and publish().status_code == 403)
    Config.HIDRO.update(old)
Config.HIDRO["chain"], Config.DRY_RUN = 100, True
check("moeda de verdade com publicação de mentira: fechado", "DRY_RUN" in access.closed(), access.closed())
Config.HIDRO["chain"], Config.DRY_RUN = 10200, False
Config.STATE_BUCKET = Config.GCS_BUCKET = "o-mesmo"
check("estado no bucket público: fechado", "público" in coin.problem(), coin.problem())
Config.STATE_BUCKET = Config.GCS_BUCKET = ""
forget()
world.wrong_token = True
r = client.get("/api/order", headers={"X-Order": secret()})
check("moeda que não confere com a rede: não mostra como pagar", r.status_code == 409 and "não confere" in r.text, r.text)
world.wrong_token = False
Config.HIDRO["start_block"] = world.head + 1000
forget()
r = client.get("/api/order", headers={"X-Order": secret()})
check("start_block depois do fim da rede: não recebe o que nunca acharia", r.status_code == 409 and "start_block" in r.text, r.text)
Config.HIDRO["start_block"] = 1
for about, why in (({"chainId": 1}, "outra rede"), ({"token": STRANGER}, "não é a que o dimdim usa")):
    world.about = about
    forget()
    r = client.get("/api/order", headers={"X-Order": secret()})
    check(f"mudaram a rede só pela metade ({why}): não recebe", r.status_code == 409 and why in r.text, r.text)
    r = client.get("/api/orders", headers=basic(ADMIN))
    check("…e quem cuida vê o motivo, com a lista", r.status_code == 200 and why in r.json()["closed"] and "payments" in r.json(), r.text)
world.about = {"token": coin.setting("token").upper().replace("0X", "0x")}
forget()
check("a mesma moeda, escrita com outras maiúsculas: vale", client.get("/api/orders", headers=basic(ADMIN)).json()["closed"] == "")
world.about, world.dimdim_down = {}, True
forget()
r = client.get("/api/order", headers={"X-Order": secret()})
check("dimdim fora do ar: não recebe, e diz por quê", r.status_code == 409 and "O dimdim não respondeu" in r.text, r.text)
world.dimdim_down = False
members, world.members = world.members, world.members[1:]
forget()
r = client.get("/api/order", headers={"X-Order": secret()})
check("conta do sabiá fora do dimdim: não recebe o que não poderia devolver", r.status_code == 409 and "dimdim" in r.text, r.text)
world.members = members
check("…e abre assim que cadastrarem", client.get("/api/order", headers={"X-Order": secret()}).status_code == 200)
forget()

print("\n3) assinatura igual à da biblioteca que o dimdim usa (viem)")
nonce = coin.once("teste:0")
got = coin.signed("0x15d34aaf54267db7d7c367839aaf71a00a2c6a65", 4 * COIN, nonce, 1800000000)
check("conta e separador de domínio", coin.account() == "0x70997970C51812dc3A010C7d01b50e0d17dc79C8"
      and coin.domain().hex() == "f23d4c20cf1964c500b53dc28446a14ce1726afc867fa1071886f3345745cbf7")
check("número de uso único", nonce.hex() == "7a7a2e5be7c1cd151fd62e3312595b2bedf66feabd7cb53d025e55ffb2dd5840")
check("assinatura", got["signature"] == "0x44b2f890a4c2fb4d426811f73805378272573530c7064dadf6a5b47b9b5f50c3"
      "35d39a982cbab32ffd09fd30e548ec92561706aa8f73b5ab0963d485afe3cc131c", got["signature"])
# O pedido de criar moedas (SelfMinter): os números são os da especificação, e o contrato confere os mesmos.
V_MINTER, V_ACCOUNT = "0x6666666666666666666666666666666666666666", "0x70997970c51812dc3a1c7b9c11be5b7a8c8779c8"
V_NONCE = bytes.fromhex("2b13b7e452bec6b05723a8f73738927b071855040bdca314d52d7b69a314bbf9")
check("criar moedas: tipo e separador de domínio", coin.keccak(coin.MINT).hex() == "635314832f9785f4133da5c0916013110e143cc333eff032839544e94a9e6937"
      and coin.mint_domain(V_MINTER, 10200).hex() == "aa7c3b938884af5d454f6c5a862bf1d3350771de37b901d4ad0b54189b0eb9db")
digest = coin.mint_digest(V_MINTER, V_ACCOUNT, 80 * COIN, 1800000000, V_NONCE, 10200)
check("criar moedas: o que se assina", digest.hex() == "e4f80082a5f2053209283741321d3461783b088ba315c1da771cc1a4319c1c36", digest.hex())
check("criar moedas: assinatura", coin._seal(digest) == "0x51650b2379b9f693471409102b01e0e8f335d3dbc50313125ca4e16b0d345f30"
      "1c29dacd9778b6a32f776886b64607a1efc26b0465ca6dfbfc31cc2b870ef0001c", coin._seal(digest))
check("endereço com maiúsculas de conferência", got["to"] == "0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65")

print("\n4) o pagamento")
s = secret()
before = files()
o = look(s)
link = urllib.parse.parse_qs(o["pay"].split("?", 1)[1])
check("o link leva conta, valor e mensagem com o código", link == {"to": [coin.account()], "amount": ["20"],
      "msg": [f"Anúncio {o['code']}"]} and re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}", o["code"]), o["pay"])
check("nada fica guardado antes de o dinheiro chegar", files() == before, set(files()) - set(before))
check("o mesmo segredo dá sempre o mesmo código, e outro dá outro", look(s)["code"] == o["code"] != look(secret())["code"])
check("não pago: publicar é 402", publish(s).status_code == 402)
code = o["code"]
for what, kw in (("recado de outra conta", {"memo_by": BIA}), ("recado pra outra conta", {"memo_to": BIA}),
                 ("recado de outro contrato", {"memo_at": person(0xbad)}), ("sem o código", {"text": "Anúncio"}),
                 ("sem recado", {"text": ""})):
    world.pay(ANA, **{"text": o["message"], **kw})
    check(f"{what} não vale como pagamento", not look(s)["paid"])
world.pay(ANA, "0,0001".replace(",", "."), text=o["message"])
check("poeira é ignorada", not look(s)["paid"] and look(s)["extras"] == [], look(s)["extras"])
world.pay(ANA, "5", text=o["message"])
check("valor errado não paga, e aparece pra devolver", not look(s)["paid"] and [e["value"] for e in look(s)["extras"]] == ["5"])
check("devolver o valor errado: a página vê que chegou", post("refund", s, payment=look(s)["extras"][0]["payment"]).status_code == 200
      and look(s)["extras"][0]["st"] == "done" and not look(s)["paid"], look(s)["extras"])
fresh = world.pay(ANA, text=f" anuncio {code.replace('-', ' ').lower().replace('0', 'o').replace('1', 'l')} valeu!", bury=1)
check("com poucos blocos por cima, ainda não", not look(s)["paid"])
world.head += 4
coin._looked = float("-inf")
o = look(s)
check("código digitado à mão (minúsculas, o por 0, l por 1): pago", o["paid"] and o["from"].lower() == ANA, o)
check("o segredo não está em lugar nenhum do estado",
      not any(s in (TMP / "state" / f).read_text(encoding="utf-8") for f in files()))
forget()
check("outra instância acha o mesmo pedido", look(s)["paid"])

s2 = secret()
message = look(s2)["message"]
first, second = world.pay(BIA, text=message), world.pay(BIA, text=message)
o = look(s2)
check("pago duas vezes: um vale, o outro dá pra devolver", o["paid"] and [e["payment"] for e in o["extras"]] == [second], o["extras"])
have = world.coins.get(BIA, 0)
together(6, lambda i: post("refund", s2, payment=second))
check("devolvido uma vez só, mesmo com 6 toques juntos", world.coins[BIA] == have + 20 * COIN, world.coins[BIA] / COIN)
check("e o pedido continua valendo", look(s2)["paid"] and look(s2)["extras"][0]["st"] == "done", look(s2)["extras"])

a, b = secret(), secret()
world.pay(CAU, text=f"{look(a)['code']} {look(b)['code']}")
paid = together(8, lambda i: look((a, b)[i % 2])["paid"])
check("uma mensagem com dois códigos paga UM pedido", look(a)["paid"] != look(b)["paid"], (look(a)["paid"], look(b)["paid"]))
check("…e o outro não vê esse pagamento como seu", look(a)["extras"] == look(b)["extras"] == [])
s4 = secret()
message = look(s4)["message"]
first, second = world.pay(EVA, text=message), world.pay(EVA, text=message)
check("pago duas vezes e devolvido o primeiro antes de a página ver: vale o segundo", post("refund", s4, payment=first).status_code == 200
      and orders.find(s4)[0] == second)

a, b = secret(), secret()
one, two = world.pay(CAU, text=look(a)["message"]), world.pay(CAU, text=look(b)["message"])
logs = [dict(e) for pid in (one, two) for e in world.receipts["0x" + pid[:64]]["logs"]]
for i, e in enumerate(logs):          # recado, moedas, recado, moedas — e moedas sem recado — juntos
    e.update(logIndex=hex(i), transactionHash="0x" + "ab" * 32, blockNumber=logs[1]["blockNumber"])
logs.append({**logs[3], "logIndex": "0x4"})
world.logs[-2:] = [logs[1], logs[3], logs[4]]
world.receipts["0x" + "ab" * 32] = {"logs": logs}
forget()
(TMP / "state" / "payments" / "10200" / f"{SABIA}.json").unlink()
check("dois pagamentos na mesma transação: cada recado vale só pro seu", look(a)["paid"] and look(b)["paid"]
      and orders.find(a)[0] == "ab" * 32 + "-0" and orders.find(b)[0] == "ab" * 32 + "-1"
      and coin.payments()["ab" * 32 + "-2"]["text"] == "", {k: v["text"] for k, v in coin.payments().items()})

s3 = secret()
message = look(s3)["message"]
world.hidden = 40
pid3 = world.pay(ANA, text=message)
check("nó atrasado: ainda não vê", not look(s3)["paid"])
world.hidden, world.head = 0, world.head + 5
coin._looked = float("-inf")
check("…e acha depois, relendo os blocos de trás", look(s3)["paid"])
tx, known = "0x" + pid3[:64], len(coin.payments())
for e in world.receipts[tx]["logs"]:   # a rede trocou o bloco: mesma transação, outro lugar
    e.update(logIndex=hex(int(e["logIndex"], 16) + 20), blockNumber=hex(world.head))
world.head += 5
coin._looked = float("-inf")
check("bloco trocado pela rede: continua sendo um pagamento só", look(s3)["paid"] and look(s3)["extras"] == []
      and len(coin.payments()) == known, look(s3))
one, two = coin.setting("rpc")


def dead(_logs):
    raise coin.Trouble("não respondeu")


def look_again(s: str) -> bool:
    coin._looked = float("-inf")
    return look(s)["paid"]


for late in (150, 11_000, 60_000):      # blocos entre pagar e voltar: 12 minutos, 15 horas, 3 dias
    world.quirk = {}
    forget()
    s = secret()
    world.pay(ANA, text=look(s)["message"])
    world.head += late
    world.quirk = {one: lambda logs: []}
    check(f"um nó diz “nada” sem avisar, {late} blocos depois: o outro mostra o pagamento", look_again(s))
    s = secret()
    world.quirk = {}
    world.pay(ANA, text=look(s)["message"])
    world.head += late
    world.quirk = {one: lambda logs: [], two: dead}
    check("…e se o outro está fora do ar, não acha", not look_again(s))
    world.quirk = {two: dead}
    check("…mas o bloco não fica como lido: a próxima olhada acha", look_again(s))
world.quirk = {}
forget()
look_again(s)                          # os dois nós de acordo: a posição chega ao fim
world.quirk = {two: dead}
forget()
coin.payments(max_age=0)
n, coin._looked = world.looks, float("-inf")
coin.payments(max_age=0)
check("um nó que travou há pouco não faz ninguém esperar de novo", world.looks == n + 2, world.looks - n)   # o último bloco e os registros
real_json, wide = coin._json, []


def picky(url, body=None, timeout=12):
    """Um nó que recusa faixas de mais de 2 mil blocos, como muitos."""
    f = ((body or {}).get("params") or [{}])[0]
    if (body or {}).get("method") == "eth_getLogs" and int(f["toBlock"], 16) - int(f["fromBlock"], 16) >= 2000:
        wide.append(1)
        return {"error": {"code": -32005, "message": "query exceeds max block range"}}
    return real_json(url, body, timeout)


world.quirk, coin._json = {}, picky
s = secret()
world.pay(ANA, text=look(s)["message"])
world.head += 9000
forget()
check("nó que só lê faixas pequenas: pergunta em pedaços menores, e acha", look(s)["paid"] and wide)
coin._json, s = real_json, secret()
world.pay(ANA, text=look(s)["message"])
world.head += 9000
forget()
world.quirk, coin._json = {two: dead}, lambda url, *a, **k: (picky if url == one else real_json)(url, *a, **k)
check("…também quando o outro nó caiu", look(s)["paid"], look(s)["trouble"])
refused = []


def hiccup(url, body=None, timeout=12):
    """O nó two recusa só a primeira pergunta."""
    if url == two and (body or {}).get("method") == "eth_getLogs" and not refused:
        refused.append(1)
        return {"error": {"code": -32000, "message": "too many requests"}}
    return real_json(url, body, timeout)


world.quirk, coin._json = {}, real_json
forget()
s = secret()
world.pay(ANA, text=look(s)["message"])
world.head += 20_000
world.quirk, coin._json = {one: lambda logs: []}, hiccup
missed = not look_again(s)
world.quirk, coin._json = {}, real_json
check("um pedaço que os dois nós não mostraram não fica pra trás, mesmo que tenham mostrado o seguinte", missed and look_again(s), missed)
# um nó VIVO mas parado faz tempo (responde "nada" sobre blocos que não tem): a rede é o nó mais à frente,
# e o atrasado não vira testemunha — senão o pagamento no nó são fica invisível
world.quirk, coin._json = {}, real_json
forget()
s = secret()
world.pay(ANA, text=look(s)["message"])
world.head += 20_000


def one_stuck(url, body=None, timeout=12):
    m = (body or {}).get("method")
    if url == one and m == "eth_blockNumber":
        return {"result": hex(max(0, world.head - 50_000))}   # o primeiro nó parou lá atrás
    if url == one and m == "eth_getLogs":
        return {"result": []}                                 # e não tem os blocos recentes
    return real_json(url, body, timeout)


coin._json = one_stuck
found_stuck = look_again(s)
coin._json = real_json
check("um nó vivo mas atrasado não cega o leitor: acha no nó que está em dia", found_stuck, look(s)["trouble"])
world.quirk = {two: lambda logs: [{**e, "logIndex": hex(int(e["logIndex"], 16) + 7)} for e in logs]}
forget()
seen = len(coin.payments())
s = bought()
check("dois nós que discordam da posição não inventam um segundo pagamento", len(coin.payments()) == seen + 1
      and look(s)["extras"] == [], look(s)["extras"])
world.quirk = {}
forget()

other = secret()
unseen = world.pay(ANA, text=look(secret())["message"])
check("segredo alheio não devolve o pagamento dos outros", post("refund", other, payment=pid3).status_code == 403
      and post("refund", other, payment=unseen).status_code == 403 and look(s3)["paid"])
check("pagamento inventado: 404", post("refund", other, payment="0" * 64 + "-1").status_code == 404)
s = secret()
world.pay(ANA, text=look(s)["message"])
coin.payments(max_age=0)                         # outra pessoa olhou, e o pagamento dela apareceu
world.down, coin._looked = True, float("-inf")
o = look(s)
check("pagamento que o sabiá já viu abre o pedido, mesmo com a rede da moeda fora do ar", o["paid"] and o["extras"] == []
      and publish(s).status_code == 200, o)
world.down, world.looks, coin._looked, coin._failed = True, 0, float("-inf"), float("-inf")
got = together(6, lambda i: look(secret()))
check("rede da moeda fora do ar: avisa, e quem espera não tenta tudo de novo", all(g["trouble"] and not g["paid"] for g in got)
      and world.looks == len(coin.setting("rpc")), world.looks)
world.down = False
forget()
r = client.get("/api/order", headers={"X-Order": "curto"})
check("segredo malformado: 400", r.status_code == 400, r.text)

print("\n5) publicar: uma no ar por vez em cada rede")
s = bought()
world.down = world.dimdim_down = True
forget()
r = publish(s, text="com a moeda fora do ar")
check("pedido pago publica mesmo com a rede da moeda e o dimdim fora do ar", r.status_code == 200, r.text)
world.down = world.dimdim_down = False
r = publish(s, text="com a moeda fora do ar")
check("de novo na mesma rede, com o anúncio no ar: recusado, e diz como corrigir", r.status_code == 409
      and r.json()["error"] == "Nesta rede o anúncio já está no ar. Pra corrigir, apague e publique de novo."
      and sent_count("com a moeda fora do ar") == 1, r.text)
o = look(s)
check("o pedido guarda o link e o registro", o["channels"]["telegram"]["st"] == "sent"
      and "t.me/" in o["channels"]["telegram"]["url"] and o["channels"]["telegram"]["iri"], o["channels"])
check("em outra rede, pode", publish(s, "whatsapp").status_code == 200)
s = bought()
slow["telegram"] = 0.3
codes = [r.status_code for r in together(8, lambda i: publish(s, text="corrida"))]
slow["telegram"] = 0
check("8 cliques juntos: sai um", sorted(codes)[0] == 200 and codes.count(200) == 1 and sent_count("corrida") == 1, codes)
uploads = len(list((TMP / "uploads").glob("*")))
publish(secret(), images=1)
publish(bought(), images=1, confirm=False)
publish(bought(), "instagram", images=1, confirm=False)
publish(images=1)
check("sem pagar ou sem confirmar, nenhuma imagem é guardada", len(list((TMP / "uploads").glob("*"))) == uploads)
s = bought()
check("rascunho e matriz com pedido pago: 403", publish(s, posted=False).status_code == 403
      and publish(s, "universal", blocks="oi").status_code == 403)
NET["telegram"] = "refuse"
r = publish(s, text="recusado")
check("a rede recusou: 422 com o motivo, e a vez volta", r.status_code == 422 and "chat not found" in r.text
      and look(s)["channels"]["telegram"]["st"] == "failed" and look(s)["refundable"], r.text)
for _ in range(orders.WINDOW_TRIES - 1):
    publish(s, text="recusado")
NET["telegram"] = "ok"
check("tentar tem fim", publish(s).status_code == 409 and "vezes demais" in publish(s).text)
pid = orders.find(s)[0]
check("quem cuida libera a rede", client.post("/api/orders/release", data={"payment": pid, "channel": "telegram"},
      headers=basic(ADMIN)).status_code == 200 and publish(s, text="liberado").status_code == 200)

print("\n6) quando não dá pra saber se saiu")
for fault in ("timeout_after", "500_after", "timeout_before"):
    s = bought()
    NET["telegram"] = fault
    r = publish(s, text=f"dúvida {fault}")
    NET["telegram"] = "ok"
    check(f"{fault}: diz que não sabe, e não deixa repetir", r.json().get("unknown") and publish(s).json().get("unknown")
          and look(s)["channels"]["telegram"]["st"] == "unknown", r.text)
    check(f"{fault}: não dá pra pedir o dinheiro de volta", not look(s)["refundable"] and post("refund", s).status_code == 409)
    check(f"{fault}: sem resposta, não resolve", post("settle", s, channel="telegram").status_code == 400)
    if fault == "timeout_before":
        r = post("settle", s, channel="telegram", went_out="false")
        check("“não saiu”: pode tentar de novo, mas não pode mais devolver", r.json()["channels"]["telegram"]["st"] == "failed"
              and not r.json()["refundable"] and post("refund", s).status_code == 409, r.text)
        check("e a segunda tentativa sai", publish(s, text="segunda").status_code == 200)
    else:
        r = post("settle", s, channel="telegram", went_out="true")
        check("“saiu”: conta como publicado", r.json()["channels"]["telegram"]["st"] == "sent" and r.json()["gifts"]["open"], r.text)
        check("e não publica de novo", publish(s).status_code == 409)
s = bought()
NET["instagram"] = "timeout_after"
r = publish(s, "instagram", images=1, caption="saiu calado")
NET["instagram"] = "ok"
check("Instagram: não respondeu, mas o container diz que saiu → publicado, com link", r.status_code == 200
      and "/p/M" in look(s)["channels"]["instagram"]["url"], r.text)
s = bought()
NET["instagram"] = "timeout_before"
r = publish(s, "instagram", images=1, caption="não saiu")
NET["instagram"] = "ok"
check("Instagram: não respondeu e não saiu → não sabe", r.json().get("unknown"), r.text)
check("cedo demais pra afirmar", post("settle", s, channel="instagram").json().get("unknown"))
box = orders.find(s)[1]["channels"]["instagram"]["ref"].split(" ")[0]
age(s, 3600)
CONTAINERS[box] = "IN_PROGRESS"
check("ainda publicando não é “não saiu”, nem uma hora depois", post("settle", s, channel="instagram").json().get("unknown"))
CONTAINERS[box] = "FINISHED"
age(s, 290)
check("em 5 minutos ainda pode aparecer", post("settle", s, channel="instagram").json().get("unknown"))
age(s, 310)
r = post("settle", s, channel="instagram", went_out="true")
check("depois vale o que o Instagram diz, não o que a pessoa diz", r.json()["channels"]["instagram"]["st"] == "failed"
      and r.json()["refundable"], r.text)

s = bought()
NET["instagram"] = "timeout_before"
publish(s, "instagram", images=1, caption="faz tempo")
NET["instagram"] = "ok"
CONTAINERS[orders.find(s)[1]["channels"]["instagram"]["ref"].split(" ")[0]] = "EXPIRED"
age(s, 90 * 86400)
real_get = instagram._get


def silent(match, broke=TimeoutError("timed out")):
    """As leituras do Instagram que batem com match falham."""
    def get(path, params):
        if match(path):
            raise broke
        return real_get(path, params)
    instagram._get = get


box = orders.find(s)[1]["channels"]["instagram"]["ref"].split(" ")[0]
for quiet in (box, "me/media"):
    silent(lambda path: path == quiet)
    check("sem resposta do Instagram não há “não saiu”", post("settle", s, channel="instagram").json().get("unknown"), quiet)
instagram._get = real_get
publish(bought(BIA), "instagram", images=1, caption="faz tempo")
MEDIA[f"M{len(MEDIA)}"]["timestamp"] = "2026-01-01T00:00:00+0000"       # o mesmo texto, muito antes
long_ago, instagram.RECENT = instagram.RECENT, min(3, len(MEDIA))
check("tantos posts depois que a lista não chega até lá: não sabe", post("settle", s, channel="instagram").json().get("unknown"))
instagram.RECENT = long_ago
check("o container venceu e não há nada parecido na conta: não saiu", post("settle", s, channel="instagram").json()
      ["channels"]["instagram"]["st"] == "failed")

for how, stuck in (("refuse_after", ""), ("refuse_after", "FINISHED"), ("timeout_after", "FINISHED"), ("timeout_after", "EXPIRED")):
    s = bought()
    NET["instagram"], IG["stuck"] = how, stuck
    r = publish(s, "instagram", images=1, caption=f"no ar\nmesmo assim, @alguém: {how} {stuck}")
    NET["instagram"], IG["stuck"] = "ok", ""
    check(f"Instagram: {how}, container {stuck or 'PUBLISHED'}, e o post no ar → publicado, com o link certo", r.status_code == 200
          and on_air(s, "instagram")["url"].endswith(f"/M{len(MEDIA)}/") and not look(s)["refundable"], r.text)
real_post = instagram._post
instagram._post = lambda path, params, final=False: {} if (said := real_post(path, params, final)) and final else said
s = bought()
publish(s, "instagram", images=1, caption="publicou e não disse qual")
instagram._post = real_post
check("publicou e não disse o id: procura, e acha o link", on_air(s, "instagram")["url"].endswith(f"/M{len(MEDIA)}/"), on_air(s, "instagram"))
s = bought()
NET["instagram"], IG["stuck"], IG["blind"] = "timeout_after", "FINISHED", True
r = publish(s, "instagram", images=1, caption="demora a aparecer")
check("no ar, mas ainda sem aparecer: não sabe", r.json().get("unknown"), r.text)
NET["instagram"], IG["stuck"], IG["blind"] = "ok", "", False
r = post("settle", s, channel="instagram")
check("…e quando aparece, acha sozinho", r.json()["channels"]["instagram"]["url"].endswith(f"/M{len(MEDIA)}/"), r.text)

s = bought()
NET["instagram"], IG["late"] = "timeout_after", 2
r = publish(s, "instagram", images=1, caption="demora a terminar")
NET["instagram"] = "ok"
check("ainda publicando nas primeiras olhadas, e no ar na terceira", r.status_code == 200 and IG["late"] == 0
      and on_air(s, "instagram")["url"].endswith(f"/M{len(MEDIA)}/"), r.text)

a, b = bought(ANA), bought(BIA)
publish(a, "instagram", images=1, caption="dois iguais")
NET["instagram"] = "timeout_after"
publish(b, "instagram", images=1, caption="dois iguais")
NET["instagram"] = "ok"
check("dois pedidos com o mesmo texto: o post de um nunca conta como o do outro, e cada um fica com o seu link",
      on_air(b, "instagram")["st"] == "sent" and on_air(b, "instagram")["url"].endswith(f"/M{len(MEDIA)}/")
      and on_air(a, "instagram")["url"].endswith(f"/M{len(MEDIA) - 1}/"), (on_air(a, "instagram"), on_air(b, "instagram")))
publish(basic(ADMIN), "instagram", images=1, caption="dois sem pedido")
NET["instagram"] = "timeout_after"
r = publish(basic(ADMIN), "instagram", images=1, caption="dois sem pedido")
NET["instagram"] = "ok"
check("sem pedido, dois posts com o mesmo texto: saiu, sem chutar qual é o link", r.status_code == 200
      and r.json()["instagram"]["permalink"] == "", r.text)
a, b = bought(ANA), bought(BIA)
publish(a, "instagram", images=1, caption="o da Ana")
NET["instagram"] = "timeout_after"
publish(b, "instagram", images=1, caption="o da Bia")
check("dois posts no mesmo minuto: cada pedido fica com o seu", on_air(a, "instagram")["url"].endswith(f"/M{len(MEDIA) - 1}/")
      and on_air(b, "instagram")["url"].endswith(f"/M{len(MEDIA)}/"), (on_air(a, "instagram"), on_air(b, "instagram")))
NET["instagram"] = "ok"
for words in ("", "🚲🚲"):
    publish(bought(BIA), "instagram", images=1, caption=words)
    s = bought()
    NET["instagram"] = "timeout_before"
    publish(s, "instagram", images=1, caption=words)
    NET["instagram"] = "ok"
    check(f"post sem palavras ({words!r}): não fica com o de outra pessoa", on_air(s, "instagram")["st"] == "unknown", on_air(s, "instagram"))
s, film = bought(), ("f.mp4", b"filme", "video/mp4")
publish(s, "instagram", images=1, caption="mesmo texto")
NET["instagram"] = "timeout_after"
publish(s, "reel", images=1, file=film, text="mesmo texto")
NET["instagram"] = "ok"
check("foto e Reel com o mesmo texto não se confundem", on_air(s, "instagram")["url"].endswith(f"/M{len(MEDIA) - 1}/")
      and on_air(s, "reel")["url"].endswith(f"/M{len(MEDIA)}/"), look(s)["channels"])
IG["captions"] = False
s = bought()
NET["instagram"] = "timeout_after"
r = publish(s, "instagram", images=1, caption="sem ver a legenda")
check("se o Instagram não mostra as legendas: saiu, sem chutar qual post é", r.status_code == 200 and on_air(s, "instagram")["url"] == "", r.text)
s = bought()
IG["stuck"] = "FINISHED"
publish(s, "instagram", images=1, caption="sem ver a legenda")
age(s, 3600)
check("…e nunca diz “não saiu” com um post novo que não sabe de quem é", post("settle", s, channel="instagram").json().get("unknown"))
NET["instagram"], IG["captions"], IG["stuck"] = "ok", True, ""

s = bought()
r = publish(s, "instagram", images=1, caption="marcação", tagged="conta_ruim")
check("conta que o Instagram não resolve: sai sem a marcação, e avisa", r.status_code == 200 and "conta_ruim" in r.json()["warning"], r.text)
r = publish(bought(), "instagram", images=3, caption="carrossel", tagged="parceira")
kids = [m for m in MADE.values() if m.get("is_carousel_item")][-3:]
check("num carrossel, a marcação vai na primeira foto", r.json()["warning"] == "" and ["user_tags" in k for k in kids] == [True, False, False], kids)
r = publish(bought(), "instagram", images=3, caption="carrossel", tagged="conta_ruim")
check("…e a que ele não resolve cai, com aviso", r.status_code == 200 and "conta_ruim" in r.json()["warning"], r.text)
for issue, says in (("USER_TAGGING_FAILURE", "SEM as marcações"), ("CAPTION_NOT_ATTACHED", "SEM a legenda"), ("OUTRA_COISA", "OUTRA_COISA")):
    IG["issue"] = issue
    r = publish(bought(), "instagram", images=1, caption=f"faltou {issue}", tagged="parceira")
    node = ttl_store.load_dataset().cbd(ttl_store.URIRef(r.json()["iri"])).serialize(format="turtle")
    check(f"publicou deixando algo pra trás ({issue}): avisa, e não registra o que não foi", says in r.json()["warning"]
          and ("parceira" in node) == (issue != "USER_TAGGING_FAILURE") and "dropped" not in r.text, r.text)
    r = publish(bought(), "reel", images=1, file=film, text=f"faltou no reel {issue}")
    check("…no Reel também", says in r.json()["warning"], r.text)
IG["issue"] = ""
check("conta com nome torto é recusada antes", publish(bought(), "instagram", images=1, tagged="a<b").status_code == 400)

s = bought()
real_send = channels.publish
channels.publish = lambda *a, **k: 1 / 0
r = publish(s)
channels.publish = real_send
check("defeito nosso antes de sair: a vez volta", r.status_code == 409 and look(s)["channels"]["telegram"]["st"] == "failed", r.text)


def dies_after(*a, before, **k):
    before()
    return 1 / 0


channels.publish = dies_after
r = publish(s)
channels.publish = real_send
check("defeito nosso depois do passo sem volta: não sabe", r.json().get("unknown") and look(s)["channels"]["telegram"]["st"] == "unknown", r.text)
s = bought()
ticket = orders.Ticket(orders.find(s)[0], "telegram")
check("requisição que morreu segura a vez por um tempo", publish(s).json().get("busy")
      and client.post("/api/orders/release", data={"payment": orders.find(s)[0], "channel": "telegram"},
                      headers=basic(ADMIN)).status_code == 409)
edit_channel(s, "telegram", at=int(time.time()) - orders.DEAD - 1)
second = orders.Ticket(orders.find(s)[0], "telegram")
ticket.failed("acordou tarde")
check("a que tinha morrido não mexe na vez de quem assumiu", look(s)["channels"]["telegram"]["st"] == "preparing")
second.failed("")
check("depois, como nada tinha saído, a vez volta", publish(s).status_code == 200)
try:
    ticket.sending()
    check("a que tinha morrido não publica se acordar", False)
except orders.Refused:
    check("a que tinha morrido não publica se acordar", True)
s = bought()
ticket = orders.Ticket(orders.find(s)[0], "telegram")
edit_channel(s, "telegram", at=int(time.time()) - orders.DEAD - 1)
check("morreu antes de sair: dá pra devolver", post("refund", s).status_code == 200)
try:
    ticket.sending()
    check("e a que tinha morrido não publica um pedido devolvido", False)
except orders.Refused:
    check("e a que tinha morrido não publica um pedido devolvido", True)
release = lambda s, ch="telegram": client.post("/api/orders/release", data={"payment": orders.find(s)[0], "channel": ch}, headers=basic(ADMIN))  # noqa: E731
s = bought()
NET["telegram"] = "timeout_after"
publish(s, text="no ar, sem saber")
NET["telegram"] = "ok"
check("quem cuida libera uma rede em dúvida: publica de novo, mas o dinheiro não volta sozinho", release(s).status_code == 200
      and not look(s)["refundable"] and post("refund", s).status_code == 409 and publish(s, text="outra vez").status_code == 200)
s = bought()
ticket = orders.Ticket(orders.find(s)[0], "telegram")
edit_channel(s, "telegram", at=int(time.time()) - orders.DEAD - 1)
release(s)
try:
    ticket.sending()
    check("a que tinha congelado não publica depois de quem cuida liberar", False)
except orders.Refused:
    check("a que tinha congelado não publica depois de quem cuida liberar", True)
s = bought()
check("sem dúvida, nada pra resolver", "Não há dúvida" in post("settle", s, channel="telegram", went_out="true").text)
orders.Ticket(orders.find(s)[0], "telegram").sending()
edit_channel(s, "telegram", at=int(time.time()) - orders.DEAD - 1)
check("morreu depois do passo sem volta: não sabe", publish(s).json().get("unknown") and look(s)["channels"]["telegram"]["st"] == "unknown")

s = bought()
pid = orders.find(s)[0]
state.change(orders._order(pid), lambda d: {**d, "cancelled": {"by": "keeper"}, "channels": {"telegram": {"st": "sent", "posts": 1, "tries": 1}},
                                            "out": [{"to": ANA, "value": d["value"], "at": 0, "hash": "", "done": True}]})
for what, act in (("publica", lambda: orders.Ticket(pid, "whatsapp")), ("presenteia", lambda: orders.give(pid, [BIA]))):
    try:
        act()
        check(f"pedido devolvido não {what}, mesmo passando pela primeira conferência", False)
    except orders.Refused as exc:
        check(f"pedido devolvido não {what}, mesmo passando pela primeira conferência", "devolvido" in str(exc), exc)

print("\n7) o estado falhando no meio")
real_change = state.change


def failing(match, times=99):
    left = [times]

    def change(key, edit):
        def peek(doc):
            new = edit(doc)
            if left[0] and new and match(key, new):
                left[0] -= 1
                raise state.Unavailable("disco cheio")
            return new
        return real_change(key, peek)
    return change


s = bought()
state.change = failing(lambda k, d: k.startswith("orders/") and any(c.get("st") == "sending" for c in d["channels"].values()))
r = publish(s, text="sem anotar não sai")
state.change = real_change
check("não deu pra anotar “vou publicar”: não publica", r.status_code == 409 and not sent_count("sem anotar não sai"), r.text)
check("e a vez volta", look(s)["channels"]["telegram"]["st"] == "failed", look(s)["channels"])
state.change = failing(lambda k, d: k.startswith("orders/") and any(c.get("st") == "sent" for c in d["channels"].values()))
r = publish(s, text="saiu mas não anotou")
state.change = real_change
check("saiu e não deu pra anotar: a pessoa fica sabendo que saiu", r.status_code == 200 and sent_count("saiu mas não anotou") == 1, r.text)
check("e não sai de novo", publish(s, text="saiu mas não anotou").status_code == 409 and sent_count("saiu mas não anotou") == 1)
real_update = ttl_store.update
ttl_store.update = lambda edit: 1 / 0
r = publish(bought(), text="dataset quebrado")
ttl_store.update = real_update
check("dataset falhou depois de sair: sucesso com aviso, não erro", r.status_code == 200 and "registro" in r.json()["warning"], r.text)
state.read, real_read = (lambda key: (_ for _ in ()).throw(state.Unavailable("fora"))), state.read
r = publish(s)
state.read = real_read
check("estado fora do ar: recusa e diz que nada saiu", r.status_code == 409 and "Nada foi publicado" in r.text, r.text)

print("\n8) presentes")
s = bought(ANA)
check("fechados antes de o anúncio sair", not look(s)["gifts"]["open"] and post("gifts", s, to=BIA).status_code == 409)
publish(s, "gcal", title="Pedal", event_start="2027-01-10T08:00")
check("só a agenda não abre", look(s)["channels"]["gcal"]["st"] == "sent" and not look(s)["gifts"]["open"])
publish(s)
o = look(s)
check("com o anúncio no ar numa rede social, abrem: 5 pessoas, 20 cada, 100 no total", o["gifts"]["open"]
      and (o["gifts"]["each"], o["gifts"]["people"], o["gifts"]["total"]) == ("20", 5, "100") and not o["refundable"], o["gifts"])
people = client.get("/api/order/people", headers={"X-Order": s}).json()
who = {p["address"].lower() for p in people}
check("a lista não tem quem pagou nem o sabiá", ANA not in who and SABIA not in who and len(who) == 6, people)
check("nomes repetidos vêm marcados, com o fim do endereço", [p["twin"] for p in people] == [True, False, False, False, True, False]
      and people[0]["end"] == BIA[-4:], people)
for fake in ("C\u200bau", "ca\u00adu", "Ｃａｕ"):
    world.members.append({"address": coin.checksum(STRANGER), "name": fake, "wallets": []})
    coin._people = (0.0, [])
    check(f"…também quando a diferença não se vê ({fake!r})", [p["name"] for p in client.get("/api/order/people", headers={"X-Order": s}).json()
          if p["twin"]].count(fake) == 1)
    world.members.pop()
coin._people = (0.0, [])
for what, to in (("quem pagou", ANA), ("a carteira de quem pagou", ANA_WALLET), ("o sabiá", SABIA), ("quem não é do dimdim", STRANGER)):
    have = world.coins.get(to, 0)
    check(f"{what} não ganha", post("gifts", s, to=to).status_code == 400 and world.coins.get(to, 0) == have)
start = {a: world.coins.get(a, 0) for a in (BIA, CAU, DEO, EVA, FIA, GIL)}
check("mais de 5 de uma vez: recusa inteira", post("gifts", s, to=[BIA, CAU, DEO, EVA, FIA, GIL]).status_code == 400
      and look(s)["gifts"]["to"] == [])
r = post("gifts", s, to=[BIA, CAU, BIA])
check("duas pessoas (repetida conta uma vez)", r.status_code == 200 and len(r.json()["gifts"]["to"]) == 2, r.text)
world.asked = 0
together(6, lambda i: post("gifts", s, to=[DEO, EVA]))
check("e um pedido só ao dimdim pra cada (o limite dele é por dia)", world.asked == 2, world.asked)
got = {a: (world.coins.get(a, 0) - start[a]) / COIN for a in start}
check("6 toques juntos: cada um recebe 20, uma vez", got == {BIA: 20, CAU: 20, DEO: 20, EVA: 20, FIA: 0, GIL: 0}, got)
world.relay = "limit"
r = post("gifts", s, to=GIL)
check("dimdim no limite do dia: explica, e a escolha fica guardada", r.status_code == 409 and "amanhã" in r.text
      and look(s)["gifts"]["to"][-1]["st"] == "waiting", r.text)
world.relay = "ok"
r = post("gifts", s)
check("tentar de novo entrega", r.status_code == 200 and world.coins[GIL] - start[GIL] == 20 * COIN, r.text)
check("a sexta pessoa não cabe", post("gifts", s, to=FIA).status_code == 400)
check("saiu da conta do sabiá: 100 no total", sum(world.coins.get(a, 0) - start[a] for a in start) == 100 * COIN
      and all(g["st"] == "done" for g in look(s)["gifts"]["to"]), look(s)["gifts"])
s = bought(CAU)
publish(s)
start = world.coins[DEO]
world.relay = "timeout_after"
r = post("gifts", s, to=DEO)
world.relay = "ok"
check("o dimdim entregou e não respondeu: avisa", r.status_code == 409 and "2 minutos" in r.text, r.text)
r = post("gifts", s)
check("e tentar de novo não paga duas vezes", world.coins[DEO] == start + 20 * COIN and look(s)["gifts"]["to"][0]["st"] == "done", r.text)
world.relay = "timeout_before"
post("gifts", s, to=EVA)
world.relay = "ok"
n = len(world.relayed)
post("gifts", s)
check("não respondeu: espera antes de mandar de novo", len(world.relayed) == n)
pid = orders.find(s)[0]
orders._slot(pid, 1, at=int(time.time()) - orders.RESEND - 1)
post("gifts", s)
check("depois da espera, manda", len(world.relayed) == n + 1 and look(s)["gifts"]["to"][1]["st"] == "done")
world.relay = "error_after"
r = post("gifts", s, to=GIL)
check("o dimdim diz que deu erro, mas as moedas foram: a página vê sozinha", r.status_code == 409
      and look(s)["gifts"]["to"][2]["st"] == "done", look(s)["gifts"])
world.relay = "busy"
r = post("gifts", s, to=FIA)
world.relay = "ok"
check("um engasgo do dimdim não é “amanhã”", r.status_code == 409 and "amanhã" not in r.text and post("gifts", s).status_code == 200, r.text)
s = bought(STRANGER)
publish(s)
check("quem pagou não está no dimdim: explica o que fazer", post("gifts", s, to=BIA).status_code == 409
      and "Ligue a carteira" in post("gifts", s, to=BIA).text)
s = bought(ANA_WALLET)
publish(s)
world.dimdim_down = True
forget()
r = post("gifts", s, to=BIA)
check("dimdim fora do ar: ninguém é aceito sem conferir quem é", r.status_code == 409 and look(s)["gifts"]["to"] == [], r.text)
world.dimdim_down = False
forget()
who = {p["address"].lower() for p in client.get("/api/order/people", headers={"X-Order": s}).json()}
check("pagou com a carteira ligada: a conta da pessoa também não ganha", ANA not in who and post("gifts", s, to=ANA).status_code == 400)
s = bought(ANA)
publish(s)
left, world.coins[SABIA], Config.HIDRO["minter"] = world.coins[SABIA], COIN, ""
r = post("gifts", s, to=BIA)
world.coins[SABIA], Config.HIDRO["minter"] = left, MINTER
check("sabiá sem moedas e sem por onde criar: explica e guarda a escolha", r.status_code == 409 and "sem moedas" in r.text
      and look(s)["gifts"]["to"] and not world.mint_posts, r.text)
Config.HIDRO["gift_each"], Config.HIDRO["price"] = "9", "70"
o = look(s)
check("mudar o preço não muda o que já foi pago", (o["gifts"]["each"], o["gifts"]["total"], o["price"]) == ("20", "100", "20"), o["gifts"])
Config.HIDRO["gift_each"], Config.HIDRO["price"] = "20", "20"

s, unused, owing = bought(ANA), bought(ANA), bought(ANA)
publish(s)
publish(owing)
world.relay = "limit"
post("gifts", owing, to=BIA)
world.relay = "ok"
Config.SABIA_WALLET_KEY = "0x" + "11" * 32
world.members.append({"address": coin.account(), "name": "sabiá novo", "wallets": []})
forget()
check("carteira do sabiá trocada: o que foi pago à antiga publica, mas não sai dinheiro da nova",
      publish(s, "whatsapp").status_code == 200 and "conta antiga" in post("gifts", s, to=BIA).text
      and "conta antiga" in look(s)["gifts"]["why"] and look(secret())["account"] == coin.account() and coin.payments() == {})
world.asked = 0
check("…nem devolução, nem presente que estava pra sair, e o pedido não é cancelado à toa", "conta antiga" in post("refund", unused).text
      and "conta antiga" in post("gifts", owing).text and world.asked == 0 and publish(unused).status_code == 200)
Config.SABIA_WALLET_KEY = KEY
world.members.pop()
forget()

print("\n9) devolução")
s = bought(DEO)
have = world.coins.get(DEO, 0)
together(6, lambda i: post("refund", s))
check("nada saiu: os 20 voltam, uma vez só", world.coins[DEO] == have + 20 * COIN, (world.coins[DEO] - have) / COIN)
s = bought(DEO)
have = world.coins[DEO]
world.relay = "limit"
r = post("refund", s)
check("dimdim no limite do dia: a devolução fica marcada", r.status_code == 409 and look(s)["returned"]["st"] == "waiting"
      and world.coins[DEO] == have and publish(s).status_code == 402, r.text)
world.relay = "ok"
check("e pedir de novo devolve", post("refund", s).status_code == 200 and world.coins[DEO] == have + 20 * COIN)
other = bought(CAU)
wrong = world.pay(CAU, "7", text=look(other)["message"])
world.relay = "limit"
post("refund", other, payment=wrong)
check("a devolução de um valor errado que o dimdim recusou continua por fazer", look(other)["extras"][0]["st"] == "waiting", look(other)["extras"])
world.relay = "ok"
check("…e dá pra pedir de novo", post("refund", other, payment=wrong).status_code == 200 and look(other)["extras"][0]["st"] == "done")
o = look(s)
check("pedido devolvido não publica nem presenteia", publish(s).status_code == 402 and o["returned"]["st"] == "done"
      and not o["gifts"]["open"] and post("gifts", s, to=BIA).status_code == 402, o)
world.pay(DEO, text=o["message"])
check("pagar de novo com o código velho: dá pra devolver", look(s)["extras"][0]["st"] == "waiting"
      and post("refund", s, payment=look(s)["extras"][0]["payment"]).status_code == 200)
s = bought(DEO)
publish(s)
check("depois de sair: não devolve", post("refund", s).status_code == 409 and not look(s)["refundable"])
both = 0
for i in range(12):
    payer = person(0x5000 + i)
    s = bought(payer)
    slow["telegram"] = 0.02
    have, n = world.coins.get(payer, 0), len(OUT)
    got = together(2, lambda i: (publish(s) if i else post("refund", s)).status_code)
    both += (world.coins.get(payer, 0) > have) and len(OUT) > n
    if len(OUT) == n and world.coins.get(payer, 0) == have:
        both += 100                   # nem um nem outro também é defeito
slow["telegram"] = 0
check("publicar e devolver ao mesmo tempo: sempre um dos dois, nunca os dois", both == 0, both)
s = secret()
pid = world.pay(EVA, text=look(s)["message"])
def row(pid: str, q: str = "") -> dict:
    """A linha deste pagamento na lista de quem cuida."""
    got = client.get("/api/orders", params={"q": q} if q else {}, headers=basic(ADMIN)).json()["payments"]
    return next((p for p in got if p["payment"] == pid), {})


give_back = lambda pid: client.post("/api/orders/refund", data={"payment": pid}, headers=basic(ADMIN))  # noqa: E731
check("quem cuida vê o pagamento sem pedido", row(pid)["returned"] == "" and not row(pid)["order"] and row(pid)["name"] == "Eva", row(pid))
have = world.coins.get(EVA, 0)
world.relay = "limit"
r = give_back(pid)
world.relay = "ok"
check("o dimdim recusou: a lista não diz que devolveu", r.status_code == 409 and row(pid)["returned"] == "waiting"
      and world.coins.get(EVA, 0) == have, row(pid))
r = give_back(pid)
check("quem cuida devolve um pagamento sem pedido", r.status_code == 200 and world.coins[EVA] == have + 20 * COIN, r.text)
check("e aí o código não vale mais", not look(s)["paid"])
check("a lista de quem cuida conta a história", row(pid)["returned"] == "done" and not row(pid)["order"], row(pid))

lost = world.pay(FIA, text="esqueci o código")
for _ in range(60):
    world.pay(STRANGER, "1")
coin._looked = float("-inf")
found = {q: bool(row(lost, q)) for q in ("", "ESQUECI O CODIGO", "BIA", FIA, lost[-9:], "0x" + lost[:64], "eva")}
check("sessenta pagamentos depois ele some da lista, e a busca acha: pela mensagem, pelo nome, pelo endereço, pela transação",
      list(found.values()) == [False, True, True, True, True, True, False], found)
hog = person(0x7000)
bills = [bought(hog, amount="20") for _ in range(orders.MAX_REFUNDS + 1)]
n = len(world.relayed)
codes = [r.status_code for r in together(len(bills), lambda i: post("refund", bills[i]))]
left = next(s for s, c in zip(bills, codes) if c != 200)
check("uma pessoa sozinha não gasta os envios do dia de todo mundo", sorted(codes) == [200] * orders.MAX_REFUNDS + [429]
      and len(world.relayed) == n + orders.MAX_REFUNDS and look(left)["returned"]["st"] == "waiting", codes)
s, world.relay = bought(person(0x7001)), "busy"
for _ in range(orders.MAX_REFUNDS + 1):
    post("refund", s)
world.relay = "ok"
check("insistir numa devolução que o dimdim recusou não gasta as do dia", post("refund", s).status_code == 200, look(s)["returned"])
check("…e isso não atrapalha os outros, nem quem cuida", post("refund", bought(GIL)).status_code == 200
      and give_back(orders.find(left)[0]).status_code == 200 and world.coins[hog] == 20 * COIN * len(bills))

print("\n10) apagar")
s, thief = bought(ANA), bought(BIA)
iri = publish(s, text="com erro").json()["iri"]
erase = lambda h: client.post("/api/announcements/delete", data={"iri": iri}, headers=h)  # noqa: E731
check("outro pedido não apaga o meu", erase({"X-Order": thief}).status_code == 403)
check("o robô não apaga o que não publicou", erase(basic(BOT)).status_code == 403)
NET["telegram"] = "refuse"
check("a rede não deixou apagar: continua no ar", erase({"X-Order": s}).status_code == 422
      and look(s)["channels"]["telegram"]["st"] == "sent")
NET["telegram"] = "ok"
check("quem publicou apaga", erase({"X-Order": s}).status_code == 200 and look(s)["channels"]["telegram"]["st"] == "deleted")
check("apagado não dá presente nem dinheiro de volta", post("gifts", s, to=BIA).status_code == 409 and post("refund", s).status_code == 409)
iri = publish(s, text="corrigido").json()["iri"]
check("e publica corrigido", look(s)["channels"]["telegram"]["st"] == "sent" and look(s)["gifts"]["open"]
      and look(s)["channels"]["telegram"]["left"] == 1, look(s)["channels"])
erase({"X-Order": s})
iri = publish(s, text="corrigido de novo").json()["iri"]
check("…e mais uma vez: são três publicações por rede nas 24 horas", look(s)["channels"]["telegram"]["st"] == "sent"
      and (look(s)["channels"]["telegram"]["left"], look(s)["channels"]["telegram"]["again"]) == (0, False), look(s)["channels"])
erase({"X-Order": s})
n = len(OUT)
r = publish(s)
check("mais que isso, não", r.status_code == 409 and r.json()["error"] ==
      "Este pedido já publicou três vezes nesta rede. Pra publicar outra vez, faça outro pedido." and len(OUT) == n, r.text)
s = bought(ANA)
iri = publish(s).json()["iri"]
post("gifts", s, to=BIA)
check("depois de dar presente, quem publicou não apaga", erase({"X-Order": s}).status_code == 403)
NET["telegram"] = "gone"
check("quem cuida apaga (e o que já sumiu da rede conta como apagado)", erase(basic(ADMIN)).status_code == 200)
NET["telegram"] = "ok"
check("e isso fecha os presentes que faltavam", post("gifts", s, to=CAU).status_code == 409 and not look(s)["gifts"]["open"])
returns = lambda s: give_back(orders.find(s)[0]).status_code  # noqa: E731
check("com presente dado, nem quem cuida devolve", returns(s) == 409)
s = bought(ANA)
iri = publish(s).json()["iri"]
check("com o anúncio no ar, nem quem cuida devolve", returns(s) == 409)
erase(basic(ADMIN))
have = world.coins.get(ANA, 0)
check("apagado o anúncio, quem cuida pode devolver", returns(s) == 200 and world.coins[ANA] == have + 20 * COIN)

wipe = lambda iri, h: client.post("/api/announcements/delete", data={"iri": iri}, headers=h)  # noqa: E731
on_list = lambda channel, iri: iri in client.get("/api/announcements", params={"channel": channel}).text  # noqa: E731
s, n = bought(ANA), len(CHAT)
iri = publish(s, images=4, text="álbum").json()["iri"]
check("um álbum no Telegram são várias mensagens", len(CHAT) == n + 4)
check("…e apagar tira todas", wipe(iri, {"X-Order": s}).status_code == 200 and len(CHAT) == n, CHAT)
s = bought(ANA)
first = publish(s, text="o primeiro").json()["iri"]
release(s)
second = publish(s, text="o corrigido").json()["iri"]
check("quem cuida apaga o primeiro anúncio: o segundo, que está no ar, continua valendo", wipe(first, basic(ADMIN)).status_code == 200
      and on_air(s, "telegram")["st"] == "sent" and look(s)["gifts"]["open"] and returns(s) == 409, look(s)["channels"])
s = bought(ANA)
iri, chain = publish(s, text="da rede velha").json()["iri"], Config.HIDRO["chain"]
Config.HIDRO["chain"] = 10201
check("anúncio pago numa rede da moeda que ficou pra trás: quem cuida apaga, e o registro sai",
      wipe(iri, basic(ADMIN)).status_code == 200 and not on_list("telegram", iri))
Config.HIDRO["chain"] = chain
s = bought(ANA)
iri, n = publish(s, text="estado caiu").json()["iri"], len(CHAT)
state.change = failing(lambda k, d: k.startswith("orders/") and any(c.get("st") == "deleted" for c in d["channels"].values()))
r = wipe(iri, {"X-Order": s})
state.change = real_change
check("apagou na rede e não deu pra anotar: a pessoa vê o erro, e o registro fica", r.status_code == 409 and "Apaguei na rede" in r.text
      and len(CHAT) == n - 1
      and on_list("telegram", iri) and on_air(s, "telegram")["st"] == "deleting", r.text)
check("…e apagar de novo termina", wipe(iri, {"X-Order": s}).status_code == 200 and on_air(s, "telegram")["st"] == "deleted"
      and not on_list("telegram", iri))
s = bought(ANA)
publish(s, text="morreu apagando")
edit_channel(s, "telegram", st="deleting", at=int(time.time()) - orders.DEAD - 1)
check("morreu no meio de apagar: conta como no ar, e nada fica preso", look(s)["gifts"]["open"] and post("gifts", s, to=BIA).status_code == 200)
s = bought(ANA)
iri = publish(s, "gcal", title="Pedal", event_start="2027-01-10T08:00").json()["iri"]
NET["calendar"] = "refuse"
r = wipe(iri, {"X-Order": s})
check("a Agenda não achou o evento: pode ser falta de acesso, então não conta como apagado", r.status_code == 422
      and on_list("gcal", iri) and on_air(s, "gcal")["st"] == "sent", r.text)
NET["calendar"] = "gone"
check("…já apagado por lá, conta", wipe(iri, {"X-Order": s}).status_code == 200 and not on_list("gcal", iri))
NET["calendar"] = "ok"
s, n = bought(ANA), len(CHAT)
iri = publish(s, text="de ontem").json()["iri"]
ttl_store.update(lambda g: g.set((ttl_store.URIRef(iri), ttl_store.DCTERMS.date,
                                  ttl_store.Literal("2026-01-01T00:00:00+00:00", datatype=ttl_store.XSD.dateTime))))
r = wipe(iri, {"X-Order": s})
check("passadas 24 horas, só quem cuida apaga", r.status_code == 403 and "24h" in r.text and len(CHAT) == n + 1
      and wipe(iri, basic(ADMIN)).status_code == 200 and len(CHAT) == n, r.text)
s = bought(ANA)
r = publish(s, "instagram", images=1, caption="post pago")
short = r.json()["iri"].rsplit("ig-", 1)[-1]
gone = lambda h: client.post("/api/posts/delete", data={"shortcode": short}, headers=h)  # noqa: E731
check("Instagram: mesmas regras", gone({"X-Order": thief}).status_code == 403 and gone(basic(BOT)).status_code == 403
      and gone({"X-Order": s}).status_code == 200 and look(s)["channels"]["instagram"]["st"] == "deleted")
s = bought(ANA)
short = publish(s, "instagram", images=1, caption="popular").json()["iri"].rsplit("ig-", 1)[-1]
MEDIA[short]["likes"] = 5
check("com 5 curtidas, quem pagou não apaga mais", gone({"X-Order": s}).status_code == 403 and "gone" not in MEDIA[short])
check("…quem cuida, sim, e o pedido fica sabendo", gone(basic(ADMIN)).status_code == 200 and MEDIA[short]["gone"]
      and on_air(s, "instagram")["st"] == "deleted")
s = bought(ANA)
short = publish(s, "instagram", images=1, caption="sem resposta ao apagar").json()["iri"].rsplit("ig-", 1)[-1]
NET["instagram"] = "timeout_before"
r = gone({"X-Order": s})
check("o Instagram não respondeu ao apagar: continua no ar, e diz o que fazer", r.status_code == 422 and "Tente apagar de novo" in r.text
      and on_air(s, "instagram")["st"] == "sent", r.text)
NET["instagram"], IG["lost_access"] = "ok", True
r = gone({"X-Order": s})
check("o token de apagar perdeu o acesso: não diz que apagou", r.status_code == 422 and "continua no ar" in r.text
      and on_air(s, "instagram")["st"] == "sent" and short in client.get("/api/posts").text, r.text)
for broke in (TimeoutError("timed out"), instagram.urllib.error.HTTPError("", 400, "", {}, io.BytesIO(b'{"error": {"code": 190}}'))):
    silent(lambda path: path == short, broke)
    r = gone({"X-Order": s})
    check("…nem quando o de publicar também não responde", r.status_code == 422 and "Não consegui conferir" in r.text
          and on_air(s, "instagram")["st"] == "sent" and short in client.get("/api/posts").text, r.text)
IG["lost_access"], instagram._get = False, real_get
MEDIA[short]["gone"] = True
check("…e o que alguém já apagou por lá, sai", gone({"X-Order": s}).status_code == 200 and on_air(s, "instagram")["st"] == "deleted")
s = bought(ANA)
NET["instagram"], IG["blind"] = "timeout_after", True
r = publish(s, "instagram", images=1, caption="saiu, mas não aparece")
NET["instagram"], IG["blind"] = "ok", False
short = r.json()["iri"].rsplit("ig-", 1)[-1]
check("saiu e o Instagram não disse qual é: publicado, sem link", r.status_code == 200 and on_air(s, "instagram")["url"] == "", r.text)
r = gone({"X-Order": s})
check("…e quem pagou não consegue “apagar” o que o sabiá não sabe qual é", r.status_code == 409 and "Não sei qual" in r.text
      and on_air(s, "instagram")["st"] == "sent", r.text)
r = gone(basic(ADMIN))
check("…quem cuida tira da lista (o aviso de que o post pode seguir no ar fica na página)", r.status_code == 200
      and not r.json()["instagram"]["deleted"] and on_air(s, "instagram")["st"] == "deleted", r.text)
iri = publish(basic(BOT), text="do robô").json()["iri"]
check("o robô apaga o que publicou", erase(basic(BOT)).status_code == 200)
iri = publish(basic(BOT), text="rascunho do robô", posted=False).json()["iri"]
check("e os rascunhos dele", erase(basic(BOT)).status_code == 200)

print("\n11) quem cuida do sabiá publica sem pagar, e o destino do e-mail é só dele")
check("publica, quantas vezes quiser", all(publish(basic(ADMIN), text="urgente").status_code == 200 for _ in range(2)))
seen = {}
channels.publish = lambda ch, **k: seen.update(k) or {"id": "1", "permalink": "", "dry_run": False}
publish(bought(), to="spam@example.org", subreddit="outro")
check("com pedido pago, o destino é o do coletivo", (seen["to"], seen["subreddit"]) == ("", ""), seen)
publish(basic(ADMIN), to="lista@example.org")
check("quem cuida escolhe", seen["to"] == "lista@example.org")
channels.publish = real_send

print("\n12) gravações ao mesmo tempo não se apagam")
real_write = main.storage.write_ttl
main.storage.write_ttl = ttl_store.storage.write_ttl = lambda text, v: (real_sleep(0.05), real_write(text, v))[1]
texts = [f"simultâneo {i}" for i in range(6)]
together(6, lambda i: ttl_store.add_channel_announcement("telegram", f"junto-{i}", text=texts[i], is_posted=False))
main.storage.write_ttl = ttl_store.storage.write_ttl = real_write
listed = {a["text"] for a in client.get("/api/announcements", params={"channel": "telegram"}).json()}
check("6 anúncios gravados juntos: os 6 ficam", set(texts) <= listed, set(texts) - listed)
real_read, data = Path.read_text, Path(Config.DATA_TTL)


def read_then_someone_saves(self, *a, **k):
    text = real_read(self, *a, **k)
    if self == data:
        Path.read_text = real_read
        data.write_text(text + "# outro\n", encoding="utf-8")
    return text


Path.read_text = read_then_someone_saves
before, version = main.storage.read_ttl()
check("alguém grava no instante em que se lê: o velho não passa por cima", not main.storage.write_ttl(before, version)
      and data.read_text(encoding="utf-8").endswith("# outro\n"))
total = together(20, lambda i: state.change("contador", lambda d: {"n": (d or {"n": 0})["n"] + 1}))
check("20 somas juntas dão 20", state.read("contador") == {"n": 20}, state.read("contador"))


class FakeBucket:
    """O Cloud Storage: grava só na geração certa, e às vezes perde a resposta de uma gravação que deu
    certo (o cliente repete sozinho e recebe 412)."""

    def __init__(self):
        self.data, self.lock, self.lose = {}, threading.Lock(), 0

    def blob(self, key):
        return FakeBlob(self, key)

    def list_blobs(self, prefix, timeout=None):
        return [FakeBlob(self, k) for k in self.data if k.startswith(prefix)]


class FakeBlob:
    def __init__(self, bucket, name):
        self.bucket, self.name, self.generation, self.cache_control = bucket, name, None, None

    def download_as_bytes(self, timeout=None):
        from google.api_core.exceptions import NotFound
        with self.bucket.lock:
            if self.name not in self.bucket.data:
                raise NotFound("não existe")
            data, self.generation = self.bucket.data[self.name]
        real_sleep(0.005)
        return data

    def upload_from_string(self, data, content_type, if_generation_match, timeout=None):
        from google.api_core.exceptions import PreconditionFailed
        with self.bucket.lock:
            if self.bucket.data.get(self.name, (None, 0))[1] != if_generation_match:
                raise PreconditionFailed("412")
            self.bucket.data[self.name] = (data.encode(), if_generation_match + 1)
            if self.bucket.lose:
                self.bucket.lose -= 1
                raise PreconditionFailed("412 na repetição de uma gravação que tinha dado certo")


old_store = state._store
gcs = state._Gcs.__new__(state._Gcs)
gcs.bucket = FakeBucket()
state._store = gcs
forget()
s = bought(ANA)
check("com o Cloud Storage: pedido, publicação e presente", publish(s).status_code == 200
      and post("gifts", s, to=BIA).status_code == 200 and look(s)["gifts"]["to"][0]["st"] == "done", look(s))
together(8, lambda i: state.change("contador", lambda d: {"n": (d or {"n": 0})["n"] + 1}))
check("8 somas juntas no Cloud Storage dão 8", state.read("contador") == {"n": 8}, state.read("contador"))
Config.DATA_TTL, local = "gs://balde/dados.ttl", Config.DATA_TTL
import google.cloud.storage as _gcs_lib  # noqa: E402
_gcs_lib.Client, real_client = (lambda: type("C", (), {"bucket": lambda self, name: gcs.bucket})()), _gcs_lib.Client
together(6, lambda i: ttl_store.add_channel_announcement("telegram", f"nuvem-{i}", text=f"nuvem {i}", is_posted=False))
check("6 anúncios gravados juntos no Cloud Storage: os 6 ficam", {f"nuvem {i}" for i in range(6)}
      == {a["text"] for a in ttl_store.channel_announcements(ttl_store.load_dataset(), "telegram")})
Config.DATA_TTL, _gcs_lib.Client = local, real_client
for step in ("__init__", "sending", "sent"):
    def losing(self, *a, _real=getattr(orders.Ticket, step), **k):
        gcs.bucket.lose = 2
        _real(self, *a, **k)
        gcs.bucket.lose = 0
    real_step = getattr(orders.Ticket, step)
    setattr(orders.Ticket, step, losing)
    s = bought(ANA)
    r = publish(s, text=f"resposta perdida em {step}.")
    setattr(orders.Ticket, step, real_step)
    check(f"gravação que deu certo e perdeu a resposta não trava nem repete ({step})", r.status_code == 200
          and sent_count(f"resposta perdida em {step}.") == 1 and look(s)["channels"]["telegram"]["st"] == "sent"
          and orders.find(s)[1]["channels"]["telegram"]["posts"] == 1, (r.text, orders.find(s)[1]))
have = world.coins[BIA]
gcs.bucket.lose = 4
post("gifts", s, to=[BIA])
gcs.bucket.lose = 0
post("gifts", s)
check("…nem paga duas vezes", world.coins[BIA] == have + 20 * COIN and len(look(s)["gifts"]["to"]) == 1, look(s)["gifts"])
state._store = old_store
forget()

print("\n13) sugestão de alt e renovação do token")
main.alt_ai.suggest_alt = lambda *a, **k: "ciclistas na ponte"
ask = lambda h=None: client.post("/api/alt-suggest", files={"image": ("f.png", PNG, "image/png")}, headers=h or {}).status_code  # noqa: E731
main.ALT_PER_DAY = 3
check("teto por dia pra todo mundo", [ask() for _ in range(5)] == [200, 200, 200, 429, 429])
check("menos pra quem cuida", ask(basic(ADMIN)) == 200)
tokens._write_env = lambda k, v: 1 / 0
r = client.post("/api/token-refresh")
check("renovar sem conseguir guardar é falha (o job fica vermelho)", r.status_code == 502 and r.json()["persist_error"], r.text)

print("\n14) o que entra e o que sai")
check("o Reel não promete mais do que o Cloud Run deixa passar", ttl_store.media_specs()["reel"]["max_video_bytes"] <= 31 * 2 ** 20)
read, real_blobs = [], main._blobs
main._blobs = lambda *a, **k: read.append(1) or real_blobs(*a, **k)
codes = [publish(secret(), "reel", images=1, file=film).status_code, publish(secret(), "instagram", images=1).status_code]
check("sem pagamento, nem lê os arquivos: a memória é de todo mundo", codes == [402, 402] and not read, codes)
main._blobs = real_blobs
check("nenhuma página que rode script de fora", all(client.get(p).status_code == 404 for p in ("/docs", "/redoc", "/openapi.json")))
s, n = bought(ANA), len(CONTAINERS)
publish(s, "instagram", images=10, tagged="amiga", collaborators="conta_ruim")     # o álbum é recusado, e ele tenta sem ela
check("uma pessoa sozinha não gasta a cota do dia do Instagram",
      (orders.MAX_REFUNDS + 1) * max(orders.WINDOW_TRIES, orders.MAX_TRIES) * (len(CONTAINERS) - n) <= 400
      and len(CONTAINERS) - n <= orders.IMAGES, len(CONTAINERS) - n)
s, n = bought(ANA), len(CONTAINERS)
publish(s, "instagram", images=10, tagged="conta_ruim", collaborators="conta_ruim")   # recusado com tudo, sem as marcações, sem ninguém
check("…nem no pior caso de uma tentativa (o carrossel refeito duas vezes)", len(CONTAINERS) - n <= orders.IMAGES
      and (orders.MAX_REFUNDS + 1) * max(orders.WINDOW_TRIES, orders.MAX_TRIES) * orders.IMAGES <= 400, len(CONTAINERS) - n)
check("…e a conta fecha com os números de agora", (orders.MAX_REFUNDS + 1) * orders.WINDOW_TRIES * 11 <= 400
      and (orders.WINDOW_POSTS, orders.WINDOW_TRIES, orders.MAX_POSTS, orders.MAX_TRIES) == (3, 5, 2, 5))
matrix = lambda file: publish(basic(ADMIN), "universal", images=1, file=file, blocks="oi")  # noqa: E731
for mime in ("text/html", "image/svg+xml", "application/xhtml+xml", "application/octet-stream"):
    evil = ("foto.jpg", b"<script>alert(1)</script>", mime)
    check(f"arquivo {mime} é recusado", matrix(evil).status_code == 400 and publish(basic(ADMIN), "instagram", images=1, file=evil).status_code == 400
          and publish(basic(ADMIN), images=1, file=evil).status_code == 400)
iri = matrix(("f.jpg", PNG, "image/jpeg")).json()["iri"]
picture = lambda: client.get("/api/universal/image", params={"iri": iri, "i": 0})  # noqa: E731
check("imagem sai como imagem", picture().headers["content-type"] == "image/jpeg")
real_image = main.storage.read_image
main.storage.read_image = lambda url: (b"<script>alert(1)</script>", "text/html")
check("o que já estava guardado com outro formato não sai como página", picture().headers["content-type"] == "application/octet-stream"
      and picture().headers["x-content-type-options"] == "nosniff")
main.storage.read_image = real_image
for name in ("nota.exe", "foto.a b", "foto.<b>", "foto.{x}", "foto.`", "x" * 300 + ".html"):
    r = publish(bought(person(0x8000)), "instagram", images=1, file=(name, PNG, "image/png"), caption=f"nome {name[:9]}")
    check(f"nome de arquivo {name[:12]!r} não vai parar em lugar nenhum", r.status_code == 200 and r.json()["warning"] == ""
          and r.json()["image_urls"][0].endswith("-1.png"), r.text)
r = publish(bought(person(0x8001)), "instagram", images=1, caption="palavra " * 260)
check("legenda comprida numa linha só: o nome do arquivo cabe no Cloud Storage", r.status_code == 200
      and len(r.json()["image_urls"][0].rsplit("/", 1)[1]) < 120, r.text)
Config.SMTP_HOST, Config.EMAIL_FROM, Config.EMAIL_TO = "smtp", "sabia@example", "ana@example;bia@example"
r = client.get("/api/config")
check("a lista de e-mails não sai na resposta pública", r.json()["channels"]["email"] == {"configured": True, "target": "a lista do coletivo"}
      and "ana@example" not in r.text)
Config.SMTP_HOST = Config.EMAIL_FROM = Config.EMAIL_TO = ""

builds, real_grid = [], main._classified_grid
main._classified_grid = lambda g: (builds.append(1), real_sleep(0.2), ["grade"])[2]
main._grid_changed()
check("a grade é montada uma vez, por mais gente que chegue junto", together(12, lambda i: client.get("/api/posts").json()) == [["grade"]] * 12
      and len(builds) == 1, len(builds))
main._grid = (main._grid[0] - 100, ["a de antes"])
got = [g[0] for g in together(8, lambda i: client.get("/api/posts").json())]
check("…e quem chega durante a montagem leva a anterior, sem esperar", len(builds) == 2 and got.count("a de antes") >= 6, got)
main._classified_grid = real_grid
main._grid_changed()

import pyshacl  # noqa: E402
inside, worst, real_shacl = [0], [0], pyshacl.validate


def one_at_a_time(data, **k):
    inside[0] += 1
    worst[0] = max(worst[0], inside[0])
    real_sleep(0.15)
    inside[0] -= 1
    return True, ttl_store.rdflib.Graph(), ""


pyshacl.validate = one_at_a_time
together(4, lambda i: real_validate("") if i % 2 else ttl_store.classify(ttl_store.rdflib.Graph()))
pyshacl.validate = real_shacl
check("a conferência do dataset é uma de cada vez (duas juntas estragam o leitor dela)", worst[0] == 1, worst)
off, ttl_store.validate = ttl_store.validate, lambda ttl: 1 / 0
r = publish(bought(person(0x8002)), text="sem conferência")
check("a conferência caiu depois de gravar: o anúncio está na lista, e ninguém diz que não", r.status_code == 200
      and r.json()["warning"] == "" and on_list("telegram", r.json()["iri"]), r.text)
check("…e a matriz também", matrix(("f.jpg", PNG, "image/jpeg")).status_code == 200)
ttl_store.validate = off

# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n15) a página")
r = client.get("/")
page, policy = r.text, r.headers["content-security-policy"]
own = re.findall(r"<script>(.*?)</script>", page, re.S)
check("a política do navegador aceita os scripts da página, e só eles", own and all(
    base64.b64encode(hashlib.sha256(c.encode()).digest()).decode() in policy for c in own)
      and "unsafe" not in policy.split("script-src")[1].split(";")[0], policy)
STATIC = Path(main.APP_DIR) / "static"
mine = {f.name: f.read_text(encoding="utf-8") for f in STATIC.iterdir() if f.suffix in (".html", ".js")}
check("nenhum onclick= escrito no HTML (a política não deixaria rodar)",
      not [(n, m) for n, t in mine.items() for m in re.findall(r"<[a-z]+[^<>]*\son[a-z]+=[\"'`]", t)])
asked = re.findall(r'"/static/([^"?]+)([^"]*)"', page)
check("cada arquivo vem com a versão certa (senão o navegador fica com o velho)", asked and all(
    v == "?v=" + hashlib.sha256((STATIC / n).read_bytes()).hexdigest()[:8] for n, v in asked), asked)

# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n16) as 24 horas do pedido e a semana dos presentes")
Config.HIDRO["mode"] = "pago"
NET.update(telegram="ok", instagram="ok", whapi="ok", calendar="ok")
world.relay = "ok"
forget()
OVER = "As 24 horas deste pedido acabaram. Pra publicar de novo, faça outro pedido."
doc = lambda s: orders.find(s)[1]  # noqa: E731


def edit_order(s: str, **info) -> None:
    """Muda campos do pedido guardado (None tira o campo): é assim que o tempo passa nos testes."""
    def change(d):
        for k, v in info.items():
            d.pop(k, None) if v is None else d.__setitem__(k, v)
        return d
    state.change(orders._order(orders.find(s)[0]), change)


s = bought(ANA)
d, o = doc(s), look(s)
check("um pedido novo tem prazo: 24 horas de quando o pagamento foi visto", d["until"] == d["at"] + 24 * 3600 == d["at"] + orders.WINDOW
      and "live" not in d and "gift_until" not in d, d)
check("a página recebe o relógio, o prazo e os presentes do pedido", abs(o["now"] - time.time()) < 5 and o["until"] == d["until"]
      and o["over"] is False and o["gifts"]["until"] is None
      and (o["price"], o["gifts"]["each"], o["gifts"]["people"], o["gifts"]["total"]) == ("20", "20", 5, "100"), o)
o = look(secret())
check("antes de pagar: sem prazo, com o preço e os presentes de agora", (o["until"], o["over"], o["price"], o["gifts"]["total"],
      o["gifts"]["until"]) == (None, False, "20", "100", None) and abs(o["now"] - time.time()) < 5, o)
NET["telegram"] = "refuse"
publish(s, text="vai falhar")
NET["telegram"] = "ok"
c = on_air(s, "telegram")
check("depois de uma recusa pode tentar de novo: gastou uma tentativa, não uma publicação", (c["st"], c["again"], c["left"])
      == ("failed", True, 3) and publish(s, text="agora vai").status_code == 200 and on_air(s, "telegram")["left"] == 2, c)
NET["whapi"] = "timeout_after"
r = publish(s, "whatsapp", text="saiu?")
NET["whapi"] = "ok"
check("em dúvida não publica de novo antes de conferir", r.json().get("unknown") and publish(s, "whatsapp").json().get("unknown"), r.text)
r = post("settle", s, channel="whatsapp", went_out="false")
c = on_air(s, "whatsapp")
check("depois de “não saiu” pode tentar de novo", r.status_code == 200 and (c["st"], c["again"], c["left"]) == ("failed", True, 3)
      and publish(s, "whatsapp", text="agora saiu").status_code == 200, c)
d = doc(s)
check("a primeira vez no ar numa rede social abre a semana dos presentes", abs(d["live"] - time.time()) < 60
      and d["gift_until"] == d["live"] + 7 * 86400 == d["live"] + orders.GIFT_WINDOW and look(s)["gifts"]["until"] == d["gift_until"], d)
edit_order(s, live=d["live"] - 1000, gift_until=d["gift_until"] - 1000)
wipe(on_air(s, "telegram")["iri"], {"X-Order": s})
wipe(on_air(s, "whatsapp")["iri"], {"X-Order": s})
kept = (doc(s)["live"], doc(s)["gift_until"])
publish(s, text="de novo no ar")
check("live e gift_until são escritos uma vez só, e apagar o anúncio não mexe neles", kept == (d["live"] - 1000, d["gift_until"] - 1000)
      == (doc(s)["live"], doc(s)["gift_until"]) and on_air(s, "telegram")["st"] == "sent", doc(s))
s = bought(BIA)
publish(s, "gcal", title="Pedal", event_start="2027-01-10T08:00")
check("só a agenda não abre a semana dos presentes", on_air(s, "gcal")["st"] == "sent" and "live" not in doc(s) and look(s)["gifts"]["until"] is None)

s = bought(ANA)
iri = publish(s, text="dentro do prazo").json()["iri"]
edit_order(s, until=int(time.time()) - 1)
read, real_blobs = [], main._blobs
main._blobs = lambda *a, **k: read.append(1) or real_blobs(*a, **k)
r = publish(s, "whatsapp", images=1)
main._blobs = real_blobs
check("depois das 24 horas: publicar é recusado com a frase certa, antes de ler os arquivos", r.status_code == 409
      and r.json()["error"] == OVER and r.json().get("over") is True and not read and "whatsapp" not in look(s)["channels"], r.text)
r = wipe(iri, {"X-Order": s})
check("…e apagar também", r.status_code == 403 and r.json()["error"] ==
      "As 24 horas deste pedido acabaram. Pra apagar agora, fale com quem cuida do sabiá." and on_air(s, "telegram")["st"] == "sent", r.text)
o = look(s)
check("a página sabe que acabou, e os presentes continuam abertos", o["over"] is True and o["channels"]["telegram"]["again"] is False
      and o["gifts"]["open"] and o["until"] < o["now"], o)
check("quem cuida do sabiá ainda apaga", wipe(iri, basic(ADMIN)).status_code == 200 and on_air(s, "telegram")["st"] == "deleted")
r = publish(s, text="depois do prazo")
check("apagado depois do prazo: não publica de novo com este pedido", r.status_code == 409 and r.json()["error"] == OVER
      and sent_count("depois do prazo") == 0, r.text)
payer = person(0x9001)
s = bought(payer)
NET["telegram"] = "refuse"
publish(s)
NET["telegram"] = "ok"
edit_order(s, until=int(time.time()) - 1)
have = world.coins.get(payer, 0)
check("nada saiu: o dinheiro volta também depois das 24 horas", look(s)["refundable"] and post("refund", s).status_code == 200
      and world.coins[payer] == have + 20 * COIN, look(s))
real_sending = orders.Ticket.sending


def late(by: int):
    def sending(self, ref=""):
        edit_order(s, until=int(time.time()) - by)       # o prazo acaba com a publicação no meio do caminho
        return real_sending(self, ref)
    return sending


s = bought(ANA)
orders.Ticket.sending = late(1)
r = publish(s, text="começou no prazo")
orders.Ticket.sending = real_sending
check("uma publicação que começou antes do fim termina, e abre os presentes", r.status_code == 200 and sent_count("começou no prazo") == 1
      and look(s)["gifts"]["open"] and "live" in doc(s) and look(s)["over"], r.text)
s = bought(ANA)
orders.Ticket.sending = late(orders.DEAD + 1)
r = publish(s, text="tarde demais")
orders.Ticket.sending = real_sending
o = look(s)
check("…mas nada passa do ponto sem volta 15 minutos depois do fim", r.status_code == 409 and r.json()["error"] == OVER
      and sent_count("tarde demais") == 0 and o["channels"]["telegram"]["st"] == "failed"
      and o["channels"]["telegram"]["again"] is False and o["refundable"], r.text)
s = bought(ANA)
NET["telegram"] = "timeout_after"
publish(s, text="em dúvida no fim do prazo")
NET["telegram"] = "ok"
edit_order(s, until=int(time.time()) - 1)
r = post("settle", s, channel="telegram", went_out="false")
o = look(s)
check("“não saiu” dito depois das 24 horas: aceito, sem prometer outra tentativa", r.status_code == 200
      and o["channels"]["telegram"]["st"] == "failed" and o["channels"]["telegram"]["again"] is False and not o["refundable"]
      and publish(s).json()["error"] == OVER, o)
s = bought(ANA)
NET["telegram"] = "timeout_after"
publish(s, text="em dúvida, e saiu")
NET["telegram"] = "ok"
left_at = doc(s)["channels"]["telegram"]["at"] - 500
edit_channel(s, "telegram", at=left_at)
edit_order(s, until=int(time.time()) - 1)
r = post("settle", s, channel="telegram", went_out="true")
check("“saiu” dito depois das 24 horas: abre os presentes, contados de quando saiu", r.status_code == 200 and look(s)["gifts"]["open"]
      and doc(s)["live"] == left_at and doc(s)["gift_until"] == left_at + 7 * 86400, doc(s))

s = bought(ANA)
publish(s)
world.relay = "limit"
post("gifts", s, to=BIA)
world.relay = "ok"
edit_order(s, gift_until=int(time.time()) - 1)
have = {a: world.coins.get(a, 0) for a in (BIA, CAU)}
r = post("gifts", s, to=CAU)
check("escolher alguém depois de uma semana: recusado", r.status_code == 409 and r.json()["error"] ==
      "O prazo pra dar os presentes deste anúncio acabou. Era de uma semana." and world.coins.get(CAU, 0) == have[CAU]
      and len(look(s)["gifts"]["to"]) == 1 and world.coins.get(BIA, 0) == have[BIA], r.text)
r = post("gifts", s)
check("o presente escolhido a tempo e ainda não entregue sai depois do prazo", r.status_code == 200
      and world.coins[BIA] == have[BIA] + 20 * COIN, r.text)
g = look(s)["gifts"]
check("a página vê o prazo fechado", g["open"] is False and g["why"] == "O prazo pra dar os presentes acabou."
      and g["until"] == doc(s)["gift_until"] and g["to"][0]["st"] == "done", g)
check("repetir quem já ganhou não é outro presente, nem erro", post("gifts", s, to=BIA).status_code == 200
      and len(look(s)["gifts"]["to"]) == 1 and world.coins[BIA] == have[BIA] + 20 * COIN)
edit_order(s, live=int(time.time()) - 8 * 86400, gift_until=None)
check("sem gift_until anotado, vale a primeira vez no ar mais uma semana", post("gifts", s, to=CAU).status_code == 409
      and look(s)["gifts"]["until"] == doc(s)["live"] + 7 * 86400 and not look(s)["gifts"]["open"])
edit_order(s, live=int(time.time()) - 6 * 86400)
check("…e dentro dela, dá", post("gifts", s, to=CAU).status_code == 200 and world.coins[CAU] == have[CAU] + 20 * COIN)
pid = orders.find(s)[0]
check("a lista de quem cuida traz os dois prazos", (row(pid)["until"], row(pid)["gift_until"]) == (doc(s)["until"], doc(s)["live"] + 7 * 86400), row(pid))

s = bought(ANA)
edit_order(s, until=None, value=str(50 * COIN), gift_each=str(4 * COIN), at=int(time.time()) - 40 * 86400)
o = look(s)
check("pedido de antes das 24 horas: sem prazo, com o preço e o presente que pagou", (o["until"], o["over"], o["price"],
      o["gifts"]["each"], o["gifts"]["total"], o["gifts"]["until"]) == (None, False, "50", "4", "20", None), o)
check("…publica quarenta dias depois", publish(s, "whatsapp", text="pedido antigo").status_code == 200)
iri = publish(s, text="pedido antigo").json()["iri"]
r = publish(s, text="pedido antigo")
check("…uma publicação em cada rede, com a frase de antes", r.status_code == 409 and r.json()["error"] ==
      "Um pagamento vale uma publicação em cada rede, e nesta já saiu." and on_air(s, "telegram")["left"] == 1, r.text)
check("…apaga, e publica corrigido", wipe(iri, {"X-Order": s}).status_code == 200 and on_air(s, "telegram")["again"]
      and wipe(publish(s, text="antigo corrigido").json()["iri"], {"X-Order": s}).status_code == 200)
r = publish(s, text="antigo, a terceira")
check("…duas publicações por rede, não três", r.status_code == 409 and "já publicou e corrigiu" in r.json()["error"]
      and (on_air(s, "telegram")["left"], on_air(s, "telegram")["again"]) == (0, False), r.text)
have = world.coins.get(BIA, 0)
r = post("gifts", s, to=BIA)
d = doc(s)
check("…e os presentes dele não têm prazo nem mudam de valor", r.status_code == 200 and world.coins[BIA] == have + 4 * COIN
      and "live" not in d and "gift_until" not in d and "until" not in d and look(s)["gifts"]["open"]
      and look(s)["gifts"]["until"] is None and row(orders.find(s)[0])["until"] is None, d)

a, b = bought(ANA), bought(BIA)
publish(a, "instagram", images=1, caption="mesma legenda, no mesmo minuto")
NET["instagram"] = "timeout_before"
r = publish(b, "instagram", images=1, caption="mesma legenda, no mesmo minuto")
NET["instagram"] = "ok"
check("dois pedidos, a mesma legenda, o segundo sem resposta e sem sair: não fica no ar com o post do primeiro",
      r.json().get("unknown") and on_air(b, "instagram")["st"] == "unknown" and not look(b)["gifts"]["open"]
      and "live" not in doc(b), r.text)
check("…nem quando pergunta de novo", post("settle", b, channel="instagram").json().get("unknown"))
age(b, 3600)
r = post("settle", b, channel="instagram")
check("…e depois de cinco minutos fica sabendo que não saiu, e pode tentar de novo", r.status_code == 200
      and on_air(b, "instagram")["st"] == "failed" and on_air(b, "instagram")["again"] and not look(b)["gifts"]["open"], r.text)
pid = orders.find(a)[0]
client.post("/api/orders/release", data={"payment": pid, "channel": "instagram"}, headers=basic(ADMIN))
NET["instagram"] = "timeout_before"
r = publish(a, "instagram", images=1, caption="mesma legenda, no mesmo minuto")
NET["instagram"] = "ok"
check("a segunda publicação de um pedido não fica com o post da primeira", r.json().get("unknown")
      and on_air(a, "instagram")["st"] == "unknown" and on_air(a, "instagram")["url"] == "", r.text)
first = {"order": pid, "channel": "instagram", "mark": "aaaaaaaaaaaa"}
check("um post tem um dono só, pra sempre", orders.take("M99999", first) and orders.take("M99999", first)
      and not orders.take("M99999", {**first, "mark": "bbbbbbbbbbbb"}) and not orders.take("M99999", {**first, "order": "0" * 64 + "-0"})
      and state.read("taken/m99999") == first)
check("…e quem pergunta “é meu?” ouve não: de outro pedido, de outra tentativa do mesmo, ou do dataset",
      orders.free(first)({"id": "M99999"}) and not orders.free({**first, "mark": "bbbbbbbbbbbb"})({"id": "M99999"})
      and not orders.free({**first, "order": "0" * 64 + "-0"})({"id": "M99999"}) and orders.free(first)({"id": "M100000"})
      and not orders.free(first, frozenset({"M100000"}))({"id": "M100000"}))
a, b = bought(ANA), bought(BIA)
NET["instagram"], IG["stuck"], IG["blind"] = "timeout_after", "FINISHED", True
publish(a, "instagram", images=1, caption="um post só, dois pedidos em dúvida")
NET["instagram"] = "timeout_before"
publish(b, "instagram", images=1, caption="um post só, dois pedidos em dúvida")
NET["instagram"], IG["stuck"], IG["blind"] = "ok", "", False
both = (on_air(a, "instagram")["st"], on_air(b, "instagram")["st"])
r = post("settle", b, channel="instagram")
check("dois pedidos em dúvida e um post só: o primeiro a perguntar fica com ele, e os presentes abrem", both == ("unknown", "unknown")
      and on_air(b, "instagram")["st"] == "sent" and on_air(b, "instagram")["url"].endswith(f"/M{len(MEDIA)}/")
      and look(b)["gifts"]["open"], (both, r.text))
age(a, 3600)
r = post("settle", a, channel="instagram")
check("…e o segundo fica sabendo que não saiu, com os presentes fechados", r.status_code == 200
      and on_air(a, "instagram")["st"] == "failed" and not look(a)["gifts"]["open"] and "live" not in doc(a), r.text)
publish(basic(ADMIN), "instagram", images=1, caption="de quem cuida, sem pedido")
b = bought(BIA)
NET["instagram"] = "timeout_before"
r = publish(b, "instagram", images=1, caption="de quem cuida, sem pedido")
NET["instagram"] = "ok"
age(b, 3600)
check("um post publicado sem pedido nunca vira o de um pedido", r.json().get("unknown")
      and post("settle", b, channel="instagram").status_code == 200 and on_air(b, "instagram")["st"] == "failed"
      and not look(b)["gifts"]["open"], r.text)
for mode, want in (("livre", {"mode": "livre", "closed": ""}),
                   ("senha", {"mode": "senha", "closed": "Publicar está fechado: por enquanto, só quem cuida do sabiá publica."})):
    Config.HIDRO["mode"] = mode
    cfg = client.get("/api/config").json()
    check(f"modo {mode}: /api/config é o de antes, chave por chave", cfg["access"] == want and sorted(cfg) == [
        "access", "alt_ai", "channels", "dry_run", "ig_user", "manage_token", "media", "using_gcs"], cfg)
Config.HIDRO["mode"] = "livre"
before = set(files())
r = publish(text="modo livre, como sempre")
check("modo livre: publica sem pedido e sem anotar pedido, dono de post nem moeda criada, como sempre", r.status_code == 200
      and sent_count("modo livre, como sempre") == 1
      and not [f for f in set(files()) - before if f.startswith(("orders/", "taken/", "mint/"))], (r.text, set(files()) - before))
Config.HIDRO["mode"] = "pago"

# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n17) criar as moedas que faltam")
coin._nap = lambda s: None            # nos testes ninguém espera de verdade
MKEY = coin._mint_key()
COMING = "As moedas deste presente estão a caminho. Volte em um minuto."
NOT_YET = "As moedas deste presente ainda não estão prontas. Volte em um minuto."
TOMORROW = "O sabiá já deu todos os presentes que podia hoje. Este está anotado: volte amanhã e toque em Tentar de novo."
BROKE = "A conta do sabiá está sem moedas pra isso agora. Fale com quem cuida dele."
DAY_OVER = "O dimdim já fez todos os envios de hoje pro sabiá. Tente de novo amanhã."
LATE = "O dimdim não respondeu a tempo. Espere uns 2 minutos e tente de novo."
FIVE = [BIA, CAU, DEO, EVA, GIL]
made = lambda n: [v for _, v, _ in world.minted[n:]]  # noqa: E731
signed = lambda p: len({m["nonce"] for m in world.mint_posts[p:]})  # noqa: E731
done = lambda s: [g["st"] for g in look(s)["gifts"]["to"]]  # noqa: E731


def on_air_order(who=ANA) -> str:
    s = bought(who)
    publish(s)
    return s


def account(have: int) -> tuple:
    """A conta do sabiá com tantas moedas, nenhum pedido de criar moedas vivo, e o dia do banco
    começando (400 pra criar). Devolve onde as listas do mundo estavam."""
    world.mint = world.relay = "ok"
    world.mint_days.clear()
    world.land()
    world.ahead(coin.MINT_LIFE + coin.MINT_GRACE + 5)     # o que estava assinado e não entrou, venceu
    world.head += coin.CONFIRM + 1                       # …e o que entrou está fundo na rede
    world.coins[SABIA] = have * COIN
    return len(world.minted), len(world.mint_posts)


def again(s: str, i: int = 0) -> None:
    """Passou o tempo de espera de um envio que ficou sem resposta."""
    orders._slot(orders.find(s)[0], i, at=int(time.time()) - orders.RESEND - 1)


check("configuração: minter é um endereço, ou vazio", not coin.problem() and coin.minter().lower() == MINTER
      and Config.HIDRO.update(minter="0x123") is None and "minter" in coin.problem()
      and Config.HIDRO.update(minter="") is None and not coin.problem() and coin.minter() == ""
      and Config.HIDRO.update(minter=MINTER) is None, coin.problem())
check("o arquivo do repositório: modo livre, 20 pra publicar, 20 pra cada uma de 5 pessoas, e sem criar moedas",
      (lambda f: (f["mode"], f["price"], f["gift_each"], f["gift_people"], f["minter"]))(
          json.loads((Path(main.APP_DIR) / "hidroreais.json").read_text(encoding="utf-8"))) == ("livre", "20", "20", 5, ""))
s = on_air_order()
n, p = account(200)
reads, real_read = [], state.read
state.read = lambda key: reads.append(key) or real_read(key)
r = post("gifts", s, to=FIVE)
state.read = real_read
check("saldo bastante: não cria nada, nem olha o pedido de criar guardado", r.status_code == 200 and made(n) == []
      and len(world.mint_posts) == p and not [k for k in reads if k.startswith("mint/")] and world.coins[SABIA] == 100 * COIN
      and done(s) == ["done"] * 5, (r.text, reads))
s = on_air_order()
n, p = account(20)
r = post("gifts", s, to=FIVE)
rec = state.read(MKEY)
check("faltou: cria uma vez só, exatamente o que falta pros presentes do pedido, e entrega", r.status_code == 200
      and made(n) == [80 * COIN] and world.coins[SABIA] == 0 and done(s) == ["done"] * 5 and len(world.mint_posts) == p + 1, (made(n), r.text))
check("o pedido de criar fica guardado, com a transação", rec["amount"] == str(80 * COIN) and rec["hash"].startswith("0x")
      and rec["account"] == coin.account() and rec["minter"].lower() == MINTER and rec["nonce"] == world.mint_posts[-1]["nonce"]
      and set(rec) == {"account", "minter", "nonce", "amount", "validBefore", "signature", "at", "hash"}
      and MKEY == f"mint/{coin.setting('chain')}/{SABIA[2:]}", rec)
check("…e o que vai ao dimdim são cinco textos", set(world.mint_posts[-1]) == {"account", "amount", "validBefore", "nonce", "signature"}
      and all(isinstance(v, str) for v in world.mint_posts[-1].values()), world.mint_posts[-1])
s = on_air_order()
n, p = account(30)
r = post("gifts", s, to=FIVE)
check("com 30 na conta: cria 70", r.status_code == 200 and made(n) == [70 * COIN] and world.coins[SABIA] == 0, made(n))
s = on_air_order()
n, p = account(0)
start = {a: world.coins.get(a, 0) for a in FIVE}
together(5, lambda i: post("gifts", s, to=FIVE))
post("gifts", s)
check("cinco toques juntos no mesmo pedido: uma criação só, do que falta", made(n) == [100 * COIN] and signed(p) == 1
      and all(world.coins[a] == start[a] + 20 * COIN for a in FIVE) and world.coins[SABIA] == 0 and done(s) == ["done"] * 5,
      ([v // COIN for v in made(n)], signed(p), done(s)))
x, y = on_air_order(ANA), on_air_order(BIA)
n, p = account(0)
others = [CAU, DEO, EVA, GIL, FIA]
coin._nap = lambda s: world.ahead(s)  # enquanto um espera, a rede anda
for _ in range(12):
    together(2, lambda i: post("gifts", (x, y)[i], to=others))
    if done(x) == done(y) == ["done"] * 5:
        break
    # os dois pedidos podem mandar juntos as últimas moedas da conta: o dimdim de verdade recusa um
    # deles, o de mentira estoura, e esse envio fica "sem resposta" até a espera passar
    for o in (x, y):
        for i, st in enumerate(done(o)):
            if st == "sent":
                again(o, i)
coin._nap = lambda s: None
check("dois pedidos juntos e a conta vazia: o que se cria soma exatamente o que os dois dão", sum(made(n)) == 200 * COIN
      and world.coins[SABIA] == 0 and done(x) == done(y) == ["done"] * 5, ([v // COIN for v in made(n)], done(x), done(y)))

s = on_air_order()
n, p = account(0)
world.mint = "timeout_after"
r = post("gifts", s, to=[BIA, CAU])
world.mint = "ok"
check("o dimdim criou e não respondeu: avisa pra esperar, e o presente fica a caminho", r.status_code == 409 and r.json()["error"] == LATE
      and done(s) == ["sent", "waiting"] and made(n) == [40 * COIN], r.text)
again(s)
r = post("gifts", s)
check("…a nova tentativa entrega sem criar de novo", r.status_code == 200 and made(n) == [40 * COIN] and signed(p) == 1
      and done(s) == ["done", "done"] and world.coins[SABIA] == 0, (made(n), r.text))
s = on_air_order()
n, p = account(0)
world.mint = "timeout_before"
r = post("gifts", s, to=[BIA, CAU])
world.mint = "ok"
rec = state.read(MKEY)
check("o pedido de criar não chegou no dimdim: fica guardado, sem transação", r.status_code == 409 and r.json()["error"] == LATE
      and made(n) == [] and rec["amount"] == str(40 * COIN) and rec["hash"] == "", (r.text, rec))
again(s)
r = post("gifts", s)
check("…e a nova tentativa manda o MESMO pedido, sem assinar outro", r.status_code == 200 and made(n) == [40 * COIN]
      and len(world.mint_posts) == p + 2 and world.mint_posts[-1] == world.mint_posts[p] and signed(p) == 1
      and state.read(MKEY)["hash"].startswith("0x") and done(s) == ["done", "done"], (made(n), r.text))
s = on_air_order()
n, p = account(0)
have = world.coins.get(BIA, 0)
world.mint = "slow"
r = post("gifts", s, to=BIA)
check("as moedas criadas ainda não entraram: “a caminho”, e o presente fica anotado", r.status_code == 409
      and r.json()["error"] == COMING and done(s) == ["waiting"] and made(n) == [], r.text)
r = post("gifts", s)
check("…tentar de novo não assina outro pedido", r.status_code == 409 and r.json()["error"] == COMING and signed(p) == 1
      and len(world.mint_posts) == p + 2 and made(n) == [], r.text)
world.land()
world.mint = "ok"
r = post("gifts", s)
check("…e quando entram, o presente sai: nada se perdeu, nada foi criado duas vezes", r.status_code == 200 and made(n) == [20 * COIN]
      and world.coins[BIA] == have + 20 * COIN and signed(p) == 1, (made(n), r.text))
s = on_air_order()
n, p = account(0)
world.mint = "error_after"
r = post("gifts", s, to=BIA)
world.mint = "ok"
rec = state.read(MKEY)
check("o dimdim recusou: o pedido de criar continua guardado (foi assinado, e alguém pode entregá-lo)", r.status_code == 409
      and "não aceitou o envio" in r.json()["error"] and rec["nonce"] == world.mint_posts[-1]["nonce"] and made(n) == []
      and done(s) == ["waiting"], (r.text, rec))
world.land()                          # alguém entregou ao contrato por conta própria
r = post("gifts", s)
check("…e quando as moedas entram assim mesmo, o presente sai sem criar de novo", r.status_code == 200 and made(n) == [20 * COIN]
      and signed(p) == 1 and state.read(MKEY)["nonce"] == rec["nonce"] and world.coins[SABIA] == 0, (made(n), r.text))

s = on_air_order()
n, p = account(0)
world.mint = "timeout_before"
post("gifts", s, to=BIA)              # assinado, e nunca chegou
rec = state.read(MKEY)
world.mint = "ok"
world.ahead(coin.MINT_LIFE + coin.MINT_GRACE - 10)
again(s)
r = post("gifts", s)
check("um pedido de criar que nunca entrou não é trocado um segundo antes de vencer", r.status_code == 409
      and r.json()["error"] == COMING and state.read(MKEY)["nonce"] == rec["nonce"] and signed(p) == 1
      and len(world.mint_posts) == p + 1 and made(n) == [], (r.text, len(world.mint_posts) - p))
world.ahead(11)
r = post("gifts", s)
check("…e depois de vencido, sim: assina outro, do que falta", r.status_code == 200 and state.read(MKEY)["nonce"] != rec["nonce"]
      and made(n) == [20 * COIN] and signed(p) == 2 and world.coins[SABIA] == 0, (made(n), r.text))
x, y = on_air_order(ANA), on_air_order(BIA)
n, p = account(0)
post("gifts", x, to=CAU)              # cria 20 e entrega
top = world.head
r = post("gifts", y, to=CAU)
check("um pedido de criar já usado só é trocado quando está 3 blocos fundo: antes disso, espera (e não diz que há moedas a caminho)",
      r.status_code == 409 and r.json()["error"] == NOT_YET and signed(p) == 1 and made(n) == [20 * COIN]
      and len(world.mint_posts) == p + 1, r.text)
world.head = top + coin.CONFIRM - 1
r = post("gifts", y)
check("…com 2 blocos por cima, ainda espera", r.status_code == 409 and signed(p) == 1 and made(n) == [20 * COIN], r.text)
world.head = top + coin.CONFIRM
r = post("gifts", y)
check("…com 3, cria o que falta", r.status_code == 200 and made(n) == [20 * COIN, 20 * COIN] and signed(p) == 2 and done(y) == ["done"], made(n))

s = on_air_order()
n, p = account(0)
day = (world._today(), SABIA)
used = world.mint_days.get(day, 0)
world.mint_days[day] = world.mint_limit - 30 * COIN
have = {a: world.coins.get(a, 0) for a in (BIA, CAU, DEO)}
r = post("gifts", s, to=[BIA, CAU, DEO])
check("o banco só deixa criar 30 hoje: cria os 30, que cobrem o primeiro presente", made(n) == [30 * COIN]
      and world.coins[BIA] == have[BIA] + 20 * COIN and world.coins[CAU] == have[CAU] and r.status_code == 409, (made(n), r.text))
world.head += coin.CONFIRM
r = post("gifts", s)
check("…e quando o que sobra não cobre o próximo, não assina nada: fica pro outro dia", r.status_code == 409 and r.json()["error"] == TOMORROW
      and signed(p) == 1 and made(n) == [30 * COIN] and done(s) == ["done", "waiting", "waiting"]
      and world.coins[CAU] == have[CAU], (r.text, done(s)))
world.mint_days[day] = used + 30 * COIN
r = post("gifts", s)
check("…no outro dia, cria só o que falta", r.status_code == 200 and made(n) == [30 * COIN, 30 * COIN] and world.coins[SABIA] == 0
      and done(s) == ["done"] * 3, (made(n), r.text))
for how, words in (("cap", TOMORROW), ("limit", DAY_OVER), ("off", BROKE)):
    s = on_air_order()
    n, p = account(0)
    have = world.coins.get(BIA, 0)
    world.mint = how
    r = post("gifts", s, to=BIA)
    world.mint = "ok"
    check(f"criar moedas com o defeito “{how}”: a frase certa, e o presente fica anotado", r.status_code == 409
          and r.json()["error"] == words and done(s) == ["waiting"] and world.coins.get(BIA, 0) == have and made(n) == []
          and len(world.mint_posts) == p + (how == "limit"), (r.text, done(s)))
s = on_air_order()
n, p = account(0)
world.mint = "timeout_before"
post("gifts", s, to=BIA)
world.mint = "off"                    # o banco tirou o limite com um pedido de criar já assinado
again(s)
r = post("gifts", s)
check("o contrato não deixa mais a conta criar (NotAllowed): “sem moedas”, e nada novo é assinado", r.status_code == 409
      and r.json()["error"] == BROKE and signed(p) == 1 and made(n) == [], r.text)
coin._checked = 0.0
r = client.get("/api/order", headers={"X-Order": secret()})
listed = client.get("/api/orders", headers=basic(ADMIN)).json()
check("…e sem limite no banco ninguém novo paga: fecha, com o motivo pra quem cuida", r.status_code == 409 and "limite" in r.text
      and "limite" in listed["closed"] and listed["mintable"] == "0", (r.text, listed["closed"]))
world.mint, world.about, coin._checked = "ok", {"selfMinter": None}, 0.0
r = client.get("/api/order", headers={"X-Order": secret()})
check("dimdim sem o caminho de criar moedas: fecha também", r.status_code == 409 and "não cria moedas" in r.text, r.text)
world.about, coin._checked = {}, 0.0
listed = client.get("/api/orders", headers=basic(ADMIN)).json()
check("quem cuida vê quanto ainda dá pra criar hoje", listed["closed"] == "" and listed["mintable"] == coin.text(world._left(SABIA))
      and client.get("/api/order", headers={"X-Order": secret()}).status_code == 200, listed["mintable"])
Config.HIDRO["minter"], coin._checked = "", 0.0
world.about = {"selfMinter": None}
listed = client.get("/api/orders", headers=basic(ADMIN)).json()
s = on_air_order()
n, p = account(0)
r = post("gifts", s, to=BIA)
check("sem minter no arquivo: vale só o saldo, como antes (“sem moedas”), e a cobrança não fecha por isso", listed["closed"] == ""
      and listed["mintable"] is None and r.status_code == 409 and r.json()["error"] == BROKE and done(s) == ["waiting"]
      and len(world.mint_posts) == p, (listed["closed"], r.text))
Config.HIDRO["minter"], world.about, coin._checked = MINTER, {}, 0.0
check("…e com ele de volta, o presente sai", post("gifts", s).status_code == 200 and made(n) == [20 * COIN])

payer = person(0x9100)
s = bought(payer)
n, p = account(5)
have = world.coins.get(payer, 0)
r = post("refund", s)
check("uma devolução sem saldo também cria o que falta", r.status_code == 200 and made(n) == [15 * COIN]
      and world.coins[payer] == have + 20 * COIN and world.coins[SABIA] == 0, (made(n), r.text))
n, p = account(0)
coin._top_up(20 * COIN)
world.head += coin.CONFIRM
world.lag[coin.setting("rpc")[0]] = coin.CONFIRM + 2      # este nó ainda não viu as moedas criadas
forget()
try:
    coin._top_up(20 * COIN)
    said = "criou ou deixou passar"
except coin.Trouble as exc:
    said = str(exc)
world.lag.clear()
check("um nó atrasado (que ainda não viu as moedas criadas) não faz criar de novo", said == COMING and made(n) == [20 * COIN]
      and signed(p) == 1, (said, made(n)))
forget()
check("…e com a rede em dia, o saldo já basta", coin._top_up(20 * COIN) is None and made(n) == [20 * COIN])
s = on_air_order()
n, p = account(20)
start = {a: world.coins.get(a, 0) for a in FIVE}
world.relay = "slow"                  # o dimdim aceita, e o envio só entra na rede no bloco seguinte
r = post("gifts", s, to=FIVE)
world.relay = "ok"
check("envios aceitos e ainda fora da rede não contam como saldo: cria o que falta de verdade", r.status_code == 200
      and made(n) == [80 * COIN] and len(world.transfer_wait) == 5 and done(s) == ["sent"] * 5, (made(n), r.text))
world.land()
check("…e todos entram, sem a moeda recusar nenhum", not world.dropped and world.coins[SABIA] == 0
      and all(world.coins[a] == start[a] + 20 * COIN for a in FIVE) and done(s) == ["done"] * 5, (world.dropped, done(s)))
# ── o que a revisão achou (cada um falhava antes do conserto) ─────────────────────────────────
s = on_air_order()
n, p = account(20)                    # o caso comum: na conta está o pagamento deste pedido
pid = orders.find(s)[0]
real_deliver, orders.deliver = orders.deliver, lambda *a, **k: None
post("gifts", s, to=FIVE)             # as cinco pessoas já escolhidas (uma gravação só); falta mandar
orders.deliver = real_deliver
real_spent, crossed = coin.spent, []


def crossing(nonce):
    """Outro toque (outra aba) manda o primeiro presente, inteiro, bem quando este acabou de olhar por ele."""
    got = real_spent(nonce)
    if not crossed and nonce == coin.once(f"{pid}:0"):
        crossed.append(1)
        assert orders._reserve(pid, 0, 0)
        orders._slot(pid, 0, hash=coin.send(BIA, 20 * COIN, nonce))
    return got


coin.spent = crossing
r = post("gifts", s)
coin.spent = real_spent
post("gifts", s)
check("dois toques que se cruzam, com o pagamento do pedido na conta: cria só os 80 que faltam, e nada sobra",
      r.status_code == 200 and made(n) == [80 * COIN] and world.coins[SABIA] == 0 and done(s) == ["done"] * 5,
      ([v // COIN for v in made(n)], world.coins[SABIA] // COIN, done(s)))
coin._nap = lambda s: world.ahead(s)  # enquanto um espera, a rede anda
rounds = []
for _ in range(6):
    s = on_air_order()
    n, p = account(20)
    codes = [r.status_code for r in together(5, lambda i: post("gifts", s, to=FIVE))]
    for _ in range(4):
        if done(s) == ["done"] * 5:
            break
        for i, st in enumerate(done(s)):
            if st == "sent":
                again(s, i)
        post("gifts", s)
    rounds.append((sum(made(n)) // COIN, world.coins[SABIA] // COIN, done(s).count("done"), 500 in codes))
check("cinco toques juntos com o pagamento na conta, seis vezes: sempre os 80 que faltam, sem a moeda recusar envio",
      all(x == (80, 0, 5, False) for x in rounds), rounds)
s = on_air_order()
n, p = account(20)
r = post("gifts", s, to=[BIA, CAU, DEO])
r2 = post("gifts", s, to=[EVA, GIL])  # logo em seguida: a criação anterior entrou agora, e as moedas dela já foram
coin._nap = lambda s: None
check("mais presentes logo depois dos primeiros: no mesmo toque espera a criação anterior ficar funda, cria o resto e entrega",
      r.status_code == r2.status_code == 200 and made(n) == [40 * COIN, 40 * COIN] and signed(p) == 2
      and done(s) == ["done"] * 5 and world.coins[SABIA] == 0, (r2.text[:160], [v // COIN for v in made(n)], done(s)))
check("a frase de quem espera o outro dia diz o que fazer, e não promete que algo sai sozinho",
      coin.TOMORROW == "O sabiá já deu todos os presentes que podia hoje. Este está anotado: volte amanhã e toque em Tentar de novo.",
      coin.TOMORROW)
s = on_air_order()
n, p = account(0)
world.mint = "cap"
r = post("gifts", s, to=BIA)
world.mint = "ok"
world.mint_days.clear()               # no outro dia o banco deixa criar de novo…
world.ahead(86400)
before = len(world.mint_posts)
seen = [look(s)["gifts"]["to"][0]["st"] for _ in range(3)]
check("o presente que esperou o outro dia não sai sozinho (ninguém pediu nada, nada foi criado)…",
      r.status_code == 409 and r.json()["error"] == coin.TOMORROW and seen == ["waiting"] * 3 and len(world.mint_posts) == before, (r.text, seen))
check("…sai quando a pessoa volta e toca em Tentar de novo, como a frase diz", post("gifts", s).status_code == 200
      and done(s) == ["done"] and made(n) == [20 * COIN], done(s))
payer = person(0x9101)
s = bought(payer)
n, p = account(0)
have = world.coins.get(payer, 0)
world.mint = "cap"
r = post("refund", s)
check("devolução com o limite do dia gasto: a frase é da devolução, não de presente, e diz o que fazer", r.status_code == 409
      and r.json()["error"] == "O sabiá não consegue devolver hoje. A devolução está anotada: volte amanhã e tente de novo."
      and look(s)["returned"]["st"] == "waiting" and world.coins.get(payer, 0) == have, r.text)
world.mint = "slow"
r = post("refund", s)
check("…com as moedas criadas ainda fora da rede, também", r.status_code == 409
      and r.json()["error"] == "As moedas da devolução estão a caminho. Volte em um minuto." and "presente" not in r.text, r.text)
world.land()
world.mint = "ok"
r = post("refund", s)
check("…e quando elas entram e a pessoa tenta de novo, o dinheiro volta", r.status_code == 200 and made(n) == [20 * COIN]
      and world.coins[payer] == have + 20 * COIN and look(s)["returned"]["st"] == "done", (r.text, made(n)))
listed = client.get("/api/orders", headers=basic(ADMIN)).json()
check("quem cuida vê por que contrato o sabiá NO AR cria moedas (é o que o conferir compara com o arquivo)",
      listed.get("minter") == coin.checksum(MINTER), listed.get("minter"))
account(0)

print("\n" + ("TUDO PASSOU" if not FAILURES else f"{len(FAILURES)} FALHAS: {FAILURES}"))
sys.exit(1 if FAILURES else 0)
