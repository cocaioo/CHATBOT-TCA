(() => {
  const PAGE_SIZE = 10;
  const MAX_PDF_BYTES = 50 * 1024 * 1024;
  const MAX_INTEGRATED_FILES = 10;

  const state = {
    user: null,
    filesOffset: 0,
    filesTotal: 0,
    files: [],
    selectedFiles: new Map(), // id -> nome (preserva ordem de seleção)
    summariesOffset: 0,
    summariesTotal: 0,
    summaries: [],
    filterFileId: null,
    filterFileName: null,
    activeSummary: null,
    isUploading: false,
    isGenerating: false,
  };

  // --- Utilitários ---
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

  function showFeedback(message, type = "info") {
    const banner = document.getElementById("dash-feedback");
    const text = document.getElementById("dash-feedback-text");
    if (!banner || !text) return;
    banner.className = "feedback-banner";
    if (type === "error") banner.classList.add("is-error");
    if (type === "success") banner.classList.add("is-success");
    text.textContent = message;
    banner.hidden = false;
  }

  function hideFeedback() {
    const banner = document.getElementById("dash-feedback");
    if (banner) banner.hidden = true;
  }

  async function extractErrorMessage(response, fallback) {
    try {
      const data = await response.json();
      if (typeof data?.detail === "string") return data.detail;
      if (Array.isArray(data?.detail) && data.detail[0]?.msg) return data.detail[0].msg;
    } catch {
      // ignora erro de parse
    }
    return fallback;
  }

  function renderMarkdownSafe(markdownText) {
    const rawHtml = window.marked
      ? window.marked.parse(markdownText || "", { breaks: true, gfm: true })
      : `<pre>${(markdownText || "").replace(/[<>&]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]))}</pre>`;
    return window.DOMPurify ? window.DOMPurify.sanitize(rawHtml) : rawHtml;
  }

  // --- Tema ---
  function initTheme() {
    const btn = document.getElementById("theme-toggle");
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

  // --- Autenticação & Sessão ---
  async function checkSession() {
    try {
      const res = await fetch("/auth/eu", { cache: "no-store" });
      if (!res.ok) {
        showAuthView();
        return false;
      }
      state.user = await res.json();
      showDashboardView();
      return true;
    } catch {
      showAuthView();
      return false;
    }
  }

  function showAuthView() {
    const authSec = document.getElementById("view-auth");
    const dashSec = document.getElementById("view-dashboard");
    const userControls = document.getElementById("topbar-user-controls");
    if (authSec) authSec.hidden = false;
    if (dashSec) dashSec.hidden = true;
    if (userControls) userControls.hidden = true;
  }

  function showDashboardView() {
    const authSec = document.getElementById("view-auth");
    const dashSec = document.getElementById("view-dashboard");
    const userControls = document.getElementById("topbar-user-controls");
    if (authSec) authSec.hidden = true;
    if (dashSec) dashSec.hidden = false;
    if (userControls) userControls.hidden = false;

    const nameEl = document.getElementById("topbar-username");
    const avatarEl = document.getElementById("topbar-avatar");
    if (nameEl && state.user) {
      nameEl.textContent = state.user.username;
    }
    if (avatarEl && state.user) {
      if (state.user.imagem_perfil_url) {
        avatarEl.innerHTML = `<img class="user-avatar" src="${state.user.imagem_perfil_url}" alt="">`;
      } else {
        avatarEl.textContent = (state.user.nome_completo || state.user.username || "?")[0].toUpperCase();
      }
    }
  }

  // --- Arquivos PDF (Issue #17) ---
  async function loadFiles(offset = state.filesOffset) {
    try {
      const res = await fetch(`/arquivos?deslocamento=${offset}`, { cache: "no-store" });
      if (res.status === 401) {
        showAuthView();
        return;
      }
      if (!res.ok) throw new Error("Não foi possível carregar os PDFs.");
      const data = await res.json();
      state.filesOffset = offset;
      state.files = data.arquivos || [];
      state.filesTotal = data.total ?? 0;

      // Se a página atual ficou vazia após exclusão, volta uma página
      if (state.files.length === 0 && offset > 0) {
        await loadFiles(Math.max(0, offset - PAGE_SIZE));
        return;
      }

      renderQuota(data.usado_bytes ?? 0, data.cota_bytes ?? 500 * 1024 * 1024);
      renderFilesList();
      updateSelectionBar();
    } catch (err) {
      showFeedback(err.message || "Erro ao carregar a lista de arquivos.", "error");
    }
  }

  function renderQuota(usado, cota) {
    const textEl = document.getElementById("quota-text");
    const fillEl = document.getElementById("quota-fill");
    const pct = cota > 0 ? Math.min(100, (usado / cota) * 100) : 0;
    if (textEl) {
      textEl.textContent = `${formatBytes(usado)} de ${formatBytes(cota)} (${pct.toFixed(0)}%)`;
    }
    if (fillEl) {
      fillEl.style.width = `${pct}%`;
      fillEl.classList.toggle("is-warning", pct >= 85);
    }
  }

  function renderFilesList() {
    const listEl = document.getElementById("files-list");
    const metaEl = document.getElementById("files-total-meta");
    const pageInfoEl = document.getElementById("files-page-info");
    const prevBtn = document.getElementById("files-prev");
    const nextBtn = document.getElementById("files-next");

    if (metaEl) {
      metaEl.textContent = `${state.filesTotal} ${state.filesTotal === 1 ? "arquivo" : "arquivos"}`;
    }

    if (!listEl) return;
    listEl.innerHTML = "";

    if (state.files.length === 0) {
      listEl.innerHTML = `<li class="empty-state">Nenhum PDF enviado ainda. Envie um arquivo acima para começar.</li>`;
    } else {
      for (const file of state.files) {
        const isSelected = state.selectedFiles.has(file.id);
        const li = document.createElement("li");
        li.className = `file-item${isSelected ? " is-selected" : ""}`;

        const left = document.createElement("div");
        left.className = "file-left";

        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.className = "file-checkbox";
        checkbox.checked = isSelected;
        checkbox.setAttribute("aria-label", `Selecionar ${file.nome}`);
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

        const btnSummarize = document.createElement("button");
        btnSummarize.type = "button";
        btnSummarize.className = "btn btn-primary btn-sm";
        btnSummarize.textContent = "Resumir";
        btnSummarize.disabled = state.isGenerating;
        btnSummarize.addEventListener("click", () => generateSingleSummary(file));

        const btnFilter = document.createElement("button");
        btnFilter.type = "button";
        btnFilter.className = "btn btn-secondary btn-sm";
        btnFilter.textContent = "Resumos";
        btnFilter.title = "Filtrar resumos deste PDF";
        btnFilter.addEventListener("click", () => filterSummariesByFile(file.id, file.nome));

        const btnOpen = document.createElement("a");
        btnOpen.className = "btn btn-secondary btn-sm";
        btnOpen.href = `/arquivos/${encodeURIComponent(file.id)}/pdf`;
        btnOpen.target = "_blank";
        btnOpen.rel = "noopener";
        btnOpen.textContent = "Abrir";
        btnOpen.style.textDecoration = "none";

        const btnDelete = document.createElement("button");
        btnDelete.type = "button";
        btnDelete.className = "btn btn-danger btn-sm";
        btnDelete.textContent = "Excluir";
        btnDelete.addEventListener("click", () => deleteFile(file));

        actions.append(btnSummarize, btnFilter, btnOpen, btnDelete);
        li.append(left, actions);
        listEl.appendChild(li);
      }
    }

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
    const bar = document.getElementById("selection-bar");
    const label = document.getElementById("selection-count");
    const genBtn = document.getElementById("btn-generate-integrated");
    if (!bar || !label || !genBtn) return;

    const count = state.selectedFiles.size;
    bar.hidden = count === 0;
    if (count > 0) {
      const names = Array.from(state.selectedFiles.values()).join(", ");
      label.textContent = `${count} ${count === 1 ? "PDF selecionado" : "PDFs selecionados"}: ${names}`;
      genBtn.disabled = count < 2 || state.isGenerating;
      genBtn.textContent = state.isGenerating
        ? "Gerando resumo integrado..."
        : count < 2
          ? "Selecione mais 1 PDF para integrar"
          : `Gerar resumo integrado (${count} PDFs)`;
    }
  }

  async function uploadPdfFile(file) {
    if (!file || state.isUploading) return;
    hideFeedback();

    if (file.size === 0) {
      showFeedback("O arquivo selecionado está vazio.", "error");
      return;
    }
    if (file.size > MAX_PDF_BYTES) {
      showFeedback("O arquivo ultrapassa o limite máximo de 50 MB por PDF.", "error");
      return;
    }

    // Valida assinatura %PDF- nos primeiros 5 bytes antes de enviar
    try {
      const headerBuf = await file.slice(0, 5).arrayBuffer();
      const headerStr = new TextDecoder("ascii").decode(headerBuf);
      if (headerStr !== "%PDF-") {
        showFeedback("O arquivo selecionado não é um PDF válido.", "error");
        return;
      }
    } catch {
      // deixa o servidor validar se falhar a leitura local
    }

    state.isUploading = true;
    const dropLabel = document.getElementById("upload-status-text");
    if (dropLabel) dropLabel.textContent = `Enviando "${file.name}"...`;

    try {
      const url = `/arquivos?nome=${encodeURIComponent(file.name)}`;
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/pdf" },
        body: file,
      });
      if (res.status === 401) {
        showAuthView();
        return;
      }
      if (!res.ok) {
        const msg = await extractErrorMessage(res, "Falha ao enviar o PDF.");
        throw new Error(msg);
      }
      const created = await res.json();
      showFeedback(`PDF "${created.nome}" enviado com sucesso.`, "success");
      await loadFiles(0);
    } catch (err) {
      showFeedback(err.message || "Erro ao enviar o PDF.", "error");
    } finally {
      state.isUploading = false;
      if (dropLabel) dropLabel.textContent = "Clique para escolher um PDF ou arraste aqui (até 50 MB)";
      const input = document.getElementById("pdf-file-input");
      if (input) input.value = "";
    }
  }

  async function deleteFile(file) {
    if (!window.confirm(`Excluir o PDF "${file.nome}"? Os resumos já gerados continuarão salvos.`)) {
      return;
    }
    hideFeedback();
    try {
      const res = await fetch(`/arquivos/${encodeURIComponent(file.id)}`, { method: "DELETE" });
      if (res.status === 401) {
        showAuthView();
        return;
      }
      if (!res.ok && res.status !== 202) {
        const msg = await extractErrorMessage(res, "Não foi possível excluir o PDF.");
        throw new Error(msg);
      }
      state.selectedFiles.delete(file.id);
      if (state.filterFileId === file.id) {
        state.filterFileId = null;
        state.filterFileName = null;
      }
      showFeedback(`PDF "${file.nome}" excluído.`, "success");
      await Promise.all([loadFiles(state.filesOffset), loadSummaries(0)]);
    } catch (err) {
      showFeedback(err.message || "Erro ao excluir o PDF.", "error");
    }
  }

  // --- Resumos (Issue #18) ---
  async function generateSingleSummary(file) {
    if (state.isGenerating) return;
    state.isGenerating = true;
    renderFilesList();
    updateSelectionBar();
    showFeedback(`Gerando resumo de "${file.nome}" com o Gemini... isso pode levar alguns segundos.`, "info");

    try {
      const res = await fetch("/resumos/arquivo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ arquivo_id: file.id }),
      });
      if (res.status === 401) {
        showAuthView();
        return;
      }
      if (!res.ok) {
        const msg = await extractErrorMessage(res, "Não foi possível gerar o resumo.");
        throw new Error(msg);
      }
      const resumo = await res.json();
      hideFeedback();
      openSummaryModal(resumo);
      await loadSummaries(0);
    } catch (err) {
      showFeedback(err.message || "Erro ao gerar o resumo.", "error");
    } finally {
      state.isGenerating = false;
      renderFilesList();
      updateSelectionBar();
    }
  }

  async function generateIntegratedSummary() {
    const ids = Array.from(state.selectedFiles.keys());
    if (ids.length < 2 || state.isGenerating) return;

    state.isGenerating = true;
    renderFilesList();
    updateSelectionBar();
    showFeedback(`Gerando resumo integrado de ${ids.length} PDFs com o Gemini... aguarde alguns segundos.`, "info");

    try {
      const res = await fetch("/resumos/integrado", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ arquivo_ids: ids }),
      });
      if (res.status === 401) {
        showAuthView();
        return;
      }
      if (!res.ok) {
        const msg = await extractErrorMessage(res, "Não foi possível gerar o resumo integrado.");
        throw new Error(msg);
      }
      const resumo = await res.json();
      state.selectedFiles.clear();
      hideFeedback();
      openSummaryModal(resumo);
      await loadSummaries(0);
    } catch (err) {
      showFeedback(err.message || "Erro ao gerar o resumo integrado.", "error");
    } finally {
      state.isGenerating = false;
      renderFilesList();
      updateSelectionBar();
    }
  }

  async function loadSummaries(offset = state.summariesOffset) {
    try {
      const params = new URLSearchParams({ deslocamento: String(offset) });
      if (state.filterFileId) {
        params.set("arquivo_id", state.filterFileId);
      }
      const res = await fetch(`/resumos?${params.toString()}`, { cache: "no-store" });
      if (res.status === 401) {
        showAuthView();
        return;
      }
      if (res.status === 404 && state.filterFileId) {
        // PDF filtrado foi excluído: limpa o filtro e recarrega todos
        state.filterFileId = null;
        state.filterFileName = null;
        await loadSummaries(0);
        return;
      }
      if (!res.ok) throw new Error("Não foi possível carregar os resumos.");

      const data = await res.json();
      state.summariesOffset = offset;
      state.summaries = data.resumos || [];
      state.summariesTotal = data.total ?? 0;

      if (state.summaries.length === 0 && offset > 0) {
        await loadSummaries(Math.max(0, offset - PAGE_SIZE));
        return;
      }

      renderFilterChip();
      renderSummariesList();
    } catch (err) {
      showFeedback(err.message || "Erro ao carregar resumos.", "error");
    }
  }

  function filterSummariesByFile(fileId, fileName) {
    state.filterFileId = fileId;
    state.filterFileName = fileName;
    loadSummaries(0);
  }

  function clearSummaryFilter() {
    state.filterFileId = null;
    state.filterFileName = null;
    loadSummaries(0);
  }

  function renderFilterChip() {
    const chip = document.getElementById("summaries-filter-chip");
    const label = document.getElementById("summaries-filter-label");
    if (!chip || !label) return;
    if (state.filterFileId) {
      label.textContent = `Filtrando por: ${state.filterFileName}`;
      chip.hidden = false;
    } else {
      chip.hidden = true;
    }
  }

  function renderSummariesList() {
    const listEl = document.getElementById("summaries-list");
    const metaEl = document.getElementById("summaries-total-meta");
    const pageInfoEl = document.getElementById("summaries-page-info");
    const prevBtn = document.getElementById("summaries-prev");
    const nextBtn = document.getElementById("summaries-next");

    if (metaEl) {
      metaEl.textContent = `${state.summariesTotal} ${state.summariesTotal === 1 ? "resumo" : "resumos"}`;
    }

    if (!listEl) return;
    listEl.innerHTML = "";

    if (state.summaries.length === 0) {
      listEl.innerHTML = `<li class="empty-state">${
        state.filterFileId
          ? "Nenhum resumo encontrado para este PDF."
          : "Nenhum resumo gerado ainda. Selecione um ou mais PDFs ao lado."
      }</li>`;
    } else {
      for (const resumo of state.summaries) {
        const origens = resumo.origens || [];
        const isIntegrado = origens.length > 1;
        const titulo = isIntegrado
          ? `Integrado (${origens.length}): ${origens.map((o) => o.nome).join(", ")}`
          : origens[0]?.nome || "Resumo de documento";

        const li = document.createElement("li");
        li.className = "summary-item";

        const info = document.createElement("div");
        info.className = "item-info";

        const titleEl = document.createElement("span");
        titleEl.className = "item-title";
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
          truncBadge.textContent = "Trecho inicial";
          sub.appendChild(truncBadge);
        }

        const dateSpan = document.createElement("span");
        dateSpan.textContent = formatDate(resumo.criado_em);
        sub.appendChild(dateSpan);

        info.append(titleEl, sub);

        const actions = document.createElement("div");
        actions.className = "item-actions";

        const btnRead = document.createElement("button");
        btnRead.type = "button";
        btnRead.className = "btn btn-primary btn-sm";
        btnRead.textContent = "Ler";
        btnRead.addEventListener("click", () => openSummaryModal(resumo));

        const btnDelete = document.createElement("button");
        btnDelete.type = "button";
        btnDelete.className = "btn btn-danger btn-sm";
        btnDelete.textContent = "Excluir";
        btnDelete.addEventListener("click", () => deleteSummary(resumo.id));

        actions.append(btnRead, btnDelete);
        li.append(info, actions);
        listEl.appendChild(li);
      }
    }

    const totalPages = Math.max(1, Math.ceil(state.summariesTotal / PAGE_SIZE));
    const currentPage = Math.floor(state.summariesOffset / PAGE_SIZE) + 1;
    if (pageInfoEl) pageInfoEl.textContent = `Página ${currentPage} de ${totalPages}`;
    if (prevBtn) prevBtn.disabled = state.summariesOffset === 0;
    if (nextBtn) nextBtn.disabled = state.summariesOffset + PAGE_SIZE >= state.summariesTotal;
  }

  function openSummaryModal(resumo) {
    state.activeSummary = resumo;
    const modal = document.getElementById("summary-modal");
    const titleEl = document.getElementById("modal-summary-title");
    const originsEl = document.getElementById("modal-summary-origins");
    const bodyEl = document.getElementById("modal-summary-body");
    const dateEl = document.getElementById("modal-summary-date");

    if (!modal || !titleEl || !originsEl || !bodyEl) return;

    const origens = resumo.origens || [];
    const isIntegrado = origens.length > 1;
    titleEl.textContent = isIntegrado
      ? `Resumo Integrado (${origens.length} documentos)`
      : origens[0]?.nome || "Resumo do Documento";

    originsEl.innerHTML = "";
    origens.forEach((orig, idx) => {
      const chip = document.createElement("span");
      chip.className = orig.arquivo_id ? "badge" : "badge badge-muted";
      const prefix = isIntegrado ? `Doc ${idx + 1}: ` : "";
      const suffix = orig.arquivo_id ? "" : " (PDF excluído)";
      chip.textContent = `${prefix}${orig.nome}${suffix}`;
      originsEl.appendChild(chip);
    });

    if (resumo.entrada_truncada) {
      const warn = document.createElement("span");
      warn.className = "badge badge-warn";
      warn.textContent = "Documento longo: resumido pelo trecho inicial";
      originsEl.appendChild(warn);
    }

    bodyEl.innerHTML = renderMarkdownSafe(resumo.conteudo);
    if (dateEl) dateEl.textContent = `Gerado em ${formatDate(resumo.criado_em)}`;

    modal.hidden = false;
  }

  function closeSummaryModal() {
    const modal = document.getElementById("summary-modal");
    if (modal) modal.hidden = true;
    state.activeSummary = null;
  }

  async function deleteSummary(resumoId) {
    if (!window.confirm("Excluir este resumo permanentemente?")) return;
    hideFeedback();
    try {
      const res = await fetch(`/resumos/${encodeURIComponent(resumoId)}`, { method: "DELETE" });
      if (res.status === 401) {
        showAuthView();
        return;
      }
      if (!res.ok) {
        const msg = await extractErrorMessage(res, "Não foi possível excluir o resumo.");
        throw new Error(msg);
      }
      if (state.activeSummary?.id === resumoId) {
        closeSummaryModal();
      }
      showFeedback("Resumo excluído.", "success");
      await loadSummaries(state.summariesOffset);
    } catch (err) {
      showFeedback(err.message || "Erro ao excluir o resumo.", "error");
    }
  }

  // --- Eventos iniciais ---
  function bindEvents() {
    const dropzone = document.getElementById("upload-dropzone");
    const fileInput = document.getElementById("pdf-file-input");

    if (dropzone && fileInput) {
      dropzone.addEventListener("click", () => fileInput.click());
      dropzone.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          fileInput.click();
        }
      });
      dropzone.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropzone.classList.add("is-dragover");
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
        if (file) uploadPdfFile(file);
      });
    }

    document.getElementById("btn-generate-integrated")?.addEventListener("click", generateIntegratedSummary);
    document.getElementById("btn-clear-selection")?.addEventListener("click", () => {
      state.selectedFiles.clear();
      renderFilesList();
      updateSelectionBar();
    });

    document.getElementById("files-prev")?.addEventListener("click", () => {
      loadFiles(Math.max(0, state.filesOffset - PAGE_SIZE));
    });
    document.getElementById("files-next")?.addEventListener("click", () => {
      loadFiles(state.filesOffset + PAGE_SIZE);
    });

    document.getElementById("summaries-prev")?.addEventListener("click", () => {
      loadSummaries(Math.max(0, state.summariesOffset - PAGE_SIZE));
    });
    document.getElementById("summaries-next")?.addEventListener("click", () => {
      loadSummaries(state.summariesOffset + PAGE_SIZE);
    });
    document.getElementById("btn-clear-filter")?.addEventListener("click", clearSummaryFilter);

    document.getElementById("modal-close-btn")?.addEventListener("click", closeSummaryModal);
    document.getElementById("modal-delete-btn")?.addEventListener("click", () => {
      if (state.activeSummary) deleteSummary(state.activeSummary.id);
    });
    document.getElementById("modal-copy-btn")?.addEventListener("click", async () => {
      if (!state.activeSummary) return;
      try {
        await navigator.clipboard.writeText(state.activeSummary.conteudo);
        showFeedback("Texto em Markdown copiado para a área de transferência.", "success");
      } catch {
        showFeedback("Não foi possível copiar o texto.", "error");
      }
    });
    document.getElementById("summary-modal")?.addEventListener("click", (e) => {
      if (e.target.id === "summary-modal") closeSummaryModal();
    });

    document.getElementById("dash-feedback-close")?.addEventListener("click", hideFeedback);

    // Login rápido caso o usuário ainda não esteja autenticado
    document.getElementById("quick-login-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const login = document.getElementById("quick-login-user").value.trim();
      const senha = document.getElementById("quick-login-pass").value;
      const errEl = document.getElementById("quick-login-error");
      if (errEl) errEl.hidden = true;

      try {
        const res = await fetch("/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ login, senha }),
        });
        if (!res.ok) {
          const msg = await extractErrorMessage(res, "Usuário ou senha inválidos.");
          throw new Error(msg);
        }
        state.user = await res.json();
        showDashboardView();
        await Promise.all([loadFiles(0), loadSummaries(0)]);
      } catch (err) {
        if (errEl) {
          errEl.textContent = err.message;
          errEl.hidden = false;
        }
      }
    });

    document.getElementById("btn-logout")?.addEventListener("click", async () => {
      await fetch("/auth/logout", { method: "POST" });
      state.user = null;
      state.selectedFiles.clear();
      showAuthView();
    });
  }

  // Expõe pontos de entrada caso a tela de Login/Perfil do Anderson (#16) queira disparar o carregamento
  window.DashboardTCA = {
    initAfterLogin: async (user) => {
      state.user = user || state.user;
      showDashboardView();
      await Promise.all([loadFiles(0), loadSummaries(0)]);
    },
  };

  document.addEventListener("DOMContentLoaded", async () => {
    initTheme();
    bindEvents();
    const loggedIn = await checkSession();
    if (loggedIn) {
      await Promise.all([loadFiles(0), loadSummaries(0)]);
    }
  });
})();