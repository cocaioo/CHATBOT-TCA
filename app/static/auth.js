(() => {
  const MAX_IMAGE_BYTES = 2 * 1024 * 1024;
  const IMAGE_TYPES = new Set(["image/png", "image/jpeg", "image/webp"]);
  const state = { profileUser: null, previewUrl: null };
  const byId = (id) => document.getElementById(id);

  function setFeedback(element, message, type = "error") {
    if (!element) return;
    element.textContent = message;
    element.classList.toggle("is-error", type === "error");
    element.classList.toggle("is-success", type === "success");
    element.hidden = false;
  }

  function clearFeedback(element) {
    if (element) element.hidden = true;
  }

  function validateImage(file) {
    if (!file) return "Escolha uma imagem antes de continuar.";
    if (file.size > MAX_IMAGE_BYTES) return "A imagem deve ter no máximo 2 MB.";
    if (!IMAGE_TYPES.has(file.type)) return "Formato não suportado. Envie PNG, JPEG ou WebP.";
    return "";
  }

  async function responseError(response, context) {
    let detail = "";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // Algumas respostas de erro não têm corpo JSON.
    }

    switch (response.status) {
      case 400:
        return "A senha atual informada está incorreta.";
      case 401:
        window.DashboardTCA?.expireSession?.();
        return context === "entrar"
          ? "Username/e-mail ou senha inválidos. Confira os dados e tente novamente."
          : "Sua sessão expirou. Entre novamente para continuar.";
      case 403:
        return "A solicitação foi recusada. Recarregue a página e tente novamente.";
      case 409:
        return "Este username ou e-mail já está em uso.";
      case 413:
        return "A imagem excede o limite de 2 MB.";
      case 415:
        return "Formato de imagem não suportado. Envie PNG, JPEG ou WebP.";
      case 422:
        return "Confira os campos: há dados obrigatórios ou formatos inválidos.";
      case 507:
        return "Não há espaço disponível no servidor para salvar a imagem.";
      default:
        return detail || `Não foi possível ${context} (erro ${response.status}).`;
    }
  }

  async function request(url, options = {}) {
    let response;
    try {
      response = await fetch(url, { credentials: "same-origin", ...options });
    } catch {
      throw new Error("Não foi possível conectar ao servidor. Verifique sua conexão e tente novamente.");
    }
    return response;
  }

  async function ensureSuccess(response, context) {
    if (!response.ok) throw new Error(await responseError(response, context));
    return response;
  }

  function setBusy(form, busy, label) {
    const button = form.querySelector('[type="submit"]');
    if (!button) return;
    if (busy) {
      button.dataset.label = button.textContent;
      button.textContent = label;
    } else if (button.dataset.label) {
      button.textContent = button.dataset.label;
      delete button.dataset.label;
    }
    button.disabled = busy;
  }

  function resetPasswordVisibility(scope = document) {
    scope.querySelectorAll("[data-password-target]").forEach((button) => {
      const input = byId(button.dataset.passwordTarget);
      if (input) input.type = "password";
      button.classList.remove("is-visible");
      button.setAttribute("aria-pressed", "false");
      button.setAttribute("aria-label", "Mostrar senha");
      button.title = "Mostrar senha";
    });
  }

  function initPasswordToggles() {
    document.querySelectorAll("[data-password-target]").forEach((button) => {
      button.addEventListener("click", () => {
        const input = byId(button.dataset.passwordTarget);
        if (!input) return;
        const show = input.type === "password";
        input.type = show ? "text" : "password";
        button.classList.toggle("is-visible", show);
        button.setAttribute("aria-pressed", String(show));
        const label = show ? "Ocultar senha" : "Mostrar senha";
        button.setAttribute("aria-label", label);
        button.title = label;
        input.focus({ preventScroll: true });
      });
    });

    ["quick-login-form", "register-form", "password-form"].forEach((formId) => {
      const form = byId(formId);
      if (form) form.addEventListener("reset", () => resetPasswordVisibility(form));
    });
  }

  function showAuthTab(tab) {
    const isLogin = tab === "login";
    const loginForm = byId("quick-login-form");
    const registerForm = byId("register-form");
    loginForm.hidden = !isLogin;
    registerForm.hidden = isLogin;
    byId("tab-login").classList.toggle("is-active", isLogin);
    byId("tab-register").classList.toggle("is-active", !isLogin);
    byId("tab-login").setAttribute("aria-selected", String(isLogin));
    byId("tab-register").setAttribute("aria-selected", String(!isLogin));
    byId("auth-title").textContent = isLogin ? "Entrar na conta" : "Criar conta";
    resetPasswordVisibility(byId("view-auth"));
    clearFeedback(byId("register-feedback"));
    clearFeedback(byId("quick-login-error"));
  }

  window.DashboardTCA.showLogin = () => {
    showAuthTab("login");
    byId("register-form").reset();
  };

  async function register(event) {
    event.preventDefault();
    const form = event.currentTarget;
    if (!form.reportValidity()) return;

    const file = byId("register-image").files[0];
    if (file) {
      const imageError = validateImage(file);
      if (imageError) {
        setFeedback(byId("register-feedback"), imageError);
        return;
      }
    }

    clearFeedback(byId("register-feedback"));
    setBusy(form, true, "Criando conta...");
    const data = new FormData();
    for (const name of ["nome_completo", "username", "email", "senha"]) {
      data.append(name, form.elements[name].value.trim());
    }
    const description = byId("register-description").value.trim();
    if (description) data.append("descricao", description);
    if (file) data.append("imagem", file);

    try {
      const response = await request("/auth/registro", { method: "POST", body: data });
      await ensureSuccess(response, "criar a conta");
      const user = await response.json();
      form.reset();
      window.DashboardTCA?.initAfterLogin(user);
    } catch (error) {
      setFeedback(byId("register-feedback"), error.message);
    } finally {
      setBusy(form, false);
    }
  }

  function clearPreview() {
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = null;
  }

  function setAvatarPreview(user) {
    const image = byId("edit-avatar-preview");
    const initial = byId("edit-avatar-initial");
    if (!image || !initial || !user) return;
    const letter = (user.nome_completo || user.username || "?").trim().charAt(0).toUpperCase() || "?";
    const url = state.previewUrl || (user.imagem_perfil_url
      ? `${user.imagem_perfil_url}${user.imagem_perfil_url.includes("?") ? "&" : "?"}v=${Date.now()}`
      : "");
    initial.textContent = letter;
    image.onerror = () => {
      image.hidden = true;
      initial.hidden = false;
    };
    if (url) {
      image.src = url;
      image.hidden = false;
      initial.hidden = true;
    } else {
      image.removeAttribute("src");
      image.hidden = true;
      initial.hidden = false;
    }
  }

  function fillProfile(user) {
    if (!user) return;
    state.profileUser = user;
    byId("edit-name").value = user.nome_completo || "";
    byId("edit-username").value = user.username || "";
    byId("edit-email").value = user.email || "";
    byId("edit-description").value = user.descricao || "";
    setAvatarPreview(user);
  }

  async function loadProfile() {
    const currentUser = window.DashboardTCA?.getUser?.();
    if (currentUser) {
      fillProfile(currentUser);
      return;
    }
    try {
      const response = await request("/auth/eu", { cache: "no-store" });
      await ensureSuccess(response, "carregar o perfil");
      fillProfile(await response.json());
    } catch (error) {
      setFeedback(byId("profile-edit-feedback"), error.message);
    }
  }

  async function saveProfile(event) {
    event.preventDefault();
    const form = event.currentTarget;
    if (!form.reportValidity()) return;
    clearFeedback(byId("profile-edit-feedback"));
    setBusy(form, true, "Salvando...");
    try {
      const response = await request("/usuarios/eu", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          nome_completo: byId("edit-name").value.trim(),
          username: byId("edit-username").value.trim(),
          email: byId("edit-email").value.trim(),
          descricao: byId("edit-description").value.trim(),
        }),
      });
      await ensureSuccess(response, "salvar o perfil");
      const user = await response.json();
      fillProfile(user);
      window.DashboardTCA?.updateUser?.(user);
      setFeedback(byId("profile-edit-feedback"), "Seus dados foram atualizados.", "success");
    } catch (error) {
      setFeedback(byId("profile-edit-feedback"), error.message);
    } finally {
      setBusy(form, false);
    }
  }

  function selectImage() {
    const file = byId("edit-profile-image").files[0];
    clearPreview();
    if (!file) {
      setAvatarPreview(state.profileUser);
      return;
    }
    const error = validateImage(file);
    if (error) {
      byId("edit-profile-image").value = "";
      setAvatarPreview(state.profileUser);
      setFeedback(byId("image-feedback"), error);
      return;
    }
    clearFeedback(byId("image-feedback"));
    state.previewUrl = URL.createObjectURL(file);
    setAvatarPreview(state.profileUser);
  }

  async function uploadImage() {
    const file = byId("edit-profile-image").files[0];
    const error = validateImage(file);
    if (error) {
      setFeedback(byId("image-feedback"), error);
      return;
    }
    const button = byId("upload-profile-image");
    const data = new FormData();
    data.append("arquivo", file);
    button.disabled = true;
    clearFeedback(byId("image-feedback"));
    try {
      const response = await request("/usuarios/eu/imagem", { method: "PUT", body: data });
      await ensureSuccess(response, "enviar a imagem");
      const user = await response.json();
      clearPreview();
      byId("edit-profile-image").value = "";
      fillProfile(user);
      window.DashboardTCA?.updateUser?.(user);
      setFeedback(byId("image-feedback"), "Imagem de perfil atualizada.", "success");
    } catch (error) {
      setFeedback(byId("image-feedback"), error.message);
    } finally {
      button.disabled = false;
    }
  }

  async function removeImage() {
    const button = byId("remove-profile-image");
    button.disabled = true;
    clearFeedback(byId("image-feedback"));
    try {
      const response = await request("/usuarios/eu/imagem", { method: "DELETE" });
      await ensureSuccess(response, "remover a imagem");
      clearPreview();
      byId("edit-profile-image").value = "";
      const user = { ...state.profileUser, imagem_perfil_url: null };
      fillProfile(user);
      window.DashboardTCA?.updateUser?.(user);
      setFeedback(byId("image-feedback"), "Imagem de perfil removida.", "success");
    } catch (error) {
      setFeedback(byId("image-feedback"), error.message);
    } finally {
      button.disabled = false;
    }
  }

  async function changePassword(event) {
    event.preventDefault();
    const form = event.currentTarget;
    if (!form.reportValidity()) return;
    clearFeedback(byId("password-feedback"));
    setBusy(form, true, "Atualizando...");
    try {
      const response = await request("/usuarios/eu/senha", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          senha_atual: byId("current-password").value,
          senha_nova: byId("new-password").value,
        }),
      });
      await ensureSuccess(response, "atualizar a senha");
      form.reset();
      setFeedback(byId("password-feedback"), "Senha atualizada com sucesso.", "success");
    } catch (error) {
      setFeedback(byId("password-feedback"), error.message);
    } finally {
      setBusy(form, false);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    initPasswordToggles();
    byId("tab-login").addEventListener("click", () => showAuthTab("login"));
    byId("tab-register").addEventListener("click", () => showAuthTab("register"));
    byId("register-form").addEventListener("submit", register);
    byId("profile-edit-form").addEventListener("submit", saveProfile);
    byId("edit-profile-image").addEventListener("change", selectImage);
    byId("upload-profile-image").addEventListener("click", uploadImage);
    byId("remove-profile-image").addEventListener("click", removeImage);
    byId("password-form").addEventListener("submit", changePassword);
    window.addEventListener("hashchange", () => {
      if (location.hash === "#/perfil") loadProfile();
      else clearPreview();
    });
    if (location.hash === "#/perfil") loadProfile();
    window.addEventListener("pagehide", clearPreview);
  });
})();
