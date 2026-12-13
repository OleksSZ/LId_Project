"use strict";

const $ = (sel) => document.querySelector(sel);
const PRIORITY = { hot: "Гарячий", warm: "Теплий", cold: "Холодний" };
const PHONE_TYPE = { mobile: "мобільний", landline: "стаціонарний", unknown: "не розпізнано", none: "" };
const CATEGORY = {
  crm: "CRM", chat: "Онлайн-чат", messenger: "Месенджери", callback: "Зворотний дзвінок",
  booking: "Онлайн-запис", analytics: "Аналітика", payments: "Онлайн-оплата",
  email_marketing: "Email-розсилки", reviews: "Віджет відгуків", platform: "Платформа",
};
const GSM7 = new Set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà^{}\\[~]|€");

const state = { meta: null, run: null, runId: null, tab: "with_site", pollTimer: null, openLeadId: null };

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const isJson = (response.headers.get("content-type") || "").includes("json");
  const body = isJson ? await response.json() : await response.text();
  if (!response.ok) {
    const detail = isJson ? body.detail : body;
    const message = Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : detail;
    throw new Error(message || `HTTP ${response.status}`);
  }
  return body;
}

function smsSegments(text) {
  if (!text) return { segments: 0, encoding: "GSM-7", limit: 160 };
  const gsm = [...text].every((ch) => GSM7.has(ch));
  const [single, multi] = gsm ? [160, 153] : [70, 67];
  const segments = text.length <= single ? 1 : Math.ceil(text.length / multi);
  return { segments, encoding: gsm ? "GSM-7" : "UCS-2 (кирилиця)", limit: single };
}

function scoreClass(score) {
  return score < 45 ? "s-low" : score < 70 ? "s-mid" : "s-high";
}

function domain(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; }
}

function nicheLabel(params) {
  const niche = state.meta?.niches.find((n) => n.key === params.niche);
  return params.niche === "custom" ? params.custom_query : niche?.label || params.niche;
}

// ---------- Init ----------

async function init() {
  state.meta = await api("/api/meta");
  renderStatus();
  $("#niche").innerHTML = state.meta.niches.map((n) => `<option value="${esc(n.key)}">${esc(n.label)}</option>`).join("");
  $("#source").innerHTML = state.meta.sources
    .map((s) => `<option value="${esc(s.key)}" ${s.available ? "" : "disabled"}>${esc(s.label)}${s.available ? "" : " — немає ключа"}</option>`)
    .join("");
  $("#niche").addEventListener("change", toggleCustom);
  $("#source").addEventListener("change", toggleCustom);
  $("#runForm").addEventListener("submit", startRun);
  $("#refreshHistory").addEventListener("click", loadHistory);
  $("#search").addEventListener("input", renderTable);
  $("#priorityFilter").addEventListener("change", renderTable);
  document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => {
    state.tab = tab.dataset.tab;
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
    renderTable();
  }));
  $("#drawerClose").addEventListener("click", closeDrawer);
  $("#backdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
  await loadHistory();
  // Deep links: #<runId> opens a run, #<runId>/<leadId> also opens that lead's details.
  const [runFromHash, leadFromHash] = location.hash.slice(1).split("/");
  if (runFromHash) {
    await openRun(runFromHash);
    if (leadFromHash) openDrawer(decodeURIComponent(leadFromHash));
  }
}

function renderStatus() {
  const m = state.meta;
  const llm = m.llm.enabled
    ? `<span class="pill on">ШІ: Cerebras${m.llm.model ? " · " + esc(m.llm.model) : ""}</span>`
    : `<span class="pill warn" title="Додайте CEREBRAS_API_KEY у .env">ШІ вимкнено · оцінка за правилами</span>`;
  const google = m.sources.find((s) => s.key === "google");
  $("#statusPills").innerHTML = `${llm}
    <span class="pill ${google.available ? "on" : ""}">Google Places ${google.available ? "увімкнено" : "вимкнено"}</span>
    <span class="pill">SMS: ${esc(m.sms.provider)} · ${m.sms.dry_run ? "демо" : "живий режим"}</span>`;
}

function toggleCustom() {
  const custom = $("#niche").value === "custom";
  $("#customWrap").classList.toggle("hidden", !custom);
  $("#customQuery").required = custom;
  const osm = $("#source").value === "osm";
  $("#customQuery").placeholder = osm ? "shop=bakery" : "пекарня";
  $("#customHint").textContent = osm ? "Для OpenStreetMap: ключ=значення тегу OSM" : "Будь-який текст для пошуку в Google";
}

// ---------- Runs ----------

async function startRun(event) {
  event.preventDefault();
  $("#formError").textContent = "";
  const button = $("#startBtn");
  button.disabled = true;
  button.textContent = "Запускаю…";
  try {
    const body = {
      niche: $("#niche").value,
      custom_query: $("#customQuery").value.trim(),
      city: $("#city").value.trim(),
      limit: Number($("#limit").value),
      source: $("#source").value,
    };
    const { id } = await api("/api/runs", { method: "POST", body: JSON.stringify(body) });
    await openRun(id);
    loadHistory();
  } catch (err) {
    $("#formError").textContent = err.message;
  } finally {
    button.disabled = false;
    button.textContent = "Запустити";
  }
}

async function loadHistory() {
  try {
    const runs = await api("/api/runs");
    const list = $("#history");
    if (!runs.length) { list.innerHTML = '<li class="muted">Поки порожньо</li>'; return; }
    list.innerHTML = runs.map((r) => {
      const status = { done: `${r.total} лідів · ${r.hot} гарячих`, error: "помилка", running: "виконується…", queued: "у черзі" }[r.status];
      const date = new Date(r.created_at).toLocaleString("uk-UA", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
      return `<li><button data-id="${esc(r.id)}" class="${r.id === state.runId ? "active" : ""}">
        <div class="h-title">${esc(nicheLabel(r))} · ${esc(r.city)}</div>
        <div class="h-meta">${esc(date)} · ${esc(status)}</div></button></li>`;
    }).join("");
    list.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => openRun(b.dataset.id)));
  } catch (err) {
    console.error(err);
  }
}

async function openRun(id) {
  state.runId = id;
  location.hash = id;
  clearTimeout(state.pollTimer);
  $("#emptyState").classList.add("hidden");
  $("#runView").classList.remove("hidden");
  document.querySelectorAll("#history button").forEach((b) => b.classList.toggle("active", b.dataset.id === id));
  await poll();
}

async function poll() {
  const id = state.runId;
  try {
    const run = await api(`/api/runs/${id}`);
    if (id !== state.runId) return;
    const wasRunning = state.run && state.run.id === run.id && ["queued", "running"].includes(state.run.status);
    state.run = run;
    renderRun();
    if (["queued", "running"].includes(run.status)) {
      state.pollTimer = setTimeout(poll, 1500);
    } else if (wasRunning) {
      loadHistory();
    }
  } catch (err) {
    $("#stage").textContent = err.message;
  }
}

function renderRun() {
  const run = state.run;
  const p = run.params;
  $("#runTitle").textContent = `${nicheLabel(p)} · ${p.city}`;
  $("#runMeta").textContent = `${p.source === "google" ? "Google Places" : "OpenStreetMap"} · ліміт ${p.limit} · ${new Date(run.created_at).toLocaleString("uk-UA")}${run.model ? " · модель " + run.model : ""}`;
  $("#exportBtn").href = `/api/runs/${run.id}/export.xlsx`;
  $("#exportBtn").classList.toggle("hidden", !run.leads.length);

  const card = $("#progressCard");
  card.classList.toggle("done", run.status === "done");
  card.classList.toggle("error", run.status === "error");
  const pct = run.total ? Math.round((run.processed / run.total) * 100) : (run.status === "done" ? 100 : 4);
  $("#progressBar").style.width = `${pct}%`;
  $("#stage").textContent = run.status === "error" ? `Помилка: ${run.error}` : run.stage;
  $("#progressText").textContent = run.total ? `${run.processed} / ${run.total}` : "";
  $("#log").textContent = run.log.join("\n");

  const leads = run.leads;
  const withSite = leads.filter((l) => l.segment === "with_site");
  // Average over sites that actually open: a dead domain's 0 says nothing about site quality.
  const scores = withSite.filter((l) => l.evaluation && l.audit?.ok).map((l) => l.evaluation.score);
  const hot = leads.filter((l) => l.evaluation?.priority === "hot").length;
  const avg = scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : "—";
  const llm = leads.filter((l) => l.evaluation?.generated_by === "llm").length;
  $("#stats").innerHTML = [
    ["Знайдено", leads.length, ""], ["З сайтом", withSite.length, ""], ["Без сайту", leads.length - withSite.length, ""],
    ["Гарячі ліди", hot, "hot"], ["Сер. оцінка сайтів", avg, ""],
    ["Оцінено ШІ", `${llm}/${leads.length}`, ""],
  ].map(([l, v, c]) => `<div class="stat ${c}"><div class="v">${esc(v)}</div><div class="l">${esc(l)}</div></div>`).join("");
  $("#countWith").textContent = withSite.length;
  $("#countNo").textContent = leads.length - withSite.length;
  renderTable();
  if (state.openLeadId) {
    const lead = leads.find((l) => l.id === state.openLeadId);
    // Keep the open drawer in sync with polling, except while the user is editing the SMS.
    if (lead && document.activeElement?.id !== "smsText") renderDrawer(lead);
  }
}

// ---------- Table ----------

function statusCell(lead) {
  if (lead.status === "done") {
    return lead.evaluation ? `<span class="badge ${lead.evaluation.generated_by}">${lead.evaluation.generated_by === "llm" ? "ШІ" : "Правила"}</span>` : "";
  }
  if (lead.status === "error") return '<span class="badge hot">Помилка</span>';
  const label = { pending: "в черзі", auditing: "аналіз сайту", evaluating: "оцінка ШІ" }[lead.status];
  return `<span class="status-dot"><span class="spinner"></span>${label}</span>`;
}

function priorityCell(lead) {
  const pr = lead.evaluation?.priority;
  return pr ? `<span class="badge ${pr}">${PRIORITY[pr]}</span>` : '<span class="muted">—</span>';
}

function scoreCell(score) {
  if (score === null || score === undefined) return '<span class="muted">—</span>';
  return `<div class="score"><b>${score}</b><span class="bar"><i class="${scoreClass(score)}" style="width:${score}%"></i></span></div>`;
}

function caps(lead) {
  const a = lead.audit;
  if (!a) return '<span class="muted">—</span>';
  if (!a.ok) return `<span class="badge hot" title="${esc(a.error)}">не відкривається</span>`;
  const t = a.tools || {};
  const items = [
    ["CRM", !!t.crm], ["Форма", a.has_contact_form], ["Чат", !!t.chat || !!t.messenger],
    ["Запис", !!t.booking], ["Аналітика", !!t.analytics], ["Моб.", a.has_viewport], ["HTTPS", a.https],
  ];
  return `<div class="caps">${items.map(([n, ok]) => `<span class="cap ${ok ? "yes" : ""}">${n}</span>`).join("")}</div>`;
}

function phoneCell(lead) {
  const phone = lead.phone_e164 || lead.business.phone;
  if (!phone) return '<span class="muted">—</span>';
  return `${esc(phone)}<div class="sub">${esc(PHONE_TYPE[lead.phone_type])}</div>`;
}

function renderTable() {
  if (!state.run) return;
  const query = $("#search").value.trim().toLowerCase();
  const priority = $("#priorityFilter").value;
  const order = { hot: 0, warm: 1, cold: 2 };
  const leads = state.run.leads
    .filter((l) => l.segment === state.tab)
    .filter((l) => !query || l.business.name.toLowerCase().includes(query))
    .filter((l) => !priority || l.evaluation?.priority === priority)
    .sort((a, b) => (order[a.evaluation?.priority] ?? 3) - (order[b.evaluation?.priority] ?? 3)
      || (a.evaluation?.score ?? 999) - (b.evaluation?.score ?? 999));

  if (state.tab === "with_site") {
    $("#thead").innerHTML = "<tr><th>Пріоритет</th><th>Бізнес</th><th>Оцінка</th><th>Сайт</th><th>Що є на сайті</th><th>Телефон</th><th>Оцінив</th></tr>";
    $("#tbody").innerHTML = leads.map((l) => `<tr data-id="${esc(l.id)}">
      <td>${priorityCell(l)}</td>
      <td><div class="name">${esc(l.business.name)}</div><div class="sub">${esc(l.business.address || l.business.category)}</div></td>
      <td>${scoreCell(l.evaluation?.score)}</td>
      <td><a href="${esc(l.business.website)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${esc(domain(l.business.website))}</a></td>
      <td>${caps(l)}</td>
      <td>${phoneCell(l)}</td>
      <td>${statusCell(l)}</td></tr>`).join("");
  } else {
    $("#thead").innerHTML = "<tr><th>Пріоритет</th><th>Бізнес</th><th>Телефон</th><th>Соцмережі</th><th>Рейтинг</th><th>Оцінив</th></tr>";
    $("#tbody").innerHTML = leads.map((l) => `<tr data-id="${esc(l.id)}">
      <td>${priorityCell(l)}</td>
      <td><div class="name">${esc(l.business.name)}</div><div class="sub">${esc(l.business.address || l.business.category)}</div></td>
      <td>${phoneCell(l)}</td>
      <td>${Object.keys(l.business.socials || {}).map((s) => `<span class="chip">${esc(s)}</span>`).join(" ") || '<span class="muted">—</span>'}</td>
      <td>${l.business.rating ? `${esc(l.business.rating)}★ <span class="muted">(${esc(l.business.reviews_count ?? 0)})</span>` : '<span class="muted">—</span>'}</td>
      <td>${statusCell(l)}</td></tr>`).join("");
  }
  $("#tableEmpty").classList.toggle("hidden", leads.length > 0);
  $("#tbody").querySelectorAll("tr").forEach((tr) => tr.addEventListener("click", () => openDrawer(tr.dataset.id)));
}

// ---------- Drawer ----------

function openDrawer(id) {
  const lead = state.run.leads.find((l) => l.id === id);
  if (!lead) return;
  state.openLeadId = id;
  history.replaceState(null, "", `#${state.run.id}/${encodeURIComponent(id)}`);
  renderDrawer(lead);
  $("#drawer").classList.add("open");
  $("#drawer").setAttribute("aria-hidden", "false");
  $("#backdrop").classList.add("open");
}

function closeDrawer() {
  if (state.openLeadId && state.run) history.replaceState(null, "", `#${state.run.id}`);
  state.openLeadId = null;
  $("#drawer").classList.remove("open");
  $("#drawer").setAttribute("aria-hidden", "true");
  $("#backdrop").classList.remove("open");
}

function check(label, value, goodWhenTrue = true) {
  if (value === null || value === undefined) return `<div class="check na">${esc(label)}: н/д</div>`;
  const good = goodWhenTrue ? value : !value;
  return `<div class="check ${good ? "" : "bad"}">${good ? "✓" : "✗"} ${esc(label)}</div>`;
}

function renderDrawer(lead) {
  const b = lead.business;
  const a = lead.audit;
  const e = lead.evaluation;
  const links = [
    b.website && `<a href="${esc(b.website)}" target="_blank" rel="noopener">Сайт ↗</a>`,
    b.maps_url && `<a href="${esc(b.maps_url)}" target="_blank" rel="noopener">На карті ↗</a>`,
    ...Object.entries(b.socials || {}).map(([k, v]) => `<a href="${esc(v.startsWith("http") ? v : "https://" + v)}" target="_blank" rel="noopener">${esc(k)} ↗</a>`),
  ].filter(Boolean).join("");

  let html = `<div class="d-head">
      <div>${priorityCell(lead)} ${e ? `<span class="badge ${e.generated_by}">${e.generated_by === "llm" ? "Оцінив ШІ" + (e.model ? " · " + esc(e.model) : "") : "Оцінено за правилами"}</span>` : ""}</div>
      <h1 style="margin-top:8px">${esc(b.name)}</h1>
      <div class="muted">${esc([b.category, b.address].filter(Boolean).join(" · "))}</div>
      <div class="d-links">${links}</div>
    </div>`;

  if (lead.status !== "done" && lead.status !== "error") {
    html += `<p class="status-dot"><span class="spinner"></span>Обробка…</p>`;
  }
  if (lead.error) html += `<div class="note">${esc(lead.error)}</div>`;

  html += `<div class="d-scores">
      <div class="d-score"><div class="v">${e ? e.score : "—"}</div><div class="l">Оцінка ШІ</div></div>
      <div class="d-score"><div class="v">${a?.tech_score ?? "—"}</div><div class="l">Технічна оцінка</div></div>
      <div class="d-score"><div class="v">${esc(lead.phone_e164 || b.phone || "—")}</div><div class="l">${esc(PHONE_TYPE[lead.phone_type] || "телефон")}${b.email ? " · " + esc(b.email) : ""}</div></div>
    </div>`;

  if (e) {
    html += `<div class="summary">${esc(e.summary)}</div>`;
    if (e.note) html += `<div class="note">${esc(e.note)}</div>`;
    if (lead.segment_note) html += `<div class="note">${esc(lead.segment_note)}</div>`;
    html += `<h3>Слабкі місця</h3><ul class="clean">${e.weaknesses.map((w) => `<li>${esc(w)}</li>`).join("") || "<li class='muted'>—</li>"}</ul>`;
    html += `<h3>Що запропонувати</h3><div class="chips">${e.offers.map((o) => `<span class="chip offer">${esc(o)}</span>`).join("")}</div>`;
  }

  if (a) {
    html += `<h3>Аудит сайту</h3>`;
    if (!a.ok) {
      html += `<div class="note">Сайт не відкрився: ${esc(a.error)}</div>`;
    } else {
      const speed = a.load_time_ms ? a.load_time_ms / 1000 : null;
      const outdated = a.copyright_year ? a.copyright_year <= new Date().getFullYear() - 2 : null;
      html += `<div class="checks">
        ${check("HTTPS", a.https)}${check("SSL дійсний", a.ssl_valid)}${check("Мобільна версія", a.has_viewport)}
        ${check(speed ? `Швидкість ${speed.toFixed(1)} с` : "Швидкість", speed === null ? null : speed <= 2.5)}
        ${check("Форма заявки", a.has_contact_form)}${check("Клікабельний телефон", a.has_click_to_call)}
        ${check("Title", !!a.title)}${check("Meta description", !!a.meta_description)}${check("H1", !!a.h1)}
        ${check("Schema.org", a.has_schema)}${check("Sitemap.xml", a.has_sitemap)}
        ${check(a.copyright_year ? `Оновлено (© ${a.copyright_year})` : "Рік у ©", outdated === null ? null : !outdated)}
      </div>`;
      const tools = Object.entries(a.tools || {});
      html += `<h3>Знайдені інструменти</h3>`;
      html += tools.length
        ? `<div class="tool-grid">${tools.map(([k, v]) => `<div class="k">${esc(CATEGORY[k] || k)}</div><div>${v.map(esc).join(", ")}</div>`).join("")}</div>`
        : `<p class="muted">Жодного відомого інструменту не знайдено</p>`;
      html += `<p class="sms-log">Перевірено сторінок: ${a.pages_checked.map((u) => esc(u)).join(", ")}</p>`;
    }
  }

  if (e) {
    html += `<h3>SMS</h3>
      <textarea id="smsText">${esc(e.sms)}</textarea>
      <div class="sms-meta"><span id="smsCounter"></span>
        <button class="btn" id="smsSend" ${lead.phone_e164 || b.phone ? "" : "disabled title='Немає номера'"}>Надіслати через Telnyx (демо)</button></div>
      ${lead.sms_log.length ? `<div class="sms-log">${lead.sms_log.map((s) => `${esc(new Date(s.at).toLocaleString("uk-UA"))} · ${esc(s.status)} · ${esc(s.to)}`).join("<br>")}</div>` : ""}
      <h3>Лист</h3>
      <div class="email-box"><div class="subj">${esc(e.email_subject)}</div>${esc(e.email_body)}</div>
      <div class="sms-meta"><span></span><button class="btn" id="copyEmail">Скопіювати лист</button></div>`;
  }

  if (b.reviews?.length) {
    html += `<h3>Відгуки з Google</h3>${b.reviews.map((r) => `<div class="review">${esc(r)}</div>`).join("")}`;
  }

  $("#drawerBody").innerHTML = html;

  const textarea = $("#smsText");
  if (textarea) {
    const update = () => {
      const s = smsSegments(textarea.value);
      $("#smsCounter").innerHTML = `${textarea.value.length} симв. · <span class="${s.segments > 2 ? "over" : ""}">${s.segments} SMS</span> · ${esc(s.encoding)}`;
    };
    textarea.addEventListener("input", update);
    update();
    $("#smsSend").addEventListener("click", () => sendSms(lead, textarea.value));
    $("#copyEmail").addEventListener("click", async (ev) => {
      await navigator.clipboard.writeText(`${e.email_subject}\n\n${e.email_body}`);
      ev.target.textContent = "Скопійовано ✓";
    });
  }
}

async function sendSms(lead, text) {
  try {
    const result = await api(`/api/runs/${state.run.id}/leads/${lead.id}/sms`, { method: "POST", body: JSON.stringify({ text }) });
    $("#smsDetail").textContent = `${result.detail} Частин: ${result.segments} (${result.encoding}).`;
    $("#smsPayload").textContent = `POST https://api.telnyx.com/v2/messages\nAuthorization: Bearer ••••\n\n${JSON.stringify(result.payload, null, 2)}`;
    $("#smsDialog").showModal();
    const run = await api(`/api/runs/${state.run.id}`);
    state.run = run;
    const fresh = run.leads.find((l) => l.id === lead.id);
    if (fresh) renderDrawer(fresh);
  } catch (err) {
    alert(err.message);
  }
}

init().catch((err) => {
  document.body.insertAdjacentHTML("afterbegin", `<div class="note" style="margin:12px">Не вдалося завантажити: ${esc(err.message)}</div>`);
});
