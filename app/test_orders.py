"""Testa quem pode publicar (access.py) e os pedidos pagos em hidroreais (orders.py, coin.py,
state.py), contra uma rede da moeda, um dimdim e redes sociais FALSOS (fakes.py).

    cd app && python test_orders.py

O que importa aqui é dinheiro e permissão: um pagamento nunca vale duas vezes, ninguém recebe
duas vezes, nada sai sem estar pago, e na dúvida a porta fica fechada.
"""
from __future__ import annotations

import base64
import hashlib
import itertools
import json
import re
import sys
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fakes import (ADMIN, ANA, ANA_WALLET, BIA, BOT, CAU, DEO, EVA, FIA, GIL, KEY, NET, OUT, SABIA, STRANGER,
                   TMP, channels, coin, forget, person, real_sleep, slow, tokens, world)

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


def publish(headers=None, channel="telegram", images=0, confirm=True, posted=True, **fields):
    if isinstance(headers, str):
        headers = {"X-Order": headers}
    data = {"channel": channel, "text": "Pedal domingo", "is_posted": str(posted).lower(),
            "confirm": str(confirm).lower(), **fields}
    return client.post("/api/publish", data=data, headers=headers or {},
                       files=[("images", (f"f{i}.jpg", PNG, "image/jpeg")) for i in range(images)])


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
check("sem pagar: 402 que diz o preço e onde pagar", r.status_code == 402 and "50 hidroreais" in r.json()["error"]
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
      == ("pago", "50", "4", 5, ""), cfg)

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
check("endereço com maiúsculas de conferência", got["to"] == "0x15d34AAf54267DB7D7c367839AAf71A00a2C6A65")

print("\n4) o pagamento")
s = secret()
before = files()
o = look(s)
link = urllib.parse.parse_qs(o["pay"].split("?", 1)[1])
check("o link leva conta, valor e mensagem com o código", link == {"to": [coin.account()], "amount": ["50"],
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
check("devolvido uma vez só, mesmo com 6 toques juntos", world.coins[BIA] == have + 50 * COIN, world.coins[BIA] / COIN)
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
other = secret()
unseen = world.pay(ANA, text=look(secret())["message"])
check("segredo alheio não devolve o pagamento dos outros", post("refund", other, payment=pid3).status_code == 403
      and post("refund", other, payment=unseen).status_code == 403 and look(s3)["paid"])
check("pagamento inventado: 404", post("refund", other, payment="0" * 64 + "-1").status_code == 404)
world.down, world.looks, coin._looked = True, 0, float("-inf")
got = together(6, lambda i: look(secret()))
check("rede da moeda fora do ar: avisa, e quem espera não tenta tudo de novo", all(g["trouble"] and not g["paid"] for g in got)
      and world.looks == 1, world.looks)
world.down = False
forget()
r = client.get("/api/order", headers={"X-Order": "curto"})
check("segredo malformado: 400", r.status_code == 400, r.text)

print("\n5) publicar: uma vez em cada rede")
s = bought()
world.down = world.dimdim_down = True
forget()
r = publish(s, text="com a moeda fora do ar")
check("pedido pago publica mesmo com a rede da moeda e o dimdim fora do ar", r.status_code == 200, r.text)
world.down = world.dimdim_down = False
check("de novo na mesma rede: recusado", publish(s, text="com a moeda fora do ar").status_code == 409
      and sent_count("com a moeda fora do ar") == 1)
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
for _ in range(orders.MAX_TRIES - 1):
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
edit_channel(s, "instagram", at=int(time.time()) - 90)
r = post("settle", s, channel="instagram", went_out="true")
check("depois de um minuto vale o que o Instagram diz, não o que a pessoa diz", r.json()["channels"]["instagram"]["st"] == "failed"
      and r.json()["refundable"], r.text)
s = bought()
r = publish(s, "instagram", images=1, caption="marcação", tagged="conta_ruim")
check("conta que o Instagram não resolve: sai sem a marcação, e avisa", r.status_code == 200 and "conta_ruim" in r.json()["warning"], r.text)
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
s = bought()
check("sem dúvida, nada pra resolver", "Não há dúvida" in post("settle", s, channel="telegram", went_out="true").text)
orders.Ticket(orders.find(s)[0], "telegram").sending()
edit_channel(s, "telegram", at=int(time.time()) - orders.DEAD - 1)
check("morreu depois do passo sem volta: não sabe", publish(s).json().get("unknown") and look(s)["channels"]["telegram"]["st"] == "unknown")

s = bought()
pid = orders.find(s)[0]
state.change(orders._order(pid), lambda d: {**d, "cancelled": {"by": "keeper"}, "channels": {"telegram": {"st": "sent", "posts": 1, "tries": 1}}})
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
check("com o anúncio no ar numa rede social, abrem: 5 pessoas, 4 cada", o["gifts"]["open"]
      and (o["gifts"]["each"], o["gifts"]["people"]) == ("4", 5) and not o["refundable"], o["gifts"])
people = client.get("/api/order/people", headers={"X-Order": s}).json()
who = {p["address"].lower() for p in people}
check("a lista não tem quem pagou nem o sabiá", ANA not in who and SABIA not in who and len(who) == 6, people)
check("nomes repetidos vêm marcados, com o fim do endereço", [p["twin"] for p in people] == [True, False, False, False, True, False]
      and people[0]["end"] == BIA[-4:], people)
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
check("6 toques juntos: cada um recebe 4, uma vez", got == {BIA: 4, CAU: 4, DEO: 4, EVA: 4, FIA: 0, GIL: 0}, got)
world.relay = "limit"
r = post("gifts", s, to=GIL)
check("dimdim no limite do dia: explica, e a escolha fica guardada", r.status_code == 409 and "amanhã" in r.text
      and look(s)["gifts"]["to"][-1]["st"] == "waiting", r.text)
world.relay = "ok"
r = post("gifts", s)
check("tentar de novo entrega", r.status_code == 200 and world.coins[GIL] - start[GIL] == 4 * COIN, r.text)
check("a sexta pessoa não cabe", post("gifts", s, to=FIA).status_code == 400)
check("saiu da conta do sabiá: 20 no total", sum(world.coins.get(a, 0) - start[a] for a in start) == 20 * COIN
      and all(g["st"] == "done" for g in look(s)["gifts"]["to"]), look(s)["gifts"])
s = bought(CAU)
publish(s)
start = world.coins[DEO]
world.relay = "timeout_after"
r = post("gifts", s, to=DEO)
world.relay = "ok"
check("o dimdim entregou e não respondeu: avisa", r.status_code == 409 and "2 minutos" in r.text, r.text)
r = post("gifts", s)
check("e tentar de novo não paga duas vezes", world.coins[DEO] == start + 4 * COIN and look(s)["gifts"]["to"][0]["st"] == "done", r.text)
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
left, world.coins[SABIA] = world.coins[SABIA], COIN
r = post("gifts", s, to=BIA)
world.coins[SABIA] = left
check("sabiá sem moedas: explica e guarda a escolha", r.status_code == 409 and "sem moedas" in r.text and look(s)["gifts"]["to"], r.text)
Config.HIDRO["gift_each"], Config.HIDRO["price"] = "9", "70"
check("mudar o preço não muda o que já foi pago", (look(s)["gifts"]["each"], look(s)["price"]) == ("4", "50"), look(s)["gifts"])
Config.HIDRO["gift_each"], Config.HIDRO["price"] = "4", "50"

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
check("nada saiu: os 50 voltam, uma vez só", world.coins[DEO] == have + 50 * COIN, (world.coins[DEO] - have) / COIN)
s = bought(DEO)
have = world.coins[DEO]
world.relay = "limit"
r = post("refund", s)
check("dimdim no limite do dia: a devolução fica marcada", r.status_code == 409 and look(s)["returned"]["st"] == "waiting"
      and world.coins[DEO] == have and publish(s).status_code == 402, r.text)
world.relay = "ok"
check("e pedir de novo devolve", post("refund", s).status_code == 200 and world.coins[DEO] == have + 50 * COIN)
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
for _ in range(12):
    s = bought(DEO)
    slow["telegram"] = 0.02
    have, n = world.coins[DEO], len(OUT)
    got = together(2, lambda i: (publish(s) if i else post("refund", s)).status_code)
    both += (world.coins[DEO] > have) and len(OUT) > n
    if len(OUT) == n and world.coins[DEO] == have:
        both += 100                   # nem um nem outro também é defeito
slow["telegram"] = 0
check("publicar e devolver ao mesmo tempo: sempre um dos dois, nunca os dois", both == 0, both)
s = secret()
pid = world.pay(EVA, text=look(s)["message"])
client.get("/api/orders", headers=basic(ADMIN))
have = world.coins.get(EVA, 0)
r = client.post("/api/orders/refund", data={"payment": pid}, headers=basic(ADMIN))
check("quem cuida devolve um pagamento sem pedido", r.status_code == 200 and world.coins[EVA] == have + 50 * COIN, r.text)
check("e aí o código não vale mais", not look(s)["paid"])
rows = {p["payment"]: p for p in client.get("/api/orders", headers=basic(ADMIN)).json()["payments"]}
check("a lista de quem cuida conta a história", rows[pid]["returned"] and not rows[pid]["order"] and rows[pid]["name"] == "Eva", rows[pid])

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
check("e publica corrigido, uma vez", look(s)["channels"]["telegram"]["st"] == "sent" and look(s)["gifts"]["open"])
erase({"X-Order": s})
check("mais que isso, não", publish(s).status_code == 409 and "corrigiu" in publish(s).text)
s = bought(ANA)
iri = publish(s).json()["iri"]
post("gifts", s, to=BIA)
check("depois de dar presente, quem publicou não apaga", erase({"X-Order": s}).status_code == 403)
NET["telegram"] = "gone"
check("quem cuida apaga (e o que já sumiu da rede conta como apagado)", erase(basic(ADMIN)).status_code == 200)
NET["telegram"] = "ok"
check("e isso fecha os presentes que faltavam", post("gifts", s, to=CAU).status_code == 409 and not look(s)["gifts"]["open"])
give_back = lambda s: client.post("/api/orders/refund", data={"payment": orders.find(s)[0]}, headers=basic(ADMIN)).status_code  # noqa: E731
check("com presente dado, nem quem cuida devolve", give_back(s) == 409)
s = bought(ANA)
iri = publish(s).json()["iri"]
check("com o anúncio no ar, nem quem cuida devolve", give_back(s) == 409)
erase(basic(ADMIN))
have = world.coins.get(ANA, 0)
check("apagado o anúncio, quem cuida pode devolver", give_back(s) == 200 and world.coins[ANA] == have + 50 * COIN)
s = bought(ANA)
r = publish(s, "instagram", images=1, caption="post pago")
short = r.json()["iri"].rsplit("ig-", 1)[-1]
gone = lambda h: client.post("/api/posts/delete", data={"shortcode": short}, headers=h)  # noqa: E731
check("Instagram: mesmas regras", gone({"X-Order": thief}).status_code == 403 and gone(basic(BOT)).status_code == 403
      and gone({"X-Order": s}).status_code == 200 and look(s)["channels"]["instagram"]["st"] == "deleted")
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
check("…nem paga duas vezes", world.coins[BIA] == have + 4 * COIN and len(look(s)["gifts"]["to"]) == 1, look(s)["gifts"])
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

# ═════════════════════════════════════════════════════════════════════════════════════════════
print("\n14) a página")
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

print("\n" + ("TUDO PASSOU" if not FAILURES else f"{len(FAILURES)} FALHAS: {FAILURES}"))
sys.exit(1 if FAILURES else 0)
