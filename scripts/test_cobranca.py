"""Confere o scripts/cobranca.sh ("rede", "conferir" e a lista do que falta) num mundo de mentira:
um gcloud de mentira e um servidor local que faz de sabiá no ar, de dimdim e de rede da moeda.
Nada sai de 127.0.0.1, e o script roda numa cópia: o repositório não é tocado.

    python3 scripts/test_cobranca.py [porta]      (sem porta, uma livre)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACCOUNT = "0x" + "5a" * 20
MINTER = "0x" + "66" * 20
OTHER = "0x" + "77" * 20
COIN = 10 ** 18
FAILURES: list[str] = []
# running: por onde o sabiá "no ar" cria moedas (None = nenhum; "antiga" = versão que nem diz)
WORLD = {"running": MINTER, "dimdim": MINTER, "limit": 400, "left": 400}


def check(name: str, ok, detail="") -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"   [{str(detail)[:400]}]" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, body) -> None:
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/api/orders":
            said = {"account": ACCOUNT, "balance": "20", "closed": "", "mintable": None, "payments": []}
            if WORLD["running"] != "antiga":
                said["minter"] = WORLD["running"]
            return self.answer(said)
        if self.path == "/api/config":
            return self.answer({"access": {"mode": "livre", "closed": ""}})
        if self.path == "/dimdim/directory":
            return self.answer([{"address": ACCOUNT, "name": "sabiá"}])
        if self.path == "/dimdim/config":
            return self.answer({"chainId": 10200, "selfMinter": WORLD["dimdim"]})
        self.send_error(404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/api/token-refresh":
            return self.answer({"ok": True, "refreshed": True})
        if self.path == "/rpc":
            call = json.loads(body)["params"][0]
            assert call["to"].lower() == MINTER, call
            value = {"0x546a2ca4": WORLD["limit"], "0xac26de0c": WORLD["left"]}[call["data"][:10]] * COIN
            return self.answer({"jsonrpc": "2.0", "id": 1, "result": hex(value)})
        self.send_error(404)


server = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 0), Fake)
SITE = f"http://127.0.0.1:{server.server_address[1]}"
threading.Thread(target=server.serve_forever, daemon=True).start()
TMP = Path(tempfile.mkdtemp(prefix="sabia-cobranca-"))
(TMP / "bin").mkdir()
(TMP / "bin" / "gcloud").write_text(f"""#!/usr/bin/env bash
# gcloud de mentira: responde o que o cobranca.sh lê, e não muda nada em lugar nenhum
case "$*" in
  *"run services describe"*"value(status.url)"*) echo "{SITE}" ;;
  *"run services describe"*"format=json"*) echo '{{"spec":{{"template":{{"spec":{{"containers":[{{"env":[]}}]}}}}}}}}' ;;
  *"run revisions list"*) echo '[]' ;;
  *"secrets versions access"*) printf 'senha-de-mentira' ;;
  *"secrets versions list"*) echo 1 ;;
esac
""")
(TMP / "bin" / "gcloud").chmod(0o755)
ENV = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()}
ENV.update(PATH=f"{TMP / 'bin'}:{ENV['PATH']}", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
count = iter(range(1, 99))


def copy(**settings) -> Path:
    """Uma cópia do script e do arquivo de configuração, apontada pro mundo de mentira."""
    repo = TMP / f"repo{next(count)}"
    (repo / "scripts").mkdir(parents=True)
    (repo / "app").mkdir()
    shutil.copy(ROOT / "scripts" / "cobranca.sh", repo / "scripts" / "cobranca.sh")
    text = (ROOT / "app" / "hidroreais.json").read_text(encoding="utf-8")
    conf = {"rpc": [SITE + "/rpc"], "api": SITE + "/dimdim", "minter": MINTER, **settings}
    lines = []
    for line in text.splitlines():
        name = line.strip().split('"')[1] if line.strip().startswith('"') else ""
        lines.append(f'  "{name}": {json.dumps(conf[name])}{"," if line.rstrip().endswith(",") else ""}' if name in conf else line)
    (repo / "app" / "hidroreais.json").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@127.0.0.1", "commit", "-qm", "antes"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True, env=ENV, capture_output=True)
    return repo


def run(repo: Path, *args: str) -> tuple:
    if args[:1] != ("rede",):         # o que confere fala com a rede: só com tudo apontado pra cá
        conf = json.loads((repo / "app" / "hidroreais.json").read_text(encoding="utf-8"))
        assert all(u.startswith(SITE) for u in [*conf["rpc"], conf["api"]]), conf
    got = subprocess.run(["bash", "scripts/cobranca.sh", *args], cwd=repo, env=ENV, capture_output=True, text=True, timeout=120)
    return got.returncode, got.stdout + got.stderr


def conf_of(repo: Path) -> dict:
    return json.loads((repo / "app" / "hidroreais.json").read_text(encoding="utf-8"))


def network(path: Path, chain: int, token: str, **more) -> str:
    path.write_text(json.dumps({"chainId": chain, "startBlock": 4242, "token": {"address": token}, **more}))
    return str(path)


CAN = "✓ o sabiá pode criar até 400 hidroreais hoje"
CANNOT = "✗ o sabiá não pode criar moedas nesta rede: os presentes dependem do saldo"

print("1) rede: copiar o que mudou nos hidroreais")
repo = copy(minter="")
before = conf_of(repo)
code, said = run(repo, "rede")
check("sem os dois argumentos: mostra como se usa, com um exemplo inteiro, e não muda nada", code == 2
      and "scripts/cobranca.sh rede ../hidroreais/deployments/10200.json https://dimdim-api.pedalhidrografi.co" in said
      and conf_of(repo) == before, said)
same = network(TMP / "same.json", before["chain"], before["token"], selfMinter=MINTER)
code, said = run(repo, "rede", same, "https://dimdim.example")
after = conf_of(repo)
check("a mesma rede ganhou o contrato que cria moedas, e o arquivo dela não traz os recados: copia o contrato e fica com os recados de antes",
      code == 0 and after["minter"] == MINTER and after["memos"] == before["memos"] and after["token"] == before["token"]
      and after["api"] == "https://dimdim.example" and "fica o que já estava" in said, (code, said))
check("…sem mexer em quem pode publicar nem no preço", {k: after[k] for k in ("mode", "price", "gift_each", "gift_people", "app")}
      == {k: before[k] for k in ("mode", "price", "gift_each", "gift_people", "app")})
check("…e avisa que só o arquivo mudou: publicar, e só depois conferir", "publique o sabiá, e depois rode" in said, said)
repo = copy(minter="")
before = conf_of(repo)
code, said = run(repo, "rede", network(TMP / "other.json", 100, OTHER, selfMinter=MINTER), "https://dimdim.example")
check("outra rede sem o contrato de recados: recusa, e o arquivo fica como estava", code != 0 and "recados (memos)" in said
      and conf_of(repo) == before, (code, said))
code, said = run(repo, "rede", network(TMP / "same-other-coin.json", before["chain"], OTHER, selfMinter=MINTER), "https://dimdim.example")
check("a mesma rede com outra moeda, sem recados: recusa também", code != 0 and conf_of(repo) == before, (code, said))
code, said = run(repo, "rede", network(TMP / "gnosis.json", 100, OTHER, memos="0x" + "88" * 20, selfMinter=MINTER), "https://dimdim.example/")
after = conf_of(repo)
check("outra rede com tudo: troca de uma vez o que depende da rede", code == 0 and (after["chain"], after["token"], after["memos"],
      after["minter"], after["start_block"], after["api"]) == (100, OTHER, "0x" + "88" * 20, MINTER, 4242, "https://dimdim.example")
      and after["rpc"] == ["https://rpc.gnosischain.com", "https://gnosis-rpc.publicnode.com"] and after["mode"] == before["mode"], (code, said))
code, said = run(repo, "rede", network(TMP / "none.json", 100, OTHER, memos="0x" + "88" * 20), "https://dimdim.example")
check("rede sem contrato que cria moedas: o minter fica vazio", code == 0 and conf_of(repo)["minter"] == "", (code, said))

print("2) conferir: o sabiá pode criar moedas?")
repo = copy()
code, said = run(repo, "conferir")
check("o arquivo, o dimdim, o banco e o sabiá no ar de acordo: pode, e nenhum ✗", CAN in said and "✗" not in said, said)
WORLD["running"] = None
code, said = run(repo, "conferir")
check("o arquivo já tem o contrato e o sabiá no ar ainda não (faltou publicar): ✗, com o que fazer, e nenhum “pode criar”",
      CANNOT in said and "publique esta versão" in said and "no ar: nenhum" in said and CAN not in said, said)
WORLD["running"] = "antiga"
code, said = run(repo, "conferir")
check("no ar uma versão de antes de criar moedas: ✗ também", CANNOT in said and "publique esta versão" in said and CAN not in said, said)
WORLD["running"] = OTHER
code, said = run(repo, "conferir")
check("no ar outro contrato: ✗, e diz qual", CANNOT in said and OTHER in said and CAN not in said, said)
WORLD["running"] = MINTER
WORLD["dimdim"] = OTHER
code, said = run(repo, "conferir")
check("o dimdim entrega por outro contrato: ✗", CANNOT in said and "selfMinter: " + OTHER in said and CAN not in said, said)
WORLD["dimdim"] = MINTER
WORLD["limit"] = WORLD["left"] = 0
code, said = run(repo, "conferir")
check("o banco não deu limite: ✗", CANNOT in said and "o banco ainda não deu limite" in said and CAN not in said, said)
WORLD["limit"] = WORLD["left"] = 400
empty = copy(minter="")
code, said = run(empty, "conferir")
check("minter vazio no arquivo: ✗, e avisa que o que está no ar ainda cria até publicar", CANNOT in said
      and '"minter" está vazio em app/hidroreais.json' in said and "ainda cria por " + MINTER in said, said)
WORLD["running"] = None
code, said = run(empty, "conferir")
check("minter vazio no arquivo e no ar: ✗, sem falar de publicar", CANNOT in said and "está vazio" in said and "ainda cria por" not in said, said)
WORLD["running"] = MINTER

print("3) a lista do que falta, à mão")
code, said = run(copy(), "--dry-run")
steps = said[said.find("Falta, à mão"):]
check("ensaio: não confere nem muda nada, e mostra a lista", code == 0 and "Falta, à mão" in said and "DRY:" in said, said[-600:])
check("criar moedas: primeiro o contrato publicado (só então o dimdim mostra onde dar o limite), depois o limite, e por fim rede e publicar",
      0 < steps.find("docs/MAINNET.md, 1.7") < steps.find('"Emissão própria"') < steps.find("limite de 400 por dia")
      < steps.find("scripts/cobranca.sh rede ") < steps.find("publique o sabiá"), steps)
head = (ROOT / "scripts" / "cobranca.sh").read_text(encoding="utf-8").split("set -euo pipefail")[0]
check("o começo do script não diz mais que a carteira nunca é trocada, e aponta o caminho de quando a chave vaza",
      "A carteira nunca é trocada" not in head and "Se a chave do sabiá vazar" in head)

server.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("\n" + ("TUDO PASSOU" if not FAILURES else f"{len(FAILURES)} FALHAS: {FAILURES}"))
sys.exit(1 if FAILURES else 0)
