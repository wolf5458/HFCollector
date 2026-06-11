const state = {
  industries: [],
  industryId: null,
  status: "",
  loginSessions: [],
  wechatExporter: null,
  briefItems: [],
  articles: [],
};

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || response.statusText);
  }
  return response.json();
}

function toast(message) {
  const el = $("#toast");
  el.textContent = message;
  el.classList.add("show");
  setTimeout(() => el.classList.remove("show"), 2600);
}

function fmtDate(value) {
  if (!value) return "-";
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}

function freshnessLabel(ageHours) {
  if (ageHours == null) return "";
  if (ageHours <= 48) return "48h 内";
  if (ageHours <= 168) return "7 天内";
  return "";
}

function contentStateLabel(item) {
  return item.has_full_content || Number(item.content_length || 0) >= 500 ? "正文已抓取" : "仅摘要";
}

function statusTag(status) {
  const labels = { normal: "正常", pending: "待淘汰", eliminated: "已淘汰", protected: "保活", blocked: "被封禁" };
  return `<span class="tag ${status}">${labels[status] || status}</span>`;
}

function sourceType(type) {
  return { wechat: "公众号", website: "网站", rss: "RSS" }[type] || type;
}

function loginStatusLabel(status) {
  return {
    authenticated: "已确认",
    waiting: "等待登录",
    superseded: "已替换",
  }[status] || status;
}

function cookieStateLabel(state) {
  return {
    captured: "授权/Cookie 已保存",
    confirmed_only: "仅确认登录，未捕获真实 Cookie",
    placeholder: "占位文件，未捕获真实 Cookie",
    missing: "未保存 Cookie 文件",
    unknown: "Cookie 文件格式未知",
  }[state] || state;
}

function authStateLabel(provider, state) {
  if (provider === "wechat") {
    return {
      captured: "授权已保存",
      missing: "未保存授权",
      unknown: "授权状态未知",
    }[state] || cookieStateLabel(state);
  }
  return cookieStateLabel(state);
}

function loginCardMetaText(provider, session) {
  if (!session) return `未开始 · ${authStateLabel(provider, "missing")}`;
  if (provider !== "wechat" && session.status === "authenticated" && session.cookie_state !== "captured") {
    return "已确认 · OpenCLI 将复用本机浏览器会话";
  }
  return `${loginStatusLabel(session.status)} · ${authStateLabel(provider, session.cookie_state)}`;
}

function loginSessionStorageText(item) {
  if (item.provider !== "wechat" && item.status === "authenticated" && item.cookie_state !== "captured") {
    return "浏览器会话：已确认登录，OpenCLI 会通过本机 Chrome 尝试复用；HFCollector 未单独捕获 Cookie 文件。";
  }
  return `${loginStoragePrefix(item.provider)}：${authStateLabel(item.provider, item.cookie_state)} · ${item.cookie_path} · ${item.cookie_bytes} bytes`;
}

function loginStoragePrefix(provider) {
  return provider === "wechat" ? "授权" : "Cookie";
}

function loginTagClass(status, cookieState) {
  if (cookieState === "captured") return "normal";
  if (status === "authenticated") return "protected";
  if (status === "waiting") return "pending";
  return "blocked";
}

function normalizeFocus(value) {
  return value
    .split(/[\n,，;；]+/)
    .map((item) => item.trim())
    .filter(Boolean)
    .join("、");
}

function setIndustryFormStatus(message, type = "") {
  const el = $("#industryFormStatus");
  el.textContent = message;
  el.className = `form-status ${type}`.trim();
}

async function loadIndustries() {
  await api("/init", { method: "POST" });
  state.industries = await api("/industries");
  if (!state.industryId && state.industries[0]) state.industryId = state.industries[0].id;
  $("#industrySelect").innerHTML = state.industries.map((item) =>
    `<option value="${item.id}" ${item.id === state.industryId ? "selected" : ""}>${item.name}</option>`
  ).join("");
  renderIndustries();
}

function renderIndustries() {
  $("#industryRows").innerHTML = state.industries.map((item) => `
    <tr>
      <td><strong>${item.name}</strong></td>
      <td>${item.focus || "<small>未配置</small>"}</td>
      <td>${item.is_default ? "是" : "否"}</td>
      <td>${fmtDate(item.created_at)}</td>
      <td><div class="row-actions">
        <button class="icon-btn" title="编辑" onclick="editIndustry(${item.id})"><i data-lucide="pencil"></i></button>
        <button class="icon-btn" title="删除" onclick="deleteIndustry(${item.id})"><i data-lucide="trash-2"></i></button>
      </div></td>
    </tr>
  `).join("");
  lucide.createIcons();
}

window.editIndustry = (id) => {
  const item = state.industries.find((industry) => industry.id === id);
  if (!item) return;
  $("#industryForm").classList.remove("hidden");
  $("#industryForm").dataset.id = id;
  $("#industryName").value = item.name;
  $("#industryFocus").value = item.focus;
  $("#industryDefault").checked = item.is_default;
  setIndustryFormStatus("关注点可填 1 个或多个，用顿号、逗号或换行分隔。");
};

window.deleteIndustry = async (id) => {
  await api(`/industries/${id}`, { method: "DELETE" });
  state.industryId = null;
  await refreshAll();
  toast("行业已删除");
};

async function loadKeywords() {
  if (!state.industryId) return;
  const keywords = await api(`/industries/${state.industryId}/keywords`);
  $("#keywordChips").innerHTML = keywords.map((item) => `
    <span class="chip">
      ${item.value}
      <input type="checkbox" ${item.enabled ? "checked" : ""} onchange="toggleKeyword(${item.id}, '${item.value.replaceAll("'", "\\'")}', this.checked)" />
      <button class="icon-btn" title="删除" onclick="deleteKeyword(${item.id})"><i data-lucide="x"></i></button>
    </span>
  `).join("");
  lucide.createIcons();
}

window.toggleKeyword = async (id, value, enabled) => {
  await api(`/keywords/${id}`, { method: "PUT", body: JSON.stringify({ value, enabled }) });
  toast("关键词已更新");
};

window.deleteKeyword = async (id) => {
  await api(`/keywords/${id}`, { method: "DELETE" });
  await loadKeywords();
};

async function loadSources() {
  const params = new URLSearchParams();
  if (state.industryId) params.set("industry_id", state.industryId);
  if (state.status) params.set("status", state.status);
  const sources = await api(`/sources?${params}`);
  $("#metricSources").textContent = sources.length;
  $("#metricWechat").textContent = sources.filter((item) => item.type === "wechat").length;
  $("#sourceRows").innerHTML = sources.map((item) => `
    <tr>
      <td><strong>${item.name}</strong><br><small>${item.url || item.external_id || "-"}</small></td>
      <td>${sourceType(item.type)}</td>
      <td><strong>${item.score.total ?? "-"}</strong></td>
      <td>
        质 ${item.score.contentQuality ?? "-"} / 频 ${item.score.updateFrequency ?? "-"} /
        权 ${item.score.authority ?? "-"} / 关 ${item.score.industryRelevance ?? "-"} /
        准 ${item.score.accuracy ?? "-"}
      </td>
      <td>${statusTag(item.status)}</td>
      <td>${item.discovered_from}</td>
      <td><div class="row-actions">
        <button class="icon-btn" title="保活" onclick="setSourceStatus('${item.id}', 'protected')"><i data-lucide="shield-check"></i></button>
        <button class="icon-btn" title="淘汰" onclick="setSourceStatus('${item.id}', 'eliminated')"><i data-lucide="archive-x"></i></button>
        <button class="icon-btn" title="恢复" onclick="setSourceStatus('${item.id}', 'normal')"><i data-lucide="rotate-ccw"></i></button>
        <button class="icon-btn" title="采集" onclick="collectSource('${item.id}')"><i data-lucide="download"></i></button>
      </div></td>
    </tr>
  `).join("");
  $("#topSources").innerHTML = sources.slice(0, 6).map((item) => `
    <div class="list-item">
      <strong>${item.name}</strong>
      <span class="muted">${sourceType(item.type)} · ${item.score.total ?? "-"} 分 · ${item.status}</span>
    </div>
  `).join("") || `<div class="list-item muted">暂无信息源</div>`;
  lucide.createIcons();
}

window.setSourceStatus = async (id, status) => {
  await api(`/sources/${id}/status?status=${status}`, { method: "PATCH" });
  await loadSources();
};

window.collectSource = async (id) => {
  await api(`/sources/${id}/collect`, { method: "POST" });
  await loadArticles();
  toast("采集完成");
};

async function loadArticles() {
  const params = new URLSearchParams({ limit: "80" });
  if (state.industryId) params.set("industry_id", state.industryId);
  const articles = await api(`/articles?${params}`);
  state.articles = articles;
  $("#metricArticles").textContent = articles.length;
  $("#articleList").innerHTML = articles.map((item) => `
    <article class="article article-clickable" onclick="openArticleDetail('${item.id}')">
      <h3>${item.title}</h3>
      <p>${item.summary || item.content || ""}</p>
      <small class="muted">${fmtDate(item.publish_time)} · ${item.content ? `${item.content.length} 字` : "仅摘要"}${item.source_url ? ` · <a href="${escapeHtml(item.source_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">原文</a>` : ""}</small>
    </article>
  `).join("") || `<div class="list-item muted">暂无采集结果</div>`;
}

async function loadBriefs() {
  const params = new URLSearchParams({ limit: "20" });
  if (state.industryId) params.set("industry_id", state.industryId);
  const items = await api(`/briefs/daily?${params}`);
  state.briefItems = items;
  $("#briefList").innerHTML = items.map((item) => `
    <article class="brief-card brief-clickable" onclick="openBriefDetail('${item.id}')">
      <div class="brief-score">
        <strong>${item.rank}</strong>
        <span>${Number(item.score).toFixed(1)}</span>
      </div>
      <div class="brief-body">
        <div class="brief-meta">
          <span>${escapeHtml(item.source_name)} · ${sourceType(item.source_type)}</span>
          <span>相关度 ${Number(item.relevance).toFixed(1)}</span>
          <span>${fmtDate(item.publish_time)}</span>
          ${freshnessLabel(item.age_hours) ? `<span class="fresh">${freshnessLabel(item.age_hours)}</span>` : ""}
          <span>${contentStateLabel(item)}</span>
        </div>
        <h3>${escapeHtml(item.title)}</h3>
        <p>${escapeHtml(item.summary)}</p>
        <div class="brief-footer">
          <div class="brief-tags">${item.tags.map((tag) => `<span>${escapeHtml(tag)}</span>`).join("")}</div>
          ${item.source_url ? `<a class="secondary" href="${escapeHtml(item.source_url)}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()"><i data-lucide="external-link"></i>原文</a>` : ""}
        </div>
      </div>
    </article>
  `).join("") || `<div class="list-item muted">暂无简报。可先运行采集，或点击“生成简报”从已采集文章中筛选。</div>`;
  lucide.createIcons();
}

function briefDetailMarkup(item) {
  return `
    <div class="detail-kicker">
      <span>第 ${item.rank} 条</span>
      <strong>${Number(item.score).toFixed(1)}</strong>
      <span>相关度 ${Number(item.relevance).toFixed(1)}</span>
    </div>
    <h2>${escapeHtml(item.title)}</h2>
    <div class="detail-meta">
      <span>${escapeHtml(item.source_name)} · ${sourceType(item.source_type)}</span>
      <span>${fmtDate(item.publish_time)}</span>
      ${freshnessLabel(item.age_hours) ? `<span class="fresh">${freshnessLabel(item.age_hours)}</span>` : ""}
      <span>${contentStateLabel(item)} · ${item.content_length || 0} 字</span>
    </div>
    <section class="detail-section detail-lead">
      <h3>精华摘要</h3>
      <p>${escapeHtml(item.summary)}</p>
    </section>
    ${item.key_points.length ? `
      <section class="detail-section">
        <h3>关键变化</h3>
        <ul>${item.key_points.map((point) => `<li>${escapeHtml(point)}</li>`).join("")}</ul>
      </section>
    ` : ""}
    ${item.why_it_matters ? `
      <section class="detail-section">
        <h3>影响判断</h3>
        <p>${escapeHtml(item.why_it_matters)}</p>
      </section>
    ` : ""}
    ${item.source_signal ? `
      <section class="detail-section">
        <h3>信源判断</h3>
        <p>${escapeHtml(item.source_signal)}</p>
      </section>
    ` : ""}
    <div class="detail-bottom">
      <div class="brief-tags">${item.tags.map((tag) => `<span>${escapeHtml(tag)}</span>`).join("")}</div>
      ${item.source_url ? `<a class="primary" href="${escapeHtml(item.source_url)}" target="_blank" rel="noopener noreferrer"><i data-lucide="external-link"></i>阅读原文</a>` : ""}
    </div>
  `;
}

function articleDetailMarkup(item) {
  const content = item.content || item.summary || "暂无正文。";
  return `
    <div class="detail-kicker">
      <span>${fmtDate(item.publish_time)}</span>
      <strong>${item.content ? `${item.content.length} 字` : "摘要"}</strong>
    </div>
    <h2>${escapeHtml(item.title)}</h2>
    <section class="detail-section detail-lead">
      <h3>摘要</h3>
      <p>${escapeHtml(item.summary || content.slice(0, 240))}</p>
    </section>
    <section class="detail-section">
      <h3>正文</h3>
      <p class="article-content">${escapeHtml(content)}</p>
    </section>
    <div class="detail-bottom">
      ${item.source_url ? `<a class="primary" href="${escapeHtml(item.source_url)}" target="_blank" rel="noopener noreferrer"><i data-lucide="external-link"></i>阅读原文</a>` : ""}
    </div>
  `;
}

window.openBriefDetail = (id) => {
  const item = state.briefItems.find((brief) => String(brief.id) === String(id));
  if (!item) return;
  $("#briefDetailContent").innerHTML = briefDetailMarkup(item);
  $("#briefModal").classList.remove("hidden");
  $("#briefModal").setAttribute("aria-hidden", "false");
  lucide.createIcons();
};

function closeBriefDetail() {
  $("#briefModal").classList.add("hidden");
  $("#briefModal").setAttribute("aria-hidden", "true");
}

window.openArticleDetail = (id) => {
  const item = state.articles.find((article) => String(article.id) === String(id));
  if (!item) return;
  $("#briefDetailContent").innerHTML = articleDetailMarkup(item);
  $("#briefModal").classList.remove("hidden");
  $("#briefModal").setAttribute("aria-hidden", "false");
  lucide.createIcons();
};

async function generateBrief() {
  const button = $("#generateBriefBtn");
  const originalText = button.innerHTML;
  button.disabled = true;
  button.innerHTML = '<i data-lucide="loader"></i>生成中';
  lucide.createIcons();
  try {
    const params = new URLSearchParams();
    if (state.industryId) params.set("industry_id", state.industryId);
    const items = await api(`/briefs/daily/generate?${params}`, { method: "POST" });
    toast(`已生成 ${items.length} 条简报`);
    await loadBriefs();
  } catch (error) {
    toast(`生成失败：${error.message}`);
  } finally {
    button.disabled = false;
    button.innerHTML = originalText;
    lucide.createIcons();
  }
}

async function loadRuns() {
  const runs = await api("/runs");
  const latest = runs[0];
  $("#metricRun").textContent = latest ? latest.status : "-";
  const markup = runs.map((run) => `
    <div class="list-item">
      <strong>${run.status} · ${fmtDate(run.started_at)}</strong>
      <span class="muted">${run.message}</span>
      <small>${(run.logs || []).join(" / ")}</small>
    </div>
  `).join("") || `<div class="list-item muted">暂无执行记录</div>`;
  $("#runList").innerHTML = markup;
  $("#recentRuns").innerHTML = markup;
}

async function loadScheduler() {
  $("#schedulerState").textContent = JSON.stringify(await api("/scheduler"), null, 2);
}

async function loadLogins() {
  const sessions = await api("/logins");
  state.loginSessions = sessions;
  await loadWeChatExporterStatus();
  renderLoginCards();
  $("#loginSessions").innerHTML = sessions.map((item) => `
    <div class="list-item login-session">
      <div class="session-head">
        <strong>${item.provider}</strong>
        <span class="tag ${loginTagClass(item.status, item.cookie_state)}">${loginStatusLabel(item.status)}</span>
      </div>
      <span class="muted">${item.note}</span>
      <small>${loginSessionStorageText(item)}</small>
      <div class="row-actions">
        <a class="secondary" href="${item.login_url}" target="_blank" rel="noopener noreferrer"><i data-lucide="external-link"></i>打开登录页</a>
        <button class="primary" ${item.status === "authenticated" ? "disabled" : ""} onclick="completeLogin('${item.id}')"><i data-lucide="check"></i>${item.status === "authenticated" ? "已确认" : "已完成"}</button>
      </div>
    </div>
  `).join("") || `<div class="list-item muted">暂无登录会话</div>`;
  lucide.createIcons();
}

async function loadWeChatExporterStatus() {
  const status = await api("/integrations/wechat-exporter");
  state.wechatExporter = status;
  $("#wechatExporterState").textContent = `${status.service_ok ? "服务已运行" : "服务不可用"} · ${status.auth_key_valid ? "授权有效" : status.message}`;
  $("#openWechatExporterBtn").href = status.url || "http://127.0.0.1:3000";
}

async function saveWeChatAuthKey(authKey = "") {
  const result = await api("/integrations/wechat-exporter/auth-key", {
    method: "POST",
    body: JSON.stringify(authKey ? { auth_key: authKey } : {}),
  });
  toast(result.message);
  $("#wechatAuthKeyInput").value = "";
  await loadLogins();
}

function renderLoginCards() {
  $$(".login-card").forEach((card) => {
    const session = state.loginSessions.find((item) => item.provider === card.dataset.provider);
    let meta = card.querySelector(".login-meta");
    if (!meta) {
      meta = document.createElement("small");
      meta.className = "login-meta";
      card.appendChild(meta);
    }
    meta.textContent = loginCardMetaText(card.dataset.provider, session);
    card.classList.toggle("is-auth", Boolean(session && session.status === "authenticated"));
    card.classList.toggle("is-waiting", Boolean(session && session.status === "waiting"));
  });
}

window.completeLogin = async (id) => {
  const session = await api(`/logins/${id}/complete`, { method: "POST" });
  await loadLogins();
  toast(`${session.provider} 已确认登录；${loginStoragePrefix(session.provider)}状态：${authStateLabel(session.provider, session.cookie_state)}`);
};

async function runCollection(asyncRun = false) {
  const body = { industry_id: state.industryId, trigger: asyncRun ? "web_async" : "web_manual" };
  const runButton = asyncRun ? $("#runAsyncBtn") : $("#runNowBtn");
  const originalText = runButton.innerHTML;
  runButton.disabled = true;
  runButton.innerHTML = '<i data-lucide="loader"></i>执行中';
  lucide.createIcons();
  try {
    const run = await api(`/runs?async_run=${asyncRun}`, { method: "POST", body: JSON.stringify(body) });
    const stats = run.stats || {};
    const summary = asyncRun
      ? `后台任务已创建：${run.status}`
      : `完成：${stats.sources ?? 0} 个信息源，${stats.articles ?? 0} 篇文章`;
    $("#lastRunSummary").textContent = [
      summary,
      ...(run.logs || []).slice(-4),
    ].join("\n");
    toast(summary);
    await refreshAll();
  } catch (error) {
    toast(`执行失败：${error.message}`);
  } finally {
    runButton.disabled = false;
    runButton.innerHTML = originalText;
    lucide.createIcons();
  }
}

async function refreshAll() {
  await loadIndustries();
  await Promise.all([loadKeywords(), loadSources(), loadArticles(), loadBriefs(), loadRuns(), loadScheduler(), loadLogins()]);
}

function bindEvents() {
  $$(".nav-item").forEach((button) => button.addEventListener("click", () => {
    activateView(button.dataset.view);
  }));
  $("#industrySelect").addEventListener("change", async (event) => {
    state.industryId = Number(event.target.value);
    await refreshAll();
  });
  $("#runNowBtn").addEventListener("click", () => runCollection(false));
  $("#runAsyncBtn").addEventListener("click", () => runCollection(true));
  $("#refreshArticlesBtn").addEventListener("click", loadArticles);
  $("#refreshBriefBtn").addEventListener("click", loadBriefs);
  $("#generateBriefBtn").addEventListener("click", generateBrief);
  $("#closeBriefModal").addEventListener("click", closeBriefDetail);
  $("#briefModalBackdrop").addEventListener("click", closeBriefDetail);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeBriefDetail();
  });
  $("#newIndustryBtn").addEventListener("click", () => {
    $("#industryForm").classList.toggle("hidden");
    $("#industryForm").dataset.id = "";
    $("#industryForm").reset();
    setIndustryFormStatus("关注点可填 1 个或多个，用顿号、逗号或换行分隔。");
  });
  $("#industryForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const saveButton = $("#industrySaveBtn");
    const id = form.dataset.id;
    const body = {
      name: $("#industryName").value.trim(),
      focus: normalizeFocus($("#industryFocus").value),
      is_default: $("#industryDefault").checked,
      keywords: [],
    };
    if (!body.name) {
      setIndustryFormStatus("请先填写行业名称。", "error");
      return;
    }
    saveButton.disabled = true;
    saveButton.innerHTML = '<i data-lucide="loader"></i>保存中';
    setIndustryFormStatus("正在保存行业配置...");
    lucide.createIcons();
    try {
      const saved = await api(id ? `/industries/${id}` : "/industries", { method: id ? "PUT" : "POST", body: JSON.stringify(body) });
      state.industryId = saved.id;
      $("#industryFocus").value = saved.focus;
      await refreshAll();
      form.classList.add("hidden");
      toast("行业配置已保存");
      setIndustryFormStatus("已保存", "success");
    } catch (error) {
      setIndustryFormStatus(`保存失败：${error.message}`, "error");
      toast("保存失败，请检查行业名称是否重复");
    } finally {
      saveButton.disabled = false;
      saveButton.innerHTML = '<i data-lucide="save"></i>保存';
      lucide.createIcons();
    }
  });
  $("#keywordForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    await api(`/industries/${state.industryId}/keywords`, {
      method: "POST",
      body: JSON.stringify({ value: $("#keywordValue").value, enabled: true }),
    });
    $("#keywordValue").value = "";
    await loadKeywords();
  });
  $$(".seg").forEach((button) => button.addEventListener("click", async () => {
    $$(".seg").forEach((item) => item.classList.remove("active"));
    button.classList.add("active");
    state.status = button.dataset.status;
    await loadSources();
  }));
  $("#enableSchedulerBtn").addEventListener("click", async () => { await api("/scheduler/enable", { method: "POST" }); await loadScheduler(); });
  $("#disableSchedulerBtn").addEventListener("click", async () => { await api("/scheduler/disable", { method: "POST" }); await loadScheduler(); });
  $$(".login-card").forEach((button) => button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const session = await api("/logins", { method: "POST", body: JSON.stringify({ provider: button.dataset.provider }) });
      await loadLogins();
      toast(`${session.provider}：已创建登录会话，请在下方打开登录页`);
    } catch (error) {
      toast(`登录入口打开失败：${error.message}`);
    } finally {
      button.disabled = false;
    }
  }));
  $("#detectWechatAuthBtn").addEventListener("click", async () => {
    try {
      await saveWeChatAuthKey("");
    } catch (error) {
      toast(`未检测到授权：${error.message}`);
    }
  });
  $("#wechatAuthForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const authKey = $("#wechatAuthKeyInput").value.trim();
    if (!authKey) {
      toast("请粘贴 auth-key，或先尝试自动检测");
      return;
    }
    try {
      await saveWeChatAuthKey(authKey);
    } catch (error) {
      toast(`保存失败：${error.message}`);
    }
  });
}

function activateView(view, persist = true) {
  const target = $(`.nav-item[data-view="${view}"]`) ? view : "dashboard";
  $$(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.view === target));
  $$(".view").forEach((item) => item.classList.toggle("active", item.id === target));
  const button = $(`.nav-item[data-view="${target}"]`);
  $("#pageTitle").textContent = button ? button.textContent.trim() : "总览";
  if (persist) {
    localStorage.setItem("hfc.activeView", target);
    if (location.hash !== `#${target}`) history.replaceState(null, "", `#${target}`);
  }
}

function initialView() {
  const hashView = location.hash.replace("#", "");
  return hashView || localStorage.getItem("hfc.activeView") || "dashboard";
}

window.addEventListener("hashchange", () => activateView(initialView(), false));

bindEvents();
activateView(initialView(), false);
refreshAll().then(() => lucide.createIcons()).catch((error) => toast(error.message));
