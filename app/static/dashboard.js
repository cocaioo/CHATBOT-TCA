(() => {
  const PAGE_SIZE = 10;
  const MAX_PDF_BYTES = 50 * 1024 * 1024;
  const MAX_INTEGRATED_FILES = 10;
  const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const DEFAULT_TITLE = document.title;
  const NETWORK_ERROR = "Não foi possível conectar ao servidor. Verifique sua conexão e tente novamente.";

  // Mensagens usadas quando a resposta não traz um "detail" legível (por exemplo, uma página
  // de erro HTML do proxy no lugar do JSON da API).
  const STATUS_MESSAGES = {
    auth: {
      401: "Username/e-mail ou senha inválidos. Confira os dados e tente novamente.",
      422: "Confira username/e-mail e senha; há dados ausentes ou inválidos.",
    },
    upload: {
      400: "O envio foi interrompido. Tente novamente.",
      413: "O PDF ultrapassa o limite de 50 MB ou a sua cota de 500 MB.",
      415: "O arquivo enviado não é um PDF válido.",
      507: "O servidor está sem espaço para novos arquivos. Tente novamente mais tarde.",
    },
    generate: {
      404: "Um dos PDFs não foi encontrado. Atualize a lista e tente de novo.",
      422: "Não foi possível ler o texto de um dos PDFs (sem texto, protegido ou ilegível).",
      502: "O modelo falhou ao gerar o resumo. Tente novamente.",
      503: "O servidor está ocupado gerando outros resumos. Tente novamente em instantes.",
      504: "O modelo demorou demais para responder. Tente novamente.",
    },
    download: {
      404: "Este resumo não existe mais (pode ter sido excluído).",
      503: "O servidor está ocupado gerando outros PDFs. Tente novamente em instantes.",
    },
  };
  STATUS_MESSAGES.regenerate = {
    ...STATUS_MESSAGES.generate,
    404: "Este resumo ou um dos PDFs de origem não existe mais.",
    409: "Um dos PDFs de origem foi excluído; não é possível regerar este resumo.",
  };

  const DETAIL_LABELS = { breve: "Breve", padrao: "Padrão", detalhado: "Detalhado" };
  const MODEL_LABELS = {
    "gemini-3.1-flash-lite": "Gemini 3.1 Flash-Lite",
    "gemini-3.5-flash": "Gemini 3.5 Flash",
    "gemini-3.8-flash": "Gemini 3.8 Flash",
  };
  const DEFAULT_MODELS = ["gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-3.8-flash"];
  const GENERATION_STAGES = [
    { afterSeconds: 3, text: "Processando conteúdo com o Gemini..." },
    { afterSeconds: 10, text: "Consolidando pontos principais, datas e valores..." },
    { afterSeconds: 22, text: "Documento extenso — finalizando síntese completa..." },
  ];

  function initialState() {
    return {
      user: null,
      view: null,
      filesOffset: 0,
      filesTotal: 0,
      files: [],
      selectedFiles: new Map(), // id -> nome (preserva a ordem de seleção)
      summariesOffset: 0,
      summariesTotal: 0,
      summaries: [],
      filterFileId: null,
      filterFileName: null,
      activeSummary: null,
      models: [...DEFAULT_MODELS],
      defaultModel: DEFAULT_MODELS[0],
      pendingFeedback: null,
      isUploading: false,
      isGenerating: false,
      generatingMessage: null,
      isDownloading: false,
    };
  }

  let state = initialState();

  // Cada carregamento recebe um número; uma resposta que chega depois de outra requisição
  // mais nova (filtro trocado, página trocada, logout) é descartada.
  const requestSeq = { files: 0, summaries: 0, summary: 0, profile: 0 };

  class SessionExpiredError extends Error {}

  // --- Utilitários ---
  const $ = (id) => document.getElementById(id);

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx++;
    }
    return `${val.toLocaleString("pt-BR", { maximumFractionDigits: idx > 1 ? 1 : 0 })} ${units[idx]}`;
  }

  function formatDate(iso) {
    if (!iso) return "";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString("pt-BR", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function dateStamp(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "resumo";
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  function escapeHtml(text) {
    return String(text ?? "").replace(
      /[<>&"']/g,
      (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&#39;" })[c],
    );
  }

  // Só a formatação de texto do Markdown vira HTML. O resumo vem do modelo a partir do PDF
  // enviado, então pode repetir HTML injetado no documento (<img>, <style>, <form>...).
  const SANITIZE_OPTIONS = {
    ALLOWED_TAGS: [
      "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em", "del", "code", "pre",
      "blockquote", "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td", "a",
    ],
    ALLOWED_ATTR: ["href", "title", "align", "start"],
    ALLOWED_URI_REGEXP: /^(?:https?:|mailto:)/i,
  };
  let markdownParser = null;

  function renderMarkdownSafe(markdownText) {
    // Sem o marked ou o DOMPurify, nada de HTML: mostra o Markdown cru, escapado.
    if (!window.marked?.Marked || !window.DOMPurify?.sanitize) {
      return `<pre class="markdown-raw">${escapeHtml(markdownText)}</pre>`;
    }
    if (!markdownParser) {
      markdownParser = new window.marked.Marked({
        gfm: true,
        breaks: true,
        renderer: {
          // HTML cru e imagens do Markdown aparecem como texto, como no PDF baixado (pdf_resumo.py).
          html: ({ text }) => escapeHtml(text),
          image: ({ text }) => escapeHtml(text),
        },
      });
      window.DOMPurify.addHook("afterSanitizeAttributes", (node) => {
        if (node.tagName === "A" && node.hasAttribute("href")) {
          node.setAttribute("target", "_blank");
          node.setAttribute("rel", "noopener noreferrer");
        }
      });
    }
    return window.DOMPurify.sanitize(markdownParser.parse(markdownText || ""), SANITIZE_OPTIONS);
  }

  function describeError(err, fallback) {
    if (err instanceof TypeError) return NETWORK_ERROR; // falha de rede no fetch
    return err?.message || fallback;
  }

  async function errorMessage(res, context, fallback) {
    let detail = null;
    try {
      if ((res.headers.get("Content-Type") || "").includes("json")) {
        detail = (await res.json())?.detail;
      }
    } catch {
      // corpo vazio ou inválido
    }
    if (typeof detail === "string" && detail.trim()) return detail;
    const byStatus = context && STATUS_MESSAGES[context]?.[res.status];
    if (byStatus) return byStatus;
    if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg;
    return res.status >= 500 ? `${fallback} (erro ${res.status} no servidor)` : fallback;
  }

  // fetch das rotas que exigem login: um 401 encerra a sessão no front-end. Uma resposta que
  // chega depois de um logout (outra sessão) não mexe na sessão atual.
  async function apiFetch(url, options = {}) {
    const owner = state;
    const res = await fetch(url, { credentials: "same-origin", ...options });
    if (res.status === 401) {
      if (state === owner && state.user) {
        endSession({ message: "Sua sessão expirou. Entre novamente para continuar." });
      }
      throw new SessionExpiredError();
    }
    return res;
  }

  // Regiões sempre presentes na página: leitores de tela anunciam o texto novo.
  let loadingModalInterval = null;

  function showLoadingModal({ title, description, stages = null }) {
    const modal = $("loading-modal");
    const titleEl = $("loading-modal-title");
    const descEl = $("loading-modal-desc");
    const timerEl = $("loading-modal-timer");
    if (!modal || !titleEl || !descEl || !timerEl) return;

    if (loadingModalInterval) {
      clearInterval(loadingModalInterval);
      loadingModalInterval = null;
    }

    const startedAt = Date.now();
    titleEl.textContent = title;
    descEl.textContent = description;
    timerEl.textContent = "Tempo decorrido: 0s";
    modal.hidden = false;

    loadingModalInterval = setInterval(() => {
      const elapsed = Math.floor((Date.now() - startedAt) / 1000);
      timerEl.textContent = `Tempo decorrido: ${elapsed}s`;
      if (Array.isArray(stages)) {
        let current = description;
        for (const stage of stages) {
          if (elapsed >= stage.afterSeconds) current = stage.text;
        }
        if (descEl.textContent !== current) descEl.textContent = current;
      }
    }, 1000);
  }

  function hideLoadingModal() {
    if (loadingModalInterval) {
      clearInterval(loadingModalInterval);
      loadingModalInterval = null;
    }
    const modal = $("loading-modal");
    if (modal) modal.hidden = true;
  }

  function announce(message, kind = "status") {
    const region = $(kind === "alert" ? "live-alert" : "live-status");
    if (!region) return;
    region.textContent = "";
    setTimeout(() => {
      region.textContent = message;
    }, 60);
  }

  function showFeedback(message, type = "info") {
    const banner = $("dash-feedback");
    const text = $("dash-feedback-text");
    if (!banner || !text) return;
    banner.className = "feedback-banner";
    if (type === "error") banner.classList.add("is-error");
    if (type === "success") banner.classList.add("is-success");
    if (type === "loading") banner.classList.add("is-loading");
    text.textContent = message;
    banner.hidden = false;
    announce(message, type === "error" ? "alert" : "status");
  }

  function hideFeedback() {
    // Enquanto um resumo é gerado, o aviso de carregamento volta no lugar de outro aviso.
    if (state.isGenerating && state.generatingMessage) {
      const banner = $("dash-feedback");
      if (banner && !banner.classList.contains("is-loading")) {
        showFeedback(state.generatingMessage, "loading");
      }
      return;
    }
    const banner = $("dash-feedback");
    if (banner) banner.hidden = true;
  }

  function prefersReducedMotion() {
    return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  }

  function navigate(hash, feedback = null) {
    state.pendingFeedback = feedback;
    if (location.hash === hash) {
      renderRoute();
    } else {
      location.hash = hash;
    }
  }

  function focusHeading(el) {
    if (!el) return;
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: "start", behavior: prefersReducedMotion() ? "auto" : "smooth" });
  }

  function renderAvatar(el, user) {
    if (!el) return;
    el.textContent = "";
    const initial = (user?.nome_completo || user?.username || "?").trim().charAt(0).toUpperCase() || "?";
    if (user?.imagem_perfil_url) {
      const img = document.createElement("img");
      img.className = "user-avatar-img";
      // A URL da foto é a mesma para todos (/usuarios/eu/imagem); o id evita que o cache de
      // imagens da página mostre a foto da conta anterior depois de um logout.
      const sep = user.imagem_perfil_url.includes("?") ? "&" : "?";
      img.src = `${user.imagem_perfil_url}${sep}u=${encodeURIComponent(user.id ?? "")}`;
      img.alt = "";
      img.addEventListener("error", () => {
        el.textContent = initial;
      });
      el.appendChild(img);
    } else {
      el.textContent = initial;
    }
  }

  // --- Tema ---
  function initTheme() {
    const btn = $("theme-toggle");
    if (!btn) return;
    const syncLabel = () => {
      const dark = document.documentElement.dataset.theme === "dark";
      const label = dark ? "Ativar tema claro" : "Ativar tema escuro";
      btn.setAttribute("aria-label", label);
      btn.title = label;
    };
    btn.addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try {
        localStorage.setItem("theme", next);
      } catch {
        // segue apenas na sessão
      }
      syncLabel();
    });
    syncLabel();
  }

  // --- Telas ---
  const VIEW_IDS = {
    boot: "view-boot",
    unavailable: "view-unavailable",
    auth: "view-auth",
    dashboard: "view-dashboard",
    summary: "view-summary",
    profile: "view-profile",
  };

  function showView(name) {
    for (const [key, id] of Object.entries(VIEW_IDS)) {
      const el = $(id);
      if (el) el.hidden = key !== name;
    }
    const loggedIn = ["dashboard", "summary", "profile"].includes(name);
    const userControls = $("topbar-user-controls");
    const appNav = $("app-nav");
    if (userControls) userControls.hidden = !loggedIn;
    if (appNav) appNav.hidden = !loggedIn;
    if (!loggedIn) hideFeedback();
  }

  function showAuthView(message = "") {
    showView("auth");
    document.title = DEFAULT_TITLE;
    window.DashboardTCA?.showLogin?.();
    const errEl = $("quick-login-error");
    if (errEl) {
      errEl.textContent = message;
      errEl.hidden = !message;
    }
  }

  function showUnavailable(message) {
    showView("unavailable");
    const text = $("unavailable-text");
    if (text) text.textContent = message || NETWORK_ERROR;
    $("unavailable-title")?.focus();
  }

  // --- Sessão ---
  async function checkSession() {
    let res;
    try {
      res = await fetch("/auth/eu", { cache: "no-store", credentials: "same-origin" });
    } catch {
      showUnavailable(NETWORK_ERROR);
      return false;
    }
    if (res.status === 401) {
      showAuthView();
      return false;
    }
    if (!res.ok) {
      showUnavailable(`O servidor não respondeu como esperado (erro ${res.status}). Tente novamente em instantes.`);
      return false;
    }
    state.user = await res.json();
    return true;
  }

  async function boot() {
    showView("boot");
    if (await checkSession()) startSession();
  }

  function formatModelName(modelId) {
    if (!modelId) return "";
    return MODEL_LABELS[modelId] || modelId;
  }

  function formatDuration(seconds) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds)) return "";
    return `${seconds.toLocaleString("pt-BR", { minimumFractionDigits: 1, maximumFractionDigits: 2 })} s`;
  }

  function renderModelOptions() {
    const select = $("summary-model-select");
    if (!select) return;
    const current = select.value;
    select.textContent = "";
    for (const modelId of state.models) {
      const opt = document.createElement("option");
      opt.value = modelId;
      const label = formatModelName(modelId);
      opt.textContent = modelId === state.defaultModel ? `${label} (padrão)` : label;
      select.appendChild(opt);
    }
    select.value = state.models.includes(current) ? current : state.defaultModel;
  }

  async function loadModels() {
    const owner = state;
    try {
      const res = await apiFetch("/resumos/modelos");
      if (!res.ok || state !== owner) return;
      const data = await res.json();
      if (state !== owner) return;
      if (Array.isArray(data.modelos) && data.modelos.length > 0) {
        state.models = data.modelos;
        state.defaultModel = data.padrao || data.modelos[0];
        renderModelOptions();
      }
    } catch {
      // Mantém a lista padrão embutida se a consulta falhar
    }
  }

  function startSession() {
    renderUserControls();
    state.view = null;
    renderRoute({ initial: true });
    loadModels();
    loadFiles(0);
    loadSummaries(0);
  }

  // Limpa tudo que é do usuário (estado, listas, telas e formulário) e volta para o login.
  // Operações ainda em andamento comparam o objeto `state` e param quando ele muda.
  function endSession({ message = "", clearRoute = false } = {}) {
    for (const key of Object.keys(requestSeq)) requestSeq[key]++;
    state = initialState();
    renderFilesList();
    renderSummariesList();
    renderQuota(0, 500 * 1024 * 1024);
    updateSelectionBar();
    renderFilterChip();
    setUploading(false);
    closeSummaryOptions();
    hideLoadingModal();
    $("dash-grid")?.setAttribute("aria-busy", "false");
    const regenerateBtn = $("summary-regenerate-btn");
    if (regenerateBtn) {
      regenerateBtn.disabled = false;
      regenerateBtn.textContent = "Regerar…";
    }
    resetDownloadButton();
    for (const id of [
      "summary-body", "summary-origins", "summary-title", "summary-date", "summary-option-chips", "dash-feedback-text",
      "profile-name", "profile-username", "profile-email", "profile-description", "profile-created",
    ]) {
      const el = $(id);
      if (el) el.textContent = "";
    }
    renderUserControls();
    renderAvatar($("profile-avatar"), null);
    $("quick-login-form")?.reset();
    if (clearRoute && location.hash) {
      history.replaceState(null, "", location.pathname + location.search);
    }
    showAuthView(message);
    if (message) announce(message, "alert");
    $("quick-login-user")?.focus();
  }

  function renderUserControls() {
    const user = state.user;
    const nameEl = $("topbar-username");
    if (nameEl) nameEl.textContent = user?.username || "";
    $("topbar-profile-link")?.setAttribute("aria-label", user ? `${user.username}, meu perfil` : "Meu perfil");
    renderAvatar($("topbar-avatar"), user);
  }

  async function login(e) {
    e.preventDefault();
    const form = e.currentTarget;
    const submitBtn = form.querySelector('button[type="submit"]');
    const errEl = $("quick-login-error");
    const loginValue = $("quick-login-user").value.trim();
    const senha = $("quick-login-pass").value;
    if (errEl) errEl.hidden = true;
    if (submitBtn) submitBtn.disabled = true;

    try {
      const res = await fetch("/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ login: loginValue, senha }),
      });
      if (!res.ok) {
        throw new Error(await errorMessage(res, "auth", "Username ou senha inválidos."));
      }
      state.user = await res.json();
      form.reset(); // não deixa a senha no formulário
      startSession();
      // Leva o foco para o título da tela que abriu (o formulário sumiu).
      document.querySelector("main:not([hidden]) h1[tabindex]")?.focus();
    } catch (err) {
      const msg = describeError(err, "Não foi possível entrar.");
      if (errEl) {
        errEl.textContent = msg;
        errEl.hidden = false;
      }
      announce(msg, "alert");
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  }

  async function logout() {
    const btn = $("btn-logout");
    if (btn) btn.disabled = true;
    try {
      const res = await fetch("/auth/logout", { method: "POST", credentials: "same-origin" });
      // 401: a sessão já tinha acabado no servidor; o resultado é o mesmo.
      if (!res.ok && res.status !== 401) {
        throw new Error(await errorMessage(res, null, "Não foi possível sair. Tente novamente."));
      }
    } catch (err) {
      showFeedback(describeError(err, "Não foi possível sair. Tente novamente."), "error");
      return;
    } finally {
      if (btn) btn.disabled = false;
    }
    endSession({ clearRoute: true });
  }

  // --- Rotas (#/arquivos, #/resumos, #/resumos/<id>, #/perfil) ---
  function parseRoute() {
    const path = location.hash.replace(/^#\/?/, "");
    if (path === "perfil") return { view: "profile" };
    const match = /^resumos\/([^/?#]+)$/.exec(path);
    if (match) {
      let id = match[1];
      try {
        id = decodeURIComponent(id);
      } catch {
        // mantém o texto como veio
      }
      return { view: "summary", id };
    }
    if (path === "resumos") return { view: "dashboard", section: "summaries" };
    return { view: "dashboard", section: "files" };
  }

  function updateNav(route) {
    const active =
      route.view === "profile"
        ? "perfil"
        : route.view === "summary" || route.section === "summaries"
          ? "resumos"
          : "arquivos";
    for (const link of document.querySelectorAll("#app-nav [data-route]")) {
      if (link.dataset.route === active) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    }
  }

  function renderRoute({ initial = false } = {}) {
    if (!state.user) return;
    const route = parseRoute();
    const previous = state.view;
    state.view = route.view;
    if (route.view !== "summary") {
      // Descarta um GET /resumos/{id} ainda pendente: ele não deve mexer na tela nova.
      requestSeq.summary++;
      state.activeSummary = null;
    }

    hideFeedback();
    if (state.pendingFeedback) {
      showFeedback(state.pendingFeedback.message, state.pendingFeedback.type);
      state.pendingFeedback = null;
    }

    showView(route.view);
    updateNav(route);

    if (route.view === "dashboard") {
      document.title = DEFAULT_TITLE;
      const showFiles = route.section === "files";
      $("files-panel").hidden = !showFiles;
      $("summaries-panel").hidden = showFiles;
      $("dash-grid").classList.add("is-single-panel");
      $("dash-title").textContent = showFiles ? "Meus arquivos" : "Meus resumos";
      $("dash-subtitle").textContent = showFiles
        ? "Envie e organize seus documentos PDF."
        : "Acompanhe e consulte os resumos gerados.";
      $("btn-upload-shortcut").hidden = !showFiles;
      $("quota-card").hidden = !showFiles;
      if (previous && previous !== "dashboard") {
        // Volta de outra tela: atualiza as listas (um resumo pode ter sido excluído).
        loadFiles(state.filesOffset);
        loadSummaries(state.summariesOffset);
      }
      if (route.section && !initial) {
        focusHeading($(route.section === "files" ? "heading-files" : "heading-summaries"));
      } else if (route.section) {
        $(route.section === "files" ? "heading-files" : "heading-summaries")?.scrollIntoView({ block: "start" });
      }
    } else if (route.view === "summary") {
      loadSummaryPage(route.id);
    } else if (route.view === "profile") {
      document.title = "Perfil | Resumos TCA";
      renderProfile();
      refreshProfile();
      if (!initial) focusHeading($("profile-title"));
    }
  }

  // --- Arquivos PDF (Issue #17) ---
  async function loadFiles(offset = state.filesOffset) {
    const seq = ++requestSeq.files;
    try {
      const res = await apiFetch(`/arquivos?deslocamento=${offset}`, { cache: "no-store" });
      if (seq !== requestSeq.files) return;
      if (!res.ok) throw new Error(await errorMessage(res, null, "Não foi possível carregar os PDFs."));
      const data = await res.json();
      if (seq !== requestSeq.files) return;

      // Se a página ficou vazia (exclusão), volta uma página.
      if ((data.arquivos || []).length === 0 && offset > 0) {
        await loadFiles(Math.max(0, offset - PAGE_SIZE));
        return;
      }

      state.filesOffset = offset;
      state.files = data.arquivos || [];
      state.filesTotal = data.total ?? 0;
      renderQuota(data.usado_bytes ?? 0, data.cota_bytes ?? 500 * 1024 * 1024);
      renderFilesList();
      updateSelectionBar();
    } catch (err) {
      if (err instanceof SessionExpiredError || seq !== requestSeq.files) return;
      showFeedback(describeError(err, "Erro ao carregar a lista de PDFs."), "error");
    }
  }

  function renderQuota(usado, cota) {
    const textEl = $("quota-text");
    const fillEl = $("quota-fill");
    const barEl = $("quota-bar");
    const pct = cota > 0 ? Math.min(100, (usado / cota) * 100) : 0;
    if (textEl) {
      textEl.textContent = `${formatBytes(usado)} de ${formatBytes(cota)} (${pct.toFixed(0)}%)`;
    }
    if (barEl) barEl.setAttribute("aria-valuenow", pct.toFixed(0));
    if (fillEl) {
      fillEl.style.width = `${pct}%`;
      fillEl.classList.toggle("is-warning", pct >= 85);
    }
  }

  function makeButton(label, className, onClick) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = className;
    btn.textContent = label;
    btn.addEventListener("click", onClick);
    return btn;
  }

  // As listas são redesenhadas a cada mudança; guarda qual controle tinha o foco para
  // devolvê-lo depois (ou ao primeiro controle habilitado da mesma linha).
  function captureListFocus(listEl) {
    const active = document.activeElement;
    if (!listEl || !active || !listEl.contains(active)) return null;
    return { key: active.dataset.focusKey || null, row: active.closest("[data-row]")?.dataset.row || null };
  }

  function restoreListFocus(listEl, saved, fallbackHeadingId) {
    if (!saved || !listEl) return;
    const byKey = saved.key && listEl.querySelector(`[data-focus-key="${CSS.escape(saved.key)}"]`);
    if (byKey && !byKey.disabled) {
      byKey.focus();
      return;
    }
    const inRow =
      saved.row &&
      listEl.querySelector(`[data-row="${CSS.escape(saved.row)}"] :is(button, a, input):not(:disabled)`);
    if (inRow) {
      inRow.focus();
      return;
    }
    $(fallbackHeadingId)?.focus({ preventScroll: true });
  }

  function renderFilesList() {
    const listEl = $("files-list");
    const metaEl = $("files-total-meta");
    const pageInfoEl = $("files-page-info");
    const prevBtn = $("files-prev");
    const nextBtn = $("files-next");

    if (metaEl) {
      metaEl.textContent = `${state.filesTotal} ${state.filesTotal === 1 ? "arquivo" : "arquivos"}`;
    }
    if (!listEl) return;
    const savedFocus = captureListFocus(listEl);
    listEl.textContent = "";

    if (state.files.length === 0) {
      const empty = document.createElement("li");
      empty.className = "empty-state";
      empty.textContent = "Nenhum PDF enviado ainda. Envie um arquivo acima para começar.";
      listEl.appendChild(empty);
    } else {
      for (const file of state.files) {
        const isSelected = state.selectedFiles.has(file.id);
        const li = document.createElement("li");
        li.className = `file-item${isSelected ? " is-selected" : ""}`;
        li.dataset.row = file.id;

        const left = document.createElement("div");
        left.className = "file-left";

        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.className = "file-checkbox";
        checkbox.checked = isSelected;
        checkbox.disabled = state.isGenerating;
        checkbox.setAttribute("aria-label", `Selecionar ${file.nome}`);
        checkbox.dataset.focusKey = `${file.id}|selecionar`;
        checkbox.addEventListener("change", () => toggleFileSelection(file));

        const info = document.createElement("div");
        info.className = "item-info";
        const title = document.createElement("span");
        title.className = "item-title";
        title.title = file.nome;
        title.textContent = file.nome;
        const sub = document.createElement("div");
        sub.className = "item-sub";
        sub.textContent = `${formatBytes(file.tamanho_bytes)} · Enviado em ${formatDate(file.enviado_em)}`;
        info.append(title, sub);
        left.append(checkbox, info);

        const actions = document.createElement("div");
        actions.className = "item-actions";

        const btnSummarize = makeButton("Resumir…", "btn btn-primary btn-sm", () =>
          generateSummary([file.id], {
            fromSelection: false,
            label: `o resumo de "${file.nome}"`,
            subtitle: file.nome,
          }),
        );
        btnSummarize.disabled = state.isGenerating;
        btnSummarize.setAttribute("aria-label", `Resumir ${file.nome}`);
        btnSummarize.dataset.focusKey = `${file.id}|resumir`;

        const btnFilter = makeButton("Resumos", "btn btn-secondary btn-sm", () =>
          filterSummariesByFile(file.id, file.nome),
        );
        btnFilter.title = "Ver os resumos deste PDF";
        btnFilter.setAttribute("aria-label", `Resumos de ${file.nome}`);
        btnFilter.dataset.focusKey = `${file.id}|filtrar`;

        const btnOpen = document.createElement("a");
        btnOpen.className = "btn btn-secondary btn-sm";
        btnOpen.href = `/arquivos/${encodeURIComponent(file.id)}/pdf`;
        btnOpen.target = "_blank";
        btnOpen.rel = "noopener";
        btnOpen.textContent = "Abrir";
        btnOpen.setAttribute("aria-label", `Abrir ${file.nome} em nova aba`);
        btnOpen.dataset.focusKey = `${file.id}|abrir`;

        const btnDelete = makeButton("Excluir", "btn btn-danger btn-sm", () => deleteFile(file));
        btnDelete.setAttribute("aria-label", `Excluir ${file.nome}`);
        btnDelete.dataset.focusKey = `${file.id}|excluir`;

        actions.append(btnSummarize, btnFilter, btnOpen, btnDelete);
        li.append(left, actions);
        listEl.appendChild(li);
      }
    }

    restoreListFocus(listEl, savedFocus, "heading-files");

    const totalPages = Math.max(1, Math.ceil(state.filesTotal / PAGE_SIZE));
    const currentPage = Math.floor(state.filesOffset / PAGE_SIZE) + 1;
    if (pageInfoEl) pageInfoEl.textContent = `Página ${currentPage} de ${totalPages}`;
    if (prevBtn) prevBtn.disabled = state.filesOffset === 0;
    if (nextBtn) nextBtn.disabled = state.filesOffset + PAGE_SIZE >= state.filesTotal;
  }

  function toggleFileSelection(file) {
    if (state.selectedFiles.has(file.id)) {
      state.selectedFiles.delete(file.id);
    } else {
      if (state.selectedFiles.size >= MAX_INTEGRATED_FILES) {
        showFeedback(`Você pode selecionar no máximo ${MAX_INTEGRATED_FILES} PDFs por resumo integrado.`, "error");
        renderFilesList();
        return;
      }
      state.selectedFiles.set(file.id, file.nome);
    }
    renderFilesList();
    updateSelectionBar();
  }

  function updateSelectionBar() {
    const bar = $("selection-bar");
    const label = $("selection-count");
    const genBtn = $("btn-generate-selection");
    const clearBtn = $("btn-clear-selection");
    if (!bar || !label || !genBtn) return;

    const count = state.selectedFiles.size;
    bar.hidden = count === 0;
    if (clearBtn) clearBtn.disabled = state.isGenerating;
    if (count === 0) return;

    const names = Array.from(state.selectedFiles.values()).join(", ");
    // A seleção serve só ao resumo integrado: o resumo de um PDF é o "Resumir…" da linha.
    label.textContent =
      count === 1
        ? `1 PDF selecionado: ${names}. Selecione mais PDFs para um resumo integrado.`
        : `${count} PDFs selecionados: ${names}`;
    genBtn.hidden = count < 2;
    genBtn.disabled = state.isGenerating;
    genBtn.textContent = state.isGenerating ? "Gerando resumo..." : `Resumo integrado (${count} PDFs)…`;
  }

  function setUploading(uploading, fileName = "") {
    state.isUploading = uploading;
    const dropzone = $("upload-dropzone");
    const dropLabel = $("upload-status-text");
    if (dropzone) {
      dropzone.classList.toggle("is-busy", uploading);
      dropzone.setAttribute("aria-disabled", String(uploading));
      dropzone.setAttribute("aria-busy", String(uploading));
    }
    if (dropLabel) {
      dropLabel.textContent = uploading
        ? `Enviando "${fileName}"...`
        : "Clique para escolher um PDF ou arraste aqui (até 50 MB)";
    }
    const shortcut = $("btn-upload-shortcut");
    if (shortcut) shortcut.disabled = uploading;
  }

  function openFilePicker() {
    if (state.isUploading) {
      showFeedback("Aguarde o envio atual terminar antes de enviar outro PDF.", "error");
      return;
    }
    $("pdf-file-input")?.click();
  }

  async function uploadPdfFile(file) {
    if (!file) return;
    if (state.isUploading) {
      showFeedback("Aguarde o envio atual terminar antes de enviar outro PDF.", "error");
      return;
    }
    const owner = state;
    hideFeedback();

    if (file.size === 0) {
      showFeedback("O arquivo selecionado está vazio.", "error");
      return;
    }
    if (file.size > MAX_PDF_BYTES) {
      showFeedback("O arquivo ultrapassa o limite máximo de 50 MB por PDF.", "error");
      return;
    }

    setUploading(true, file.name);
    showLoadingModal({
      title: "Enviando PDF",
      description: `Transferindo "${file.name}" para o servidor...`,
    });
    try {
      // Confere a assinatura %PDF- antes de enviar o arquivo inteiro.
      try {
        const header = new TextDecoder("ascii").decode(await file.slice(0, 5).arrayBuffer());
        if (header !== "%PDF-") {
          if (state === owner) showFeedback("O arquivo selecionado não é um PDF válido.", "error");
          return;
        }
      } catch {
        // deixa o servidor validar se a leitura local falhar
      }
      if (state !== owner) return;

      const res = await apiFetch(`/arquivos?nome=${encodeURIComponent(file.name)}`, {
        method: "POST",
        headers: { "Content-Type": "application/pdf" },
        body: file,
      });
      if (!res.ok) throw new Error(await errorMessage(res, "upload", "Falha ao enviar o PDF."));
      const created = await res.json();
      if (state !== owner) return;
      showFeedback(`PDF "${created.nome}" enviado com sucesso.`, "success");
      await loadFiles(0);
    } catch (err) {
      if (err instanceof SessionExpiredError || state !== owner) return;
      showFeedback(describeError(err, "Erro ao enviar o PDF."), "error");
    } finally {
      if (state === owner) {
        setUploading(false);
        hideLoadingModal();
      }
    }
  }

  async function deleteFile(file) {
    if (!window.confirm(`Excluir o PDF "${file.nome}"? Os resumos já gerados continuarão salvos.`)) {
      return;
    }
    const owner = state;
    hideFeedback();
    try {
      const res = await apiFetch(`/arquivos/${encodeURIComponent(file.id)}`, { method: "DELETE" });
      // 202: a exclusão do arquivo em disco termina em segundo plano.
      if (!res.ok) throw new Error(await errorMessage(res, null, "Não foi possível excluir o PDF."));
      if (state !== owner) return;
      state.selectedFiles.delete(file.id);
      updateSelectionBar();
      if (state.filterFileId === file.id) {
        state.filterFileId = null;
        state.filterFileName = null;
      }
      showFeedback(`PDF "${file.nome}" excluído.`, "success");
      await Promise.all([loadFiles(state.filesOffset), loadSummaries(0)]);
    } catch (err) {
      if (err instanceof SessionExpiredError || state !== owner) return;
      showFeedback(describeError(err, "Erro ao excluir o PDF."), "error");
    }
  }

  // --- Resumos (Issue #18) ---
  function setGenerating(generating, message = null) {
    state.isGenerating = generating;
    state.generatingMessage = generating ? message : null;
    renderFilesList();
    updateSelectionBar();
    $("dash-grid")?.setAttribute("aria-busy", String(generating));
    const regenerateBtn = $("summary-regenerate-btn");
    if (regenerateBtn) {
      regenerateBtn.disabled = generating;
      regenerateBtn.textContent = generating ? "Regerando..." : "Regerar…";
    }
  }

  // --- Diálogo de opções do resumo (#33) ---
  // Resolve com { detalhamento, relacionados, modelo } ou null se o usuário cancelar.
  function askSummaryOptions({ count, initial = {}, subtitle = "", confirmLabel = "Gerar", showOrderHint = true }) {
    const dialog = $("summary-options");
    const form = $("summary-options-form");
    const integrated = count > 1;
    const defaultModel = state.defaultModel || DEFAULT_MODELS[0];
    const initialModel = initial.modelo && state.models.includes(initial.modelo) ? initial.modelo : defaultModel;
    const fallback = {
      detalhamento: initial.detalhamento || "padrao",
      relacionados: integrated && Boolean(initial.relacionados),
      modelo: initialModel,
    };
    if (!dialog || !form || typeof dialog.showModal !== "function") return Promise.resolve(fallback);

    renderModelOptions();
    $("summary-options-relation").hidden = !integrated;
    $("summary-options-order-hint").hidden = !showOrderHint;
    $("summary-options-subtitle").textContent = subtitle;
    $("summary-options-confirm").textContent = confirmLabel;
    form.elements.detalhamento.value = fallback.detalhamento;
    form.elements.relacionados.value = fallback.relacionados ? "sim" : "nao";
    if (form.elements.modelo) form.elements.modelo.value = fallback.modelo;

    return new Promise((resolve) => {
      dialog.addEventListener(
        "close",
        () => {
          if (dialog.returnValue !== "ok") {
            resolve(null);
            return;
          }
          resolve({
            detalhamento: form.elements.detalhamento.value,
            relacionados: integrated && form.elements.relacionados.value === "sim",
            modelo: form.elements.modelo?.value || defaultModel,
          });
        },
        { once: true },
      );
      dialog.returnValue = "";
      dialog.showModal();
      const firstGroup = integrated ? "relacionados" : "detalhamento";
      form.querySelector(`input[name="${firstGroup}"]:checked`)?.focus();
    });
  }

  function closeSummaryOptions() {
    const dialog = $("summary-options");
    if (dialog?.open) dialog.close("");
  }

  async function generateSummary(ids, { fromSelection, label, subtitle }) {
    if (state.isGenerating || ids.length === 0) return;
    const owner = state;
    const integrated = ids.length > 1;
    const options = await askSummaryOptions({ count: ids.length, subtitle });
    if (!options || state !== owner || state.isGenerating) return;

    const loadingMessage = `Gerando ${label} com o Gemini... isso pode levar alguns segundos.`;
    setGenerating(true, loadingMessage);
    showFeedback(loadingMessage, "loading");
    showLoadingModal({
      title: integrated ? "Gerando resumo integrado" : "Gerando resumo",
      description: "Extraindo texto e analisando a estrutura do documento...",
      stages: GENERATION_STAGES,
    });

    try {
      const res = await apiFetch(integrated ? "/resumos/integrado" : "/resumos/arquivo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          integrated
            ? {
                arquivo_ids: ids,
                detalhamento: options.detalhamento,
                relacionados: options.relacionados,
                modelo: options.modelo,
              }
            : { arquivo_id: ids[0], detalhamento: options.detalhamento, modelo: options.modelo },
        ),
      });
      if (!res.ok) {
        throw new Error(
          await errorMessage(
            res,
            "generate",
            integrated ? "Não foi possível gerar o resumo integrado." : "Não foi possível gerar o resumo.",
          ),
        );
      }
      const resumo = await res.json();
      if (state !== owner) return; // houve logout durante a geração
      if (fromSelection) state.selectedFiles.clear();
      setGenerating(false);
      loadSummaries(0);
      navigate(`#/resumos/${resumo.id}`);
    } catch (err) {
      if (err instanceof SessionExpiredError || state !== owner) return;
      setGenerating(false);
      showFeedback(describeError(err, "Erro ao gerar o resumo."), "error");
    } finally {
      if (state === owner) {
        if (state.isGenerating) setGenerating(false);
        hideLoadingModal();
      }
    }
  }

  function generateFromSelection() {
    const ids = Array.from(state.selectedFiles.keys());
    if (ids.length < 2) return; // um PDF só: "Resumir…" na linha do arquivo
    generateSummary(ids, {
      fromSelection: true,
      label: `o resumo integrado de ${ids.length} PDFs`,
      subtitle: `${ids.length} PDFs, nesta ordem: ${Array.from(state.selectedFiles.values()).join(", ")}`,
    });
  }

  async function regenerateSummary() {
    const resumo = state.activeSummary;
    if (!resumo || state.isGenerating) return;
    const owner = state;
    const count = (resumo.origens || []).length;
    const options = await askSummaryOptions({
      count,
      initial: {
        detalhamento: resumo.detalhamento,
        relacionados: resumo.relacionados,
        modelo: resumo.modelo,
      },
      subtitle: "A nova versão substitui o resumo atual.",
      confirmLabel: "Regerar",
      showOrderHint: false,
    });
    if (!options || state !== owner || state.isGenerating || state.activeSummary?.id !== resumo.id) return;

    const loadingMessage = "Regerando o resumo com o Gemini... isso pode levar alguns segundos.";
    setGenerating(true, loadingMessage);
    showFeedback(loadingMessage, "loading");
    showLoadingModal({
      title: "Regerando resumo",
      description: "Extraindo texto e analisando a estrutura do documento...",
      stages: GENERATION_STAGES,
    });
    try {
      const res = await apiFetch(`/resumos/${encodeURIComponent(resumo.id)}/regerar`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          count > 1 ? options : { detalhamento: options.detalhamento, modelo: options.modelo },
        ),
      });
      if (!res.ok) throw new Error(await errorMessage(res, "regenerate", "Não foi possível regerar o resumo."));
      const novo = await res.json();
      if (state !== owner) return;
      setGenerating(false);
      if (state.activeSummary?.id === novo.id) {
        state.activeSummary = novo;
        renderSummaryPage(novo);
        $("summary-title")?.focus({ preventScroll: true });
      }
      showFeedback("Resumo regerado com as novas opções.", "success");
      loadSummaries(0);
    } catch (err) {
      if (err instanceof SessionExpiredError || state !== owner) return;
      setGenerating(false);
      showFeedback(describeError(err, "Erro ao regerar o resumo."), "error");
    } finally {
      if (state === owner) {
        if (state.isGenerating) setGenerating(false);
        hideLoadingModal();
      }
    }
  }

  async function loadSummaries(offset = state.summariesOffset) {
    const seq = ++requestSeq.summaries;
    const filterId = state.filterFileId;
    try {
      const params = new URLSearchParams({ deslocamento: String(offset) });
      if (filterId) params.set("arquivo_id", filterId);
      const res = await apiFetch(`/resumos?${params.toString()}`, { cache: "no-store" });
      if (seq !== requestSeq.summaries) return;

      if (res.status === 404 && filterId) {
        // O PDF do filtro foi excluído: remove o filtro e lista todos.
        if (state.filterFileId === filterId) {
          state.filterFileId = null;
          state.filterFileName = null;
        }
        await loadSummaries(0);
        return;
      }
      if (!res.ok) throw new Error(await errorMessage(res, null, "Não foi possível carregar os resumos."));

      const data = await res.json();
      if (seq !== requestSeq.summaries) return;

      if ((data.resumos || []).length === 0 && offset > 0) {
        await loadSummaries(Math.max(0, offset - PAGE_SIZE));
        return;
      }

      state.summariesOffset = offset;
      state.summaries = data.resumos || [];
      state.summariesTotal = data.total ?? 0;
      renderFilterChip();
      renderSummariesList();
    } catch (err) {
      if (err instanceof SessionExpiredError || seq !== requestSeq.summaries) return;
      showFeedback(describeError(err, "Erro ao carregar os resumos."), "error");
    }
  }

  function filterSummariesByFile(fileId, fileName) {
    state.filterFileId = fileId;
    state.filterFileName = fileName;
    renderFilterChip();
    navigate("#/resumos");
    loadSummaries(0);
  }

  function clearSummaryFilter() {
    state.filterFileId = null;
    state.filterFileName = null;
    renderFilterChip();
    loadSummaries(0);
  }

  function renderFilterChip() {
    const chip = $("summaries-filter-chip");
    const label = $("summaries-filter-label");
    if (!chip || !label) return;
    if (state.filterFileId) {
      label.textContent = `Filtrando por: ${state.filterFileName}`;
      chip.hidden = false;
    } else {
      chip.hidden = true;
    }
  }

  function summaryTitle(resumo) {
    const origens = resumo.origens || [];
    return origens.length > 1
      ? `Integrado (${origens.length}): ${origens.map((o) => o.nome).join(", ")}`
      : origens[0]?.nome || "Resumo de documento";
  }

  function renderSummariesList() {
    const listEl = $("summaries-list");
    const metaEl = $("summaries-total-meta");
    const pageInfoEl = $("summaries-page-info");
    const prevBtn = $("summaries-prev");
    const nextBtn = $("summaries-next");

    if (metaEl) {
      metaEl.textContent = `${state.summariesTotal} ${state.summariesTotal === 1 ? "resumo" : "resumos"}`;
    }
    if (!listEl) return;
    const savedFocus = captureListFocus(listEl);
    listEl.textContent = "";

    if (state.summaries.length === 0) {
      const empty = document.createElement("li");
      empty.className = "empty-state";
      empty.textContent = state.filterFileId
        ? "Nenhum resumo encontrado para este PDF."
        : "Nenhum resumo gerado ainda. Acesse Arquivos para selecionar PDFs.";
      listEl.appendChild(empty);
    } else {
      for (const resumo of state.summaries) {
        const isIntegrado = (resumo.origens || []).length > 1;
        const titulo = summaryTitle(resumo);
        const href = `#/resumos/${encodeURIComponent(resumo.id)}`;

        const li = document.createElement("li");
        li.className = "summary-item";
        li.dataset.row = resumo.id;

        const info = document.createElement("div");
        info.className = "item-info";
        const titleEl = document.createElement("a");
        titleEl.className = "item-title item-link";
        titleEl.href = href;
        titleEl.title = titulo;
        titleEl.textContent = titulo;

        const sub = document.createElement("div");
        sub.className = "item-sub";
        const tipoBadge = document.createElement("span");
        tipoBadge.className = "badge";
        tipoBadge.textContent = isIntegrado ? "Integrado" : "Arquivo único";
        sub.appendChild(tipoBadge);
        if (resumo.entrada_truncada) {
          const truncBadge = document.createElement("span");
          truncBadge.className = "badge badge-warn";
          truncBadge.textContent = "Resumo parcial";
          sub.appendChild(truncBadge);
        }
        if (resumo.modelo) {
          const modelBadge = document.createElement("span");
          modelBadge.className = "badge badge-muted";
          modelBadge.textContent = formatModelName(resumo.modelo);
          sub.appendChild(modelBadge);
        }
        if (typeof resumo.tempo_geracao_s === "number") {
          const timeBadge = document.createElement("span");
          timeBadge.className = `badge ${resumo.dentro_da_meta === false ? "badge-warn" : "badge-success"}`;
          timeBadge.textContent = formatDuration(resumo.tempo_geracao_s);
          timeBadge.title = resumo.dentro_da_meta === false ? "Acima da meta de 30 s" : "Dentro da meta (< 30 s)";
          sub.appendChild(timeBadge);
        }
        const dateSpan = document.createElement("span");
        dateSpan.textContent = formatDate(resumo.criado_em);
        sub.appendChild(dateSpan);
        info.append(titleEl, sub);

        const actions = document.createElement("div");
        actions.className = "item-actions";
        const btnRead = document.createElement("a");
        btnRead.className = "btn btn-primary btn-sm";
        btnRead.href = href;
        btnRead.textContent = "Ler";
        btnRead.setAttribute("aria-label", `Ler resumo: ${titulo}`);
        btnRead.dataset.focusKey = `${resumo.id}|ler`;
        const btnDelete = makeButton("Excluir", "btn btn-danger btn-sm", () => deleteSummary(resumo.id));
        btnDelete.setAttribute("aria-label", `Excluir resumo: ${titulo}`);
        btnDelete.dataset.focusKey = `${resumo.id}|excluir`;
        actions.append(btnRead, btnDelete);

        li.append(info, actions);
        listEl.appendChild(li);
      }
    }

    restoreListFocus(listEl, savedFocus, "heading-summaries");

    const totalPages = Math.max(1, Math.ceil(state.summariesTotal / PAGE_SIZE));
    const currentPage = Math.floor(state.summariesOffset / PAGE_SIZE) + 1;
    if (pageInfoEl) pageInfoEl.textContent = `Página ${currentPage} de ${totalPages}`;
    if (prevBtn) prevBtn.disabled = state.summariesOffset === 0;
    if (nextBtn) nextBtn.disabled = state.summariesOffset + PAGE_SIZE >= state.summariesTotal;
  }

  async function deleteSummary(resumoId) {
    if (!window.confirm("Excluir este resumo permanentemente?")) return false;
    const owner = state;
    hideFeedback();
    try {
      const res = await apiFetch(`/resumos/${encodeURIComponent(resumoId)}`, { method: "DELETE" });
      if (!res.ok && res.status !== 404) {
        throw new Error(await errorMessage(res, null, "Não foi possível excluir o resumo."));
      }
      if (state !== owner) return false;
      if (state.view === "summary") {
        navigate("#/resumos", { message: "Resumo excluído.", type: "success" });
      } else {
        showFeedback("Resumo excluído.", "success");
        await loadSummaries(state.summariesOffset);
      }
      return true;
    } catch (err) {
      if (!(err instanceof SessionExpiredError) && state === owner) {
        showFeedback(describeError(err, "Erro ao excluir o resumo."), "error");
      }
      return false;
    }
  }

  // --- Página do resumo (#/resumos/<id>) ---
  function setSummaryPageState(status, message = "") {
    const loading = $("summary-loading");
    const error = $("summary-error");
    const article = $("summary-article");
    if (loading) loading.hidden = status !== "loading";
    if (error) error.hidden = status !== "error";
    if (article) article.hidden = status !== "ready";
    if (status === "error") {
      const text = $("summary-error-text");
      if (text) text.textContent = message;
      document.title = "Resumo não encontrado | Resumos TCA";
      $("summary-error-title")?.focus();
    }
  }

  async function loadSummaryPage(id) {
    const seq = ++requestSeq.summary;
    state.activeSummary = null;
    document.title = "Resumo | Resumos TCA";
    setSummaryPageState("loading");

    if (!UUID_RE.test(id)) {
      setSummaryPageState("error", "Resumo não encontrado. Confira o endereço ou volte à lista de resumos.");
      announce("Resumo não encontrado.", "alert");
      return;
    }

    try {
      const res = await apiFetch(`/resumos/${encodeURIComponent(id)}`, { cache: "no-store" });
      if (seq !== requestSeq.summary) return;
      if (res.status === 404) {
        setSummaryPageState("error", "Resumo não encontrado. Ele pode ter sido excluído.");
        return;
      }
      if (!res.ok) throw new Error(await errorMessage(res, null, "Não foi possível carregar o resumo."));
      const resumo = await res.json();
      if (seq !== requestSeq.summary) return;
      state.activeSummary = resumo;
      renderSummaryPage(resumo);
      setSummaryPageState("ready");
      $("summary-title")?.focus({ preventScroll: true });
      window.scrollTo({ top: 0 });
    } catch (err) {
      if (err instanceof SessionExpiredError || seq !== requestSeq.summary) return;
      setSummaryPageState("error", describeError(err, "Não foi possível carregar o resumo."));
    }
  }

  function renderSummaryPage(resumo) {
    const origens = resumo.origens || [];
    const isIntegrado = origens.length > 1;
    const title = isIntegrado ? "Resumo integrado" : "Resumo";
    document.title = `${title} | Resumos TCA`;

    $("summary-kind").textContent = isIntegrado ? `RESUMO DE ${origens.length} PDFs` : "RESUMO DE 1 PDF";
    $("summary-title").textContent = title;
    $("summary-date").textContent = `Gerado em ${formatDate(resumo.criado_em)}`;
    $("summary-partial").hidden = !resumo.entrada_truncada;

    const chips = $("summary-option-chips");
    chips.textContent = "";
    const chipItems = [{ text: `Detalhamento: ${DETAIL_LABELS[resumo.detalhamento] || "Padrão"}`, cls: "badge" }];
    if (isIntegrado) {
      chipItems.push({
        text: resumo.relacionados ? "Documentos relacionados" : "Documentos independentes",
        cls: "badge",
      });
    }
    if (resumo.modelo) {
      chipItems.push({ text: `Modelo: ${formatModelName(resumo.modelo)}`, cls: "badge" });
    }
    if (typeof resumo.tempo_geracao_s === "number") {
      const ok = resumo.dentro_da_meta !== false;
      chipItems.push({
        text: `${formatDuration(resumo.tempo_geracao_s)} · ${ok ? "Dentro da meta (< 30 s)" : "Acima da meta (≥ 30 s)"}`,
        cls: ok ? "badge badge-success" : "badge badge-warn",
      });
    }
    for (const { text, cls } of chipItems) {
      const chip = document.createElement("span");
      chip.className = cls;
      chip.textContent = text;
      chips.appendChild(chip);
    }

    const list = $("summary-origins");
    list.textContent = "";
    for (const origem of origens) {
      const li = document.createElement("li");
      li.className = "origin-item";
      const name = document.createElement("span");
      name.className = "origin-name";
      name.textContent = origem.nome;
      li.appendChild(name);
      if (origem.arquivo_id) {
        const link = document.createElement("a");
        link.className = "nav-link origin-link";
        link.href = `/arquivos/${encodeURIComponent(origem.arquivo_id)}/pdf`;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = "Abrir PDF";
        link.setAttribute("aria-label", `Abrir PDF ${origem.nome} em nova aba`);
        li.appendChild(link);
      } else {
        const badge = document.createElement("span");
        badge.className = "badge badge-muted";
        badge.textContent = "PDF excluído";
        li.appendChild(badge);
      }
      list.appendChild(li);
    }

    $("summary-body").innerHTML = renderMarkdownSafe(resumo.conteudo);
  }

  function filenameFromDisposition(header) {
    if (!header) return null;
    const star = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(header);
    if (star) {
      try {
        return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ""));
      } catch {
        // cai para o filename simples
      }
    }
    const plain = /filename="?([^";]+)"?/i.exec(header);
    return plain ? plain[1].trim() : null;
  }

  function resetDownloadButton() {
    const btn = $("summary-download-btn");
    if (!btn) return;
    btn.disabled = false;
    btn.removeAttribute("aria-busy");
    btn.textContent = "Baixar PDF";
  }

  async function downloadSummaryPdf() {
    const resumo = state.activeSummary;
    const btn = $("summary-download-btn");
    if (!resumo || state.isDownloading) return;
    const owner = state;
    state.isDownloading = true;
    if (btn) {
      btn.disabled = true;
      btn.setAttribute("aria-busy", "true");
      btn.textContent = "Gerando PDF...";
    }
    hideFeedback();
    announce("Gerando o PDF do resumo...");
    showLoadingModal({
      title: "Gerando PDF do resumo",
      description: "Formatando o documento para download...",
    });
    try {
      const res = await apiFetch(`/resumos/${encodeURIComponent(resumo.id)}/pdf`, { cache: "no-store" });
      if (!res.ok) throw new Error(await errorMessage(res, "download", "Não foi possível baixar o PDF."));
      const blob = await res.blob();
      if (state !== owner) return; // houve logout: não salva o PDF da conta anterior
      const fileName =
        filenameFromDisposition(res.headers.get("Content-Disposition")) || `resumo-${dateStamp(resumo.criado_em)}.pdf`;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = fileName;
      link.hidden = true;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
      showFeedback(`Download de "${fileName}" iniciado.`, "success");
    } catch (err) {
      if (err instanceof SessionExpiredError || state !== owner) return;
      showFeedback(describeError(err, "Erro ao baixar o PDF."), "error");
    } finally {
      if (state === owner) {
        state.isDownloading = false;
        resetDownloadButton();
        hideLoadingModal();
      }
    }
  }

  async function copySummaryMarkdown() {
    const text = state.activeSummary?.conteudo;
    if (!text) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        // Fallback para páginas fora de contexto seguro (HTTP sem localhost).
        const area = document.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        const ok = document.execCommand("copy");
        area.remove();
        if (!ok) throw new Error();
      }
      showFeedback("Texto em Markdown copiado para a área de transferência.", "success");
    } catch {
      showFeedback("Não foi possível copiar o texto.", "error");
    }
  }

  // --- Perfil (#/perfil) ---
  function renderProfile() {
    const user = state.user;
    if (!user) return;
    renderAvatar($("profile-avatar"), user);
    $("profile-name").textContent = user.nome_completo || "—";
    $("profile-username").textContent = user.username || "—";
    $("profile-email").textContent = user.email || "—";
    $("profile-description").textContent = user.descricao || "Sem descrição.";
    $("profile-created").textContent = formatDate(user.criado_em) || "—";
  }

  async function refreshProfile() {
    const seq = ++requestSeq.profile;
    try {
      const res = await apiFetch("/auth/eu", { cache: "no-store" });
      if (seq !== requestSeq.profile || !res.ok) return;
      const user = await res.json();
      if (seq !== requestSeq.profile || !state.user) return;
      state.user = user;
      renderUserControls();
      if (state.view === "profile") renderProfile();
    } catch {
      // mantém os dados já exibidos
    }
  }

  // --- Eventos ---
  function bindEvents() {
    const dropzone = $("upload-dropzone");
    const fileInput = $("pdf-file-input");

    if (dropzone && fileInput) {
      dropzone.addEventListener("click", openFilePicker);
      dropzone.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openFilePicker();
        }
      });
      dropzone.addEventListener("dragover", (e) => {
        e.preventDefault();
        if (!state.isUploading) dropzone.classList.add("is-dragover");
      });
      dropzone.addEventListener("dragleave", () => dropzone.classList.remove("is-dragover"));
      dropzone.addEventListener("drop", (e) => {
        e.preventDefault();
        dropzone.classList.remove("is-dragover");
        const file = e.dataTransfer?.files?.[0];
        if (file) uploadPdfFile(file);
      });
      fileInput.addEventListener("change", () => {
        const file = fileInput.files?.[0];
        // Limpa o input já: assim escolher o mesmo arquivo de novo sempre dispara "change".
        fileInput.value = "";
        if (file) uploadPdfFile(file);
      });
    }

    $("btn-upload-shortcut")?.addEventListener("click", openFilePicker);
    $("btn-generate-selection")?.addEventListener("click", generateFromSelection);
    $("btn-clear-selection")?.addEventListener("click", () => {
      state.selectedFiles.clear();
      renderFilesList();
      updateSelectionBar();
    });

    $("files-prev")?.addEventListener("click", () => loadFiles(Math.max(0, state.filesOffset - PAGE_SIZE)));
    $("files-next")?.addEventListener("click", () => loadFiles(state.filesOffset + PAGE_SIZE));
    $("summaries-prev")?.addEventListener("click", () =>
      loadSummaries(Math.max(0, state.summariesOffset - PAGE_SIZE)),
    );
    $("summaries-next")?.addEventListener("click", () => loadSummaries(state.summariesOffset + PAGE_SIZE));
    $("btn-clear-filter")?.addEventListener("click", clearSummaryFilter);

    $("summary-download-btn")?.addEventListener("click", downloadSummaryPdf);
    $("summary-regenerate-btn")?.addEventListener("click", regenerateSummary);
    $("summary-options-cancel")?.addEventListener("click", closeSummaryOptions);
    $("summary-copy-btn")?.addEventListener("click", copySummaryMarkdown);
    $("summary-delete-btn")?.addEventListener("click", () => {
      if (state.activeSummary) deleteSummary(state.activeSummary.id);
    });

    $("dash-feedback-close")?.addEventListener("click", hideFeedback);
    $("quick-login-form")?.addEventListener("submit", login);
    $("btn-logout")?.addEventListener("click", logout);
    $("btn-retry")?.addEventListener("click", boot);

    // Clicar no item do menu que já está ativo não dispara "hashchange": rola até a seção.
    for (const link of document.querySelectorAll("#app-nav [data-route]")) {
      link.addEventListener("click", () => {
        if (link.getAttribute("href") === location.hash) setTimeout(() => renderRoute(), 0);
      });
    }

    // O link "Pular para o conteúdo" não pode mudar a hash: ela é a rota da tela atual.
    document.querySelector(".skip-link")?.addEventListener("click", (e) => {
      e.preventDefault();
      $("conteudo")?.focus();
    });

    window.addEventListener("hashchange", () => {
      // Só "#/..." (ou hash vazia) é rota; outros fragmentos não trocam de tela.
      if (location.hash && !location.hash.startsWith("#/")) return;
      renderRoute();
    });
  }

  // Ponto de entrada para a tela de login/cadastro da #16, quando ela for integrada.
  window.DashboardTCA = {
    initAfterLogin: (user) => {
      if (user) state.user = user;
      if (state.user) startSession();
    },
    getUser: () => state.user,
    updateUser: (user) => {
      if (!user || !state.user) return;
      state.user = user;
      renderUserControls();
      if (state.view === "profile") renderProfile();
    },
    expireSession: () => endSession({
      message: "Sua sessão expirou. Entre novamente para continuar.",
      clearRoute: true,
    }),
  };

  document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    bindEvents();
    boot();
  });
})();
