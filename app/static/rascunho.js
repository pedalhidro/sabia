/* Os anúncios que estão sendo escritos, guardados NESTE aparelho: textos, imagens, alts,
   enquadramentos e a aba aberta. Quem sai pra pagar no dimdim pode voltar pra uma página que o iPhone
   jogou fora, e o anúncio tem que estar aqui. Cada pedido tem o seu, e o que começa a ser escrito ganha
   um pedido na primeira gravação. Quem liga é o pedido.js, só pra quem publica com pedido.

   Os textos vão pro localStorage, que grava na hora até com a página indo embora; as imagens, que não
   cabem lá, pro IndexedDB. Usa $, ORDER, UNI, imgArrays… do script da página, só na hora em que roda. */
const Rascunho = (() => {
  "use strict";
  const CHAVE = "sabia:rascunho:", LOJA = "imagens";
  // Quando, onde e com quem: outro anúncio escrito a partir deste não leva.
  const SO_DESTE = ["f-gcal-start", "f-gcal-end", "f-gcal-place", "location_name", "location_id", "location_url", "tagged", "collaborators"];
  const ids = new WeakMap();      // File → o nome dele no banco (o mesmo arquivo serve a várias abas)
  let dono = "";                  // o pedido de que é o anúncio desta página ("" = nada escrito ainda)
  let pedeDono = null;            // dá um pedido a ele (pedido.js); false = o navegador não guarda nada
  let ligado = false, relogio = 0;
  let salvo = "", gravado = null, noBanco = null, certo = true, fila = Promise.resolve();
  let perdidas = 0, vieram = new Set();        // imagens que não voltaram, e as que voltaram

  function id(file){
    if (!ids.has(file)) ids.set(file, Date.now().toString(36) + Math.random().toString(36).slice(2, 10));
    return ids.get(file);
  }
  const campos = () => [...document.querySelectorAll(".page textarea[id], .page input[id]")]
    .filter(el => !["checkbox", "file"].includes(el.type));
  const cru = (s = dono) => { try { return localStorage.getItem(CHAVE + s); } catch { return null; } };
  function le(s = dono){
    try {
      const r = JSON.parse(cru(s));
      return Object.keys(r.textos).length || Object.keys(r.imagens).length ? r : null;
    } catch { return null; }
  }

  // ── o banco das imagens ──
  function abre(){
    return new Promise((ok, no) => {
      const r = indexedDB.open("sabia", 1);
      r.onupgradeneeded = () => r.result.createObjectStore(LOJA);
      r.onsuccess = () => ok(r.result);
      r.onerror = () => no(r.error);
    });
  }
  async function usa(modo, faz){
    const db = await abre();
    try {
      return await new Promise((ok, no) => {
        const tx = db.transaction(LOJA, modo), sai = {};
        tx.oncomplete = () => ok(sai);
        tx.onabort = tx.onerror = () => no(tx.error);
        faz(tx.objectStore(LOJA), sai);
      });
    } finally { db.close(); }
  }
  // O banco do Safari às vezes não responde nunca, e ninguém pode ficar sem pagar por causa dele.
  const banco = (modo, faz) => Promise.race([usa(modo, faz), new Promise((_, no) =>
    setTimeout(() => no(new Error("o banco do navegador não respondeu")), modo === "readonly" ? 4000 : 15000))]);
  // Põe no banco estas imagens (Map id → File) e tira as que nenhum anúncio guardado usa mais.
  const guardaImagens = novas => banco("readwrite", loja => {
    const usadas = new Set(Object.keys(localStorage).filter(k => k.startsWith(CHAVE))
      .flatMap(k => Object.values((le(k.slice(CHAVE.length)) || { imagens: {} }).imagens).flat().map(im => im.id)));
    loja.getAllKeys().onsuccess = e => {
      const la = new Set(e.target.result);
      for (const k of la) if (!usadas.has(k)) loja.delete(k);
      for (const [k, f] of novas) if (!la.has(k)) loja.put(f, k);
    };
  });

  // ── guardar ──
  // O anúncio como está na página: o que vai pro localStorage, e as imagens, que vão pro banco.
  function retrato(){
    const arquivos = new Map(), imagens = {};
    for (const k of ORDER){
      const [fs, , alts, hints] = imgArrays(k);
      if (fs.length) imagens[k] = fs.map((f, i) => {
        arquivos.set(id(f), f);
        return { id: id(f), nome: f.name, alt: alts[i] || "", hint: hints[i] || null };
      });
    }
    if ([...arquivos.keys()].some(k => !vieram.has(k))) perdidas = 0;     // a pessoa já escolheu outras
    const textos = Object.fromEntries(campos().filter(el => el.value.trim()).map(el => [el.id, el.value]));
    return { agora: JSON.stringify({ aba: cur, textos, imagens, nasAbas: UNI_TABS, perdidas }), arquivos, lista: [...arquivos.keys()].join(),
             nada: !Object.keys(textos).length && !arquivos.size };
  }
  // Devolve o que NÃO coube neste navegador: "" (está tudo salvo), "imagens" ou "nada". Sem insistir, uma
  // lista de imagens que já falhou não é tentada outra vez.
  async function guarda(insiste = false){
    if (!ligado) return "";
    const { agora, arquivos, lista, nada } = retrato(), outra = cru() !== gravado;     // outra aba gravou por cima
    if (!dono) return nada ? "" : pedeDono() ? guarda(insiste) : "nada";
    if (nada && outra) return "";               // em branco, esta não apaga o que a outra guardou
    if (agora !== salvo || (insiste && cru() === null)){
      if (outra) noBanco = null;                // e as imagens que estão no banco são as dela
      try { localStorage.setItem(CHAVE + dono, agora); } catch { return "nada"; }
      salvo = gravado = agora;
    }
    if (lista !== noBanco || (insiste && !certo)){
      noBanco = lista;
      fila = fila.then(() => guardaImagens(arquivos)).then(() => { certo = true; }, () => { certo = false; });
    }
    await fila;
    return certo ? "" : "imagens";
  }
  function liga(sim, pede){
    ligado = sim; pedeDono = pede;
    if (!sim || relogio) return;
    // Olha de tempos em tempos em vez de ser avisado por cada caminho que muda o anúncio (digitar,
    // derivar, copiar, recortar, reordenar…); e na hora quando a página vai embora.
    relogio = setInterval(guarda, 500);
    addEventListener("pagehide", () => guarda());
    document.addEventListener("visibilitychange", () => guarda());
  }

  // ── trazer de volta ──
  // Põe na página o anúncio do pedido s. Devolve quantas imagens não voltaram.
  async function traz(s){
    dono = s;
    const r = le() || { textos: {}, imagens: {} };
    gravado = cru();
    // também limpa: ao recarregar, o navegador devolve sozinho o que estava nos campos
    for (const el of campos()) el.value = r.textos[el.id] || "";
    const nomes = new Map(Object.values(r.imagens).flat().map(im => [im.id, im.nome]));
    const arquivo = {};
    try {
      const la = nomes.size ? await banco("readonly", (loja, sai) => {
        for (const k of nomes.keys()) loja.get(k).onsuccess = e => { sai[k] = e.target.result; };
      }) : {};
      for (const [k, nome] of nomes) if (la[k]){
        arquivo[k] = new File([la[k]], nome, { type: la[k].type });
        ids.set(arquivo[k], k);
      }
    } catch { /* sem banco: todas contam como perdidas */ }

    for (const k of ORDER){
      const lista = (r.imagens[k] || []).filter(im => arquivo[im.id]);
      const [fs, us, alts, hints] = imgArrays(k);
      for (const im of lista){ fs.push(arquivo[im.id]); us.push(URL.createObjectURL(arquivo[im.id])); alts.push(im.alt); hints.push(im.hint); }
      const video = k !== "instagram" && CH[k].video;
      if (lista.length) video ? videoHints(k) : imgRefresh(k);
      if (k === "universal") uniUpdate();
      else if (k === "instagram") render();
      else chUpdate(k);
    }
    // a imagem que não voltou sumiu da aba universal e das outras: ninguém a tirou à mão
    UNI_TABS = r.nasAbas || {};
    for (const aba of Object.values(UNI_TABS)) aba.i = aba.i.split(",").filter(im => arquivo[im.split(" ")[0]]).join();
    if (ORDER.includes(r.aba)) setTab(r.aba);
    vieram = new Set(Object.keys(arquivo));
    perdidas = nomes.size - vieram.size || r.perdidas || 0;
    // Está salvo como veio. Mesmo se faltou imagem: o banco pode só ter engasgado, e enquanto a pessoa
    // não mudar nada o que está guardado fica.
    ({ agora: salvo, lista: noBanco } = retrato());
    return perdidas;
  }
  // Outra aba gravou este anúncio depois, e nesta ninguém escreveu nada de lá pra cá: vale o dela.
  function deOutraAba(){
    const { agora, nada } = retrato();
    return ligado && cru() !== gravado && !!le() && (nada || agora === salvo);
  }

  // ── de quem é cada anúncio ──
  // O anúncio desta página passa a ser do pedido s. O de antes fica sem ele, mas só depois de gravado aqui.
  function passa(s){
    const era = dono;
    dono = s; salvo = ""; gravado = cru();
    guarda();
    if (era && cru() !== null) larga(era);
  }
  // Uma cópia do anúncio desta página pro pedido s, pra virar outro: texto e imagens, sem o que é só deste.
  function copia(s){
    const r = JSON.parse(retrato().agora);
    SO_DESTE.forEach(id => delete r.textos[id]);
    try { localStorage.setItem(CHAVE + s, JSON.stringify(r)); } catch { /* sem espaço */ }
  }
  // Joga fora o anúncio de um pedido (as imagens saem do banco na próxima vez que ele gravar).
  function larga(s){ try { localStorage.removeItem(CHAVE + s); } catch { /* não havia */ } }
  // O nome do anúncio guardado, que é o título ou a primeira linha escrita ("" = não há anúncio).
  function tem(s){
    const r = le(s);
    if (!r) return "";
    const x = r.textos, linha = [x["f-universal-title"], x["f-universal-b1"], ...allPub().map(k => x[k === "instagram" ? "caption" : `f-${k}-text`])].find(Boolean);
    return linha ? [...linha.trim().split("\n")[0]].slice(0, 60).join("") : "Sem título";
  }
  // O anúncio guardado é este texto, ainda sem nenhuma imagem?
  function soTexto(s, texto){
    const r = le(s);
    return !!r && !Object.keys(r.imagens).length && (r.textos["f-universal-b1"] || "").trim() === texto.trim();
  }

  return { SO_DESTE, id, liga, guarda, traz, passa, copia, larga, tem, soTexto, deOutraAba,
           dono: () => dono, ligado: () => ligado, vazio: () => retrato().nada, mudou: () => retrato().agora !== salvo,
           faltam: () => (retrato(), perdidas), semElas: () => { perdidas = 0; } };
})();
