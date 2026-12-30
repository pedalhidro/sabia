/* Publicar com pedido. Quem paga em hidroreais tem 24 horas, contadas de quando o pagamento aparece, pra
   publicar o anúncio (uma publicação por vez em cada rede: dá pra apagar e publicar de novo) e, com ele
   no ar, uma semana pra presentear gente da comunidade; quem cuida do sabiá entra com a senha e publica
   direto. Quem decide é sempre o servidor (app/orders.py, app/access.py): aqui moram a faixa embaixo do
   título, a folha "Meu anúncio", o segredo do pedido e o acerto das abas das redes com a universal.

   O SEGREDO manda no pedido. Nasce aqui, com a primeira letra escrita, mora no localStorage e só viaja no
   cabeçalho X-Order: nunca num formulário, num log ou num endereço que o servidor veja. Um segredo nunca é
   jogado fora. Cada pedido tem o seu texto e as suas imagens (rascunho.js), e trocar de pedido recarrega a
   página.

   Carregado antes do script da página, que chama Pedido.comeca() com a configuração na mão. As funções
   usam $, CFG, chForm… de lá só na hora em que rodam. No modo "livre" nada daqui aparece. */
const Pedido = (() => {
  "use strict";
  // localStorage: o pedido de agora (também no sessionStorage: cada aba volta pro seu), um registro por
  // segredo, e o link que ainda não deu pra abrir
  const ATUAL = "sabia:atual", UM = "sabia:pedido:", LINK = "sabia:link";
  const SENHA = "sabia:senha", ABERTA = "sabia:folha";     // sessionStorage: some com a aba
  const SEGREDO = /^[\w-]{32}$/;
  const OCUPADA = ["preparing", "sending", "deleting"];
  // Todo texto de fora passa por t(). O que não se vê, e podia embaralhar um nome, sai.
  const limpa = s => String(s ?? "").replace(/[\u0000-\u001f\u007f-\u009f\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff]+/g, " ").trim();
  const t = s => escapeHtml(limpa(s));

  let segredo = "";          // do pedido desta página ("" = nada escrito ainda)
  let visto = false;         // a folha já abriu com ele? Antes disso ninguém pagou, e não há o que perguntar
  let P = null;              // o pedido como o servidor o vê (GET /api/order); null = ainda não sei
  let erro = "";             // por que não deu pra ver o pedido agora
  let senha = "";            // de quem cuida do sabiá
  let rodando = "", naFila = [];               // a rede que esta página está publicando, e as próximas
  let falhas = {};           // rede → recusa que veio antes de a rede ser tentada (não está no pedido)
  let fora = new Set(), so = "";               // redes desmarcadas à mão; só esta, desta vez (veio da aba dela)
  let escolhidas = new Set();                  // endereços de quem vai ganhar presente
  let gente = null, genteErro = "", buscou = 0, busca = "";
  let pagos = null;          // a lista de quem cuida (GET /api/orders)
  let folha = null, tela = "", passo = 0;      // passo 0 = o que importa agora
  let recado = null;         // {texto, ruim, de}: o que a última ação respondeu, e o pedido daquela hora
  let ocupado = false, abrindo = false, pronto = false, semLugar = false, naoCoube = "";
  let desde = 0, mexido = 0, relogio = 0, vez = 0, valeu = 0;
  let viu = 0, tique = 0, vencia = false, fechava = false;     // os prazos: quando o pedido chegou, e como estavam

  // ── o que fica no aparelho ───────────────────────────────────────────────────────────────
  // Com os cookies bloqueados o Safari lança só de encostar no localStorage.
  const le = (k, onde = "localStorage") => { try { return window[onde].getItem(k); } catch { return null; } };
  const poe = (k, v, onde = "localStorage") => { try { window[onde].setItem(k, v); } catch { return false; } return le(k, onde) === v; };
  const tira = (k, onde = "localStorage") => { try { window[onde].removeItem(k); } catch { /* não havia */ } };

  const atual = s => poe(ATUAL, s) && (poe(ATUAL, s, "sessionStorage") || true);
  const ficha = (s = segredo) => { try { return JSON.parse(le(UM + s)) || {}; } catch { return {}; } };
  const anota = (mais, s = segredo) => poe(UM + s, JSON.stringify({ ...ficha(s), ...mais }));   // também avisa as outras abas
  // Os outros pedidos deste aparelho que ainda servem pra alguma coisa.
  function anteriores(){
    let chaves = [];
    try { chaves = Object.keys(localStorage); } catch { /* bloqueado */ }
    return chaves.filter(k => k.startsWith(UM) && k !== UM + segredo).map(k => ({ s: k.slice(UM.length), ...ficha(k.slice(UM.length)) }))
      .filter(f => f.pago || f.foi || f.link || Rascunho.tem(f.s)).sort((a, b) => (b.quando || 0) - (a.quando || 0));
  }
  function assume(s){
    segredo = s; P = gente = recado = null; erro = genteErro = busca = ""; falhas = {}; passo = buscou = 0;
    const f = ficha();
    visto = !!(f.visto || f.link);
    fora = new Set(f.fora || ["email"]);       // e-mail só vai se a pessoa pedir na aba dele
    so = f.so || ""; escolhidas = new Set(f.escolhidas);
  }
  const lembra = () => anota({ visto, fora: [...fora], so, escolhidas: [...escolhidas] });
  // Um segredo novo, já gravado e lido de volta: um pagamento cujo segredo se perdeu fica sem dono.
  function nasce(){
    const s = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(24)))).replace(/\+/g, "-").replace(/\//g, "_");
    return anota({ quando: Date.now() }, s) ? s : "";
  }
  // O que está escrito nesta página tem um pedido? Sem um, ou se é outro anúncio, ganha. false = este
  // navegador não guarda nada.
  function garante(outro = false){
    const s = !outro && segredo || nasce();
    if (!s || !(le(UM + s) || anota({ quando: Date.now(), visto }, s)) || !atual(s)) return false;
    if (s !== segredo){ Rascunho.passa(s); assume(s); }
    return true;
  }
  // Vai pra outro pedido, ou pra uma página em branco (""). O texto e as imagens vêm quando ela recarrega.
  function vaiPro(s, abre = !!s){
    Rascunho.guarda();
    atual(s); poe(ABERTA, abre ? "1" : "", "sessionStorage");
    location.reload();
    return new Promise(() => {});              // nesta página não acontece mais nada
  }

  // O link de outro aparelho, /#pedido=<segredo>, sai da barra de endereço na hora, em qualquer modo, e
  // espera guardado até dar pra abrir.
  let link = "", chegou = false;
  function pegaLink(){
    const m = /[#&]pedido=([^&]*)/.exec(location.hash);
    if (!m) return;
    history.replaceState(null, "", location.pathname + location.search);
    link = m[1]; chegou = true; poe(LINK, link);
  }
  pegaLink();
  addEventListener("hashchange", async () => { pegaLink(); if (await adota()) leva(); });
  // true = o anúncio do link é o desta página, e é pra abrir a folha.
  async function adota(){
    const q = quem(), s = q !== "livre" && (link || le(LINK));
    if (!s || rodando || document.querySelector(".pd-pergunta")) return false;
    if (q !== "paga"){
      if (chegou) pergunta("Este link fica pra depois", `${q === "cuida" ? "Você entrou como quem cuida do sabiá. Toque em Sair, e ele abre." : acesso().closed} O link ficou guardado neste aparelho.`, "Entendi");
      return chegou = false;
    }
    link = ""; chegou = false; tira(LINK);
    if (!SEGREDO.test(s)) return !!await pergunta("Este link está incompleto", "No outro aparelho, toque de novo em “Copiar o link deste anúncio” e traga o link inteiro.", "Entendi");
    if (s === segredo) return true;
    const guardou = le(UM + s) || anota({ quando: Date.now(), link: true }, s);
    if ((ficha().pago || Rascunho.tem(segredo)) && !await pergunta("Abrir o anúncio do link?", "Este aparelho já tem um anúncio. O outro fica guardado em “Outros anúncios”.", "Abrir o do link", "Ficar com o meu")) return false;
    if (guardou) return vaiPro(s);
    link = s;                                  // não dá pra guardar nada: a folha explica, e copia este link
    return true;
  }

  // ── quem está aqui ───────────────────────────────────────────────────────────────────────
  // CFG só existe depois do script da página; sem access (a configuração não veio), vale o livre.
  const acesso = () => CFG.access || { mode: "livre" };
  function quem(){
    const a = acesso();
    if (a.mode === "livre") return "livre";
    if (senha) return "cuida";
    return a.mode === "pago" && !a.closed ? "paga" : "visita";
  }
  const direto = () => quem() === "livre" || quem() === "cuida";
  const guardavel = () => acesso().mode === "pago" && !direto();     // o que se escreve fica no aparelho
  const basica = s => ({ Authorization: "Basic " + btoa(String.fromCharCode(...new TextEncoder().encode("x:" + s))) });
  const deQuemCuida = () => quem() === "cuida" ? basica(senha) : {};
  const cabecalho = () => quem() === "paga" && segredo ? { "X-Order": segredo } : deQuemCuida();

  // ── conversa com o servidor ──────────────────────────────────────────────────────────────
  // As recusas do sabiá também são JSON ({ok:false, error}). mudo = a resposta não veio dele: sem
  // internet, ou a página de erro da Cloudflare no lugar.
  async function chama(rota, dados, headers = cabecalho()){
    let j = { ok: false, mudo: true };
    const signal = dados ? undefined : AbortSignal.timeout?.(30000);    // um vídeo pode levar minutos subindo; uma pergunta, não
    try {
      const r = await fetch(rota, { method: dados ? "POST" : "GET", headers, body: dados, signal, cache: "no-store" });
      j = await respJson(r);
      if (r.status === 413) return { ok: false, error: "É grande demais pro sabiá receber. Use menos imagens, ou um vídeo menor." };
    } catch { /* mudo */ }
    if (j.mudo) j.error = "Sem resposta do sabiá. Veja se a internet está funcionando.";
    return j;
  }
  function forma(campos){
    const fd = new FormData();
    for (const [k, v] of Object.entries(campos)) [].concat(v).forEach(x => fd.append(k, x));
    return fd;
  }
  // Pergunta em que pé está o pedido. true = o servidor respondeu.
  async function olha(){
    if (!visto || quem() !== "paga"){ pinta(); return true; }
    if (le(ATUAL) === null && garante()) Rascunho.guarda(true);     // apagaram os dados do navegador com a página aberta
    const s = segredo, n = ++vez, j = await chama("/api/order", null, { "X-Order": s });
    if (s !== segredo || n < valeu) return true;        // já é outro pedido, ou já há resposta mais nova
    if (j.ok) aceita(j, n);
    else if (j.closed && await mudou()) return true;
    else {
      erro = j.error;
      if (!j.mudo && !(P && P.paid)) P = null;          // sem certeza, nada de mostrar como pagar
    }
    pinta(); agenda(); esperaPrazo();
    return !j.mudo;
  }
  // O pedido como veio, pra saber se mudou. A hora do servidor (now) vem outra em cada resposta, e não conta.
  const retrato = j => JSON.stringify(j, (k, v) => k === "now" ? undefined : v);
  function aceita(j, n = ++vez){
    if (recado && recado.de && recado.de !== retrato(j)) recado = null;      // era sobre como estava antes
    if (j.paid && !(P && P.paid)) mexido = Date.now();
    valeu = n; P = j; erro = ""; viu = Date.now();
    vencia = venceu(); fechava = passou(); esperaPrazo();
    P.gifts.to.forEach(x => escolhidas.delete(x.address));
    if (P.paid) pagou(P);
    // apagado, e não por este aparelho: pode ter sido quem cuida do sabiá. Só volta se a pessoa marcar.
    const a = ficha().apagou || {}, sumiu = redesEm("deleted").filter(k => !a[k]);
    if (sumiu.length){
      sumiu.forEach(k => { a[k] = "outro"; fora.add(k); });
      anota({ apagou: a, fora: [...fora] });
    }
  }
  // Está pago: o registro dele fica sabendo, e em que pé está, pra lista de "Outros anúncios".
  const PAGO = "pago, falta publicar", noArEm = n => `no ar em ${n} ${n === 1 ? "rede" : "redes"}`;
  function pagou(p, s = segredo){
    const st = Object.values(p.channels).map(c => c.st), n = st.filter(x => x === "sent").length, sobra = p.gifts.open ? p.gifts.people - p.gifts.to.length : 0;
    const como = p.returned ? "devolvido" : n ? noArEm(n) + (sobra > 0 ? `, dá pra presentear ${pessoas(sobra)}` : "") : st.includes("deleted") ? "apagado"
      : p.over ? "pago, o prazo de publicar acabou" : PAGO;
    if (ficha(s).como !== como) anota({ pago: true, codigo: p.code, como }, s);
  }
  // Uma mudança no pedido. A resposta já é o pedido novo; na recusa (e ao apagar) olha de novo, porque
  // parte pode ter dado certo.
  async function muda(rota, campos = {}){
    if (ocupado) return;
    ocupado = true; recado = null; pinta();
    const antes = retrato(P), manda = chama(rota, forma(campos));
    // a resposta pode se perder com tudo já feito: de 10 em 10 s, quem conta é o pedido
    let j;
    do j = await Promise.race([manda, dorme(10000)]);
    while (!j && (await olha(), !P || retrato(P) === antes || movendo()));
    j = j || { mudo: true };
    anota({ mandou: Date.now() });
    if (j.code) aceita(j); else await olha();
    ocupado = false; acabou();
    const de = retrato(P);
    // com a resposta perdida, ou o dimdim demorando, pode ter dado certo assim mesmo: aí o pedido já mostra
    const foi = x => !!x && x.st === "done", deu = P && de !== antes && (j.mudo
      || (rota.endsWith("gifts") && !escolhidas.size && P.gifts.to.every(foi))
      || (rota.endsWith("refund") && foi(campos.payment ? P.extras.find(x => x.payment === campos.payment) : P.returned)));
    const nao = j.mudo ? "Não chegou no sabiá. Tente de novo." : j.blocked ? `Não deu pra apagar: ${j.metrics
      ? "o post já tem muitas curtidas, comentários ou visualizações" : "já passou do prazo, que é de um dia"}. Fale com quem cuida do sabiá.`
      : (rota.endsWith("delete") ? "Não deu pra apagar. " : "") + j.error;
    if (!j.ok && !deu && !(j.mudo && erro)) recado = { ruim: true, texto: nao, de };
    pinta(); agenda();
  }
  const dorme = ms => new Promise(ok => setTimeout(ok, ms));
  const movendo = () => Object.values(P.channels).some(c => OCUPADA.includes(c.st))
    || [...P.gifts.to, ...P.extras, P.returned || {}].some(x => x.st === "sent");
  // A próxima pergunta: de 4 em 4 s esperando o pagamento (de 30 em 30 depois de 10 minutos); de 5 em 5
  // enquanto algo se mexe, a internet falha, ou faz menos de um minuto que o pagamento chegou (um segundo
  // pode vir logo atrás) ou que outra aba mexeu no pedido; e nunca com a página escondida.
  function agenda(){
    clearTimeout(relogio);
    if (document.hidden || rodando || !visto || quem() !== "paga") return;
    const espera = !(P && P.paid) ? (Date.now() - desde < 600e3 ? 4000 : 30000)
      : erro || movendo() || Date.now() - mexido < 60e3 ? 5000 : 0;
    if (espera) relogio = setTimeout(olha, espera);
  }
  function voltei(){
    if (document.hidden || rodando) return;
    if (quem() === "visita") return mudou();
    if (quem() !== "paga") return;
    // outra aba mudou este anúncio, ou começou um e esta está em branco
    if (Rascunho.deOutraAba() || (!segredo && le(ATUAL) && le(ATUAL, "sessionStorage") === null && Rascunho.vazio())) return location.reload();
    desde = Date.now(); olha();
  }

  // ── o modo mudou com a página aberta ─────────────────────────────────────────────────────
  // true = mudou mesmo, e a página já está como deve.
  async function mudou(){
    const c = await chama("/api/config", null, {}), era = quem();
    if (!c.access || JSON.stringify(c.access) === JSON.stringify(CFG.access)) return false;
    CFG.access = c.access;
    if (folha && quem() !== era) folha.close();
    if (guardavel() && !Rascunho.ligado()) comeca(true); else veste();     // passou a cobrar
    if (era === "paga" && quem() !== era && !rodando) avisa([]);
    return true;
  }
  // O que a folha, que não abre mais, ainda tinha pra dizer.
  function avisa(foram){
    const livre = quem() === "livre", r = $("f-universal-result"), ja = [...new Set([...redesEm("sent"), ...foram])];
    const diz = [livre && "Agora publicar no sabiá não custa nada, e os botões publicam direto.",
      ja.length && `Este anúncio já saiu ${ja.map(no).join(", ")}${livre ? ": publique nas outras redes pela aba de cada uma" : ""}.`,
      P && P.paid && !P.returned && `Você pagou ${hr(P.price)}. Se precisar, fale com quem cuida do sabiá e diga o código ${P.code}.`].filter(Boolean);
    if (livre) Rascunho.liga(false);
    if (!diz.length) return;
    setTab("universal");
    r.className = "result ok"; r.textContent = diz.join(" ");
    r.scrollIntoView({ block: "center" });
  }

  // ── as redes ─────────────────────────────────────────────────────────────────────────────
  const hr = v => `${v} ${String(v) === "1" ? "hidroreal" : "hidroreais"}`;
  const pessoas = n => `${n} ${n === 1 ? "pessoa" : "pessoas"}`;
  const nome = k => k === "instagram" ? "Instagram" : CH[k].label;
  const icone = k => k === "instagram" ? "📷" : CH[k].icon;
  const no = k => `n${k === "gcal" ? "a" : "o"} ${nome(k)}`;        // no Instagram, na Agenda
  const em = l => l.length === 1 ? no(l[0]) : `em ${l.length} redes`;
  const video = k => k !== "instagram" && !!CH[k].video;
  const canal = k => (P && P.channels[k]) || {};
  const estado = k => canal(k).st || "free";
  const redesEm = (...st) => Object.keys(P ? P.channels : {}).filter(k => st.includes(estado(k)));
  const andando = () => rodando || redesEm(...OCUPADA)[0] || "";    // aqui, em outra aba ou em outro aparelho
  const ligada = k => DRY || !!(CFG.channels[k] || {}).configured;
  const usa = k => direto() || ligada(k);                           // as outras não têm aba pra quem paga
  const temTitulo = k => k !== "instagram" && !!CH[k].hasTitle;
  const titulo = k => temTitulo(k) ? $(`f-${k}-title`).value : "";
  const corpo = k => $(k === "instagram" ? "caption" : `f-${k}-text`).value;
  const texto = k => [titulo(k), corpo(k)].filter(Boolean).join(" · ");

  // ── os prazos ────────────────────────────────────────────────────────────────────────────
  // As 24 horas de publicar e a semana de presentear correm no relógio do servidor: ele manda a hora dele
  // (now) junto com o pedido, e daí em diante conta o tempo que passou neste aparelho. Um pedido pago antes
  // de haver prazo vem sem until, e segue como era.
  const la = () => (P.now || viu / 1000) + (Date.now() - viu) / 1000;
  const horas = () => +acesso().hours || 24;
  const semana = () => { const d = +acesso().gift_days || 7; return d === 7 ? "uma semana" : `${d} dias`; };
  const comPrazo = () => !!P && P.paid && !P.returned && P.until != null;
  const venceu = () => comPrazo() && (P.over || la() >= P.until);            // acabaram as 24 horas
  const passou = () => !!P && P.paid && !P.returned && P.gifts.until != null && la() >= P.gifts.until;      // acabou a semana
  // …e é por isso que não dá mais pra presentear (se o anúncio foi apagado, o motivo que vale é esse)
  const semDar = () => passou() && (P.gifts.open || /^O prazo/.test(P.gifts.why || ""));
  const umVale = () => !P || !P.paid || P.until != null ? `Um pagamento vale ${horas()} horas: uma publicação por vez em cada rede.`
    : "Um pagamento vale uma publicação em cada rede.";
  function prazoPublicar(){
    if (!comPrazo()) return "";
    if (venceu()) return `As ${horas()} horas deste pedido acabaram.${redesEm("sent").length ? " O que está no ar continua no ar." : ""} Pra publicar outra vez, faça outro pedido.`;
    const s = P.until - la(), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
    return s < 60 ? "Menos de um minuto pra publicar." : `Você tem mais ${h ? `${h} h e ` : ""}${m} min pra publicar, apagar e publicar de novo.`;
  }
  function prazoDar(){
    if (!P || P.gifts.until == null || passou()) return "";
    // dias E horas, sem arredondar pra cima: logo depois de ir pro ar são "6 dias e 23 h", não "6 dias"
    // (parece um dia perdido) nem "7 dias" (prometeria tempo que não há)
    const s = P.gifts.until - la(), d = Math.floor(s / 86400), h = Math.floor(s / 3600), r = h % 24;
    const dias = `${d} ${d === 1 ? "dia" : "dias"}`;
    return `${d && r ? `Faltam ${dias} e ${r} h` : d > 1 ? `Faltam ${dias}` : d ? "Falta 1 dia" : h > 1 ? `Faltam ${h} h` : h ? "Falta 1 h" : "Falta menos de uma hora"} pra escolher quem ganha.`;
  }
  // As duas linhas de prazo são pintadas à parte: mudam sozinhas, e o resto da folha não pode ser refeito
  // por causa delas (a busca perderia o teclado).
  function pintaPrazo(){
    for (const [id, diz] of [["pd-prazo", prazoPublicar], ["pd-dar", prazoDar]]){
      const el = $(id), v = el && diz();
      if (el && el.textContent !== v) el.textContent = v;
      if (el) el.classList.toggle("fim", id === "pd-prazo" && venceu());
    }
    // quem ouve a tela não precisa da conta a cada minuto, mas precisa saber do fim
    const fim = $("pd-prazo"), perto = comPrazo() && (venceu() || P.until - la() < 90) ? "polite" : "off";
    if (fim && fim.getAttribute("aria-live") !== perto) fim.setAttribute("aria-live", perto);
  }
  // De 30 em 30 s (ou antes, na virada do minuto), e de segundo em segundo no último minuto. Quando um prazo
  // acaba com a página aberta, ela já se pinta sem os botões e pergunta uma vez ao servidor, que é quem decide.
  function esperaPrazo(){
    clearTimeout(tique);
    if (document.hidden || quem() !== "paga" || !P || !P.paid || P.returned) return;
    const faltam = [comPrazo() && !venceu() && P.until - la(), P.gifts.until != null && !passou() && P.gifts.until - la()].filter(x => x !== false);
    if (!faltam.length) return;
    const s = Math.min(...faltam);
    tique = setTimeout(bate, s > 60 ? Math.max(Math.min(30, s - 60, s % 60 + .05) * 1000, 250) : 1000);
  }
  function bate(){
    if (!P) return;
    const v = venceu(), f = passou(), virou = v !== vencia || f !== fechava;
    vencia = v; fechava = f;
    if (virou){ pinta(); if (!rodando) olha(); } else pintaPrazo();
    esperaPrazo();
  }

  // ── as abas das redes acompanham a universal ─────────────────────────────────────────────
  // Uma aba em poucas letras, em duas partes: t, o título com o texto; i, as imagens, cada uma com a
  // descrição e o enquadramento.
  const miudo = x => [...x].reduce((h, c) => Math.imul(h ^ c.codePointAt(0), 16777619) >>> 0, 2166136261).toString(36);
  const marca = aba => ({ t: aba.titulo || aba.texto ? miudo(JSON.stringify([aba.titulo, aba.texto])) : "",
                          i: aba.imagens.map(([f, alt, hint]) => `${Rascunho.id(f)} ${miudo(JSON.stringify([alt, hint]))}`).join() });
  const cabem = k => k === "instagram" ? 10 : video(k) ? 0 : CH[k].maxImages;       // imagens
  function naAba(k){
    const [fs, , alts, hints] = imgArrays(k);
    return { titulo: titulo(k), texto: corpo(k), imagens: fs.slice(0, cabem(k)).map((f, i) => [f, alts[i] || "", hints[i] || null]) };
  }
  // O que a universal põe na aba de uma rede agora.
  function daUniversal(k){
    const primeira = (uniBlocks()[0] || "").trim().split("\n")[0];
    return { titulo: temTitulo(k) ? comeco($("f-universal-title").value.trim() || primeira, CH[k].maxTitle) : "", texto: uniText(k),
             imagens: UNI.files.slice(0, cabem(k)).map((f, i) => [f, UNI.alts[i] || "", cloneHint(UNI.cropHints[i]) || defaultHint()]) };
  }
  function poeNaAba(k, parte, { titulo, texto, imagens }){
    const insta = k === "instagram";
    if (parte === "i"){
      const [fs, us, alts, hints] = imgArrays(k), poe = (l, x) => l.splice(0, l.length, ...x);
      us.forEach(u => URL.revokeObjectURL(u));
      poe(fs, imagens.map(x => x[0])); poe(alts, imagens.map(x => x[1])); poe(hints, imagens.map(x => x[2]));
      poe(us, fs.map(f => URL.createObjectURL(f)));
      return imgRefresh(k);
    }
    if (temTitulo(k)) $(`f-${k}-title`).value = titulo;
    $(insta ? "caption" : `f-${k}-text`).value = texto;
    if (insta) render(); else chUpdate(k);
  }
  // Passa pra aba k o que mudou na universal desde a última vez (UNI_TABS). O que só a aba mudou, à mão,
  // fica. Devolve as partes que as duas mudaram; nessas, trocar diz quem vale: true = a universal.
  function segue(k, trocar){
    if (direto() || k === "universal" || !ligada(k)) return [];
    const nova = daUniversal(k), la = marca(nova), aqui = marca(naAba(k)), antes = UNI_TABS[k] || { t: "", i: "" }, briga = [];
    for (const parte of ["t", "i"]){
      if (la[parte] === antes[parte] || aqui[parte] === la[parte]) continue;
      const mao = aqui[parte] !== antes[parte];
      if (!mao || trocar) poeNaAba(k, parte, nova);
      else if (trocar === undefined){ briga.push(parte); la[parte] = antes[parte]; }
    }
    UNI_TABS[k] = la;
    recorta();
    return briga;
  }
  // Passa pra todas, e pergunta do que também foi mudado à mão. false = a pessoa desistiu.
  async function emDia(){
    const brigas = allPub().map(k => [k, segue(k)]).filter(([, l]) => l.length), que = { t: "texto", i: "imagens" };
    if (!brigas.length) return true;
    const r = await pergunta("Trocar pelo da aba Universal?", `Isto foi mudado à mão, e está diferente da aba Universal: ${
      brigas.map(([k, l]) => `${nome(k)} (${l.map(x => que[x]).join(" e ")})`).join(", ")}.`,
      "Trocar pelo da aba Universal", "Deixar como está", "Voltar");
    if (r) brigas.forEach(([k]) => segue(k, r === 1));
    return !!r;
  }
  // As imagens entram na aba como vieram, e as prévias do enquadramento chegam depois, uma por vez: as da
  // aba aberta, e a primeira de cada rede, que a folha mostra. Ao publicar, o enquadramento é feito de novo.
  const previas = new Set();
  let recortando = false;
  async function recorta(){
    if (recortando) return;
    recortando = true;
    const proxima = () => allPub().filter(ligada).sort((a, b) => (b === cur) - (a === cur))
      .flatMap(k => chHints(k).map((hint, i) => ({ k, i, hint, u: chUrlList(k)[i] })))
      .find(x => x.hint && (x.k === cur || !x.i) && !previas.has(x.u));
    try {
      for (let x; (x = proxima()); ){
        const f = await exportImage(x.k, chFileList(x.k)[x.i], x.hint), us = chUrlList(x.k), i = us.indexOf(x.u);
        if (i < 0) continue;                   // tiraram ou trocaram a imagem no meio
        us[i] = URL.createObjectURL(f); previas.add(us[i]);
        document.querySelectorAll("img").forEach(el => { if (el.src === x.u) el.src = us[i]; });
        URL.revokeObjectURL(x.u);
        if (x.k === "instagram" && cur === x.k) render();
      }
    } finally { recortando = false; }
  }

  // ── as imagens que a pessoa escolhe ──────────────────────────────────────────────────────
  // O que uma rede recusaria, só depois de pago, se acerta aqui: o que este navegador não abre fica de fora,
  // o que é comprido demais ganha borda, e o que pesa demais vira um JPEG menor.
  const CABE = 30 * 1048576;                   // o servidor não recebe mais de 32 MB de uma vez
  const proporcao = f => new Promise(ok => {   // 0 = não abre
    const im = new Image(), u = URL.createObjectURL(f);
    im.onload = im.onerror = () => { URL.revokeObjectURL(u); ok(im.naturalHeight && im.naturalWidth / im.naturalHeight); };
    im.src = u;
  });
  const serve = (tipos, f) => !tipos || !tipos.length || tipos.includes(f.type);
  let chegando = Promise.resolve();
  function poeImagens(k, input, cap){
    const novas = [...input.files], m = CFG.media[k] || {}, teto = Math.min(m.max_image_bytes || CABE, CABE / cap);
    input.value = "";
    return chegando = chegando.then(async () => {
      const [fs, us, alts, hints] = imgArrays(k), nao = [];
      let demais = 0;
      for (let f of novas){
        if (fs.length >= cap){ demais++; continue; }
        const filme = f.type.startsWith("video/"), r = filme ? 0 : await proporcao(f), comprida = r < (m.min_ratio || 0) || r > (m.max_ratio || Infinity);
        if (!r){ nao.push(filme && ligada("reel") ? `“${f.name}” é um vídeo, e vídeo vai na aba Reel.` : `“${f.name}” não abre como imagem neste navegador.`); continue; }
        // as da universal são sempre enquadradas, e saem pequenas
        if (k !== "universal" && !comprida && (f.size > teto || !serve(m.image_formats, f))) f = await cropToRatio(f, 0);
        fs.push(f); us.push(URL.createObjectURL(f)); alts.push(""); hints.push(comprida ? defaultHint() : null);
      }
      imgRefresh(k); recorta();
      if (demais) nao.push(`${demais === 1 ? "1 imagem ficou" : `${demais} imagens ficaram`} de fora: ${cap === 1 ? "cabe 1" : `cabem ${cap}`}.`);
      if (!input.aviso){
        input.aviso = document.createElement("div");
        input.aviso.className = "hint warn"; input.aviso.setAttribute("role", "status");
        input.after(input.aviso);
      }
      input.aviso.textContent = nao.join(" ");
    }).catch(console.error);
  }

  // ── o que pode sair ──────────────────────────────────────────────────────────────────────
  // O que a aba não confere, e o servidor só recusaria depois de pago: {at, msg}, como no chProblem.
  function impede(k){
    const id = x => k === "instagram" ? { alts: "ig-alts", images: "images" }[x] : `f-${k}-${x}`, m = CFG.media[k] || {}, [fs, , alts, hints] = imgArrays(k);
    const longa = alts.findIndex(a => (a || "").trim().length > 500);
    if (longa >= 0) return { at: id("alts"), msg: `A descrição da imagem ${longa + 1} passa de 500 letras.` };
    if (k === "gcal" && new Date($("f-gcal-start").value) < Date.now()) return { at: "f-gcal-start", msg: "A data do evento já passou." };
    const tipos = video(k) ? m.video_formats : m.image_formats, teto = Math.min((video(k) ? m.max_video_bytes : m.max_image_bytes) || CABE, CABE);
    // com enquadramento sai um JPEG novo, de 1080 px, e o arquivo original não importa
    const f = fs.find((x, i) => !hints[i] && (x.size > teto || !serve(tipos, x)));
    if (f) return { at: id("images"), msg: `${f.name}: ${f.size > teto ? `aqui cabem até ${fmtMB(teto)}` : "esta rede não aceita este formato"}.` };
    if (k !== "instagram") return null;
    for (const at of ["tagged", "collaborators"]){
      const torta = parseHandles($(at).value).find(c => !/^[\w.]{1,30}$/.test(c));
      if (torta) return { at, msg: `“${torta}” não é um nome de conta do Instagram.` };
    }
    const dupla = parseHandles($("tagged").value).find(c => parseHandles($("collaborators").value).includes(c));
    return dupla ? { at: "tagged", msg: `@${dupla} está marcada e também é colaboradora: escolha uma das duas coisas.` } : null;
  }
  const entrave = k => chProblem(k) || impede(k);
  // Por que o anúncio não pode ir pra esta rede agora ("" = pode).
  const problema = k => ligada(k) ? (entrave(k) || { msg: "" }).msg : "Esta rede não está ligada no sabiá.";
  const parada = k => ["free", "deleted", "failed"].includes(estado(k));       // nem no ar, nem a caminho, nem em dúvida
  const esgotou = k => venceu() || canal(k).again === false;         // sem mais vez nesta rede, ou acabaram as 24 horas
  // Quem cuida do sabiá devolveu a vez desta rede (só aí a recusa vem sem motivo): o anúncio de antes pode
  // ainda estar lá.
  const solta = k => estado(k) === "failed" && !canal(k).why && !esgotou(k);
  const falhou = k => parada(k) && !solta(k) && !esgotou(k) && (!!falhas[k] || estado(k) === "failed");
  // Pronta pra sair: nunca foi, ou foi apagada e ainda pode sair corrigida.
  const nova = k => parada(k) && !esgotou(k) && !falhas[k] && estado(k) !== "failed";
  // As redes da folha: as que já têm história neste pedido, as sociais, e as outras quando a pessoa pôs
  // nelas o que só elas pedem (o vídeo do Reel, a data da Agenda).
  const redes = () => allPub().filter(k => canal(k).st || (!venceu() && (falhas[k] || (ligada(k)
    && (k === "reel" ? ST.reel.files.length : k === "gcal" ? $("f-gcal-start").value : SOCIAL.includes(k) || !problema(k))))));
  const marcada = k => so ? k === so : !fora.has(k);
  const vai = k => nova(k) && marcada(k) && !problema(k);
  // Ainda há o que publicar com este pedido?
  const pende = () => !!andando() || redesEm("unknown").length > 0 || redes().some(k => vai(k) || falhou(k) || solta(k));
  const acabou = () => { if (P && P.paid) anota({ fim: !!P.returned || !pende() }); };

  // Publica nestas redes, uma de cada vez, o Instagram primeiro. Sem ele no ar, para e pergunta:
  // enquanto nada saiu, o dinheiro ainda pode voltar.
  async function publica(lista){
    if (rodando || ocupado) return;
    if (Rascunho.deOutraAba()) return location.reload();       // a folha volta aberta, com o que a outra aba mudou
    ocupado = true; recado = null; pinta();
    await olha();                              // o modo pode ter mudado, e outra aba pode ter publicado
    ocupado = false; pinta();
    lista = allPub().filter(k => lista.includes(k) && parada(k));
    if (erro || quem() !== "paga" || andando() || !lista.length || venceu()) return;
    const r = await oMesmo();
    if (r === 1){ outro(); return abreFolha("anuncio"); }
    if (!r) return;
    // até acabar, o que está escrito não muda: é o que vai pras próximas redes
    const pagina = document.querySelector(".wrap"), foram = [];
    pagina.inert = true; passo = 2; naFila = lista;
    Rascunho.guarda();
    try {
      for (const k of lista){
        rodando = k; naFila = naFila.slice(1); delete falhas[k]; pinta();
        anota({ nome: Rascunho.tem(segredo), saiu: { ...ficha().saiu, [k]: { ...versao(k), quando: Date.now() } },
                deste: Object.fromEntries(Rascunho.SO_DESTE.map(id => [id, $(id).value])) });
        if (await enviando(k, () => envia(k))){ foram.push(k); if (!DRY) postou(k); }
        else if (k === "instagram") break;
        if (quem() !== "paga" || venceu()) break;      // as que ainda esperavam a vez não saem mais
      }
    } catch (e) { console.error(e); recado = { texto: `Deu um erro nesta página: ${e.message}`, ruim: true }; }
    pagina.inert = false; rodando = so = ""; naFila = [];
    lembra();
    if (quem() !== "paga") return avisa(foram);
    await olha();
    acabou();
    if (await adota()) abreFolha("anuncio");
  }
  // Manda uma rede e espera o servidor saber o que houve. true = saiu. A resposta pode demorar, ou se
  // perder (o Reel passa do tempo da Cloudflare, a internet cai), com a publicação andando ou já pronta:
  // quem conta é o pedido.
  async function envia(k){
    // again e left não contam: mudam sozinhos quando as 24 horas acabam, sem a rede ter feito nada
    const cara = () => JSON.stringify(["st", "url", "iri", "why"].map(c => canal(k)[c]));
    const fd = await chForm(k), antes = cara(), mexeu = () => cara() !== antes;
    fd.set("is_posted", "true"); fd.append("confirm", "true");
    let j = null, calma = 0;
    const manda = chama("/api/publish", fd, { "X-Order": segredo }).then(r => { j = r; });
    for (;;){
      await (j ? dorme(5000) : Promise.race([manda, dorme(10000)]));
      const soube = await olha();
      if (quem() !== "paga"){ if (j) return j.ok; }      // deixou de cobrar no meio: só a resposta conta
      else if (soube && !OCUPADA.includes(estado(k)) && (mexeu() || (j && (!j.mudo || ++calma > 2)))) break;
    }
    if (j && j.warning) recado = { texto: [recado && recado.texto, j.warning].filter(Boolean).join(" ") };
    // A recusa da rede está no pedido; as outras, só aqui. Recarregar resolve quando o iPhone perdeu as
    // imagens com a página parada: as do aparelho voltam.
    if (j && j.over) recado = { ruim: true, texto: j.error };       // as 24 horas acabaram bem na hora: não é defeito desta rede
    else if (j && !j.ok && !mexeu() && canal(k).why !== j.error)
      falhas[k] = j.mudo ? "O anúncio não chegou no sabiá. Se repetir, recarregue a página." : j.error;
    return estado(k) === "sent";
  }
  // O que está na página pra uma rede ainda é o que foi? Imagem que falta não conta: ela pode não ter voltado.
  const versao = k => ({ t: marca(naAba(k)).t, i: chFileList(k).map(Rascunho.id) });
  const igual = (k, foi) => !!foi && foi.t === versao(k).t && versao(k).i.every(x => foi.i.includes(x));
  // Um pagamento vale um anúncio. Se o que está escrito não é o que já saiu (ou se já saiu tudo, e a
  // pessoa pediu pra publicar), pergunta. 0 = desistiu, 1 = é outro anúncio, 2 = é o mesmo, 3 = nem perguntei.
  async function oMesmo(jaFoi = false){
    const noAr = redesEm("sent"), { saiu = {}, mesmo = {}, nome } = ficha(), mudou = noAr.some(k => !igual(k, saiu[k]) && !igual(k, mesmo[k]));
    if (!mudou && !jaFoi) return 3;
    const r = await pergunta("É outro anúncio?", [`“${nome || "O anterior"}” já saiu${mudou ? ", e o que está na página agora é diferente" : ""}.`, ...falta(),
      P.until != null ? `${umVale()} Outro anúncio custa mais ${hr(acesso().price)}.` : `Um pagamento vale uma publicação em cada rede: outro anúncio custa mais ${hr(acesso().price)}.`,
      deste().length && "Se for outro, a data, o local e as contas deste saem da página."].filter(Boolean).join(" "), "É outro anúncio", "É o mesmo", "Voltar");
    if (r === 2) anota({ mesmo: Object.fromEntries(noAr.map(k => [k, versao(k)])) });
    return r;
  }
  // Quando, onde e com quem: o que ainda está na página como foi no anúncio que já saiu.
  const deste = () => redesEm("sent").length ? Rascunho.SO_DESTE.filter(id => $(id).value && $(id).value === (ficha().deste || {})[id]) : [];
  // O que está na página passa a ser outro anúncio, com outro pedido.
  function outro(){
    deste().forEach(id => { $(id).value = ""; });
    garante(true);
    render(); chUpdate("gcal");
  }

  // ── o que a pessoa lê ────────────────────────────────────────────────────────────────────
  const fazendo = k => `${estado(k) === "deleting" ? "Apagando" : "Publicando"} ${no(k)}`;
  // Sem o recibo do dimdim (hash), ninguém sabe se as moedas foram.
  const voltam = R => R.st === "done" ? `Os ${hr(R.value)} voltaram pra você.`
    : R.st === "waiting" ? `Ainda não consegui devolver os ${hr(R.value)}.`
    : R.hash ? `Os ${hr(R.value)} estão voltando pra você. Leva uns 20 segundos.`
    : `Pedi ao dimdim pra devolver os ${hr(R.value)}, e ele não confirmou.`;
  // Pagamento de outro valor, ou o segundo com o mesmo código.
  const aMais = x => x.st === "done" ? `Devolvi ${hr(x.value)}.` : x.st === "sent" ? `Pedi a devolução de ${hr(x.value)}.`
    : P.paid ? `Recebi mais ${hr(x.value)} com o mesmo código.` : `Recebi ${hr(x.value)}, mas o pagamento tem que ser de ${P.price} exatos.`;
  const alheio = k => (ficha().apagou || {})[k] === "outro", NAO_FUI = "Se não foi você, fale com quem cuida do sabiá.";
  // O que falta neste pedido, do mais urgente pro menos. A faixa mostra o primeiro; quem vai começar
  // outro anúncio lê todos.
  function falta(){
    const R = P.returned, g = P.gifts, l = redes(), n = g.people - g.to.length;
    const frases = [R && R.st !== "done" && voltam(R), ...P.extras.filter(x => x.st !== "done").map(aMais)];
    if (P.paid && !R){
      const duvida = redesEm("unknown"), nao = l.filter(falhou), soltas = l.filter(solta), novas = l.filter(vai), indo = g.to.filter(x => x.st !== "done").length;
      const tirado = redesEm("deleted").filter(alheio);
      const nunca = l.filter(k => esgotou(k) && estado(k) === "failed");
      frases.push(duvida.length && `Não sei se saiu ${em(duvida)}. Confira.`,
        nao.length && `O anúncio não saiu ${em(nao)}.`,
        soltas.length && `Dá pra publicar de novo ${em(soltas)}.`,
        tirado.length && `O anúncio foi apagado ${em(tirado)}. ${NAO_FUI}`,
        novas.length ? `Falta publicar ${em(novas)}.` : !Object.keys(P.channels).length && !venceu() && "Falta publicar.",
        venceu() && P.refundable && `Você ainda pode pegar os ${t(P.price)} de volta.`,
        indo && (indo === 1 ? "Falta chegar 1 presente." : `Faltam chegar ${indo} presentes.`),
        g.open && !semDar() && n > 0 && `Dá pra presentear ${g.to.length ? "mais " : ""}${pessoas(n)}.`,
        nunca.length && `O anúncio não saiu ${em(nunca)}, e não dá pra tentar mais.`);
    }
    return frases.filter(Boolean);
  }
  // Quem já foi pagar não pode ler que falta pagar: pagaria de novo.
  const SUMIU = "Ainda não vi o pagamento. Se você já pagou, não pague de novo", foiPagar = () => ficha().foi, demora = () => Date.now() - foiPagar() > 90e3;
  function resumo(){
    if (!visto) return `Escreva primeiro, pague depois: ${hr(acesso().price)}.`;
    if (!P) return erro || "Vendo como está o seu anúncio…";
    const l = falta(), foram = redesEm("sent").length;
    if (P.returned) return l[0] || voltam(P.returned);
    if (!P.paid) return ficha().pago ? "Não estou achando o seu pagamento. Não pague de novo." : P.trouble || l[0]
      || (demora() ? `${SUMIU}.` : foiPagar() ? "Esperando o pagamento." : `Falta pagar ${hr(P.price)}.`);
    if (andando()) return fazendo(andando()) + "…";
    return foram && !l.length ? `Pronto: ${noArEm(foram)}.`
      : [foram ? `N${noArEm(foram).slice(1)}.` : venceu() ? `As ${horas()} horas deste pedido acabaram.` : redesEm("deleted").length ? "Anúncio apagado." : "Pagamento recebido.", l[0]].filter(Boolean).join(" ");
  }

  const bt = (faz, rotulo, { k = "", cls = "pd-bt", off = false, diz = "" } = {}) =>
    `<button type="button" class="${cls}" data-faz="${faz}" data-f="${faz}${t(k)}" data-k="${t(k)}"${diz ? ` aria-label="${t(diz)}"` : ""}${off ? " disabled" : ""}>${rotulo}</button>`;
  const grande = (faz, rotulo, k = "", off = !!andando() || ocupado) => bt(faz, rotulo, { k, cls: "pd-main", off });
  const nota = (texto, botoes = "") => `<div class="pd-nota"><p>${texto}</p>${botoes}</div>`;
  // Recusa clara: já dá pra mandar outra vez. Sem resposta, só uns 2 minutos depois da última tentativa.
  const insistir = x => x.st === "waiting" || (x.st === "sent" && Date.now() - (ficha().mandou || 0) > 150e3);

  // Sem a rede da moeda (trouble) o servidor não sabe separar o pagamento errado do certo, e devolver o
  // certo acabaria com o pedido.
  const verExtras = () => !P || P.trouble ? "" : P.extras.map(x => nota(t(aMais(x)), insistir(x)
    ? bt("devolveExtra", x.st === "waiting" ? `Devolver ${t(x.value)}` : "Tentar de novo", { k: x.payment, off: ocupado }) : "")).join("");
  const verFaltam = n => !n ? "" : nota(`<b>${n === 1 ? "Uma imagem não voltou" : `${n} imagens não voltaram`}</b> quando a página recarregou.`,
    bt("imagens", "Escolher de novo") + bt("semElas", `Seguir sem ${n === 1 ? "ela" : "elas"}`));

  let qrDe = "", qrFeito = "";
  function qr(url){
    if (url !== qrDe){
      const q = qrcode(0, "M");
      q.addData(url); q.make();
      qrDe = url; qrFeito = q.createSvgTag({ cellSize: 4, margin: 2, scalable: true });
    }
    return qrFeito;
  }
  const naMesa = () => window.qrcode && matchMedia("(min-width: 700px) and (hover: hover) and (pointer: fine)").matches;

  function verPagar(){
    // quem mandou o link também manda no pedido: publicaria com o pagamento de quem abriu
    if (ficha().link) return {
      miolo: `<p><b>Este anúncio veio por um link, e ainda não está pago.</b> Quem tem o link também manda nele. Só pague por aqui se foi você que copiou o link em outro aparelho.</p>${verMais()}`,
      pe: grande("novo", "Fazer o meu anúncio") + bt("eMeu", "O link é meu, continuar"),
    };
    const v = t(P ? P.price : acesso().price), nada = Rascunho.vazio(), l = nada ? [] : redes(), mais = verMais();
    const dar = P ? P.gifts : { each: acesso().gift_each, people: acesso().gift_people };
    const vao = l.filter(vai), ruins = l.filter(k => marcada(k) && problema(k)), parado = velhos.findIndex(f => f.como === PAGO);
    const da = pronto && P && !P.trouble && safeHref(P.pay), mesa = da && naMesa();
    const pagar = (rotulo, cls) => `<a class="${cls}" data-faz="fuiPagar" data-f="pagar" href="${safeHref(P.pay)}" target="_blank" rel="noopener">${rotulo}</a>`;
    const copiar = (k, rotulo, valor) => `<div class="pd-copia"><span><small>${rotulo}</small><b>${t(valor)}</b></span>${bt("copia", "Copiar", { k, diz: `Copiar: ${rotulo}` })}</div>`;
    return {
      miolo: `${verExtras()}${parado < 0 ? "" : nota(`Você já pagou por “${t(chamado(velhos[parado]))}”, e ele ainda não saiu.`, bt("reabre", "Abrir esse anúncio", { k: String(parado) }))}
        ${verFaltam(Rascunho.faltam())}${naoCoube === "imagens"
        ? nota("Este navegador não guardou as imagens. Se a página recarregar, escolha elas de novo.")
        : naoCoube ? nota("Este navegador está sem espaço e não guardou o anúncio. Copie o texto antes de ir pagar: se a página recarregar, ele some.") : ""}
        <p>${hr(v)} valem ${horas()} horas de sabiá: publique em todas as redes, apague e publique de novo se algo sair
          errado. As ${horas()} horas começam quando o pagamento aparece aqui. Se nada sair, você pode pegar os ${v} de volta.</p>
        <p>Com o anúncio no ar, você dá ${hr(t(dar.each))} a até ${pessoas(+dar.people)}, por conta do sabiá. Tem ${semana()} pra escolher.</p>
        ${acesso().test_coins ? `<p class="hint">Por enquanto, os hidroreais são de teste.</p>` : ""}
        ${nada ? `<p><b>Escreva o anúncio antes de pagar.</b> Assim você já vê o que vai sair em cada rede.</p>` : ""}
        ${vao.length ? `<h3>Vai sair em</h3><p class="pd-vao">${vao.map(k => `<span>${icone(k)} ${t(nome(k))}</span>`).join("")}</p>` : ""}
        ${l.some(k => nova(k) && !marcada(k) && !problema(k)) ? `<p class="hint">As outras redes você marca depois de pagar.</p>` : ""}
        ${ruins.length ? `<h3>${vao.length ? "Ainda não dá" : "Nenhuma rede está pronta"}</h3><ul class="pd-redes">${ruins.map(linhaRuim).join("")}</ul>` : ""}
        ${da ? `${mesa ? `<div class="pd-qr"><div role="img" aria-label="Código QR do pagamento">${qr(P.pay)}</div>
          <p>Aponte a câmera do celular pra pagar no dimdim. Ou use o botão aqui embaixo.</p></div>` : ""}
        <details data-f="mao"><summary data-faz="fuiPagar">Pagar de outro jeito</summary>
          <p>No dimdim, mande pro sabiá com estes dados. Sem a mensagem, eu não sei que o pagamento é seu.</p>
          ${copiar("conta", "Conta", P.account)}${copiar("valor", "Valor", P.price)}${copiar("mensagem", "Mensagem", P.message)}
        </details>` : ""}
        ${mais}
        <p class="hint">Já pagou um anúncio e ele não está aqui? Abra o link dele, ou fale com quem cuida do sabiá.</p>`,
      depois: () => { if (mesa && !foiPagar()) FAZ.fuiPagar(); },        // com o QR à vista já dá pra ter pago
      fala: !pronto ? "Guardando o anúncio neste aparelho…" : erro ? erro : !P ? "Preparando o pagamento…"
        : P.trouble ? `${P.trouble} Se você já pagou, não pague de novo: o pagamento aparece aqui sozinho.`
        : falta()[0] || (demora() ? `${SUMIU}: fale com quem cuida do sabiá e diga o código ${P.code}.`
        : "Esperando o pagamento. Ele aparece aqui sozinho, uns 20 segundos depois de pago."),
      ruim: !!(erro || (P && P.trouble)),
      pe: !da ? "" : (vao.length ? pagar(`Pagar ${v} no dimdim`, "pd-main")
          : grande("escrever", "Escrever o anúncio") + pagar(`Pagar ${v} antes de escrever`, "pd-quieto"))
        + `<p class="hint">Se o dimdim pedir pra entrar, entre, volte aqui e toque em Pagar de novo.</p>`,
    };
  }

  const desenho = k => `<span class="pd-ico" aria-hidden="true">${icone(k)}</span>`;
  const foto = k => chUrlList(k)[0] && !video(k) ? `<img src="${t(chUrlList(k)[0])}" alt="">` : desenho(k);
  const linhaRuim = k => `<li class="pd-rede">${desenho(k)}
      <span class="pd-txt"><b>${t(nome(k))}</b><small class="ruim">${t(problema(k))}</small></span>${bt("aba", "Corrigir", { k, diz: `Corrigir: ${nome(k)}` })}</li>`;
  // Uma rede em que o anúncio pode sair: o começo do texto, e o que só ela leva (data, local, contas).
  function linhaNova(k){
    const n = chFileList(k).length, todo = $("f-universal-b1").value.trim(), este = corpo(k).trim(), insta = k === "instagram";
    const contas = id => parseHandles($(id).value).map(c => "@" + c).join(", ");
    const mais = [
      estado(k) === "deleted" && (alheio(k) ? `foi apagado. ${NAO_FUI}` : "apagado: dá pra publicar de novo"),
      n && (video(k) ? "vídeo" : n === 1 ? "1 imagem" : `${n} imagens`),
      este && este.length < todo.length && todo.startsWith(este) && "só o começo do texto cabe",
      k === "gcal" && new Date($("f-gcal-start").value).toLocaleString("pt-BR", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }),
      k === "gcal" && $("f-gcal-place").value,
      insta && $("location_name").value,
      insta && contas("tagged") && `marca ${contas("tagged")}`,
      insta && contas("collaborators") && `com ${contas("collaborators")}`,
    ].filter(Boolean).join(" · ");
    return `<li class="pd-rede"><label><input type="checkbox" data-rede="${k}" data-f="rede${k}">${foto(k)}
      <span class="pd-txt"><b>${t(nome(k))}</b><small class="pd-trecho">${t(texto(k)) || "sem texto"}</small>${mais ? `<small>${t(mais)}</small>` : ""}</span></label>
      ${bt("aba", "Editar", { k, diz: `Editar: ${nome(k)}` })}</li>`;
  }
  // Uma rede que já foi tentada: o estado vem do pedido no servidor.
  function linhaTentada(k, decidindo){
    const c = canal(k), st = rodando === k ? "sending" : estado(k), off = !!andando() || ocupado, porque = falhas[k] || (c.why && `Resposta da rede: ${c.why}`);
    const b = (faz, rotulo, mais = {}) => bt(faz, rotulo, { k, off, diz: `${rotulo}: ${nome(k)}`, ...mais });
    let diz = "", cor = "ruim", botoes = "";
    if (st === "preparing" || st === "sending"){ cor = ""; diz = `publicando…${k === "reel" ? " Vídeo leva até 3 minutos." : ""}`; }
    // se o sabiá caiu no meio de apagar, é pedindo de novo que resolve
    else if (st === "deleting" && venceu()){ cor = ""; diz = `apagando…${rodando || ocupado ? "" : " Se não terminar, fale com quem cuida do sabiá."}`; }
    else if (st === "deleting"){ cor = ""; diz = "apagando…"; botoes = b("apaga", "Tentar de novo", { off: ocupado }); }
    else if (st === "sent"){
      const { saiu = {} } = ficha();
      cor = "bom"; diz = `✓ no ar${saiu[k] && !Rascunho.vazio() && !igual(k, saiu[k]) ? ", sem a última mudança" : ""}`;
      // depois de um dia o servidor não apaga mais (o Instagram conta as curtidas)
      botoes = podeApagar(c.iri) && (k === "instagram" || !(Date.now() - (saiu[k] || {}).quando > 864e5)) ? b("apaga", "Apagar") : "";
    }
    else if (st === "unknown" && ["instagram", "reel"].includes(k)){ diz = "Não sei se saiu."; botoes = decidindo ? "" : b("acerta", "Conferir"); }
    else if (st === "unknown"){
      diz = `Não sei se saiu. Olhe ${t(no(k))} e diga:`;
      botoes = b("acerta", "Saiu", { k: `${k} true` }) + b("acerta", "Não saiu", { k: `${k} false` })
        + (redesEm("sent").length ? "" : `<small>${venceu() ? `Se disser que não saiu, não dá pra tentar de novo, e os ${t(P.price)} não voltam mais.`
          : `Se disser que não saiu, você pode tentar de novo, mas os ${t(P.price)} não voltam mais.`}</small>`);
    } else if (esgotou(k)) diz = `${st === "deleted" ? "apagado" : "✕ não saiu"}. Nesta rede não dá pra tentar mais. Se precisar, fale com quem cuida do sabiá.`;
    else if (solta(k)){ diz = "Quem cuida do sabiá liberou esta rede. Antes de publicar de novo, confira se o anúncio já não está lá."; botoes = b("repete", "Publicar de novo", { off: off || !!Rascunho.faltam() }); }
    else {
      diz = `✕ não saiu${porque ? `<br>${t(porque)}` : ""}`;
      botoes = (decidindo ? "" : b("repete", "Tentar de novo", { off: off || !!problema(k) || !!Rascunho.faltam() })) + b("aba", "Editar");
    }
    return `<li class="pd-rede">${desenho(k)}<span class="pd-txt"><b>${t(nome(k))}</b><small class="${cor}">${diz}</small></span>
      ${(st === "sent" || solta(k)) && safeHref(c.url) ? `<a class="pd-bt" href="${safeHref(c.url)}" target="_blank" rel="noopener" aria-label="Ver ${t(no(k))}">Ver</a>` : ""}
      ${botoes ? st === "sent" ? botoes : `<span class="pd-acoes">${botoes}</span>` : ""}</li>`;
  }

  function verPublicar(){
    const l = redes(), novas = l.filter(vai), naoForam = l.filter(k => falhou(k) && !problema(k)), foram = redesEm("sent").length;
    const agora = andando(), nada = Rascunho.vazio() && !Object.keys(P.channels).length && !venceu();
    const faltam = !agora && (novas.length || naoForam.length || l.some(solta)) ? Rascunho.faltam() : 0;      // sem elas, nada sai
    // o Instagram não saiu e as outras ainda não foram: quem decide é a pessoa
    const duvida = estado("instagram") === "unknown", decide = !agora && !foram && novas.length > 0
      && (duvida || falhou("instagram") || (esgotou("instagram") && estado("instagram") === "failed"));
    const presentear = P.gifts.open && !semDar() && P.gifts.to.length < P.gifts.people, resto = novas.join(" ");
    const naLinha = redesEm("unknown").length || l.some(solta);      // o que falta resolver está na linha da rede
    const nenhuma = !foram && !novas.length && !naoForam.length && !naLinha && l.some(nova);     // tudo desmarcado, ou com algum problema
    let pe = "";
    if (agora) pe = grande("publica", estado(agora) === "deleting" ? "Apagando…" : "Publicando…");
    else if (nada) pe = grande("escrever", "Escrever o anúncio");
    else if (faltam) pe = "";
    else if (decide) pe = (duvida ? grande("acerta", "Conferir no Instagram", "instagram")
        : naoForam.includes("instagram") ? grande("publica", "Tentar o Instagram de novo", `instagram ${resto}`) : "")
      + bt("publica", "Seguir sem o Instagram", { k: resto, off: ocupado });
    else if (novas.length) pe = grande("publica", !foram ? "Publicar agora" : novas.length === 1 ? `Publicar ${em(novas)}` : `Publicar em mais ${novas.length} redes`, resto);
    else if (naoForam.length) pe = grande("publica", `Tentar de novo ${em(naoForam)}`, naoForam.join(" "));
    else if (nenhuma) pe = grande("publica", "Publicar agora", "", true);
    else if (!presentear && !P.refundable && !naLinha) pe = grande("novo", "Começar outro anúncio");
    if (presentear && !agora) pe += bt("passo", "Presentear pessoas", { k: "3", cls: pe || naLinha ? "pd-bt" : "pd-main", off: ocupado });
    if (P.refundable && !agora) pe += bt("desiste", `Desistir e receber os ${t(P.price)} de volta`, { cls: pe || faltam ? "pd-quieto" : "pd-main", off: ocupado });
    return {
      miolo: `${verExtras()}${verFaltam(faltam)}
        ${nada ? `<p><b>Falta o anúncio.</b> O texto e as imagens ficam só no aparelho em que foram escritos.</p>`
          : `<ul class="pd-redes">${l.map(k => naFila.includes(k) ? `<li class="pd-rede">${foto(k)}<span class="pd-txt"><b>${t(nome(k))}</b><small>esperando a vez</small></span></li>`
            : !nova(k) || rodando === k ? linhaTentada(k, decide && k === "instagram")
            : problema(k) ? linhaRuim(k) : linhaNova(k)).join("")}</ul>`}
        ${verMais()}`,
      fala: erro ? erro : rodando ? `${fazendo(rodando)}. Deixe esta página aberta até terminar.`
        : decide ? `${duvida ? "Não sei se o anúncio saiu no Instagram." : "O anúncio não saiu no Instagram."} As outras redes estão esperando você decidir.`
        : nenhuma && !agora && !nada ? "Marque ou corrija pelo menos uma rede."
        : venceu() && !foram && !agora ? falta()[0] || "" : resumo(),         // que as horas acabaram, a linha do prazo já diz
      ruim: !!erro, pe,
    };
  }

  function verPresentear(){
    const g = P.gifts, cada = hr(t(g.each)), sobra = g.people - g.to.length, n = escolhidas.size;
    // a semana acabou: quem já foi escolhido ainda recebe, e ninguém mais entra
    if (semDar()){
      const indo = g.to.filter(x => x.st !== "done").length;
      return {
        miolo: `${verExtras()}<p>O prazo pra dar os presentes acabou. Era de ${semana()} depois do anúncio ir pro ar.</p>
          ${g.to.length ? `<h3>Presentes</h3><div id="pd-dados"></div>` : ""}
          ${indo ? `<p>${indo === 1 ? "Este presente já estava escolhido e ainda vai chegar." : "Estes presentes já estavam escolhidos e ainda vão chegar."}</p>` : ""}
          ${verMais()}`,
        depois: pintaGente,
        fala: ocupado ? "Mandando os presentes…" : erro || resumo(), ruim: !!erro,
        pe: g.to.some(insistir) ? grande("insistePresentes", "Tentar de novo", "", ocupado) : pende() ? "" : grande("novo", "Começar outro anúncio"),
      };
    }
    return {
      miolo: `
        ${verExtras()}
        ${!g.open ? `<p>${t(g.why)}</p>` : `
        <h3>${g.to.length ? "Presentes" : `Dê ${cada} a até ${pessoas(g.people)}`}</h3>
        <div id="pd-dados"></div>
        ${sobra > 0 ? `${g.to.length ? `<h3>Dê ${cada} a mais ${pessoas(sobra)}</h3>`
            : `<p class="hint">Quem paga é o sabiá, não você. Dá pra escolher mais gente depois.</p>`}
          ${g.until != null ? `<p class="pd-prazo" id="pd-dar"></p>` : ""}
          <input type="search" id="pd-busca" data-f="busca" placeholder="Buscar pelo nome" aria-label="Buscar pelo nome" autocomplete="off">
          <p id="pd-conta" aria-live="polite"></p><div id="pd-gente"></div>` : ""}`}
        ${verMais()}`,
      depois: pintaGente,
      fala: ocupado ? "Mandando os presentes…" : erro || resumo(), ruim: !!erro,
      pe: !g.open ? "" : sobra > 0
        ? `<p class="hint">Presente dado não volta${g.to.length ? "" : ", e depois do primeiro você não apaga mais o anúncio"}.</p>`
          // outra aba, ou outro aparelho, pode ter dado presentes no meio da escolha
          + grande("presenteia", n > sobra ? `Desmarque ${pessoas(n - sobra)}` : n ? `Dar ${cada} a ${pessoas(n)}` : "Escolha quem vai ganhar", "", !n || n > sobra || ocupado)
        : g.to.some(insistir) ? grande("insistePresentes", "Tentar de novo", "", ocupado)
        : pende() ? "" : grande("novo", "Começar outro anúncio"),
    };
  }
  const fim = a => `…${a.slice(-4).toLowerCase()}`, curto = a => a.slice(0, 6) + fim(a);
  // Pra comparar nomes: sem acento, sem maiúscula e sem o que não aparece (o braile em branco também).
  const simples = s => limpa(String(s ?? "").normalize("NFKD").replace(/[\p{Default_Ignorable_Code_Point}\p{M}\u2800]/gu, "")).replace(/\s+/g, " ").toLowerCase();
  const quemE = p => limpa(p.name) ? `<bdi>${t(p.name)}</bdi> <small>${t(fim(p.address))}</small>` : t(curto(p.address));
  const CHEGOU = { done: "✓ chegou", waiting: "ainda não foi" };
  // Quem já ganhou e quem pode ganhar são pintados à parte: com presentes chegando e a pessoa
  // digitando na busca, o campo não pode ser refeito (o iPhone fecharia o teclado).
  function pintaGente(){
    const dados = P.gifts.to, host = $("pd-gente");
    if ($("pd-dados")) troca($("pd-dados"), !dados.length ? "" : `<ul class="pd-gente dados">${dados.map(x => `<li><span>${
        quemE((gente || []).find(p => p.address === x.address) || x)}</span><b class="${x.st === "done" ? "bom" : ""}">${
        CHEGOU[x.st] || (x.hash ? "a caminho" : "sem confirmação")}</b></li>`).join("")}</ul>
      ${host && dados.some(insistir) ? bt("insistePresentes", "Tentar de novo", { off: ocupado }) : ""}`);
    if (!host) return;
    if ($("pd-busca").value !== busca) $("pd-busca").value = busca;
    const ja = new Set(dados.map(x => x.address)), n = ja.size + escolhidas.size, q = simples(busca);
    const l = (gente || []).filter(p => !ja.has(p.address) && (!q || simples(p.name).includes(q) || p.address.toLowerCase().includes(q)));
    troca(host, !gente ? (genteErro ? `<p class="hint warn">${t(genteErro)}</p>${bt("gente", "Tentar de novo")}` : `<p class="hint">Buscando as pessoas do dimdim…</p>`)
      : !l.length ? `<p class="hint">${q ? "Ninguém com esse nome na lista." : "Não há mais ninguém no dimdim."}</p>`
      : `<ul class="pd-gente">${l.map(p => `<li><label><input type="checkbox" data-pessoa="${t(p.address)}" data-f="pessoa${t(p.address)}">
          <span>${quemE(p)}
          ${p.twin ? `<small class="ruim">há outra pessoa com este nome: confira o final da conta</small>` : ""}</span></label></li>`).join("")}</ul>`);
    host.querySelectorAll("[data-pessoa]").forEach(c => {
      c.checked = escolhidas.has(c.dataset.pessoa); c.disabled = ocupado || (n >= P.gifts.people && !c.checked); });
    const nomes = (gente || []).filter(p => escolhidas.has(p.address)).map(p => `${limpa(p.name) || curto(p.address)}${p.twin ? ` ${fim(p.address)}` : ""}`);
    const conta = `${n} de ${P.gifts.people}${nomes.length ? `: ${nomes.join(", ")}` : ""}${q ? `. Na busca: ${pessoas(l.length)}` : ""}`;
    if ($("pd-conta").textContent !== conta) $("pd-conta").textContent = conta;
  }
  // Relida de vez em quando: quem acabou de entrar no dimdim também pode ganhar. Depois do prazo ninguém
  // mais entra, mas quem já ganhou continua aparecendo pelo nome: busca uma vez, só pra isso.
  async function trazGente(){
    const escolhe = P.gifts.open && !semDar(), nomes = semDar() && P.gifts.to.length && !gente;
    if (Date.now() - buscou < 60e3 || !(escolhe || nomes)) return;
    buscou = Date.now(); genteErro = "";
    const s = segredo, j = await chama("/api/order/people");
    if (s !== segredo) return;
    if (Array.isArray(j)){
      const vezes = {};
      j.forEach(p => { const n = simples(p.name); vezes[n] = (vezes[n] || 0) + 1; });
      gente = j.map(p => ({ ...p, twin: !!simples(p.name) && vezes[simples(p.name)] > 1 }))
        .sort((a, b) => !simples(a.name) - !simples(b.name) || limpa(a.name).localeCompare(limpa(b.name), "pt-BR"));
      escolhidas.forEach(a => gente.some(p => p.address === a) || escolhidas.delete(a));
    } else genteErro = j.error;
    pinta();
  }

  // Este anúncio em outro aparelho, e outros anúncios neste.
  let velhos = [], todos = false;
  const chamado = f => f.nome || Rascunho.tem(f.s) || (f.link ? "Anúncio que veio por um link" : "Sem título");
  function verMais(){
    velhos = anteriores();
    const off = !!rodando || ocupado, ano = new Date().getFullYear(), dia = d => d.toLocaleDateString("pt-BR", { day: "numeric", month: "short", year: d.getFullYear() === ano ? undefined : "numeric" });
    // pago e com algo por fazer, o aviso fica à vista: se o navegador esquecer o segredo, só o link traz de volta
    const aberto = P && P.paid && falta().length, guarda = `<p>${aberto ? "Este navegador pode esquecer o seu pagamento depois de uns dias. Guarde o link, que abre este anúncio de novo. O texto e as imagens não vão nele: guarde uma cópia."
      : "O link abre este anúncio em outro aparelho, sem o texto e as imagens."}</p>${bt("copia", "Copiar o link deste anúncio", { k: "link" })}
      <p class="hint">Quem tiver este link manda nele: não passe adiante.</p>`;
    return `${!P ? "" : aberto ? `<div class="pd-guarda">${guarda}</div>` : `<details data-f="link"><summary>Guardar o link deste anúncio</summary>${guarda}</details>`}
      ${velhos.length || (P && P.paid) || Rascunho.tem(segredo) ? `<details data-f="outros"><summary data-faz="confere">Outros anúncios</summary>
      ${bt("novo", "Começar outro anúncio", { off })}
      ${velhos.length ? `<h3>Anúncios anteriores</h3><ul class="pd-velhos">${(todos ? velhos : velhos.slice(0, 10)).map((f, i) => `<li>${bt("reabre",
        `<b>${t(chamado(f))}</b><small>${t([f.como, f.codigo && `código ${f.codigo}`, f.quando && dia(new Date(f.quando))].filter(Boolean).join(" · "))}</small>`, { k: String(i), off })}</li>`).join("")}</ul>
        ${todos || velhos.length <= 10 ? "" : bt("todos", `Mostrar todos (${velhos.length})`)}` : ""}</details>` : ""}`;
  }
  // Pergunta ao servidor por um pedido que não é o desta página. true = com certeza não foi pago.
  async function semPagar(s){
    const j = await chama("/api/order", null, { "X-Order": s });
    if (j.paid) pagou(j, s);
    return !!j.code && !j.paid && !j.trouble;
  }
  // Quem pagou e foi pra outro anúncio antes de o pagamento aparecer: a lista não pode ficar sem saber.
  async function confere(){
    for (const f of velhos.filter(f => !f.pago && (f.visto || f.link)).slice(0, 9)) if (!await semPagar(f.s)) pinta();
  }
  // O texto fica com cada pedido. Dos que acabaram, ou que ninguém pagou, só com os 5 últimos.
  async function varre(){
    for (const f of anteriores().filter(f => Rascunho.tem(f.s) && (f.pago ? f.fim : true)).slice(5, 15))
      if (f.pago || !f.visto || await semPagar(f.s)) Rascunho.larga(f.s);
  }

  function verAnuncio(){
    const titulo = "Meu anúncio", R = P && P.returned;
    if (semLugar) return { titulo,
      miolo: `<p>Este navegador não deixa o sabiá guardar nada neste aparelho. Se você pagasse por aqui, eu não teria como saber depois que o anúncio é seu.</p>
        <p>Abra o sabiá em outro navegador, como o Safari ou o Chrome, fora do modo privado.</p>`,
      pe: link ? bt("copia", "Copiar o link deste anúncio", { k: "link", cls: "pd-main" }) : bt("copia", "Copiar o endereço do sabiá", { k: "site", cls: "pd-main" }) };
    const pago = P && P.paid, nome = pago && `<p class="pd-nome"><b>${t(ficha().nome) || "Sem título"}</b> <small>código ${t(P.code)}</small></p>${
      comPrazo() ? `<p class="pd-prazo" id="pd-prazo"></p>` : ""}`;
    if (R) return { titulo,
      miolo: `${nome}<p>${t(voltam(R))}</p><p>O texto e as imagens continuam na página.</p>${verExtras()}${verMais()}`,
      fala: erro, ruim: !!erro,
      pe: R.st === "done" ? grande("novo", "Começar outro anúncio") : insistir(R) ? grande("insisteDevolver", "Tentar de novo") : "" };
    // o aparelho sabe que está pago, e o servidor não respondeu ainda ou não acha o pagamento (a rede da
    // moeda fora do ar, ou outra): nada de mostrar como pagar
    if (!pago && ficha().pago) return { titulo,
      miolo: `<p><b>Este anúncio está pago${P ? ", mas não estou achando o pagamento" : ""}.</b></p>
        ${P ? `<p>Não pague de novo. Se continuar assim, fale com quem cuida do sabiá e diga o código ${t(ficha().codigo)}.</p>` : ""}${verMais()}`,
      fala: P ? P.trouble : resumo(), ruim: !!erro };
    const saiu = pago && (P.gifts.open || semDar()), dados = pago && P.gifts.to.length >= P.gifts.people && P.gifts.to.every(x => x.st === "done");
    const resta = pago && pende(), n = !pago ? 1 : passo || (saiu && !resta ? 3 : 2);
    if (n === 3) trazGente();
    const li = (i, rotulo, feito) => `<li class="${i === n ? "agora" : ""} ${feito ? "feito" : ""}"${i === n ? ' aria-current="step"' : ""}>${
      pago && i > 1 && i !== n ? bt("passo", rotulo, { k: String(i), cls: "" }) : `<span>${rotulo}</span>`}</li>`;
    const v = n === 1 ? verPagar() : n === 2 ? verPublicar() : verPresentear();
    return { titulo, ...v, miolo: `${nome || ""}<ol class="pd-passos">${li(1, pago ? "✓ Pago" : "1 Pagar", pago)}${
      li(2, saiu && !resta ? "✓ Publicar" : "2 Publicar", saiu && !resta)}${li(3, dados ? "✓ Presentear" : "3 Presentear", dados)}</ol>${v.miolo}` };
  }

  // ── quem cuida do sabiá ──────────────────────────────────────────────────────────────────
  const verEntrar = () => ({
    titulo: "Quem cuida do sabiá",
    miolo: `<p>Com a senha, você publica sem pagar.</p>
      <form id="pd-entrar"><input type="text" name="username" value="sabiá" autocomplete="username" hidden>
        <label for="pd-senha">Senha</label>
        <input type="password" id="pd-senha" name="password" autocomplete="current-password" required data-f="senha">
        <button class="pd-main">Entrar</button></form>`,
  });
  async function entra(valor){
    recado = { texto: "Conferindo a senha…" }; pinta();
    const j = await chama("/api/whoami", null, basica(valor));
    if (j.who !== "keeper"){ recado = { ruim: true, texto: j.error || "Esta senha não é de quem cuida do sabiá." }; pinta(); return $("pd-senha")?.select(); }
    Rascunho.guarda(); Rascunho.liga(false);
    senha = valor; poe(SENHA, valor, "sessionStorage");
    folha.close(); veste(); scrollTo(0, 0);
    $("faixaBotoes").querySelector("button").focus();
  }
  // A página recarrega, e volta o anúncio que este aparelho tinha guardado.
  async function sai(){
    if (document.querySelector(".publish:disabled")) return void pergunta("Ainda publicando", "Espere terminar pra sair.", "Entendi");
    if (!Rascunho.vazio() && Rascunho.mudou() && !await pergunta("Sair?", "O que está escrito agora não fica guardado.", "Sair", "Voltar")) return;
    tira(SENHA, "sessionStorage"); location.reload();
  }

  const VIROU = { sent: "no ar", failed: "não saiu", unknown: "não se sabe se saiu", preparing: "publicando", sending: "publicando", deleting: "apagando", deleted: "apagado" };
  const dono = p => limpa(p.name) || curto(p.from);
  function verPagamentos(){
    const linha = p => {
      const c = Object.entries(p.channels).filter(([, st]) => VIROU[st]), valor = `${hr(p.value)} pra ${dono(p)}`;
      const em = st => c.filter(([, x]) => x === st).map(([k]) => nome(k)).join(", ");
      const virou = p.returned ? "devolução pedida" : [
        ...Object.keys(VIROU).filter(em).map(st => st === "sent" ? `no ar em ${em(st)}` : `${em(st)}: ${VIROU[st]}`),
        p.gifts ? `${p.gifts} ${p.gifts === 1 ? "presente" : "presentes"}` : ""].filter(Boolean).join(" · ") || (p.order ? "anúncio pago, falta publicar" : "sem anúncio");
      const libera = p.returned ? [] : c.filter(([, st]) => ["unknown", "failed", "sent"].includes(st));
      const devolve = !p.returned && !p.gifts && !c.some(([, st]) => st === "sent" || OCUPADA.includes(st));
      return `<li><div class="pd-quem"><b>${limpa(p.name) ? `<bdi>${t(p.name)}</bdi>` : "Sem nome"}</b> <small>${t(fim(p.from))}</small><b>${hr(t(p.value))}</b></div>
        <p class="pd-msg">${p.text ? `“${t(p.text)}”` : "sem mensagem"}</p><p>${t(virou)}</p>
        ${p.returned ? bt("devolvePagamento", "Mandar de novo", { k: p.payment, off: ocupado, diz: `Mandar de novo ${valor}` })
          : devolve ? bt("devolvePagamento", "Devolver", { k: p.payment, off: ocupado, diz: `Devolver ${valor}` }) : ""}
        ${libera.length ? `<details data-f="solta${t(p.payment)}"><summary aria-label="${t(`Liberar uma rede pra ${dono(p)} tentar outra vez`)}">Liberar uma rede pra tentar outra vez</summary>
          ${libera.map(([k, st]) => bt("libera", `Liberar ${t(nome(k))} <small>(${VIROU[st]})</small>`, { k: `${p.payment} ${k}`, off: ocupado })).join("")}</details>` : ""}</li>`;
    };
    return {
      titulo: "Pagamentos",
      miolo: !pagos ? "" : `<p>Na conta do sabiá: <b>${hr(t(pagos.balance))}</b></p><p class="hint">${t(pagos.account)}</p>
        ${pagos.payments.length ? `<ul class="pd-pagos">${pagos.payments.map(linha).join("")}</ul>` : "<p>Nenhum pagamento ainda.</p>"}
        ${pagos.payments.length >= 60 ? `<p class="hint">Aqui só aparecem os 60 mais recentes.</p>` : ""}`,
      fala: pagos ? "" : "Buscando os pagamentos…",
      pe: !pagos && recado ? bt("pagamentos", "Tentar de novo", { cls: "pd-main" }) : "",
    };
  }
  async function trazPagamentos(){
    const j = await chama("/api/orders");
    if (j.payments) pagos = j; else recado = { ruim: true, texto: j.error };
    pinta();
  }
  async function mandaQuemCuida(rota, campos, feito){
    ocupado = true; recado = null; pinta();
    const j = await chama(rota, forma(campos));
    ocupado = false;
    recado = j.ok ? { texto: feito } : { ruim: true, texto: j.error };
    await trazPagamentos();
  }

  // ── a folha ──────────────────────────────────────────────────────────────────────────────
  // Tocar fora fecha, mas só se o toque começou e acabou fora: quem arrasta pra selecionar um texto, não.
  function fechaFora(d){
    let onde = null;
    d.addEventListener("pointerdown", e => { onde = calma(d) ? acalma(d) : e.target; });
    d.addEventListener("click", e => { if (e.target === d && onde === d) d.close(); });
  }
  // O que está debaixo do dedo acabou de virar outra coisa: por um segundo a folha não responde, e o toque de
  // quem insiste recomeça a contagem. Senão o segundo toque de quem só queria um publicaria ou diria "sim".
  const calma = d => d.classList.contains("calma");
  function acalma(d = folha){
    d.classList.add("calma");
    clearTimeout(d.volta); d.volta = setTimeout(() => d.classList.remove("calma"), 1000);
  }
  function monta(){
    folha = document.createElement("dialog");
    folha.className = "folha";
    folha.setAttribute("aria-labelledby", "pd-titulo");
    folha.innerHTML = `<div class="pd-topo"><h2 id="pd-titulo"></h2>
        <button type="button" class="pd-x" data-faz="fecha" aria-label="Fechar">✕</button></div>
      <div class="pd-miolo" id="pd-miolo" tabindex="-1" role="group" aria-labelledby="pd-titulo"></div>
      <div class="pd-pe"><p id="pd-fala" role="status" aria-live="polite"></p><div id="pd-pe"></div></div>`;
    fechaFora(folha);
    folha.addEventListener("click", e => {
      const b = e.target.closest("[data-faz]");
      if (b) FAZ[b.dataset.faz](b.dataset.k, b);
    });
    folha.addEventListener("change", e => {
      const { rede, pessoa } = e.target.dataset;
      if (!rede && !pessoa) return;
      if (rede && so){ redes().forEach(k => fora.add(k)); fora.delete(so); so = ""; }     // o que estava à vista vira o que vale
      const qual = rede ? fora : escolhidas;
      // a caixa de uma rede marcada a tira de "fora"; a de uma pessoa a põe em "escolhidas"
      if (e.target.checked === !!rede) qual.delete(rede || pessoa); else qual.add(rede || pessoa);
      lembra(); pinta();
    });
    folha.addEventListener("input", e => { if (e.target.id === "pd-busca"){ busca = e.target.value; pintaGente(); } });
    // com o teclado aberto sobra meia tela: a busca sobe, e os nomes ficam à vista
    folha.addEventListener("focusin", e => { if (e.target.id === "pd-busca") e.target.scrollIntoView({ block: "start" }); });
    folha.addEventListener("submit", e => { if (e.target.id === "pd-entrar"){ e.preventDefault(); entra($("pd-senha").value); } });
    folha.addEventListener("close", () => {
      tira(ABERTA, "sessionStorage"); tela = "";
      troca($("pd-miolo"), "");                // a senha digitada não fica no campo
      if (rodando) $("faixaBotoes").querySelector("button").focus();       // o resto da página está parado
    });
    document.body.append(folha);
  }
  function abreFolha(qual, soEsta = so){
    if (!folha) monta();
    tela = qual; passo = 0; recado = null;
    if (!folha.open) folha.showModal();
    if (qual === "anuncio"){ poe(ABERTA, "1", "sessionStorage"); prepara(soEsta); }
    if (qual === "pagamentos") trazPagamentos();
    pinta(); acalma();
    $("pd-miolo").scrollTop = 0;
    ($("pd-senha") || $("pd-miolo")).focus();
  }
  // Antes de mostrar como pagar: o segredo gravado e lido de volta, e o anúncio inteiro salvo.
  async function prepara(soEsta){
    semLugar = !garante();
    if (semLugar) return pinta();
    so = soEsta; visto = true; lembra();
    allPub().forEach(k => segue(k));
    desde = Date.now(); pronto = false;
    const guardou = Rascunho.guarda(true);     // os textos já foram; as imagens podem demorar
    if (!ficha().saiu) anota({ nome: Rascunho.tem(segredo) });
    naoCoube = await guardou;
    pronto = true;
    await olha();
  }
  // Pinta só o que mudou, e devolve o foco, a rolagem e as dobras abertas: a página se repinta a cada
  // resposta do servidor, com a pessoa no meio de alguma coisa.
  let espera = "";           // o botão que perdeu o foco porque desligou: quando voltar a ligar, o foco volta
  function troca(el, html){
    if (el.pintado === html) return;
    const ativo = el.contains(document.activeElement) ? document.activeElement.dataset.f || espera : null;
    const abertas = [...el.querySelectorAll("details[open]")].map(d => d.dataset.f), rolagem = el.scrollTop;
    el.pintado = html; el.innerHTML = html;
    el.querySelectorAll("details").forEach(d => { d.open = abertas.includes(d.dataset.f); });
    el.scrollTop = rolagem;
    if (ativo === null) return;
    const volta = [...el.querySelectorAll("[data-f]")].find(x => x.dataset.f === ativo);
    espera = volta && volta.disabled ? ativo : "";
    (volta && !espera ? volta : $("pd-miolo"))?.focus({ preventScroll: true });
  }
  const TELAS = { anuncio: verAnuncio, entrar: verEntrar, pagamentos: verPagamentos };
  let andava = false;
  function pinta(){
    pintaFaixa(); pintaListas();
    if (!folha || !folha.open) return;
    const v = TELAS[tela](), fala = limpa(recado ? recado.texto : v.fala), el = $("pd-fala"), pe = $("pd-pe"), anda = !!andando() || ocupado;
    const faz = () => { const b = pe.querySelector(".pd-main"); return b && b.dataset.faz; }, antes = faz();
    $("pd-titulo").textContent = v.titulo;
    troca($("pd-miolo"), v.miolo);
    folha.querySelectorAll("[data-rede]").forEach(c => { c.checked = marcada(c.dataset.rede); });
    if (v.depois) v.depois();
    pintaPrazo();
    troca(pe, v.pe || "");
    if (faz() !== antes || (andava && !anda)) acalma();
    andava = anda;
    if (el.textContent !== fala) el.textContent = fala;
    el.classList.toggle("ruim", recado ? !!recado.ruim : !!v.ruim);
  }

  function pintaFaixa(){
    const q = quem(), a = acesso();
    $("faixa").hidden = q === "livre";
    $("cuido").hidden = direto() || !!rodando;
    if (q === "livre") return;
    const diz = limpa(q === "cuida" ? "Você cuida do sabiá: publica sem pagar." : q === "visita" ? a.closed : resumo());
    if ($("faixaTexto").textContent !== diz) $("faixaTexto").textContent = diz;
    troca($("faixaBotoes"), q === "cuida" ? bt("pagamentos", "Pagamentos") + bt("sai", "Sair")
      : q === "visita" ? bt("entrar", "Entrar com a senha") : bt("abre", "Meu anúncio"));
    if (q !== "paga") return;
    $("f-universal-all").textContent = P && P.paid && !P.returned ? "📣 Publicar" : `📣 Publicar · ${hr(a.price)}`;
    document.querySelectorAll(".porque").forEach(el => { if (el.textContent !== umVale()) el.textContent = umVale(); });      // um pedido de antes dos prazos vale como valia
  }
  // Os ✕ das listas mudam quando muda quem está aqui ou o que este pedido pode apagar.
  let apagava = null;
  const APAGA = ["instagram", "whatsapp", "telegram", "mastodon", "gcal"];
  // "deleting" também: se o sabiá caiu no meio de apagar, é pedindo de novo que resolve
  const meus = () => P && !P.returned && !P.gifts.to.length && !venceu() ? APAGA.filter(k => ["sent", "deleting"].includes(estado(k))).map(k => canal(k).iri).filter(Boolean) : [];
  const podeApagar = iri => quem() === "paga" ? meus().includes(iri) : direto();
  function pintaListas(){
    const agora = quem() + meus();
    if (agora === apagava) return;
    apagava = agora;
    loadGrid(); if (cur !== "instagram") loadRecent(cur);
  }
  // Uma pergunta, uma de cada vez. Devolve 1, 2… na ordem dos botões; 0 é o último deles, Escape ou tocar fora.
  function pergunta(titulo, texto, ...botoes){
    if (document.querySelector(".pd-pergunta")) return Promise.resolve(0);
    return new Promise(ok => {
      const d = document.createElement("dialog"), fim = botoes.length - 1;
      d.className = "folha pd-pergunta";
      d.setAttribute("aria-labelledby", "pd-pergunta");
      d.setAttribute("aria-describedby", "pd-porque");
      d.innerHTML = `<form method="dialog"><h2 id="pd-pergunta">${t(titulo)}</h2><p id="pd-porque">${t(texto)}</p>${botoes.map((b, i) =>
        `<button class="${i ? "pd-bt" : "pd-main"}" value="${i === fim ? 0 : i + 1}"${i === fim ? " autofocus" : ""}>${t(b)}</button>`).join("")}</form>`;
      fechaFora(d);
      d.addEventListener("close", () => { d.remove(); ok(+d.returnValue || 0); });
      document.body.append(d);
      d.showModal(); acalma(d);
    });
  }

  // ── o que cada botão faz ─────────────────────────────────────────────────────────────────
  async function copia(que, b){
    const texto = { conta: P && P.account, valor: P && P.price, mensagem: P && P.message,
                    link: `${location.origin}/#pedido=${segredo || link}`, site: location.origin }[que];
    if (["conta", "mensagem"].includes(que)) anota({ foi: Date.now() });       // vai pagar à mão
    try { await navigator.clipboard.writeText(texto); } catch { return void prompt("Copie daqui:", texto); }
    b.dataset.era = b.dataset.era || b.textContent;
    b.textContent = "Copiado ✓"; $("pd-fala").textContent = "Copiado.";       // o segundo é pra quem ouve a tela
    clearTimeout(b.volta); b.volta = setTimeout(() => { b.textContent = b.dataset.era; pinta(); }, 2000);
  }
  function vaiPra(k, onde){
    folha.close(); setTab(k);
    const p = k !== "universal" && entrave(k);
    const el = $(onde || (p ? p.at : k === "instagram" ? "caption" : k === "universal" ? "f-universal-b1" : `f-${k}-text`));
    if (p){ chResult(k).className = "result err"; chResult(k).textContent = p.msg; }      // o motivo fica escrito na aba também
    el.scrollIntoView({ block: "center" });
    (el.querySelector("textarea") || el).focus({ preventScroll: true });
  }
  async function novo(){
    const nada = Rascunho.vazio(), fica = P ? falta().join(" ") : ficha().pago ? "Este anúncio está pago." : "", imagens = naoCoube ? "" : " e as imagens";
    const guarda = naoCoube === "nada" ? "Este navegador não guardou o texto: copie antes, ou ele some." : `Este fica guardado em “Outros anúncios”${nada ? "" : `, com o texto${imagens}`}.`;
    const r = nada && !fica ? 2 : await pergunta("Começar outro anúncio?", `${fica} ${guarda}`,
      ...(nada ? ["Começar outro"] : [`Aproveitar o texto${imagens}`, "Começar do zero"]), "Voltar");
    if (!r) return;
    const s = r === 1 && !nada ? nasce() : "";
    if (s) Rascunho.copia(s);
    vaiPro(s, false);
  }
  // Apaga o que este pedido publicou numa rede. O ✕ das listas da página também vem pra cá.
  async function apaga(k){
    const c = canal(k), v = hr(P.price);
    if (!await pergunta(`Apagar o anúncio ${k === "gcal" ? "da" : "do"} ${nome(k)}?`, `${esgotou(k) || c.left === 0 ? "Nesta rede não dá pra publicar outra vez." : P.until != null ? `Dá pra publicar de novo nesta rede, corrigido, até o fim das ${horas()} horas.`
      : "Dá pra publicar de novo nesta rede, corrigido, uma vez."} Os ${v} não voltam.${
      k === "instagram" ? " Só dá pra apagar se o post ainda tiver poucas curtidas, comentários e visualizações." : ""}`, "Apagar", "Voltar")) return;
    if (!folha || !folha.open) abreFolha("anuncio");
    passo = 2; anota({ apagou: { ...ficha().apagou, [k]: "eu" } });
    await (k === "instagram" ? muda("/api/posts/delete", { shortcode: c.iri.split("ig-").pop() }) : muda("/api/announcements/delete", { iri: c.iri }));
  }
  async function presenteia(){
    await muda("/api/order/gifts", { to: [...escolhidas] });
    busca = ""; lembra(); pinta();
    $("pd-miolo").scrollTop = 0;               // quem ganhou está no alto
  }

  const FAZ = {
    fecha: () => folha.close(),
    abre: () => leva(),
    entrar: () => abreFolha("entrar"),
    pagamentos: () => { pagos = null; abreFolha("pagamentos"); },
    fuiPagar: () => { desde = Date.now(); anota({ foi: desde }); },
    eMeu: () => { anota({ link: false }); pinta(); },
    escrever: () => vaiPra("universal"),
    imagens: () => vaiPra("universal", "f-universal-images"),
    semElas: () => { Rascunho.semElas(); pinta(); },
    todos: () => { todos = true; pinta(); },
    aba: k => vaiPra(k),
    passo: k => { passo = +k; recado = null; pinta(); $("pd-miolo").scrollTop = 0; },
    publica: k => publica(k.split(" ")),
    repete: async k => {
      if (!solta(k) || await pergunta(`Publicar de novo ${no(k)}?`, "Se o anúncio de antes ainda estiver no ar, vai sair duas vezes.", "Publicar de novo", "Voltar")) publica([k]);
    },
    acerta: async k => {
      const [channel, went_out = ""] = k.split(" ");
      if (went_out !== "true" || await pergunta(`Saiu mesmo ${no(channel)}?`, "Se você disser que saiu, não dá mais pra publicar nesta rede com este pagamento.", "Saiu", "Voltar"))
        muda("/api/order/settle", { channel, went_out });
    },
    gente: () => { buscou = 0; genteErro = ""; pinta(); },
    insistePresentes: () => muda("/api/order/gifts"),
    insisteDevolver: () => muda("/api/order/refund"),
    devolveExtra: k => muda("/api/order/refund", { payment: k }),
    desiste: async () => {
      if (await pergunta(`Receber os ${P.price} de volta?`, `“${ficha().nome || "Este anúncio"}” acaba aqui, sem sair em nenhuma rede. O texto e as imagens continuam na página.`, `Devolver os ${P.price}`, "Voltar")) muda("/api/order/refund");
    },
    reabre: i => vaiPro(velhos[+i].s),
    devolvePagamento: async k => {
      const p = pagos.payments.find(x => x.payment === k), v = hr(p.value);
      if (await (p.returned ? pergunta(`Mandar de novo os ${v}?`, `É pra quando a devolução não chegou pra ${dono(p)}. Se já chegou, nada muda.`, "Mandar de novo", "Voltar")
        : pergunta(`Devolver ${v}?`, `${p.order ? "Este pagamento é de um anúncio. " : ""}Tudo volta pra ${dono(p)}, e este pagamento não publica mais nada.`, "Devolver", "Voltar")))
        mandaQuemCuida("/api/orders/refund", { payment: k }, `Pedi ao dimdim pra devolver ${v} pra ${dono(p)}.`);
    },
    libera: async k => {
      const [payment, channel] = k.split(" "), p = pagos.payments.find(x => x.payment === payment), st = p.channels[channel];
      if (st === "failed" || await pergunta(`Liberar ${channel === "gcal" ? "a" : "o"} ${nome(channel)}?`, `${st === "sent" ? "O anúncio está no ar" : "O anúncio pode estar no ar"}. Se ninguém apagar antes, ele pode sair duas vezes.`, "Liberar", "Voltar"))
        mandaQuemCuida("/api/orders/release", { payment, channel }, `Pronto: ${dono(p)} pode tentar de novo ${no(channel)}.`);
    },
    copia, novo, presenteia, sai, confere, apaga,
  };

  // Abre a folha. k: a rede de cuja aba veio o Publicar; "": veio do 📣; sem k: da faixa, só pra ver.
  async function leva(k, b){
    if (abrindo) return;
    if (Rascunho.deOutraAba()){ poe(ABERTA, "1", "sessionStorage"); return location.reload(); }
    abrindo = true; if (b) b.disabled = true;
    let r = 3;
    try {
      await chegando;                          // imagens que ainda estão sendo abertas
      if (k !== undefined && visto && !P) await olha();
      if (!k && !await emDia()) return;
      if (k !== undefined && P && P.returned) r = P.returned.st === "done" ? 1 : 3;
      else if (k !== undefined) r = await oMesmo(k ? estado(k) === "sent" : redesEm("sent").length && !pende());
    } finally { abrindo = false; if (b){ b.disabled = false; b.focus({ preventScroll: true }); } }    // é pra ele que o foco volta quando a folha fecha
    if (r === 1) outro();
    if (!r) return;
    abreFolha("anuncio", k === undefined ? so : k);
    if (r === 2){ passo = 2; recado = { texto: `O que já saiu não muda${meus().length ? ` sozinho: pra corrigir, apague na rede e publique de novo, ${P.until != null ? `dentro das ${horas()} horas` : "uma vez"}` : " mais"}.` }; pinta(); }
  }
  // O Publicar da aba de uma rede: a mesma folha, com só ela marcada.
  function rede(k){
    const p = problema(k), r = chResult(k);
    r.className = p ? "result err" : ""; r.textContent = p;
    if (!p) leva(k, $(k === "instagram" ? "go" : `f-${k}-go`));
  }

  // ── a página conforme quem está aqui ─────────────────────────────────────────────────────
  const rotulo = k => direto() ? "Publicar" : `Publicar só ${no(k)}`;     // o botão da aba de uma rede
  function veste(){
    const pede = !direto(), a = acesso(), fechou = quem() === "visita" && t(a.closed);
    const corrido = uniLadder().map((_, i) => $(`f-universal-b${i + 1}`).value).join(""), pedia = document.body.classList.contains("por-pedido");
    if (quem() === "livre") delete document.body.dataset.quem; else document.body.dataset.quem = quem();
    document.body.classList.toggle("por-pedido", pede);
    if (pede !== pedia) uniPoe(corrido);         // quem publica com pedido escreve um texto só; quem cuida, em blocos
    const diz = (el, html) => { if (el.antes == null) el.antes = el.innerHTML; el.innerHTML = pede ? html : el.antes; };
    const dica = (el, texto) => { if (el.dica == null) el.dica = el.placeholder; el.placeholder = pede ? texto : el.dica; };
    const conta = id => `<span class="count" id="${id}"></span>`, rotula = id => $(id).previousElementSibling;
    const guarda = a.mode === "pago" ? " Tudo fica guardado neste aparelho." : "";
    diz($("intro"), fechou ? `Dá pra escrever e ver como o anúncio fica em cada rede. Pra publicar, é preciso a senha.${guarda}${ficha().pago ? " O anúncio que você pagou continua guardado." : ""}`
      : `Escreva o texto, escolha as imagens e toque em <b>📣 Publicar</b>. Você vê o que vai sair em cada rede antes de pagar.
         Pra mudar só numa rede, abra a aba dela.${guarda}`);
    diz($("f-universal-diz"), "Escreva aqui uma vez só: vale pra todas as redes. Se o texto não couber numa delas, vai só o começo.");
    const comTitulo = allPub().filter(k => temTitulo(k) && ligada(k)).map(no).join(" e ");
    diz(rotula("f-universal-title"), `Título (só ${comTitulo || "na sua lista"}) ${conta("f-universal-titlecount")}`);
    dica($("f-universal-title"), "opcional: em branco, vale a primeira linha do texto");
    diz(rotula("f-universal-b1"), `Texto ${conta("f-universal-b1count")}`);
    dica($("f-universal-b1"), "");
    diz($("f-universal-imghint"), "Cada rede leva as primeiras que couberem, inteiras, com a borda desfocada quando precisa.");
    diz($("f-universal-all"), "📣 Publicar");
    diz($("f-universal-porque"), fechou || "📣 não publica ainda: mostra o que vai sair em cada rede e como pagar.");
    const limite = CFG.media.reel?.max_video_bytes, reel = $("f-reel-imghint");
    if (limite > CABE && !ST.reel.files.length) diz(reel, (reel.antes ?? reel.innerHTML).replace(fmtMB(limite), fmtMB(CABE)));
    document.querySelectorAll(".porque").forEach(el => diz(el, fechou || umVale()));
    Object.keys(ST).forEach(k => diz(document.querySelector(`.pane[data-ch="${k}"] .target`), `→ ${t(CH[k].targetLabel)}`));     // sem o número do grupo
    if (pede) document.querySelectorAll("#is_posted, [id$='-posted']").forEach(c => { c.checked = true; });   // rascunho é de quem cuida
    document.querySelectorAll(".tab").forEach(b => { b.hidden = pede && b.dataset.ch !== "universal" && !ligada(b.dataset.ch); });
    if (document.querySelector(".tab.on").hidden) setTab("universal");
    render(); Object.keys(ST).forEach(chUpdate); uniUpdate();
    ["go", "f-universal-all", ...Object.keys(ST).map(k => `f-${k}-go`)].forEach(id => { $(id).disabled = !!fechou; });
    pinta();
  }

  // O que foi escrito neste aparelho volta pra página. Até chegar tudo ninguém mexe nela: um toque no
  // meio publicaria sem as imagens.
  async function traz(){
    const pagina = document.querySelector(".page"), r = $("f-universal-result");
    let perdidas = 1;
    pagina.inert = true;
    try { perdidas = await Rascunho.traz(segredo); } catch (e) { console.error(e); }
    pagina.inert = false; recorta();
    if (perdidas){ r.className = "result err"; r.textContent = "O texto está aqui, mas faltam imagens que não voltaram. Escolha de novo."; }
  }
  // A configuração não veio, e sem ela a página não sabe nem o modo. Quem deixou um anúncio aqui, ou abriu
  // o link de um, não pode achar que ele sumiu.
  const semResposta = () => { if (le(ATUAL) || link) recarregue("Sem resposta do sabiá. Recarregue a página."); };

  let ouvindo = false;
  function ouve(){
    if (ouvindo) return;
    ouvindo = true;
    document.querySelector("meta[name=viewport]").content += ", viewport-fit=cover";     // sem isto, env(safe-area-inset-*) é sempre 0
    $("faixa").addEventListener("click", e => {
      const b = e.target.closest("[data-faz]");
      if (b) FAZ[b.dataset.faz](); else if (quem() === "paga") leva();
    });
    $("cuido").querySelector("button").addEventListener("click", () => abreFolha("entrar"));
    document.addEventListener("visibilitychange", voltei);
    addEventListener("pageshow", e => { if (e.persisted) voltei(); });
    // outra aba mexeu neste pedido, ou apagaram os dados do navegador
    addEventListener("storage", e => {
      if (rodando || quem() !== "paga" || ![UM + segredo, null].includes(e.key)) return;
      mexido = Date.now(); visto = visto || !!ficha().visto;
      clearTimeout(relogio); relogio = setTimeout(olha, 1500);     // o que ela mandou ainda está chegando no servidor
    });
  }
  // Chamado pela página quando a configuração chega e as abas estão montadas. fica = o sabiá passou a
  // cobrar com a página aberta: o que já está escrito nela é um anúncio ainda sem pedido.
  async function comeca(fica = false){
    if (quem() === "livre") return;
    ouve();
    senha = le(SENHA, "sessionStorage") || "";
    if (senha){
      const j = await chama("/api/whoami", null, basica(senha));
      if (!j.mudo && j.who !== "keeper"){ senha = ""; tira(SENHA, "sessionStorage"); }
    }
    const s = le(ATUAL, "sessionStorage") ?? le(ATUAL);
    assume(fica ? Rascunho.dono() : SEGREDO.test(s) ? s : "");
    if (segredo) poe(ATUAL, segredo, "sessionStorage");      // outra aba pode trocar de pedido; esta volta pra este
    veste();
    desde = Date.now(); olha();                  // não espera as imagens nem as perguntas
    const abre = await adota() || le(ABERTA, "sessionStorage");
    if (guardavel()){
      const doAmora = !fica && readAmoraPrefill(), { como } = ficha();
      // se a página recarregou com a arte dele ainda chegando, o que há aqui é ele mesmo, sem a arte: começa de novo
      const tem = doAmora && !Rascunho.soTexto(segredo, String(doAmora.text || "")) && Rascunho.tem(segredo);
      if (tem && await pergunta("Chegou um anúncio do amora", `Abrir “${doAmora.title || "Sem título"}”? O que você estava escrevendo, “${tem}”${como ? ` (${como})` : ""}, fica guardado em “Outros anúncios”.`,
        "Abrir o do amora", "Continuar o meu")) return vaiPro("");             // recarrega, e ele entra numa página em branco
      if (tem) history.replaceState(null, "", location.pathname + location.search);
      if (!fica) await traz();
      await importFromAmora();
      if (doAmora && !tem) UNI_TABS.gcal = marca(naAba("gcal"));       // o que ele pôs na aba da Agenda não foi escrito à mão
      Rascunho.liga(true, garante);
      Rascunho.guarda();
      if (quem() === "paga") varre();
    }
    if (quem() === "paga" && abre) leva();
  }

  return { direto, usa, segue, poeImagens, deQuemCuida, comeca, semResposta, rede, rotulo, podeApagar, apaga, mudou,
           tudo: () => leva("", $("f-universal-all")) };     // o 📣 da aba universal
})();
