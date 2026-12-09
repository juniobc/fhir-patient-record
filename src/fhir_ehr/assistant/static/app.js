(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };

  // ------------------------------------------------------------------ texts
  const UI = {
    en: {
      pill: "Synthetic data · not for clinical use", h1: "Clinical Assistant",
      tagline: "Search records, summarise patients, de-identify data, read documents from any system and language, and learn how to integrate.",
      tour: "Start guided tour", tourStop: "Tour running…",
      loginTitle: "Sign in", loginText: "Use the built-in demo account, or paste an access token.", demo: "Enter as Dr. Alves (demo)",
      tokenLabel: "Access token", go: "Use token", loginFail: "Sign-in failed. If the demo login is disabled, paste a token.",
      chips: ["What can you do?", "How many patients?", "List patients", "How do I integrate?"],
      msgPh: "e.g. summary of Maria Silva", send: "Send",
      drop: "Drop a document here (FHIR, CDA, HL7 v2, PDF, text) or click to choose",
      footer: "Synthetic data only. Not for clinical use. Every action is audited.",
      capTitle: "What it does", safeTitle: "Safety", intTitle: "Integration", intText: "Ask “how do I integrate?” and the assistant hands over the manual for this exact server.",
      cap: [["Find patients", "By name, then open the summary, the whole record or a de-identified copy."], ["Read documents", "FHIR, CDA, HL7 v2, text or PDF, in any language, into a reviewable FHIR draft."], ["Answer questions", "Through your own model, local or cloud, on de-identified data only."], ["Explain integration", "API, authentication, bulk load, MCP: a ready manual."]],
      safe: [["Role and consent based", "Each person sees only what their role and the patient's consent allow."], ["Audited", "Every access is recorded in the same transaction."], ["Private by design", "De-identification happens before any language model."]],
      reading: "Reading the document…", working: "Working…", netErr: "The server could not be reached.", authErr: "Session expired. Please sign in again.",
      draft: "Document read as {source}{lang}. Review the draft, then import it.", draftWarn: "Warnings", review: "A person must review this draft (machine-extracted).",
      importBtn: "Import into the record", imported: "Imported {n} resources.", importFail: "The server rejected the import: {why}", ingestFail: "The document could not be read: {why}",
      summary: "Summary", record: "Whole record", deid: "De-identify", choose: "Choose", downloadJson: "Download JSON", downloadMd: "Download manual (.md)",
      voiceOn: "Voice on", voiceOff: "Voice off", pause: "Pause", resume: "Resume", skip: "Skip step", name: "Assistant", of: "of",
    },
    pt: {
      pill: "Dados sintéticos · não é para uso clínico", h1: "Assistente Clínico",
      tagline: "Busca prontuários, resume pacientes, desidentifica dados, lê documentos de qualquer sistema e idioma e ensina a integrar.",
      tour: "Iniciar tour guiado", tourStop: "Tour em andamento…",
      loginTitle: "Entrar", loginText: "Use a conta demo embutida ou cole um token de acesso.", demo: "Entrar como Dr. Alves (demo)",
      tokenLabel: "Token de acesso", go: "Usar token", loginFail: "Não foi possível entrar. Se o login demo estiver desligado, cole um token.",
      chips: ["O que você faz?", "Quantos pacientes?", "Listar pacientes", "Como integro?"],
      msgPh: "ex.: resumo da Maria Silva", send: "Enviar",
      drop: "Arraste um documento aqui (FHIR, CDA, HL7 v2, PDF, texto) ou clique para escolher",
      footer: "Só dados sintéticos. Não é para uso clínico. Toda ação é auditada.",
      capTitle: "O que faz", safeTitle: "Segurança", intTitle: "Integração", intText: "Pergunte “como integro?” e o assistente entrega o manual deste servidor.",
      cap: [["Buscar pacientes", "Por nome; depois abrir o resumo, o prontuário inteiro ou uma cópia desidentificada."], ["Ler documentos", "FHIR, CDA, HL7 v2, texto ou PDF, em qualquer idioma, para um rascunho FHIR revisável."], ["Responder perguntas", "Pelo seu modelo, local ou na nuvem, só com dados desidentificados."], ["Explicar a integração", "API, autenticação, carga em lote, MCP: um manual pronto."]],
      safe: [["Por papel e consentimento", "Cada pessoa vê só o que o papel e o consentimento do paciente permitem."], ["Auditado", "Todo acesso é registrado na mesma transação."], ["Privado por desenho", "A desidentificação acontece antes de qualquer modelo de linguagem."]],
      reading: "Lendo o documento…", working: "Processando…", netErr: "Não foi possível falar com o servidor.", authErr: "Sessão expirada. Entre de novo.",
      draft: "Documento lido como {source}{lang}. Revise o rascunho e depois importe.", draftWarn: "Avisos", review: "Uma pessoa precisa revisar este rascunho (extraído por máquina).",
      importBtn: "Importar para o prontuário", imported: "Importei {n} recursos.", importFail: "O servidor recusou a importação: {why}", ingestFail: "Não foi possível ler o documento: {why}",
      summary: "Resumo", record: "Prontuário", deid: "Desidentificar", choose: "Escolher", downloadJson: "Baixar JSON", downloadMd: "Baixar manual (.md)",
      voiceOn: "Voz ligada", voiceOff: "Voz desligada", pause: "Pausar", resume: "Continuar", skip: "Pular passo", name: "Assistente", of: "de",
    },
  };
  const TOUR = {
    en: {
      intro: "Hello. I am the assistant of this FHIR patient record. I will show you everything the system does by actually doing it, step by step. Nothing here is real patient data.",
      login: "First, I sign in as a clinician, Dr. Alves, using the demo account. What I may see and do now depends on this person's role.",
      count: "Let me ask something simple: how many patients are in the system?",
      list: "Now I list them. Searches work by name, and the engine behind them supports chained search, includes and paging.",
      summary: "I open the summary of the first patient. This is an International Patient Summary, the standard document that travels between countries: problems, allergies, medications, immunizations, results and vital signs.",
      record: "Next, the whole record: every resource that belongs to this patient, grouped by type.",
      code: "I also know medical codes. Here I look up a SNOMED CT code without leaving the page.",
      roles: "Now access control. I switch to a patient account and try to open someone else's record. It is refused, and the refusal is audited.",
      deid: "A researcher may not see identities, only de-identified data. Watch the same record with names, ids and dates generalised.",
      ingest: "The system reads documents from other systems and countries, in any language. This one is a CDA summary in Portuguese, the format used in many national health networks.",
      importDoc: "It became a reviewable FHIR draft. Nothing is stored until a person approves. I approve it now, and the patient is created with all its data.",
      manual: "Last capability: integration. If you ask how to integrate, I produce the manual for this exact server: API, authentication, bulk load, document import and the MCP server for AI assistants.",
      explain: "I can also answer open questions about the system, using its own documentation and a language model. Watch.",
      audit: "Everything I just did was recorded. An auditor can see who accessed what, and when.",
      outro: "That is the tour. Now it is your turn: type anything, or drop a document on me.",
    },
    pt: {
      intro: "Olá. Eu sou o assistente deste prontuário FHIR. Vou mostrar tudo o que o sistema faz fazendo de verdade, passo a passo. Nenhum dado aqui é de paciente real.",
      login: "Primeiro, entro como médico, o Dr. Alves, com a conta demo. O que eu posso ver e fazer agora depende do papel desta pessoa.",
      count: "Vou perguntar algo simples: quantos pacientes existem no sistema?",
      list: "Agora listo os pacientes. A busca é por nome, e o motor por trás aceita busca encadeada, includes e paginação.",
      summary: "Abro o resumo do primeiro paciente. É um International Patient Summary, o documento padrão que viaja entre países: problemas, alergias, medicamentos, imunizações, resultados e sinais vitais.",
      record: "Depois, o prontuário inteiro: todos os recursos deste paciente, agrupados por tipo.",
      code: "Também conheço códigos médicos. Aqui consulto um código SNOMED CT sem sair da página.",
      roles: "Agora o controle de acesso. Troco para uma conta de paciente e tento abrir o prontuário de outra pessoa. É recusado, e a recusa fica auditada.",
      deid: "Um pesquisador não pode ver identidades, só dados desidentificados. Veja o mesmo prontuário com nomes, ids e datas generalizados.",
      ingest: "O sistema lê documentos de outros sistemas e países, em qualquer idioma. Este é um resumo CDA em português, formato usado em várias redes nacionais de saúde.",
      importDoc: "Virou um rascunho FHIR revisável. Nada é gravado até uma pessoa aprovar. Eu aprovo agora, e o paciente é criado com todos os dados.",
      manual: "Última capacidade: integração. Se você perguntar como integrar, eu gero o manual deste servidor: API, autenticação, carga em lote, importação de documentos e o servidor MCP para assistentes de IA.",
      explain: "Também respondo perguntas abertas sobre o sistema, usando a documentação dele e um modelo de linguagem. Veja.",
      audit: "Tudo o que acabei de fazer ficou registrado. Um auditor vê quem acessou o quê, e quando.",
      outro: "Esse foi o tour. Agora é com você: digite qualquer coisa ou arraste um documento até mim.",
    },
  };
  const ASK = {
    en: { count: "how many patients", list: "list patients", summary: "summary", record: "everything", code: "code 44054006", denied: "summary", deid: "anonymize", manual: "how do I integrate with this system?", explain: "how does consent work in this system?" },
    pt: { count: "quantos pacientes", list: "listar pacientes", summary: "resumo", record: "tudo", code: "código 44054006", denied: "resumo", deid: "anonimize", manual: "como integro com este sistema?", explain: "como funciona o consentimento neste sistema?" },
  };

  let lang = (navigator.language || "en").toLowerCase().startsWith("pt") ? "pt" : "en";
  let token = null, context = null, lastMessage = "", lastPatients = [], pending = Promise.resolve();
  const t = (k, vars) => { let s = UI[lang][k]; if (s === undefined) s = k; for (const [a, b] of Object.entries(vars || {})) s = s.replace("{" + a + "}", b); return s; };

  // ------------------------------------------------------------------ the robot
  const bt = $("r-bt"), balao = $("balao"), anel = $("anel"), mao = $("mao");
  let robot = { x: 0, y: 0 };
  let touring = false, paused = false, stopped = false, skipNow = false, speed = 1, voice = false;
  try { voice = localStorage.getItem("assistant-voice") === "1"; } catch (e) { /* no storage */ }
  const STOP = Symbol("stop");
  const raw = (ms) => new Promise((r) => setTimeout(r, ms));

  function place(x, y) {
    robot = { x: Math.max(4, Math.min(innerWidth - 68, x)), y: Math.max(4, Math.min(innerHeight - 68, y)) };
    bt.style.transform = "translate(" + robot.x + "px," + robot.y + "px)";
    if (!balao.hidden) placeBalao();
  }
  function park() { place(innerWidth - 84, innerHeight - 84); }
  function placeBalao() {
    const bw = balao.getBoundingClientRect(), bh = bw.height, w = bw.width;
    const left = robot.x > innerWidth / 2 ? robot.x - w - 10 : robot.x + 74;
    const top = Math.max(8, Math.min(innerHeight - bh - 8, robot.y + 56 - bh));
    balao.style.transform = "translate(" + Math.max(8, Math.min(innerWidth - w - 8, left)) + "px," + top + "px)";
  }
  window.addEventListener("resize", () => { if (!touring) park(); else placeBalao(); });

  async function gate() { while (paused && !stopped) await raw(120); if (stopped) throw STOP; }
  async function wait(ms) {
    const end = Date.now() + ms / speed;
    while (Date.now() < end) { if (stopped) throw STOP; if (skipNow) { skipNow = false; return; } await gate(); await raw(80); }
  }
  function speak(text) {
    if (!voice || !("speechSynthesis" in window)) return;
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text); u.lang = lang === "pt" ? "pt-BR" : "en-US"; u.rate = 1.02;
    speechSynthesis.speak(u);
  }
  function narrate(text, n, total) {
    $("r-nome").textContent = t("name");
    $("r-n").textContent = total ? n + " " + t("of") + " " + total : "";
    $("r-prog").style.width = total ? (n / total) * 100 + "%" : "0";
    $("r-texto").textContent = text;
    balao.hidden = false; placeBalao(); speak(text);
    bt.classList.add("fala");
    return wait(Math.max(2400, text.length * 52)).finally(() => bt.classList.remove("fala"));
  }
  async function pointAt(target) {
    const e = typeof target === "string" ? document.querySelector(target) : target;
    if (!e) return null;
    e.scrollIntoView({ block: "center", behavior: "smooth" });
    await wait(550);
    const r = e.getBoundingClientRect();
    const toRight = r.left < 100;
    place(toRight ? r.right + 12 : r.left - 76, Math.max(8, r.top + Math.min(r.height / 2, 60) - 32));
    mao.hidden = false; anel.hidden = false;
    mao.style.transform = "translate(" + (r.left + Math.min(r.width / 2, 130)) + "px," + (r.top + Math.min(r.height / 2, 28)) + "px)";
    anel.style.transform = "translate(" + (r.left - 6) + "px," + (r.top - 6) + "px)";
    anel.style.width = r.width + 12 + "px"; anel.style.height = Math.min(r.height, 140) + 12 + "px";
    await wait(900);
    return e;
  }
  async function touch(e) {
    mao.classList.remove("toca"); void mao.offsetWidth; mao.classList.add("toca");
    await wait(450);
    e.click();
  }
  function offStage() { mao.hidden = true; anel.hidden = true; }
  async function typeInto(input, text) {
    input.focus(); input.value = "";
    for (const ch of text) { input.value += ch; await wait(45); }
    await wait(250);
  }
  async function ask(key, narr) {
    if (narr) await narrate(narr, step, total);
    const input = await pointAt("#msg");
    await typeInto(input, ASK[lang][key]);
    const b = await pointAt("#send");
    await touch(b);
    await pending;
    await wait(1200);
  }

  // ------------------------------------------------------------------ network + chat
  async function api(path, opts, tok) {
    const res = await fetch(path, { ...opts, headers: { ...(opts && opts.headers), Authorization: "Bearer " + (tok || token) } });
    if (res.status === 401 && !tok) { token = null; $("chat").hidden = true; $("login").hidden = false; setReply(t("authErr")); throw new Error("auth"); }
    return res;
  }
  async function tokenFor(user, extra) {
    const r = await fetch("/auth/token", { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: "grant_type=password&username=" + user + "&password=demo-password" + (extra || "") });
    if (!r.ok) throw new Error("demo accounts unavailable");
    return (await r.json()).access_token;
  }
  async function signIn(tok) {
    const probe = await fetch("/Patient?_summary=count", { headers: { Authorization: "Bearer " + tok } });
    if (!probe.ok) throw new Error("bad token");
    token = tok; $("login").hidden = true; $("chat").hidden = false; setReply("");
  }
  function setReply(text) { const r = $("reply"); r.textContent = text; r.hidden = !text; }

  function send(message, patientId, asToken) {
    if (!message.trim()) return Promise.resolve();
    lastMessage = message; $("msg").value = ""; setReply(t("working"));
    pending = (async () => {
      try {
        const res = await api("/assistant/chat", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message, patient_id: patientId || null, context_patient_id: context ? context.id : null, lang }) }, asToken);
        if (!res.ok) throw new Error("http " + res.status);
        show(await res.json());
      } catch (e) { if (e.message !== "auth") setReply(t("netErr")); }
    })();
    return pending;
  }
  $("form").addEventListener("submit", (e) => { e.preventDefault(); send($("msg").value); });

  function show(r) {
    if (r.lang && r.lang !== lang) { lang = r.lang; paint(); }
    if (r.patient) context = r.patient;
    setReply(r.say);
    const cards = $("cards"); cards.textContent = "";
    for (const c of r.cards || []) cards.appendChild(renderCard(c));
    if ((r.choices || []).length) cards.appendChild(renderChoices(r.choices));
  }
  function personRow(p, actions) {
    const row = el("div", "person");
    const who = el("div", "who", p.name);
    who.appendChild(el("small", "", [p.gender, p.birthDate].filter(Boolean).join(" · ")));
    row.appendChild(who);
    const acts = el("div", "acts");
    for (const [key, label, msg] of actions) {
      const b = el("button", "b s", label); b.type = "button"; b.dataset.act = key;
      b.addEventListener("click", () => send(msg, p.id));
      acts.appendChild(b);
    }
    row.appendChild(acts);
    return row;
  }
  function renderChoices(list) {
    const card = el("div", "card"); const msg = lastMessage;
    for (const p of list) card.appendChild(personRow(p, [["choose", t("choose"), msg]]));
    return card;
  }
  function renderCard(c) {
    const card = el("div", "card");
    if (c.type === "patients") {
      lastPatients = c.items;
      const q = lang === "pt" ? ["resumo", "tudo", "anonimize"] : ["summary", "everything", "anonymize"];
      for (const p of c.items) card.appendChild(personRow(p, [["summary", t("summary"), q[0]], ["record", t("record"), q[1]], ["deid", t("deid"), q[2]]]));
    } else if (c.type === "summary") {
      for (const s of c.sections) {
        const sec = el("div", "sec"); sec.appendChild(el("h3", "", s.title));
        if (s.empty) sec.appendChild(el("div", "empty", "—"));
        else { const ul = el("ul"); for (const i of s.items) ul.appendChild(el("li", "", i)); sec.appendChild(ul); }
        card.appendChild(sec);
      }
    } else if (c.type === "counts") {
      for (const [k, v] of Object.entries(c.counts)) card.appendChild(el("span", "pill", k + " · " + v));
    } else if (c.type === "code") {
      for (const h of c.hits) { card.appendChild(el("h3", "", h.code + " — " + h.display)); card.appendChild(el("div", "mini", h.system)); }
    } else if (c.type === "manual") {
      card.appendChild(el("h3", "", c.title));
      for (const sec of c.sections) {
        const d = document.createElement("details"); d.appendChild(el("summary", "", sec.title)); d.appendChild(el("p", "", sec.body));
        if (sec.code) d.appendChild(el("pre", "", sec.code)); card.appendChild(d);
      }
      card.appendChild(downloadButton(t("downloadMd"), c.markdown, "text/markdown", "fhir-patient-record-manual.md"));
    } else if (c.type === "deid") {
      card.appendChild(el("h3", "", c.mode + " · " + c.resources));
      card.appendChild(el("pre", "", JSON.stringify(c.patient, null, 2)));
      card.appendChild(downloadButton(t("downloadJson"), JSON.stringify(c.bundle, null, 2), "application/fhir+json", "deidentified-" + c.mode + ".json"));
    } else if (c.type === "audit") {
      card.appendChild(el("h3", "", c.title));
      const ul = el("ul"); for (const l of c.lines) ul.appendChild(el("li", "", l)); card.appendChild(ul);
    } else {
      card.appendChild(el("div", "", c.text || ""));
    }
    return card;
  }
  function downloadButton(label, content, type, name) {
    const b = el("button", "b s", label); b.type = "button"; b.style.marginTop = "10px";
    b.addEventListener("click", () => {
      const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([content], { type })); a.download = name; a.click(); URL.revokeObjectURL(a.href);
    });
    return b;
  }

  // ------------------------------------------------------------------ documents
  const drop = $("drop"), file = $("file");
  drop.addEventListener("click", () => file.click());
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") file.click(); });
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); });
  drop.addEventListener("drop", (e) => { if (e.dataTransfer.files[0]) readDocument(e.dataTransfer.files[0]); });
  file.addEventListener("change", () => { if (file.files[0]) readDocument(file.files[0]); file.value = ""; });

  function readDocument(f) {
    pending = (async () => {
      setReply(t("reading"));
      try {
        const res = await api("/$ingest", { method: "POST", headers: { "Content-Type": f.type || "application/octet-stream", "X-Filename": encodeURIComponent(f.name) }, body: await f.arrayBuffer() });
        if (!res.ok) { let why = String(res.status); try { why = (await res.json()).issue[0].diagnostics; } catch (_) { /* keep status */ } setReply(t("ingestFail", { why })); return; }
        const bundle = await res.json();
        const source = res.headers.get("X-Ingest-Source") || "?", l = res.headers.get("X-Ingest-Language");
        const warnings = (res.headers.get("X-Conversion-Warnings") || "").split(" | ").filter(Boolean);
        const cards = $("cards"); cards.textContent = "";
        const card = el("div", "card");
        const counts = {};
        for (const e of bundle.entry) counts[e.resource.resourceType] = (counts[e.resource.resourceType] || 0) + 1;
        for (const [k, v] of Object.entries(counts)) card.appendChild(el("span", "pill", k + " · " + v));
        if (res.headers.get("X-Ingest-Review") === "required") card.appendChild(el("p", "mini", t("review")));
        if (warnings.length) { card.appendChild(el("h3", "", t("draftWarn"))); const ul = el("ul"); for (const w of warnings) ul.appendChild(el("li", "", w)); card.appendChild(ul); }
        const imp = el("button", "b p", t("importBtn")); imp.type = "button"; imp.id = "import-btn"; imp.style.marginTop = "12px";
        imp.addEventListener("click", () => { imp.disabled = true; importDraft(bundle, imp); });
        card.appendChild(imp); cards.appendChild(card);
        setReply(t("draft", { source, lang: l ? " (" + l + ")" : "" }));
      } catch (e) { if (e.message !== "auth") setReply(t("netErr")); }
    })();
    return pending;
  }
  function importDraft(bundle, btn) {
    pending = (async () => {
      try {
        const r = await api("/", { method: "POST", headers: { "Content-Type": "application/fhir+json" }, body: JSON.stringify(bundle) });
        const body = await r.json();
        if (!r.ok) { setReply(t("importFail", { why: (body.issue && body.issue[0].diagnostics) || r.status })); btn.disabled = false; return; }
        setReply(t("imported", { n: body.entry.length }));
        const loc = body.entry.map((x) => x.response && x.response.location).find((l) => l && l.includes("Patient/"));
        if (loc) { const id = loc.split("Patient/")[1].split("/")[0]; await send(lang === "pt" ? "resumo" : "summary", id); }
      } catch (e) { if (e.message !== "auth") setReply(t("netErr")); btn.disabled = false; }
    })();
    return pending;
  }

  // ------------------------------------------------------------------ the tour
  let step = 0, total = 14, hasModel = false;
  async function runTour() {
    if (touring) return;
    touring = true; stopped = false; paused = false; step = 0; total = hasModel ? 15 : 14;
    $("tour-btn").disabled = true; $("tour-btn").textContent = t("tourStop");
    $("r-pausa").textContent = t("pause"); $("r-pula").textContent = t("skip");
    const T = TOUR[lang];
    const next = () => { step += 1; };
    try {
      window.scrollTo({ top: 0, behavior: "smooth" });
      place(innerWidth / 2 - 32, 160);
      next(); await narrate(T.intro, step, total);
      if (!token) {
        next(); await narrate(T.login, step, total);
        const demo = await pointAt("#demo-login"); await touch(demo);
        await wait(1200);
        if (!token) throw new Error("demo-login-unavailable");
      } else { step += 1; }
      next(); await ask("count", T.count);
      next(); await ask("list", T.list);
      next(); await narrate(T.summary, step, total);
      const first = await pointAt('.person button[data-act="summary"]'); await touch(first); await pending; await wait(1500);
      next(); await ask("record", T.record);
      next(); await ask("code", T.code);

      next(); await narrate(T.roles, step, total);
      const ids = lastPatients.map((p) => p.id);
      const mine = ids[0] || (context && context.id), other = ids[1] || ids[0];
      if (mine && other) {
        const ptoken = await tokenFor("patient", "&patient=" + mine);
        await send(ASK[lang].denied, other, ptoken); await wait(1800);
        $("reply").scrollIntoView({ block: "center", behavior: "smooth" }); await wait(1800);
      }
      next(); await narrate(T.deid, step, total);
      if (mine) { const rtoken = await tokenFor("researcher"); await send(ASK[lang].deid, mine, rtoken); await wait(1500); }

      next(); await narrate(T.ingest, step, total);
      await pointAt("#drop");
      const xml = await (await fetch("/assistant/sample.xml")).text();
      await readDocument(new File([xml], "resumo-cda-pt.xml", { type: "application/xml" }));
      await wait(1200);
      next(); await narrate(T.importDoc, step, total);
      const imp = await pointAt("#import-btn"); if (imp) { await touch(imp); await pending; await wait(1500); }

      next(); await ask("manual", T.manual);
      if (hasModel) { total = 15; next(); await ask("explain", T.explain); }
      next(); await narrate(T.audit, step, total);
      try {
        const atoken = await tokenFor("auditor");
        const r = await fetch("/AuditEvent?_count=8", { headers: { Authorization: "Bearer " + atoken } });
        const b = await r.json();
        const lines = (b.entry || []).map((e) => { const a = e.resource; return (a.recorded || "").slice(11, 19) + " · " + ((a.subtype && a.subtype[0] && a.subtype[0].code) || a.action) + " · " + ((a.entity && a.entity[0] && a.entity[0].what && a.entity[0].what.reference) || "—"); });
        const cards = $("cards"); cards.textContent = "";
        cards.appendChild(renderCard({ type: "audit", title: (b.total || lines.length) + " AuditEvent", lines }));
        setReply("AuditEvent");
        cards.scrollIntoView({ block: "center", behavior: "smooth" });
      } catch (e) { /* the auditor view is a bonus */ }
      await wait(2200);
      next(); await narrate(T.outro, total, total);
      $("msg").focus();
    } catch (e) {
      if (e !== STOP) {
        if (e && e.message === "demo-login-unavailable") await narrate(lang === "pt" ? "O login demo está desligado neste servidor. Cole um token e inicie o tour de novo." : "The demo login is disabled on this server. Paste a token and start the tour again.");
        else setReply(t("netErr"));
      }
    } finally {
      touring = false; offStage();
      if ("speechSynthesis" in window) speechSynthesis.cancel();
      $("tour-btn").disabled = false; $("tour-btn").textContent = t("tour");
      setTimeout(() => { if (!touring) { balao.hidden = true; park(); } }, 3500);
    }
  }
  $("tour-btn").addEventListener("click", runTour);
  bt.addEventListener("click", () => { if (!touring) runTour(); else { paused = !paused; $("r-pausa").textContent = paused ? t("resume") : t("pause"); } });
  $("r-pausa").addEventListener("click", () => { paused = !paused; $("r-pausa").textContent = paused ? t("resume") : t("pause"); });
  $("r-pula").addEventListener("click", () => { skipNow = true; });
  $("r-fim").addEventListener("click", () => { stopped = true; paused = false; balao.hidden = true; });
  $("r-voz").addEventListener("click", () => {
    voice = !voice; try { localStorage.setItem("assistant-voice", voice ? "1" : "0"); } catch (e) { /* no storage */ }
    if (!voice && "speechSynthesis" in window) speechSynthesis.cancel();
    paintVoice();
  });
  function paintVoice() { const b = $("r-voz"); b.textContent = voice ? t("voiceOn") : t("voiceOff"); b.setAttribute("aria-pressed", String(voice)); }

  // ------------------------------------------------------------------ login + chrome
  $("demo-login").addEventListener("click", async () => {
    $("login-error").hidden = true;
    try { await signIn(await tokenFor("dr.alves")); }
    catch (e) { $("login-error").textContent = t("loginFail"); $("login-error").hidden = false; }
  });
  $("token-go").addEventListener("click", async () => {
    $("login-error").hidden = true;
    try { await signIn($("token-input").value.trim()); } catch (e) { $("login-error").textContent = t("loginFail"); $("login-error").hidden = false; }
  });
  function fillList(id, rows) { const ul = $(id); ul.textContent = ""; for (const [h, p] of rows) { const li = el("li"); li.appendChild(el("b", "", h)); li.appendChild(document.createTextNode(p)); ul.appendChild(li); } }
  function paint() {
    document.documentElement.lang = lang === "pt" ? "pt-BR" : "en";
    for (const [id, key] of [["pill", "pill"], ["h1", "h1"], ["tagline", "tagline"], ["login-title", "loginTitle"], ["login-text", "loginText"], ["demo-login", "demo"], ["token-label", "tokenLabel"], ["token-go", "go"], ["send", "send"], ["drop", "drop"], ["footer", "footer"], ["cap-title", "capTitle"], ["safe-title", "safeTitle"], ["int-title", "intTitle"], ["int-text", "intText"]]) $(id).textContent = t(key);
    $("tour-btn").textContent = touring ? t("tourStop") : t("tour");
    $("msg").placeholder = t("msgPh");
    $("lang-en").classList.toggle("on", lang === "en"); $("lang-pt").classList.toggle("on", lang === "pt");
    fillList("cap-list", UI[lang].cap); fillList("safe-list", UI[lang].safe);
    const chips = $("chips"); chips.textContent = "";
    for (const c of UI[lang].chips) { const b = el("button", "", c); b.type = "button"; b.addEventListener("click", () => send(c)); chips.appendChild(b); }
    $("r-pausa").textContent = paused ? t("resume") : t("pause"); $("r-pula").textContent = t("skip"); paintVoice();
  }
  $("lang-en").addEventListener("click", () => { lang = "en"; paint(); });
  $("lang-pt").addEventListener("click", () => { lang = "pt"; paint(); });

  paint(); park();
  fetch("/assistant/config").then((r) => r.json()).then((c) => { if (!c.demo) $("demo-login").hidden = true; hasModel = !!c.model; }).catch(() => {});
  const qs = new URLSearchParams(location.search);
  speed = Math.max(0.5, Math.min(8, Number(qs.get("speed")) || 1));
  if (qs.get("tour") === "1") setTimeout(runTour, 1200);
})();
