(() => {
  "use strict";

  const state = {
    files: [],
    config: null,
    session: null,
    maxUploadMb: 25,
    maxFiles: 12,
    allowed: new Set(["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "gif"]),
    busy: false,
    results: new Map(),
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const dom = {};
  let toastTimer = null;
  let scrolledToResults = false;

  const STORAGE_KEY = "blurx.keys";

  function loadKeys() {
    try {
      const stored = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || "{}");
      return {
        access: String(stored.access || ""),
        license: String(stored.license || ""),
      };
    } catch (error) {
      return { access: "", license: "" };
    }
  }

  function saveKeys(keys) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(keys));
    } catch (error) {
      /* private mode: keys simply stay in memory */
    }
  }

  function persistKeys() {
    saveKeys({
      access: dom.accessKey ? dom.accessKey.value.trim() : "",
      license: dom.licenseKey ? dom.licenseKey.value.trim() : "",
    });
  }

  function authHeaders() {
    const keys = loadKeys();
    const headers = {};
    if (keys.access) headers["X-BlurX-Access-Key"] = keys.access;
    if (keys.license) headers["X-BlurX-License"] = keys.license;
    return headers;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes)) return "";
    if (bytes < 1024) return `${bytes} B`;
    const units = ["KB", "MB", "GB"];
    let value = bytes / 1024;
    let index = 0;
    while (value >= 1024 && index < units.length - 1) {
      value /= 1024;
      index += 1;
    }
    return `${value.toFixed(value >= 10 ? 0 : 1)} ${units[index]}`;
  }

  function extensionOf(name) {
    const parts = String(name).toLowerCase().split(".");
    return parts.length > 1 ? parts.pop() : "";
  }

  function showToast(message, isError = false) {
    if (!dom.toast) return;
    dom.toast.textContent = message;
    dom.toast.classList.toggle("is-error", Boolean(isError));
    dom.toast.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      dom.toast.hidden = true;
    }, isError ? 6500 : 3600);
  }

  function setEngineStatus(ok, label) {
    if (!dom.engineStatus) return;
    dom.engineStatus.classList.toggle("is-ok", Boolean(ok));
    dom.engineStatus.classList.toggle("is-bad", !ok);
    dom.engineLabel.textContent = label;
  }

  async function loadConfig() {
    try {
      const response = await fetch("/api/config", {
        headers: { Accept: "application/json", ...authHeaders() },
      });
      if (response.status === 401) {
        setEngineStatus(false, "Access key required");
        showToast("This instance needs an access key. Enter it in the workbench.", true);
        return;
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const config = await response.json();
      state.config = config;
      state.maxUploadMb = Number(config.max_upload_mb) || 25;
      state.maxFiles = Number(config.max_files) || 12;
      state.allowed = new Set(
        (config.allowed_extensions || []).map((item) => String(item).replace(".", "").toLowerCase())
      );
      dom.dropHint.textContent = `${(config.allowed_extensions || [])
        .map((item) => String(item).replace(".", "").toUpperCase())
        .join(" · ")} · up to ${state.maxUploadMb} MB each`;

      const tesseract = config.tesseract || {};
      if (tesseract.available) {
        setEngineStatus(true, `Tesseract ${tesseract.version || ""} ready`.trim());
      } else {
        setEngineStatus(false, "Tesseract unavailable");
        showToast(
          (tesseract.error || "Tesseract OCR is unavailable.") +
            " Install Tesseract before analyzing images.",
          true
        );
      }
      populateProviders(config.providers || [], config.default_ai_provider);
      loadSamples();
      loadSession();
      if (config.requires_access_key && !loadKeys().access) {
        showToast(
          "This instance is protected by an access key. Enter it in the workbench to analyse images.",
          true
        );
      }
    } catch (error) {
      setEngineStatus(false, "Engine status unknown");
      console.warn("Could not load BlurX config", error);
    }
  }

  async function loadSession() {
    try {
      const response = await fetch("/api/session", {
        headers: { Accept: "application/json", ...authHeaders() },
      });
      if (!response.ok) return;
      const session = await response.json();
      state.session = session;
      const limits = session.limits || {};
      state.maxUploadMb = Number(limits.max_upload_mb) || state.maxUploadMb;
      state.maxFiles = Number(limits.max_files) || state.maxFiles;
      if (dom.tierBadge) {
        const isPro = session.tier === "pro";
        dom.tierBadge.hidden = false;
        if (dom.tierLabel) {
          dom.tierLabel.textContent = isPro
            ? `pro · ${session.license?.days_left ?? "?"} day(s) left`
            : "free tier";
        }
        dom.tierBadge.title = isPro
          ? "Your Pro license is active — see plans and validity."
          : "You are on the free limits — compare plans and upgrade.";
        dom.tierBadge.classList.toggle("is-pro", isPro);
      }
      if (dom.dropHint) {
        dom.dropHint.textContent = `${(state.config?.allowed_extensions || [])
          .map((item) => String(item).replace(".", "").toUpperCase())
          .join(" · ")} · up to ${state.maxUploadMb} MB each · ${state.maxFiles} file(s) per run`;
      }
    } catch (error) {
      console.warn("Could not load BlurX session", error);
    }
  }

  async function startCheckout() {
    const email = window.prompt("Email address for the receipt and license:");
    if (!email) return;
    try {
      const response = await fetch("/api/billing/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json", ...authHeaders() },
        body: JSON.stringify({ email }),
      });
      const payload = await response.json().catch(() => null);
      if (!response.ok || !payload?.url) {
        showToast(
          payload?.error?.message || "Checkout is not available on this instance.",
          true
        );
        return;
      }
      window.location.href = payload.url;
    } catch (error) {
      showToast("Could not start the checkout.", true);
    }
  }

  async function claimLicense() {
    const email = window.prompt("Email address used for the purchase:");
    if (!email) return;
    try {
      const response = await fetch("/api/billing/claim", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json", ...authHeaders() },
        body: JSON.stringify({ email }),
      });
      const payload = await response.json().catch(() => null);
      if (!response.ok || !payload?.license) {
        showToast(payload?.error?.message || "No license found for that email.", true);
        return;
      }
      if (dom.licenseKey) {
        dom.licenseKey.value = payload.license;
        persistKeys();
      }
      showToast("License applied. Reloading the limits…");
      loadSession();
    } catch (error) {
      showToast("Could not fetch the license.", true);
    }
  }

  const PROVIDER_LABELS = {
    none: "Off — OCR only",
    heuristic: "Local heuristics",
    ollama: "Local LLM (Ollama)",
  };

  function populateProviders(providers, defaultProvider) {
    if (!dom.ai) return;
    const current = dom.ai.value;
    dom.ai.innerHTML = "";
    let defaultValue = "none";
    for (const provider of providers) {
      const option = document.createElement("option");
      option.value = provider.name;
      const label = PROVIDER_LABELS[provider.name] || provider.label || provider.name;
      option.textContent = provider.available ? label : `${label} — unavailable`;
      option.disabled = !provider.available;
      if (provider.available) {
        option.title = provider.description || "";
      } else {
        option.title = provider.detail || "Unavailable";
      }
      dom.ai.appendChild(option);
      if (provider.name === defaultProvider && provider.available) defaultValue = provider.name;
    }
    if (!providers.length) {
      const option = document.createElement("option");
      option.value = "none";
      option.textContent = "Off — OCR only";
      dom.ai.appendChild(option);
    }
    dom.ai.value = Array.from(dom.ai.options).some(
      (option) => option.value === current && !option.disabled
    )
      ? current
      : defaultValue;
  }

  async function loadSamples() {
    if (!dom.samples) return;
    try {
      const response = await fetch("/static/samples/manifest.json", { cache: "no-cache" });
      if (!response.ok) return;
      const manifest = await response.json();
      const samples = Array.isArray(manifest.samples) ? manifest.samples : [];
      if (!samples.length) return;
      dom.sampleList.innerHTML = "";
      for (const sample of samples) {
        const button = el("button", "sample-chip", sample.label || sample.name);
        button.type = "button";
        button.title = sample.description || sample.name;
        button.addEventListener("click", () => addSample(sample));
        dom.sampleList.appendChild(button);
      }
      dom.samples.hidden = false;
    } catch (error) {
      /* Samples are optional. */
    }
  }

  async function addSample(sample) {
    try {
      const response = await fetch(`/static/samples/${encodeURIComponent(sample.file)}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob();
      const file = new File([blob], sample.file, {
        type: blob.type || "image/png",
      });
      addFiles([file]);
    } catch (error) {
      showToast("The sample could not be loaded.", true);
    }
  }

  function addFiles(fileList) {
    const incoming = Array.from(fileList || []);
    let added = 0;
    for (const file of incoming) {
      const extension = extensionOf(file.name);
      if (!state.allowed.has(extension)) {
        showToast(`${file.name}: unsupported image type.`, true);
        continue;
      }
      if (file.size > state.maxUploadMb * 1024 * 1024) {
        showToast(`${file.name} is larger than ${state.maxUploadMb} MB.`, true);
        continue;
      }
      if (state.files.length >= state.maxFiles) {
        showToast(`You can queue up to ${state.maxFiles} images at once.`, true);
        break;
      }
      const duplicate = state.files.some(
        (existing) => existing.name === file.name && existing.size === file.size
      );
      if (duplicate) continue;
      state.files.push(file);
      added += 1;
    }
    if (added) {
      renderQueue();
      if (!state.busy) dom.results.innerHTML = "";
    }
  }

  function renderQueue() {
    if (!dom.queue) return;
    dom.queue.innerHTML = "";
    dom.queue.hidden = state.files.length === 0;
    state.files.forEach((file, index) => {
      const chip = el("span", "queue-chip");
      chip.appendChild(el("span", "name", file.name));
      chip.appendChild(el("span", "size", formatBytes(file.size)));
      const remove = el("button", "", "×");
      remove.type = "button";
      remove.title = `Remove ${file.name}`;
      remove.setAttribute("aria-label", `Remove ${file.name}`);
      remove.addEventListener("click", () => {
        if (state.busy) return;
        state.files.splice(index, 1);
        renderQueue();
      });
      chip.appendChild(remove);
      dom.queue.appendChild(chip);
    });
    const count = state.files.length;
    dom.analyzeBtn.disabled = count === 0 || state.busy;
    dom.analyzeLabel.textContent = state.busy
      ? "Analyzing…"
      : count > 1
        ? `Analyze ${count} images`
        : "Analyze";
  }

  function setBusy(busy) {
    state.busy = busy;
    dom.form.classList.toggle("is-loading", busy);
    dom.analyzeBtn.disabled = busy || state.files.length === 0;
    dom.clearBtn.disabled = busy;
    dom.mode.disabled = busy;
    dom.ai.disabled = busy;
    dom.languages.disabled = busy;
    dom.progress.hidden = !busy;
    dom.analyzeLabel.textContent = busy
      ? "Analyzing…"
      : state.files.length > 1
        ? `Analyze ${state.files.length} images`
        : "Analyze";
    dom.form.setAttribute("aria-busy", busy ? "true" : "false");
  }

  function setProgress(done, total, label) {
    const percent = total > 0 ? Math.round((done / total) * 100) : 0;
    dom.progress.hidden = false;
    dom.progressLabel.textContent = label;
    dom.progressValue.textContent = `${percent}%`;
    dom.progressBar.style.width = `${percent}%`;
  }

  function severityRank(severity) {
    return severity === "critical" ? 0 : severity === "warning" ? 1 : 2;
  }

  function chip(label, value) {
    const node = el("span", "meta-chip");
    if (value !== undefined) {
      node.appendChild(el("span", "", `${label} `));
      const strong = el("strong", "", value);
      node.appendChild(strong);
    } else {
      node.textContent = label;
    }
    return node;
  }

  function buildWarnings(card, warnings) {
    const container = $(".js-banners", card);
    container.innerHTML = "";
    if (!warnings || !warnings.length) return;
    const sorted = [...warnings].sort(
      (left, right) => severityRank(left.severity) - severityRank(right.severity)
    );
    for (const warning of sorted.slice(0, 6)) {
      const banner = el("div", `banner banner-${warning.severity || "warning"}`);
      banner.appendChild(el("strong", "", warning.severity || "notice"));
      banner.appendChild(el("span", "", warning.message));
      container.appendChild(banner);
    }
    if (sorted.length > 6) {
      const banner = el("div", "banner banner-info");
      banner.appendChild(el("strong", "", "more"));
      banner.appendChild(el("span", "", `${sorted.length - 6} additional warning(s) in the report.`));
      container.appendChild(banner);
    }
  }

  function buildCodeDetails(card, result) {
    const container = $(".js-code-details", card);
    container.innerHTML = "";
    const code = result.code || {};

    const normalizations = code.normalizations || [];
    if (normalizations.length) {
      container.appendChild(el("h4", "", "Normalisation log"));
      const list = el("ul");
      for (const item of normalizations) {
        const lines = (item.lines || []).slice(0, 6).join(", ");
        list.appendChild(
          el(
            "li",
            "",
            `${JSON.stringify(item.original)} → ${JSON.stringify(item.replacement)} ` +
              `×${item.count}${lines ? ` (line ${lines})` : ""}`
          )
        );
      }
      container.appendChild(list);
    }

    const uncertain = code.uncertain_tokens || [];
    if (uncertain.length) {
      container.appendChild(el("h4", "", "Tokens for manual review"));
      const list = el("ul");
      for (const item of uncertain.slice(0, 12)) {
        const row = el("li");
        row.appendChild(
          el("span", "", `Line ${Number(item.line_index) + 1} · `)
        );
        row.appendChild(el("span", "token", item.token));
        row.appendChild(el("span", "", ` · ${Math.round(Number(item.confidence))}%`));
        const reasons = (item.reasons || []).join("; ");
        if (reasons) {
          row.appendChild(el("span", "", ` · ${reasons}`));
        } else if (item.suspicious) {
          row.appendChild(el("span", "", " · flagged by structural check"));
        }
        list.appendChild(row);
      }
      if (uncertain.length > 12) {
        list.appendChild(el("li", "", `${uncertain.length - 12} more uncertain token(s).`));
      }
      container.appendChild(list);
    }

    const warnings = code.warnings || [];
    if (warnings.length) {
      container.appendChild(el("h4", "", "Layout notes"));
      const list = el("ul");
      for (const warning of warnings) list.appendChild(el("li", "", warning));
      container.appendChild(list);
    }
    if (!container.childNodes.length) {
      container.appendChild(el("p", "image-note", "No layout notes."));
    }
  }

  function buildSuggestions(card, result, urls) {
    const outcome = result.suggestions || {};
    const suggestions = outcome.suggestions || [];
    const container = $(".js-suggestions", card);
    const message = $(".js-ai-message", card);
    container.innerHTML = "";

    const countLabel = $(".js-ai-count", card);
    if (countLabel) countLabel.textContent = suggestions.length ? `(${suggestions.length})` : "";
    const downloadLink = $(".js-suggestions-download", card);
    if (downloadLink) {
      downloadLink.hidden = !urls.downloads.suggestions;
      if (urls.downloads.suggestions) downloadLink.href = urls.downloads.suggestions;
    }

    if (!suggestions.length) {
      message.textContent =
        `${outcome.message || "No suggestions."} ` +
        `Provider: ${outcome.provider || "none"} · status: ${outcome.status || "disabled"}.`;
      return;
    }

    message.textContent =
      `${outcome.message || ""} Provider: ${outcome.provider || "unknown"} · ` +
      `status: ${outcome.status || "ok"}` +
      (outcome.model ? ` · model: ${outcome.model}` : "");

    for (const suggestion of suggestions) {
      const item = el("article", "suggestion");
      const head = el("div", "suggestion-head");
      head.appendChild(el("span", "", `Line ${Number(suggestion.line_index) + 1}`));
      head.appendChild(
        el(
          "span",
          "suggestion-conf",
          `${Math.round(Number(suggestion.confidence) * 100)}% guess`
        )
      );
      item.appendChild(head);
      const original = el("pre", "", suggestion.original_line || "");
      original.title = "Original OCR line";
      const guess = el("pre", "guess-line", suggestion.suggested_line || "");
      guess.title = "AI suggestion — not recovered text";
      item.appendChild(original);
      item.appendChild(guess);
      item.appendChild(el("p", "rationale", suggestion.rationale || ""));
      container.appendChild(item);
    }
  }

  function buildPasses(card, result) {
    const body = $(".js-passes", card);
    body.innerHTML = "";
    for (const pass of result.passes || []) {
      const row = el("tr", pass.error ? "is-error" : "");
      row.appendChild(el("td", "", pass.variant));
      row.appendChild(el("td", "", String(pass.psm)));
      row.appendChild(el("td", "", `${Number(pass.mean_confidence).toFixed(1)}%`));
      row.appendChild(el("td", "", String(pass.word_count)));
      row.appendChild(el("td", "", `${Math.round(Number(pass.duration_ms))} ms`));
      row.appendChild(el("td", "", pass.error || "—"));
      body.appendChild(row);
    }
  }

  function buildProvenance(card, result) {
    const provenance = $(".js-provenance", card);
    const limitations = $(".js-limitations", card);
    provenance.innerHTML = "";
    limitations.innerHTML = "";
    for (const [key, value] of Object.entries(result.provenance || {})) {
      const label = key.replace(/_/g, " ").replace(/\b\w/g, (match) => match.toUpperCase());
      provenance.appendChild(el("li", "", `${label}: ${value}`));
    }
    for (const item of result.limitations || []) {
      limitations.appendChild(el("li", "", item));
    }
  }

  function renderResult(item) {
    const result = item.result;
    const urls = item.urls;
    const template = $("#result-template");
    const card = template.content.firstElementChild.cloneNode(true);
    card.dataset.jobId = item.job_id;
    state.results.set(item.job_id, item);

    const ocr = result.ocr || {};
    const file = result.file || {};
    const code = result.code || {};
    const confidence = Math.round(Number(ocr.confidence) || 0);

    $(".js-filename", card).textContent = item.filename || file.filename || "image";
    $(".js-filemeta", card).textContent =
      `${file.width}×${file.height} · ${file.format} · ${formatBytes(file.size_bytes)}` +
      (file.frames > 1 ? ` · ${file.frames} frames` : "");

    const gauge = $(".js-gauge", card);
    gauge.style.setProperty("--value", String(Math.max(0, Math.min(100, confidence))));
    gauge.classList.add(confidence >= 80 ? "is-good" : confidence >= 55 ? "is-mid" : "is-low");
    gauge.setAttribute("aria-label", `OCR confidence ${confidence} percent`);
    $(".js-confidence", card).textContent = String(confidence);

    const originalImage = $(".js-original", card);
    originalImage.src = urls.original;
    originalImage.alt = `Original image ${item.filename}`;
    $(".js-original-note", card).textContent =
      `${file.format} source · ${file.width}×${file.height}px · EXIF-normalised`;

    const enhancedImage = $(".js-enhanced", card);
    enhancedImage.src = urls.enhanced;
    enhancedImage.alt = `Enhanced image ${item.filename}`;
    $(".js-enhanced-note", card).textContent = result.enhanced?.description || "Enhanced preview";

    buildWarnings(card, result.warnings);

    $(".js-ocr-text", card).textContent = ocr.text || "(no text detected)";
    $(".js-ocr-text", card).classList.toggle("is-empty", !ocr.text);
    const ocrMeta = $(".js-ocr-meta", card);
    ocrMeta.innerHTML = "";
    ocrMeta.appendChild(chip("engine", `${ocr.engine || "tesseract"} ${ocr.engine_version || ""}`.trim()));
    ocrMeta.appendChild(chip("lang", (ocr.languages || []).join("+") || "—"));
    ocrMeta.appendChild(chip("agreement", `${Math.round(Number(ocr.agreement || 0) * 100)}%`));
    ocrMeta.appendChild(chip("passes", String(ocr.passes_used || 0)));

    $(".js-code-text", card).textContent = code.text || "(no text detected)";
    $(".js-code-text", card).classList.toggle("is-empty", !code.text);
    const codeMeta = $(".js-code-meta", card);
    codeMeta.innerHTML = "";
    codeMeta.appendChild(
      chip("language", `${code.language || "text"} ${Math.round(Number(code.language_confidence || 0) * 100)}%`)
    );
    codeMeta.appendChild(chip("indent", `${code.indent_unit || "spaces"} ${code.indent_width || 4}`));
    codeMeta.appendChild(chip(code.is_code_like ? "code layout" : "document layout"));
    buildCodeDetails(card, result);
    buildSuggestions(card, result, urls);
    buildPasses(card, result);
    buildProvenance(card, result);

    for (const link of $$("[data-download]", card)) {
      const kind = link.dataset.download;
      const href = urls.downloads ? urls.downloads[kind] : null;
      if (href) {
        link.href = href;
      } else {
        link.hidden = true;
      }
    }

    const chips = $(".js-chips", card);
    chips.innerHTML = "";
    chips.appendChild(chip("mode", result.mode || "auto"));
    chips.appendChild(chip("language", code.language || "text"));
    chips.appendChild(chip("lines", String(ocr.line_count || 0)));
    chips.appendChild(chip("time", `${(Number(result.timings_ms?.total || 0) / 1000).toFixed(1)}s`));
    if (result.suggestions?.suggestions?.length) {
      chips.appendChild(chip("AI guesses", String(result.suggestions.suggestions.length)));
    }

    for (const tab of $$(".tab", card)) {
      tab.addEventListener("click", () => activateTab(card, tab.dataset.tab));
    }
    $("[data-action='copy']", card).addEventListener("click", () => copyActiveTab(card));
    dom.results.appendChild(card);

    if (!scrolledToResults) {
      scrolledToResults = true;
      window.setTimeout(() => {
        card.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 120);
    }
  }

  function activateTab(card, tabName) {
    for (const tab of $$(".tab", card)) {
      const active = tab.dataset.tab === tabName;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    }
    for (const body of $$(".tab-body", card)) {
      body.hidden = !body.classList.contains(`js-tab-${tabName}`);
    }
    const badge = $(".js-ocr-badge", card);
    if (badge) {
      badge.textContent = tabName === "ai" ? "AI prediction" : tabName === "code" ? "OCR + layout" : "OCR";
      badge.className = `badge js-ocr-badge ${tabName === "ai" ? "badge-ai" : tabName === "code" ? "badge-image" : "badge-ocr"}`;
    }
  }

  async function copyActiveTab(card) {
    const jobId = card.dataset.jobId;
    const item = state.results.get(jobId);
    if (!item) return;
    const active = $(".tab.is-active", card);
    const tabName = active ? active.dataset.tab : "ocr";
    let text = "";
    if (tabName === "code") {
      text = item.result.code?.text || "";
    } else if (tabName === "ai") {
      text = (item.result.suggestions?.suggestions || [])
        .map((suggestion) => suggestion.suggested_line)
        .join("\n");
    } else {
      text = item.result.ocr?.text || "";
    }
    if (!text) {
      showToast("There is no text to copy.", true);
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      showToast("Copied to clipboard.");
    } catch (error) {
      const textarea = document.createElement("textarea");
      textarea.value = text;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      try {
        document.execCommand("copy");
        showToast("Copied to clipboard.");
      } catch (fallbackError) {
        showToast("Copy failed; select the text manually.", true);
      } finally {
        textarea.remove();
      }
    }
  }

  function renderError(error, filename) {
    const template = $("#error-template");
    const card = template.content.firstElementChild.cloneNode(true);
    const details = error || {};
    $(".js-filename", card).textContent = filename || "image";
    $(".js-error-code", card).textContent = details.code || "processing_error";
    $(".js-error-message", card).textContent = details.message || "The image could not be analyzed.";
    const hint = $(".js-error-hint", card);
    if (details.hint) {
      hint.textContent = details.hint;
    } else {
      hint.hidden = true;
    }
    dom.results.appendChild(card);
  }

  async function analyzeBatch(event) {
    if (event) event.preventDefault();
    if (state.busy || state.files.length === 0) return;

    const files = [...state.files];
    const total = files.length;
    dom.results.innerHTML = "";
    state.results.clear();
    scrolledToResults = false;
    setBusy(true);
    setProgress(0, total, `Preparing ${total} image${total === 1 ? "" : "s"}…`);

    let completed = 0;
    let failures = 0;

    for (const file of files) {
      setProgress(completed, total, `Analyzing ${file.name}…`);
      const formData = new FormData();
      formData.append("file", file);
      formData.append("mode", dom.mode.value);
      formData.append("ai_provider", dom.ai.value || "none");
      const languages = dom.languages.value.trim();
      if (languages) formData.append("languages", languages);

      try {
        const response = await fetch("/api/analyze", {
          method: "POST",
          body: formData,
          headers: { Accept: "application/json", ...authHeaders() },
        });
        let payload = null;
        try {
          payload = await response.json();
        } catch (parseError) {
          payload = null;
        }
        if (!response.ok) {
          failures += 1;
          const details =
            payload?.error || {
              code: `http_${response.status}`,
              message: `The server rejected the image (HTTP ${response.status}).`,
            };
          if (details.code === "access_required") {
            showToast("This instance needs an access key. Enter it in the workbench.", true);
          }
          renderError(details, file.name);
        } else if (payload && Array.isArray(payload.items)) {
          for (const item of payload.items) {
            if (item.ok) {
              renderResult(item);
            } else {
              failures += 1;
              renderError(item.error, item.filename || file.name);
            }
          }
        } else {
          failures += 1;
          renderError({ code: "bad_response", message: "The server returned an unreadable response." }, file.name);
        }
      } catch (error) {
        failures += 1;
        renderError(
          {
            code: "network_error",
            message: "Could not reach the BlurX server.",
            hint: String(error?.message || error),
          },
          file.name
        );
      }

      completed += 1;
      setProgress(completed, total, `Finished ${file.name}`);
    }

    setProgress(total, total, failures ? `Completed with ${failures} failure(s)` : "Complete");
    setBusy(false);
    // Keep the queue so a failed run can be retried without re-adding files.
    renderQueue();
    dom.progress.hidden = false;
    window.setTimeout(() => {
      if (!state.busy) dom.progress.hidden = true;
    }, 2600);
    showToast(
      failures
        ? `Finished with ${failures} failure(s). Review the messages above.`
        : `Analysis complete for ${total} image${total === 1 ? "" : "s"}.`,
      failures > 0
    );
  }

  function clearAll() {
    if (state.busy) return;
    state.files = [];
    state.results.clear();
    renderQueue();
    dom.results.innerHTML = "";
    dom.progress.hidden = true;
    dom.progressBar.style.width = "0%";
    scrolledToResults = false;
    showToast("Workspace cleared.");
  }

  function bindEvents() {
    dom.form.addEventListener("submit", analyzeBatch);

    dom.dropzone.addEventListener("click", () => dom.fileInput.click());
    dom.dropzone.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        dom.fileInput.click();
      }
    });
    dom.fileInput.addEventListener("change", () => {
      addFiles(dom.fileInput.files);
      dom.fileInput.value = "";
    });

    for (const type of ["dragenter", "dragover"]) {
      dom.dropzone.addEventListener(type, (event) => {
        event.preventDefault();
        dom.dropzone.classList.add("is-dragging");
      });
    }
    for (const type of ["dragleave", "drop"]) {
      dom.dropzone.addEventListener(type, (event) => {
        event.preventDefault();
        if (type === "dragleave" && event.relatedTarget && dom.dropzone.contains(event.relatedTarget)) {
          return;
        }
        dom.dropzone.classList.remove("is-dragging");
      });
    }
    dom.dropzone.addEventListener("drop", (event) => {
      addFiles(event.dataTransfer?.files);
    });

    dom.clearBtn.addEventListener("click", clearAll);

    for (const input of [dom.accessKey, dom.licenseKey]) {
      if (!input) continue;
      input.addEventListener("change", () => {
        persistKeys();
        loadSession();
      });
    }

    if (dom.getProLink) {
      dom.getProLink.addEventListener("click", (event) => {
        event.preventDefault();
        startCheckout();
      });
    }

    if (dom.claimLicenseLink) {
      dom.claimLicenseLink.addEventListener("click", (event) => {
        event.preventDefault();
        claimLicense();
      });
    }

    window.addEventListener("paste", (event) => {
      if (state.busy) return;
      const items = event.clipboardData?.items || [];
      const files = [];
      for (const item of items) {
        if (item.kind === "file") {
          const file = item.getAsFile();
          if (file) files.push(file);
        }
      }
      if (files.length) {
        addFiles(files);
        showToast(`Added ${files.length} pasted image${files.length === 1 ? "" : "s"}.`);
      }
    });
  }

  function init() {
    dom.form = $("#analyze-form");
    dom.dropzone = $("#dropzone");
    dom.fileInput = $("#file-input");
    dom.queue = $("#queue");
    dom.analyzeBtn = $("#analyze-btn");
    dom.analyzeLabel = $("#analyze-label");
    dom.clearBtn = $("#clear-btn");
    dom.mode = $("#mode");
    dom.ai = $("#ai");
    dom.languages = $("#languages");
    dom.progress = $("#progress");
    dom.progressLabel = $("#progress-label");
    dom.progressValue = $("#progress-value");
    dom.progressBar = $("#progress-bar");
    dom.results = $("#results");
    dom.toast = $("#toast");
    dom.engineStatus = $("#engine-status");
    dom.engineLabel = $("#engine-label");
    dom.dropHint = $(".drop-hint");
    dom.samples = $("#samples");
    dom.sampleList = $("#sample-list");
    dom.accessKey = $("#access-key");
    dom.licenseKey = $("#license-key");
    dom.tierBadge = $("#tier-badge");
    dom.tierLabel = $("#tier-label");
    dom.getProLink = $("#get-pro-link");
    dom.claimLicenseLink = $("#claim-license-link");

    const stored = loadKeys();
    if (dom.accessKey) dom.accessKey.value = stored.access;
    if (dom.licenseKey) dom.licenseKey.value = stored.license;

    bindEvents();
    renderQueue();
    loadConfig();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
