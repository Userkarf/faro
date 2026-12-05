// Faro: interface. JavaScript puro, roteamento por hash (#/, #/p/12, #/desejos).

const $ = (sel, el = document) => el.querySelector(sel);
const view = $("#view");

const money = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const brl = (v) => (v == null ? "—" : money.format(v));
const shortDate = new Intl.DateTimeFormat("pt-BR", { day: "numeric", month: "short" });
const longDate = new Intl.DateTimeFormat("pt-BR", { day: "numeric", month: "short", year: "numeric" });

function ago(iso) {
  const d = new Date(iso);
  const s = (Date.now() - d) / 1000;
  if (s < 60) return "agora";
  if (s < 3600) return `há ${Math.floor(s / 60)} min`;
  if (s < 86400) return `há ${Math.floor(s / 3600)} h`;
  if (s < 172800) return "ontem";
  if (s < 604800) return `há ${Math.floor(s / 86400)} dias`;
  // Depois de uma semana, data absoluta lê melhor que "há 40 dias".
  return d.getFullYear() === new Date().getFullYear() ? shortDate.format(d).replace(".", "") : longDate.format(d).replace(".", "");
}

const VERDICT_SHORT = { menor: "Menor preço", bom: "Bom preço", normal: "Preço comum", alto: "Acima do comum", novo: "Sem histórico" };
const KIND = { bug: "Bug de preço", relampago: "Relâmpago" };
// "na Amazon", "no Mercado Livre"
const NO = new Set(["mercadolivre", "aliexpress"]);
const atStore = (o) => (o.store_label ? `${NO.has(o.store) ? "no" : "na"} ${o.store_label}` : "na loja");
const VEREDITO = { vale: "Vale a compra", depende: "Depende do uso", evite: "Melhor evitar" };

async function api(path, opts = {}) {
  const res = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!res.ok) {
    let msg = `Erro ${res.status}`;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(typeof msg === "string" ? msg : "Não foi possível concluir.");
  }
  return res.status === 204 ? null : res.json();
}

let toastTimer;
function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 4000);
}

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) el.append(k.nodeType ? k : String(k));
  return el;
}

function setTab(name) {
  document.querySelectorAll(".tabs a").forEach((a) => {
    if (a.dataset.tab === name) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
}

/* ---------- Ofertas ---------- */

const feedState = { filter: "all", q: "", next: null, newest: null, timer: null };

function rowFor(o, isNew = false) {
  const li = $("#tpl-row").content.firstElementChild.cloneNode(true);
  if (isNew) li.classList.add("is-new");
  const a = $(".row-link", li);
  a.href = `#/p/${o.product_id}`;
  $(".row-name", li).textContent = o.name;
  const kind = $(".kind", li);
  if (KIND[o.kind]) { kind.textContent = KIND[o.kind]; kind.dataset.kind = o.kind; }
  $(".store", li).textContent = o.store_label || "";
  const t = $("time", li);
  t.dateTime = o.posted_at;
  t.textContent = ago(o.posted_at);
  t.title = new Date(o.posted_at).toLocaleString("pt-BR");
  $(".price", li).textContent = brl(o.price);
  const v = $(".verdict", li);
  v.textContent = VERDICT_SHORT[o.verdict.level];
  v.dataset.level = o.verdict.level;
  v.title = o.verdict.label;
  return li;
}

async function loadFeed({ append = false } = {}) {
  const list = $(".feed", view);
  const params = new URLSearchParams({ filter: feedState.filter, q: feedState.q });
  if (append && feedState.next) params.set("before", feedState.next);
  const data = await api(`/feed?${params}`);
  if (!append) {
    list.replaceChildren();
    feedState.newest = data.items[0]?.posted_at || null;
  }
  list.append(...data.items.map((o) => rowFor(o)));
  feedState.next = data.next;
  $(".more", view).hidden = !data.next;
  const empty = $(".empty", view);
  empty.hidden = list.children.length > 0;
  if (!empty.hidden) empty.replaceChildren(...(await emptyText()));
}

async function emptyText() {
  if (feedState.q) return [`Nenhuma oferta encontrada para "${feedState.q}".`];
  if (feedState.filter === "wished") return ["Nenhuma oferta bateu com a sua lista ainda. ", h("a", { href: "#/desejos" }, "Revise seus desejos"), " ou espere o próximo post do grupo."];
  if (feedState.filter === "lows") return ["Nenhuma oferta recente bateu o menor preço do histórico."];
  const s = await api("/status");
  if (!s.channels.length) return ["Nenhum grupo configurado. Preencha ", h("code", {}, "TELEGRAM_CHANNELS"), " no arquivo .env e reinicie."];
  return ["Nenhuma oferta ainda. Rode ", h("code", {}, "python -m faro backfill"), " para importar o histórico do grupo."];
}

async function pollFeed() {
  if (document.hidden || feedState.filter !== "all" || feedState.q) return;
  try {
    const data = await api(`/feed?limit=20`);
    const fresh = data.items.filter((o) => !feedState.newest || o.posted_at > feedState.newest);
    if (!fresh.length) return;
    feedState.newest = fresh[0].posted_at;
    const list = $(".feed", view);
    list.prepend(...fresh.map((o) => rowFor(o, true)));
    $(".empty", view).hidden = true;
  } catch {}
}

function renderFeed() {
  setTab("feed");
  view.replaceChildren($("#tpl-feed").content.cloneNode(true));
  const tabs = view.querySelectorAll(".segmented button");
  const sync = () => tabs.forEach((b) => b.setAttribute("aria-selected", b.dataset.filter === feedState.filter));
  sync();
  tabs.forEach((b) => b.addEventListener("click", () => {
    if (feedState.filter === b.dataset.filter) return;
    feedState.filter = b.dataset.filter;
    sync();
    loadFeed().catch((e) => toast(e.message));
  }));
  const search = $(".search", view);
  search.value = feedState.q;
  let deb;
  search.addEventListener("input", () => {
    clearTimeout(deb);
    deb = setTimeout(() => { feedState.q = search.value.trim(); loadFeed().catch((e) => toast(e.message)); }, 200);
  });
  $(".more", view).addEventListener("click", () => loadFeed({ append: true }).catch((e) => toast(e.message)));
  loadFeed().catch((e) => toast(e.message));
  clearInterval(feedState.timer);
  feedState.timer = setInterval(pollFeed, 20000);
}

/* ---------- Produto ---------- */

function chart(offers, stats, width) {
  const pts = [...offers].sort((a, b) => a.posted_at.localeCompare(b.posted_at))
    .map((o) => ({ t: +new Date(o.posted_at), p: o.price, o }));
  if (pts.length < 2) return null;
  const W = Math.round(width), H = width < 500 ? 180 : 200, L = 4, R = 4, T = 24, B = 28;
  const t0 = pts[0].t, t1 = pts.at(-1).t || t0 + 1;
  const ps = pts.map((d) => d.p);
  const pad = (Math.max(...ps) - Math.min(...ps)) * 0.12 || 10;
  const lo = Math.min(...ps) - pad, hi = Math.max(...ps) + pad;
  const x = (t) => L + ((t - t0) / (t1 - t0 || 1)) * (W - L - R);
  const y = (p) => T + (1 - (p - lo) / (hi - lo)) * (H - T - B);
  const NS = "http://www.w3.org/2000/svg";
  const s = (tag, attrs, text) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (text != null) el.textContent = text;
    return el;
  };
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "chart", role: "img",
    "aria-label": `Preço de ${brl(Math.min(...ps))} a ${brl(Math.max(...ps))} em ${pts.length} ofertas` });
  // Uma linha de base e a mediana. O resto é o dado.
  svg.append(s("line", { x1: L, x2: W - R, y1: H - B, y2: H - B, class: "grid" }));
  svg.append(s("text", { x: L, y: H - 8, class: "axis" }, ago(pts[0].o.posted_at)));
  svg.append(s("text", { x: W - R, y: H - 8, class: "axis", "text-anchor": "end" }, ago(pts.at(-1).o.posted_at)));
  if (stats) {
    const my = y(stats.median);
    svg.append(s("line", { x1: L, x2: W - R, y1: my, y2: my, class: "median" }));
    svg.append(s("text", { x: L, y: my - 6, class: "label label-halo" }, `mediana ${brl(stats.median)}`));
  }
  const d = pts.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.p).toFixed(1)}`).join(" ");
  svg.append(s("path", { d, class: "line" }));
  const min = pts.reduce((a, b) => (b.p < a.p ? b : a));
  for (const p of pts) {
    const c = s("circle", { cx: x(p.t), cy: y(p.p), r: p === min ? 4 : 2.5, class: p === min ? "dot dot-min" : "dot" });
    c.append(s("title", {}, `${brl(p.p)} · ${p.o.store_label || ""} · ${ago(p.o.posted_at)}`));
    svg.append(c);
  }
  const mx = x(min.t), anchorEnd = mx > (W - R) * 0.7;
  svg.append(s("text", { x: anchorEnd ? mx - 8 : mx + 8, y: y(min.p) + 16, class: "label label-min label-halo",
    "text-anchor": anchorEnd ? "end" : "start" }, brl(min.p)));
  return svg;
}

// Sem chave de API, a análise não desaparece: ela vira um prompt pronto para
// colar no Claude, no ChatGPT ou onde a pessoa já tiver assinatura.
function analysisPrompt(p, best) {
  const ident = [p.brand, p.model].filter(Boolean).join(" ");
  const linhas = [
    "Estou pensando em comprar este produto numa promoção e quero saber se vale a pena.",
    "",
    `Produto: ${p.name}`,
  ];
  if (ident) linhas.push(`Marca e modelo: ${ident}`);
  if (p.specs?.length) linhas.push(`Especificações citadas: ${p.specs.join(", ")}`);
  if (best) linhas.push(`Preço na promoção: ${brl(best.price)}${best.store_label ? ` ${atStore(best)}` : ""}`);
  if (best?.url) linhas.push(`Link: ${best.url}`);
  linhas.push(
    "",
    "Pesquise reviews confiáveis do modelo exato (sites especializados, RTINGS, canais conhecidos, Reclame Aqui, fóruns) e me responda:",
    "1. Resumo em duas ou três frases do que ele é e como se sai.",
    "2. Prós e contras, em listas curtas.",
    "3. Para quem faz sentido e quando outra escolha é melhor.",
    "4. O que compradores relatam, incluindo defeitos recorrentes.",
    "5. Veredito considerando o preço acima: vale, depende ou evite.",
    "",
    "Explique cada característica técnica em linguagem simples: o que significa e por que importa. Se não achar informação do modelo exato, diga isso em vez de generalizar.",
  );
  return linhas.join("\n");
}

function freeInsight(p, best) {
  const box = h("div", { class: "insight" });
  const prompt = analysisPrompt(p, best);
  const busca = encodeURIComponent([p.brand, p.model].filter(Boolean).join(" ") || p.name);
  const copy = h("button", { class: "btn", onclick: async () => {
    try {
      await navigator.clipboard.writeText(prompt);
      toast("Prompt copiado. Cole no Claude ou onde preferir.");
    } catch {
      // Fora de https o navegador bloqueia a área de transferência.
      toast("Seu navegador não liberou a cópia. O texto está aberto abaixo.");
      details.open = true;
    }
  } }, "Copiar prompt de análise");
  const details = h("details", { class: "all" },
    h("summary", {}, "Ver o texto do prompt"),
    h("pre", { class: "prompt-box" }, prompt));

  box.append(
    h("p", { class: "prose" }, "Sem chave da API, o Faro não gera a análise sozinho. Ele monta o texto com o modelo, as especificações e o preço, e você cola onde já tem assinatura."),
    copy,
    details,
    h("h3", {}, "Pesquisar direto"),
    h("ul", { class: "sources" },
      h("li", {}, h("a", { href: `https://www.google.com/search?q=${busca}+review`, target: "_blank", rel: "noopener" }, "Reviews no Google ↗")),
      h("li", {}, h("a", { href: `https://www.google.com/search?q=${busca}+problema+defeito`, target: "_blank", rel: "noopener" }, "Problemas relatados ↗")),
      h("li", {}, h("a", { href: `https://www.youtube.com/results?search_query=${busca}+review`, target: "_blank", rel: "noopener" }, "Análises no YouTube ↗"))),
  );
  return box;
}

function insightBlock(p, llm, best) {
  const box = h("div", { class: "insight" });
  const run = async (btn) => {
    btn.disabled = true;
    btn.textContent = "Pesquisando reviews…";
    try {
      p.insight = await api(`/products/${p.id}/analyze`, { method: "POST" });
      box.replaceWith(insightBlock(p, llm, best));
    } catch (e) {
      toast(e.message);
      btn.disabled = false;
      btn.textContent = "Analisar produto";
    }
  };
  const i = p.insight;
  if (!i) {
    if (!llm) return freeInsight(p, best);
    const btn = h("button", { class: "btn", onclick: () => run(btn) }, "Analisar produto");
    box.append(h("p", { class: "prose" }, "O Faro pesquisa reviews do modelo e explica cada característica em linguagem simples."), btn);
    return box;
  }
  box.append(
    h("p", { class: "verdict-line", "data-v": i.veredito }, VEREDITO[i.veredito] || i.veredito),
    h("div", { class: "prose" }, h("p", {}, i.resumo)),
    h("div", { class: "cols" },
      h("div", {}, h("h3", {}, "Prós"), h("ul", {}, i.pros.map((x) => h("li", {}, x)))),
      h("div", {}, h("h3", {}, "Contras"), h("ul", {}, i.contras.map((x) => h("li", {}, x))))),
    h("h3", {}, "Faz sentido para"), h("div", { class: "prose" }, h("p", {}, i.para_quem)),
    h("h3", {}, "Evite se"), h("div", { class: "prose" }, h("p", {}, i.evite_se)),
    h("h3", {}, "O que compradores relatam"), h("div", { class: "prose" }, h("p", {}, i.reputacao)),
  );
  if (i.fontes?.length) {
    box.append(h("h3", {}, "Fontes"), h("ul", { class: "sources" },
      i.fontes.map((f) => h("li", {}, h("a", { href: f.url, target: "_blank", rel: "noopener" }, `${f.titulo} ↗`)))));
  }
  const foot = h("div", { class: "insight-foot" }, h("p", { class: "note" }, `Gerada ${ago(i.gerado_em)}`));
  if (llm) {
    const again = h("button", { class: "btn btn-quiet", onclick: () => run(again) }, "Refazer análise");
    foot.append(again);
  }
  box.append(foot);
  return box;
}

async function renderProduct(id) {
  setTab("feed");
  clearInterval(feedState.timer);
  view.replaceChildren(h("p", { class: "skeleton" }, "Carregando…"));
  let data, status;
  try {
    [data, status] = await Promise.all([api(`/products/${id}`), api("/status")]);
  } catch (e) {
    view.replaceChildren(h("a", { class: "back", href: "#/" }, "Voltar às ofertas"), h("p", { class: "empty" }, e.message));
    return;
  }
  const { product: p, stores, stats, offers } = data;
  const best = stores[0];
  const ident = [p.brand, p.model].filter(Boolean).join(" ");

  const storeRows = stores.map((o) => h("li", { class: "store-row" },
    h("div", {}, h("span", { class: "store-name" }, o.store_label || "Loja"), h("span", { class: "when" }, [KIND[o.kind], ago(o.posted_at)].filter(Boolean).join(" · "))),
    h("div", { class: "store-price" }, h("span", { class: "price num" }, brl(o.price)), o.coupon ? h("span", { class: "when" }, `cupom ${o.coupon}`) : null),
    o.url ? h("a", { class: "btn" + (o === best ? "" : " btn-quiet"), href: o.url, target: "_blank", rel: "noopener", "aria-label": `Abrir ${atStore(o)}` },
      "Abrir", h("span", { class: "wide-only" }, ` ${atStore(o)}`)) : h("span"),
  ));

  const graph = chart(offers, stats, Math.min(view.clientWidth - 40, 664));
  view.replaceChildren(
    h("a", { class: "back", href: "#/" }, "Voltar às ofertas"),
    h("h1", {}, p.name),
    ident ? h("p", { class: "ident" }, ident) : null,
    p.specs?.length ? h("ul", { class: "specs" }, p.specs.map((x) => h("li", {}, x))) : null,

    h("h2", {}, "Onde está mais barato"),
    h("ul", { class: "stores" }, storeRows),
    best ? h("p", { class: "lead-verdict", "data-level": best.verdict.level }, best.verdict.label) : null,

    graph ? h("h2", {}, "Histórico de preço") : null,
    graph,
    stats ? h("dl", { class: "facts num" },
      h("div", {}, h("dt", {}, "Menor já visto"), h("dd", {}, brl(stats.min)), h("span", { class: "when" }, [stats.min_store, ago(stats.min_at)].filter(Boolean).join(" · "))),
      h("div", {}, h("dt", {}, "Mediana"), h("dd", {}, brl(stats.median))),
      h("div", {}, h("dt", {}, "Aparições"), h("dd", {}, stats.count)),
    ) : null,

    h("h2", {}, "Análise"),
    insightBlock(p, status.llm, best),

    h("details", { class: "all" },
      h("summary", {}, `Todas as ofertas (${offers.length})`),
      h("table", { class: "history num" }, h("tbody", {}, offers.map((o) => h("tr", {},
        h("td", {}, ago(o.posted_at)), h("td", {}, o.store_label || ""), h("td", {}, brl(o.price))))))),
  );
  document.title = `${p.name} · Faro`;
  view.focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

/* ---------- Desejos ---------- */

async function renderWishes() {
  setTab("wishes");
  clearInterval(feedState.timer);
  const list = h("ul", { class: "wishes" });
  const q = h("input", { id: "wish-q", name: "query", required: true, minlength: 2, maxlength: 200, placeholder: "Monitor 27 polegadas, 1440p, IPS", autocomplete: "off" });
  const max = h("input", { id: "wish-max", name: "max", type: "number", min: 1, step: "0.01", inputmode: "decimal" });
  const submit = h("button", { class: "btn", type: "submit" }, "Adicionar desejo");
  const form = h("form", { class: "wish-form" },
    h("div", { class: "field field-query" }, h("label", { for: "wish-q" }, "Produto"), q),
    h("div", { class: "field" }, h("label", { for: "wish-max" }, "Preço máximo"), h("div", { class: "money" }, h("span", { "aria-hidden": "true" }, "R$"), max)),
    submit,
  );
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    submit.disabled = true;
    try {
      const w = await api("/wishes", { method: "POST", body: { query: q.value, max_price: max.value ? Number(max.value) : null } });
      list.prepend(wishRow(w, true));
      form.reset();
      q.focus();
    } catch (e) { toast(e.message); }
    submit.disabled = false;
  });

  view.replaceChildren(h("h1", {}, "Desejos"), form, list);
  const items = await api("/wishes").catch((e) => (toast(e.message), []));
  list.append(...items.map((w) => wishRow(w)));
  if (!items.length) list.append(h("li", { class: "note" }, "Sua lista está vazia. Descreva o que quer comprar e o Faro avisa quando aparecer no grupo."));
}

function wishRow(w, isNew = false) {
  const meta = [w.max_price ? `até ${brl(w.max_price)}` : "qualquer preço"];
  const li = h("li", { class: isNew ? "row is-new" : "" },
    h("div", {}, h("span", { class: "wish-q" }, w.query),
      h("span", { class: "wish-meta num" }, meta.join(""), w.matches ? [" · ", h("a", { href: "#/", onclick: () => { feedState.filter = "wished"; } }, w.matches === 1 ? "1 oferta" : `${w.matches} ofertas`)] : null)),
    h("button", { class: "btn btn-quiet", "aria-label": `Remover ${w.query}`, onclick: async () => {
      try { await api(`/wishes/${w.id}`, { method: "DELETE" }); li.remove(); } catch (e) { toast(e.message); }
    } }, "Remover"),
  );
  return li;
}

/* ---------- Rotas ---------- */

function route() {
  const hash = location.hash || "#/";
  const m = hash.match(/^#\/p\/(\d+)/);
  if (m) return renderProduct(m[1]);
  document.title = "Faro";
  if (hash.startsWith("#/desejos")) return renderWishes();
  return renderFeed();
}

window.addEventListener("hashchange", route);
route();
