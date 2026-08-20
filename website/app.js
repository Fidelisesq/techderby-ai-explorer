(() => {
  "use strict";

  const config = window.TECHDERBY_CONFIG;
  const sessionKey = "techderby-ai-passcode";
  const activeJobKey = "techderby-ai-active-job";
  const terminalStatuses = new Set(["complete", "no_content", "error"]);
  const modes = {
    image: {
      label: "Image analysis",
      accept: "image/jpeg,image/png",
      types: ["image/jpeg", "image/png"],
      hint: "Drop a JPG or PNG image here",
      limit: "JPG or PNG · 10 MB",
      processing: "Detecting objects and scenes",
      explainer: "Amazon Rekognition returns up to 30 labels that meet the confidence threshold. Results describe visible content, not intent or ownership.",
    },
    celebrity: {
      label: "Public-figure recognition",
      accept: "image/jpeg,image/png",
      types: ["image/jpeg", "image/png"],
      hint: "Drop a clear JPG or PNG portrait here",
      limit: "JPG or PNG · 10 MB",
      processing: "Checking for recognised public figures",
      explainer: "Amazon Rekognition suggests possible public-figure matches. TechDerby then shows an introductory Wikipedia summary for each recognised name without sending the image to Wikipedia.",
    },
    document: {
      label: "Document summary",
      accept: "application/pdf",
      types: ["application/pdf"],
      hint: "Drop a PDF document here",
      limit: "PDF · 10 MB · up to 20 pages",
      processing: "Reading and summarising the document",
      explainer: "Amazon Textract extracts readable text, then Amazon Bedrock creates a concise summary. Scans should be upright and clear.",
    },
    receipt: {
      label: "Receipt or invoice",
      accept: "image/jpeg,image/png,application/pdf",
      types: ["image/jpeg", "image/png", "application/pdf"],
      hint: "Drop a JPG, PNG or PDF receipt here",
      limit: "JPG, PNG or PDF · 10 MB · up to 20 pages",
      processing: "Extracting expense details",
      explainer: "Amazon Textract looks for the supplier, date, totals and line items. Amazon Bedrock explains the extracted fields in plain language.",
    },
  };

  const state = {
    mode: "image",
    file: null,
    passcode: sessionStorage.getItem(sessionKey) || "",
    jobId: null,
    previewUrl: null,
    processing: false,
    requestController: null,
    uploadRequest: null,
    lastResult: null,
    deleteArmed: false,
    deleteTimer: null,
  };

  const elements = {
    accessPanel: document.querySelector("#access-panel"),
    accessForm: document.querySelector("#access-form"),
    passcode: document.querySelector("#passcode"),
    revealPasscode: document.querySelector("#reveal-passcode"),
    accessStatus: document.querySelector("#access-status"),
    lab: document.querySelector("#lab"),
    endSession: document.querySelector("#end-session"),
    serviceStatus: document.querySelector("#service-status"),
    serviceStatusText: document.querySelector("#service-status-text"),
    networkNotice: document.querySelector("#network-notice"),
    modeCards: [...document.querySelectorAll(".mode-card")],
    modeExplainer: document.querySelector("#mode-explainer"),
    fileInput: document.querySelector("#file-input"),
    dropZone: document.querySelector("#drop-zone"),
    dropTitle: document.querySelector("#drop-title"),
    fileLimit: document.querySelector("#file-limit"),
    filePreview: document.querySelector("#file-preview"),
    fileVisual: document.querySelector("#file-visual"),
    fileName: document.querySelector("#file-name"),
    fileSize: document.querySelector("#file-size"),
    removeFile: document.querySelector("#remove-file"),
    consent: document.querySelector("#consent"),
    analyse: document.querySelector("#analyse"),
    uploadStatus: document.querySelector("#upload-status"),
    progressPanel: document.querySelector("#progress-panel"),
    progressTitle: document.querySelector("#progress-title"),
    progressDetail: document.querySelector("#progress-detail"),
    jobReference: document.querySelector("#job-reference"),
    uploadMeter: document.querySelector("#upload-meter"),
    uploadProgress: document.querySelector("#upload-progress"),
    uploadPercent: document.querySelector("#upload-percent"),
    pipelineSteps: [...document.querySelectorAll(".pipeline-step")],
    cancelAnalysis: document.querySelector("#cancel-analysis"),
    retryAnalysis: document.querySelector("#retry-analysis"),
    resultPanel: document.querySelector("#result-panel"),
    resultTitle: document.querySelector("#result-title"),
    resultTime: document.querySelector("#result-time"),
    resultMeta: document.querySelector("#result-meta"),
    resultBody: document.querySelector("#result-body"),
    resultDisclaimer: document.querySelector("#result-disclaimer"),
    resultStatus: document.querySelector("#result-status"),
    sourceLink: document.querySelector("#source-link"),
    deleteButton: document.querySelector("#delete-result"),
    newAnalysis: document.querySelector("#new-analysis"),
    copyResult: document.querySelector("#copy-result"),
    downloadResult: document.querySelector("#download-result"),
  };

  function show(element) {
    element.hidden = false;
  }

  function hide(element) {
    element.hidden = true;
  }

  function setStatus(element, message, kind = "") {
    element.textContent = message;
    element.className = `status-message${kind ? ` ${kind}` : ""}`;
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} bytes`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function formatDate(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "";
    return new Intl.DateTimeFormat("en-GB", {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(date);
  }

  function normalizeType(file) {
    if (file.type) return file.type.toLowerCase();
    const extension = file.name.split(".").pop().toLowerCase();
    return {
      jpg: "image/jpeg",
      jpeg: "image/jpeg",
      png: "image/png",
      pdf: "application/pdf",
    }[extension] || "";
  }

  function validateFile(file) {
    if (!file) return "Choose a file to continue.";
    if (file.size === 0) return "The selected file is empty.";
    if (file.size > config.MAX_UPLOAD_BYTES) {
      return `The file is larger than ${formatBytes(config.MAX_UPLOAD_BYTES)}.`;
    }
    if (!modes[state.mode].types.includes(normalizeType(file))) {
      return `Choose a file supported by ${modes[state.mode].label}.`;
    }
    return "";
  }

  function showAccess(message = "") {
    hide(elements.lab);
    hide(elements.endSession);
    show(elements.accessPanel);
    if (message) setStatus(elements.accessStatus, message, "error");
    window.setTimeout(() => elements.passcode.focus(), 0);
  }

  function showLab() {
    hide(elements.accessPanel);
    show(elements.lab);
    show(elements.endSession);
  }

  async function apiFetch(path, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("x-techderby-passcode", state.passcode);
    if (options.body && !(options.body instanceof FormData)) {
      headers.set("content-type", "application/json");
    }

    const response = await fetch(`${config.API_BASE}${path}`, {
      ...options,
      headers,
      cache: "no-store",
    });

    let body = {};
    try {
      body = await response.json();
    } catch {
      body = {};
    }

    if (!response.ok) {
      if (response.status === 401 || response.status === 403) {
        sessionStorage.removeItem(sessionKey);
        state.passcode = "";
        showAccess("Your session has ended. Enter the event passcode again.");
      }
      const error = new Error(body.error || body.message || "The request could not be completed.");
      error.status = response.status;
      throw error;
    }

    return body;
  }

  async function verifyAccess(event) {
    event.preventDefault();
    const passcode = elements.passcode.value.trim();
    if (!passcode) {
      setStatus(elements.accessStatus, "Enter the temporary passcode.", "error");
      return;
    }

    state.passcode = passcode;
    setStatus(elements.accessStatus, "Checking access…");
    const submitButton = elements.accessForm.querySelector("[type='submit']");
    submitButton.disabled = true;

    try {
      await apiFetch("/session", { method: "POST" });
      sessionStorage.setItem(sessionKey, passcode);
      elements.passcode.value = "";
      setStatus(elements.accessStatus, "");
      showLab();
      await resumeActiveJob();
    } catch (error) {
      state.passcode = "";
      if (error.name !== "AbortError") {
        setStatus(elements.accessStatus, error.message, "error");
      }
    } finally {
      submitButton.disabled = false;
    }
  }

  async function validateStoredSession() {
    if (!state.passcode) {
      showAccess();
      return;
    }
    setStatus(elements.accessStatus, "Restoring your session…");
    try {
      await apiFetch("/session", { method: "POST" });
      setStatus(elements.accessStatus, "");
      showLab();
      await resumeActiveJob();
    } catch (error) {
      if (error.status !== 401 && error.status !== 403) {
        showAccess("The service could not restore your session. Check your connection and try again.");
      }
    }
  }

  function endSession() {
    stopRequests();
    sessionStorage.removeItem(sessionKey);
    state.passcode = "";
    state.processing = false;
    showAccess();
  }

  function selectMode(mode, options = {}) {
    if (state.processing && !options.force) return;
    state.mode = mode;
    elements.modeCards.forEach((card) => {
      const selected = card.dataset.mode === mode;
      card.setAttribute("aria-pressed", String(selected));
      card.classList.toggle("selected", selected);
    });
    elements.fileInput.accept = modes[mode].accept;
    elements.dropTitle.textContent = modes[mode].hint;
    elements.fileLimit.textContent = modes[mode].limit;
    elements.modeExplainer.textContent = modes[mode].explainer;
    if (!options.preserveResult) clearResult({ clearJob: true });

    if (state.file && validateFile(state.file)) {
      clearFile();
      setStatus(elements.uploadStatus, `Choose a file for ${modes[mode].label}.`);
    } else {
      updateAnalyseButton();
    }
  }

  function clearPreviewUrl() {
    if (state.previewUrl) {
      URL.revokeObjectURL(state.previewUrl);
      state.previewUrl = null;
    }
  }

  function chooseFile(file) {
    const error = validateFile(file);
    if (error) {
      setStatus(elements.uploadStatus, error, "error");
      elements.fileInput.value = "";
      return;
    }

    clearPreviewUrl();
    state.file = file;
    elements.fileName.textContent = file.name;
    elements.fileSize.textContent = `${formatBytes(file.size)} · ${normalizeType(file)}`;
    elements.fileVisual.replaceChildren();

    if (normalizeType(file).startsWith("image/")) {
      state.previewUrl = URL.createObjectURL(file);
      const image = document.createElement("img");
      image.src = state.previewUrl;
      image.alt = "Preview of the selected upload";
      elements.fileVisual.append(image);
    } else {
      const badge = document.createElement("span");
      badge.className = "file-type-badge";
      badge.textContent = "PDF";
      elements.fileVisual.append(badge);
    }

    hide(elements.dropZone);
    show(elements.filePreview);
    setStatus(elements.uploadStatus, "");
    updateAnalyseButton();
  }

  function clearFile() {
    clearPreviewUrl();
    state.file = null;
    elements.fileInput.value = "";
    elements.fileVisual.replaceChildren();
    hide(elements.filePreview);
    show(elements.dropZone);
    updateAnalyseButton();
  }

  function updateAnalyseButton() {
    elements.analyse.disabled = (
      state.processing
      || Boolean(state.lastResult)
      || !state.file
      || !elements.consent.checked
    );
  }

  function uploadToS3(upload, file) {
    const formData = new FormData();
    Object.entries(upload.fields).forEach(([name, value]) => formData.append(name, value));
    formData.append("file", file);
    show(elements.uploadMeter);
    elements.uploadProgress.value = 0;
    elements.uploadPercent.textContent = "0%";

    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      state.uploadRequest = request;
      request.open("POST", upload.url);
      request.upload.addEventListener("progress", (event) => {
        if (!event.lengthComputable) return;
        const percent = Math.round((event.loaded / event.total) * 100);
        elements.uploadProgress.value = percent;
        elements.uploadPercent.textContent = `${percent}%`;
      });
      request.addEventListener("load", () => {
        state.uploadRequest = null;
        if (request.status >= 200 && request.status < 300) {
          resolve();
        } else {
          reject(new Error("The secure upload failed. Check your connection and try again."));
        }
      });
      request.addEventListener("error", () => {
        state.uploadRequest = null;
        reject(new Error("The secure upload could not reach Amazon S3."));
      });
      request.addEventListener("abort", () => {
        state.uploadRequest = null;
        reject(new DOMException("Upload cancelled", "AbortError"));
      });
      request.send(formData);
    });
  }

  function setPipeline(status, failed = false) {
    const order = ["uploading", "queued", "processing", "summarising", "complete"];
    const aliases = {
      waiting_upload: "queued",
      no_content: "complete",
      error: "complete",
    };
    let current = aliases[status] || status;
    if (state.mode === "document" && status === "processing") current = "summarising";
    if (state.mode === "receipt" && status === "processing") current = "summarising";
    const currentIndex = Math.max(0, order.indexOf(current));
    elements.pipelineSteps.forEach((step, index) => {
      step.classList.toggle("complete", index < currentIndex);
      step.classList.toggle("active", index === currentIndex && !failed);
      step.classList.toggle("error", index === currentIndex && failed);
    });
  }

  function persistActiveJob(uploadComplete) {
    sessionStorage.setItem(activeJobKey, JSON.stringify({
      jobId: state.jobId,
      mode: state.mode,
      filename: state.file?.name || "",
      uploadComplete,
      startedAt: new Date().toISOString(),
    }));
  }

  function clearActiveJob() {
    sessionStorage.removeItem(activeJobKey);
  }

  function showJobReference() {
    if (!state.jobId) {
      hide(elements.jobReference);
      return;
    }
    elements.jobReference.textContent = `Job ${state.jobId.slice(0, 8)}`;
    show(elements.jobReference);
  }

  async function startAnalysis() {
    const fileError = validateFile(state.file);
    if (fileError) {
      setStatus(elements.uploadStatus, fileError, "error");
      return;
    }
    if (!elements.consent.checked) {
      setStatus(elements.uploadStatus, "Confirm that you have permission to upload this file.", "error");
      return;
    }

    state.processing = true;
    state.requestController = new AbortController();
    updateAnalyseButton();
    hide(elements.resultPanel);
    hide(elements.retryAnalysis);
    show(elements.cancelAnalysis);
    show(elements.progressPanel);
    elements.progressTitle.textContent = "Preparing secure upload";
    elements.progressDetail.textContent = state.file.name;
    setPipeline("uploading");
    elements.progressPanel.focus();

    try {
      const request = await apiFetch("/upload", {
        method: "POST",
        body: JSON.stringify({
          mode: state.mode,
          filename: state.file.name,
          contentType: normalizeType(state.file),
        }),
        signal: state.requestController.signal,
      });
      state.jobId = request.jobId;
      persistActiveJob(false);
      showJobReference();

      await uploadToS3(request.upload, state.file);
      persistActiveJob(true);
      hide(elements.uploadMeter);
      elements.progressTitle.textContent = modes[state.mode].processing;
      elements.progressDetail.textContent = "The upload is secure and processing has started.";
      setPipeline("queued");
      await pollResult(state.requestController.signal);
    } catch (error) {
      if (error.name === "AbortError") return;
      failAnalysis(error.message);
    }
  }

  function wait(milliseconds, signal) {
    return new Promise((resolve, reject) => {
      const timeout = window.setTimeout(resolve, milliseconds);
      signal?.addEventListener("abort", () => {
        window.clearTimeout(timeout);
        reject(new DOMException("Request cancelled", "AbortError"));
      }, { once: true });
    });
  }

  async function pollResult(signal) {
    let transientFailures = 0;
    for (let attempt = 0; attempt < config.MAX_POLL_ATTEMPTS; attempt += 1) {
      try {
        const result = await apiFetch(`/results/${encodeURIComponent(state.jobId)}`, { signal });
        transientFailures = 0;
        setPipeline(result.status, result.status === "error");
        elements.progressDetail.textContent = result.stage || "AWS is processing your file.";

        if (terminalStatuses.has(result.status)) {
          if (result.status === "error") {
            clearActiveJob();
            throw new Error(result.result?.message || result.stage || "AWS could not complete this analysis.");
          }
          clearActiveJob();
          renderResult(result);
          return;
        }
      } catch (error) {
        if (error.name === "AbortError") throw error;
        if (error.status === 401 || error.status === 403 || error.status === 404) throw error;
        transientFailures += 1;
        if (transientFailures >= 4) throw error;
        elements.progressDetail.textContent = "Connection interrupted. Retrying automatically…";
      }

      const delay = Math.min(5000, config.POLL_INTERVAL_MS + attempt * 100);
      await wait(delay, signal);
    }
    throw new Error(`Analysis is taking longer than expected. Your job reference is ${state.jobId}.`);
  }

  function failAnalysis(message) {
    state.processing = false;
    state.requestController = null;
    hide(elements.uploadMeter);
    elements.progressTitle.textContent = "Analysis stopped";
    elements.progressDetail.textContent = message;
    setPipeline("complete", true);
    hide(elements.cancelAnalysis);
    show(elements.retryAnalysis);
    updateAnalyseButton();
    elements.progressPanel.focus();
  }

  async function resumeActiveJob() {
    const raw = sessionStorage.getItem(activeJobKey);
    if (!raw) {
      elements.modeCards[0].focus();
      return;
    }

    let active;
    try {
      active = JSON.parse(raw);
    } catch {
      clearActiveJob();
      return;
    }
    if (!active.jobId || !modes[active.mode]) {
      clearActiveJob();
      return;
    }

    state.jobId = active.jobId;
    selectMode(active.mode, { force: true, preserveResult: true });
    if (!active.uploadComplete) {
      try {
        await apiFetch(`/results/${encodeURIComponent(state.jobId)}`, { method: "DELETE" });
      } catch {
        // The retention policy remains the fallback if cleanup cannot be confirmed.
      }
      clearActiveJob();
      state.jobId = null;
      setStatus(elements.uploadStatus, "An interrupted upload was cleared. Please select the file again.", "error");
      return;
    }

    state.processing = true;
    state.requestController = new AbortController();
    hide(elements.resultPanel);
    hide(elements.uploadMeter);
    hide(elements.retryAnalysis);
    show(elements.cancelAnalysis);
    show(elements.progressPanel);
    elements.progressTitle.textContent = "Resuming your analysis";
    elements.progressDetail.textContent = active.filename || "Reconnecting to the AWS workflow.";
    showJobReference();
    setPipeline("processing");
    elements.progressPanel.focus();
    try {
      await pollResult(state.requestController.signal);
    } catch (error) {
      if (error.name !== "AbortError") {
        if (error.status === 404) clearActiveJob();
        failAnalysis(error.status === 404 ? "This analysis has expired or was deleted." : error.message);
      }
    }
  }

  function stopRequests() {
    state.requestController?.abort();
    state.requestController = null;
    state.uploadRequest?.abort();
    state.uploadRequest = null;
  }

  async function cancelAnalysis() {
    const jobId = state.jobId;
    stopRequests();
    elements.cancelAnalysis.disabled = true;
    elements.progressTitle.textContent = "Cancelling analysis";
    elements.progressDetail.textContent = "Deleting the uploaded file and result record…";
    try {
      if (jobId) {
        await apiFetch(`/results/${encodeURIComponent(jobId)}`, { method: "DELETE" });
      }
      resetAnalysis();
      setStatus(elements.uploadStatus, "The analysis was cancelled and its stored data was deleted.", "success");
    } catch (error) {
      clearActiveJob();
      resetAnalysis();
      setStatus(
        elements.uploadStatus,
        `${error.message} Automatic deletion remains scheduled within 24 hours.`,
        "error",
      );
    } finally {
      elements.cancelAnalysis.disabled = false;
    }
  }

  async function retryAnalysis() {
    const oldJobId = state.jobId;
    clearActiveJob();
    if (oldJobId) {
      try {
        await apiFetch(`/results/${encodeURIComponent(oldJobId)}`, { method: "DELETE" });
      } catch {
        // Retry is still useful; lifecycle expiry is the cleanup fallback.
      }
    }
    state.jobId = null;
    hide(elements.progressPanel);
    if (state.file) {
      await startAnalysis();
    } else {
      resetAnalysis();
      setStatus(elements.uploadStatus, "Select the file again to retry.", "error");
    }
  }

  function appendHeading(container, text, level = 3) {
    const heading = document.createElement(`h${level}`);
    heading.textContent = text;
    container.append(heading);
  }

  function appendParagraph(container, text, className = "") {
    if (!text) return;
    const paragraph = document.createElement("p");
    paragraph.textContent = text;
    if (className) paragraph.className = className;
    container.append(paragraph);
  }

  function appendConfidence(container, confidence, label = "confidence") {
    const wrapper = document.createElement("div");
    wrapper.className = "confidence";
    const text = document.createElement("span");
    const rounded = Math.round(Number(confidence) || 0);
    text.textContent = `${rounded}% ${label}`;
    const bar = document.createElement("progress");
    bar.max = 100;
    bar.value = rounded;
    bar.setAttribute("aria-label", `${rounded}% ${label}`);
    wrapper.append(text, bar);
    container.append(wrapper);
  }

  function appendSummaryText(container, text) {
    const marker = /\*\*(.+?)\*\*/g;
    let cursor = 0;
    let match;

    while ((match = marker.exec(text)) !== null) {
      const before = text.slice(cursor, match.index).replaceAll("**", "");
      if (before) container.append(document.createTextNode(before));

      const strong = document.createElement("strong");
      strong.textContent = match[1].trim();
      container.append(strong);
      cursor = marker.lastIndex;
    }

    const remainder = text.slice(cursor).replaceAll("**", "");
    if (remainder) container.append(document.createTextNode(remainder));
  }

  function appendSummary(container, summary) {
    if (!summary) return;
    const lines = summary.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    let list = null;
    lines.forEach((line) => {
      const bullet = line.match(/^(?:[-*•]|\d+[.)])\s+(.+)$/);
      if (bullet) {
        if (!list) {
          list = document.createElement("ul");
          list.className = "summary-list";
          container.append(list);
        }
        const item = document.createElement("li");
        appendSummaryText(item, bullet[1]);
        list.append(item);
      } else {
        list = null;
        const paragraph = document.createElement("p");
        paragraph.className = "result-summary";
        appendSummaryText(paragraph, line);
        container.append(paragraph);
      }
    });
  }

  function renderLabels(container, result) {
    const labels = result.result?.labels || [];
    if (!labels.length) {
      appendParagraph(container, result.result?.message || "No confident objects or scenes were detected.", "empty-result");
      return;
    }
    const grid = document.createElement("div");
    grid.className = "label-grid";
    labels.forEach((label) => {
      const card = document.createElement("article");
      card.className = "label-card";
      appendHeading(card, label.name, 3);
      appendConfidence(card, label.confidence);
      if (label.categories?.length) {
        appendParagraph(card, label.categories.slice(0, 3).join(" · "), "category");
      }
      grid.append(card);
    });
    container.append(grid);
  }

  function safeExternalLink(url, label) {
    if (!/^https:\/\/[^/]+/i.test(url || "")) return null;
    const link = document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = label;
    return link;
  }

  function appendWikipediaOverview(container, person) {
    const overview = document.createElement("section");
    overview.className = "wikipedia-overview";
    overview.setAttribute("aria-label", `Wikipedia overview for ${person.name}`);

    const sourceLabel = document.createElement("p");
    sourceLabel.className = "wikipedia-label";
    sourceLabel.textContent = "Wikipedia overview";
    overview.append(sourceLabel);

    if (person.description) {
      appendParagraph(overview, person.description, "person-description");
    }

    if (person.wikipediaSummary) {
      appendParagraph(overview, person.wikipediaSummary, "person-summary");
    } else if (
      person.wikipediaStatus === "unavailable"
      || person.wikipediaStatus === "summary_unavailable"
    ) {
      appendParagraph(
        overview,
        "The Wikipedia overview is temporarily unavailable.",
        "muted",
      );
    } else {
      appendParagraph(
        overview,
        "Wikipedia did not return an introductory overview for this match.",
        "muted",
      );
    }

    container.append(overview);
  }

  function renderCelebrities(container, result) {
    const data = result.result || {};
    const celebrities = data.celebrities || [];
    if (!celebrities.length) {
      appendParagraph(container, data.message || "No public-figure match met the confidence threshold.", "empty-result");
      if (data.unrecognisedFaces) {
        appendParagraph(container, `${data.unrecognisedFaces} face${data.unrecognisedFaces === 1 ? " was" : "s were"} visible but not matched.`, "muted");
      }
      return;
    }
    const list = document.createElement("div");
    list.className = "people-list";
    celebrities.forEach((person) => {
      const card = document.createElement("article");
      card.className = "person-card";
      const headingRow = document.createElement("div");
      headingRow.className = "person-heading";
      appendHeading(headingRow, person.name, 3);
      const badge = document.createElement("span");
      badge.className = "match-badge";
      badge.textContent = "Possible match";
      headingRow.append(badge);
      card.append(headingRow);
      appendConfidence(card, person.confidence, "match confidence");
      appendWikipediaOverview(card, person);
      const links = document.createElement("div");
      links.className = "reference-links";
      const wikiLink = safeExternalLink(person.wikipediaUrl, "View the full Wikipedia article");
      if (wikiLink) links.append(wikiLink);
      (person.informationUrls || []).slice(0, 2).forEach((url) => {
        const link = safeExternalLink(url, "Rekognition reference");
        if (link) links.append(link);
      });
      if (links.childElementCount) card.append(links);
      list.append(card);
    });
    container.append(list);
    if (data.unrecognisedFaces) {
      appendParagraph(container, `${data.unrecognisedFaces} additional face${data.unrecognisedFaces === 1 ? " was" : "s were"} not matched.`, "muted");
    }
  }

  function renderDocument(container, result) {
    const data = result.result || {};
    appendSummary(container, data.summary || data.summaryMessage || data.message);
    if (data.summaryCoversPartialDocument) {
      appendParagraph(container, "The summary covers the first portion of a long document.", "notice");
    }
    if (data.textPreview) {
      const details = document.createElement("details");
      details.className = "text-details";
      const summary = document.createElement("summary");
      summary.textContent = "View extracted text";
      const preview = document.createElement("pre");
      preview.className = "text-preview";
      preview.textContent = data.textPreview;
      details.append(summary, preview);
      container.append(details);
    }
  }

  function preferredReceiptFields(fields) {
    const order = ["VENDOR_NAME", "INVOICE_RECEIPT_DATE", "INVOICE_RECEIPT_ID", "SUBTOTAL", "TAX", "TOTAL"];
    return [...fields].sort((left, right) => {
      const a = order.indexOf(left.type);
      const b = order.indexOf(right.type);
      return (a === -1 ? 99 : a) - (b === -1 ? 99 : b);
    });
  }

  function humaniseField(value) {
    return String(value || "Field")
      .replaceAll("_", " ")
      .toLowerCase()
      .replace(/\b\w/g, (character) => character.toUpperCase());
  }

  function renderReceipt(container, result) {
    const data = result.result || {};
    appendSummary(container, data.summary || data.summaryMessage || data.message);
    const fields = preferredReceiptFields(data.summaryFields || data.fields || []);
    if (fields.length) {
      appendHeading(container, "Extracted details", 3);
      const details = document.createElement("dl");
      details.className = "receipt-fields";
      fields.forEach((field) => {
        const wrapper = document.createElement("div");
        const term = document.createElement("dt");
        term.textContent = field.label || humaniseField(field.type);
        const description = document.createElement("dd");
        description.textContent = field.value || "";
        const confidence = document.createElement("small");
        confidence.textContent = `${Math.round(Number(field.confidence) || 0)}% confidence`;
        description.append(confidence);
        wrapper.append(term, description);
        details.append(wrapper);
      });
      container.append(details);
    }

    const items = data.lineItems || [];
    if (items.length) {
      appendHeading(container, "Line items", 3);
      const columns = [...new Set(items.flatMap((item) => Object.keys(item)))].slice(0, 8);
      const tableWrap = document.createElement("div");
      tableWrap.className = "table-wrap";
      const table = document.createElement("table");
      const head = document.createElement("thead");
      const headRow = document.createElement("tr");
      columns.forEach((column) => {
        const header = document.createElement("th");
        header.scope = "col";
        header.textContent = humaniseField(column);
        headRow.append(header);
      });
      head.append(headRow);
      const body = document.createElement("tbody");
      items.forEach((item) => {
        const row = document.createElement("tr");
        columns.forEach((column) => {
          const cell = document.createElement("td");
          cell.textContent = item[column] || "—";
          row.append(cell);
        });
        body.append(row);
      });
      table.append(head, body);
      tableWrap.append(table);
      container.append(tableWrap);
    }
  }

  function appendResultMeta(result) {
    elements.resultMeta.replaceChildren();
    const values = [
      ["Task", modes[result.mode || state.mode].label],
      ["File", result.originalFilename || "Uploaded file"],
    ];
    const data = result.result || {};
    if (data.pageCount) values.push(["Pages", String(data.pageCount)]);
    if (data.characterCount) values.push(["Characters read", Number(data.characterCount).toLocaleString("en-GB")]);
    values.push(["Job", result.jobId.slice(0, 8)]);
    values.forEach(([label, value]) => {
      const item = document.createElement("span");
      const strong = document.createElement("strong");
      strong.textContent = `${label}: `;
      item.append(strong, value);
      elements.resultMeta.append(item);
    });
  }

  function renderResult(result) {
    state.processing = false;
    state.requestController = null;
    state.lastResult = result;
    hide(elements.progressPanel);
    hide(elements.uploadMeter);
    show(elements.resultPanel);
    elements.resultBody.replaceChildren();
    const mode = result.mode || state.mode;
    elements.resultTitle.textContent = result.status === "no_content"
      ? "Analysis complete — no confident result"
      : modes[mode].label;
    elements.resultTime.textContent = formatDate(result.updatedAt);
    appendResultMeta(result);

    const renderer = {
      image: renderLabels,
      celebrity: renderCelebrities,
      document: renderDocument,
      receipt: renderReceipt,
    }[mode];
    renderer(elements.resultBody, result);

    const disclaimers = {
      image: "Labels are automated observations and may miss or misclassify content.",
      celebrity: "A similarity match is not proof of identity and must not be used for consequential decisions. The overview is sourced from Wikipedia and may change.",
      document: "Check important statements against the original document. Generated summaries can omit context.",
      receipt: "Check totals and line items against the original before using them for accounting or payment.",
    };
    elements.resultDisclaimer.textContent = disclaimers[mode];
    if (result.expiresAt) {
      elements.resultDisclaimer.textContent += ` Automatic deletion is scheduled from ${formatDate(Number(result.expiresAt) * 1000)}.`;
    }

    if (result.fileUrl && /^https:\/\//i.test(result.fileUrl)) {
      elements.sourceLink.href = result.fileUrl;
      show(elements.sourceLink);
    } else {
      hide(elements.sourceLink);
    }
    resetDeleteConfirmation();
    setStatus(elements.resultStatus, "");
    elements.resultPanel.focus({ preventScroll: true });
    elements.resultPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    updateAnalyseButton();
  }

  async function deleteResult() {
    if (!state.jobId) return;
    if (!state.deleteArmed) {
      state.deleteArmed = true;
      elements.deleteButton.textContent = "Confirm permanent deletion";
      elements.deleteButton.classList.add("armed");
      setStatus(elements.resultStatus, "Select the delete button again to confirm.", "error");
      state.deleteTimer = window.setTimeout(resetDeleteConfirmation, 8000);
      return;
    }

    window.clearTimeout(state.deleteTimer);
    elements.deleteButton.disabled = true;
    try {
      await apiFetch(`/results/${encodeURIComponent(state.jobId)}`, { method: "DELETE" });
      resetAnalysis();
      setStatus(elements.uploadStatus, "The uploaded file and result were permanently deleted.", "success");
    } catch (error) {
      setStatus(elements.resultStatus, error.message, "error");
      resetDeleteConfirmation();
    } finally {
      elements.deleteButton.disabled = false;
    }
  }

  function resetDeleteConfirmation() {
    window.clearTimeout(state.deleteTimer);
    state.deleteArmed = false;
    elements.deleteButton.textContent = "Delete file and result";
    elements.deleteButton.classList.remove("armed");
  }

  async function copyResult() {
    if (!state.lastResult) return;
    try {
      await navigator.clipboard.writeText(elements.resultBody.innerText.trim());
      setStatus(elements.resultStatus, "Result copied to the clipboard.", "success");
    } catch {
      setStatus(elements.resultStatus, "Your browser did not allow clipboard access.", "error");
    }
  }

  function downloadResult() {
    if (!state.lastResult) return;
    const blob = new Blob([JSON.stringify(state.lastResult, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `techderby-${state.lastResult.jobId.slice(0, 8)}.json`;
    link.click();
    URL.revokeObjectURL(url);
    setStatus(elements.resultStatus, "JSON result downloaded.", "success");
  }

  function clearResult({ clearJob = false } = {}) {
    hide(elements.progressPanel);
    hide(elements.resultPanel);
    hide(elements.uploadMeter);
    elements.resultBody.replaceChildren();
    elements.resultMeta.replaceChildren();
    state.lastResult = null;
    resetDeleteConfirmation();
    if (clearJob) state.jobId = null;
  }

  function resetAnalysis() {
    stopRequests();
    state.processing = false;
    clearActiveJob();
    clearResult({ clearJob: true });
    clearFile();
    elements.consent.checked = false;
    setStatus(elements.resultStatus, "");
    updateAnalyseButton();
    elements.modeCards.find((card) => card.getAttribute("aria-pressed") === "true")?.focus();
  }

  function updateNetworkState() {
    const online = navigator.onLine;
    elements.networkNotice.hidden = online;
    elements.serviceStatus.classList.toggle("offline", !online);
    elements.serviceStatusText.textContent = online ? "Online" : "Offline";
  }

  elements.accessForm.addEventListener("submit", verifyAccess);
  elements.revealPasscode.addEventListener("click", () => {
    const visible = elements.passcode.type === "text";
    elements.passcode.type = visible ? "password" : "text";
    elements.revealPasscode.textContent = visible ? "Show" : "Hide";
    elements.revealPasscode.setAttribute("aria-pressed", String(!visible));
  });
  elements.endSession.addEventListener("click", endSession);
  elements.modeCards.forEach((card) => {
    card.addEventListener("click", () => selectMode(card.dataset.mode));
  });
  elements.dropZone.addEventListener("click", () => elements.fileInput.click());
  elements.dropZone.addEventListener("dragover", (event) => {
    event.preventDefault();
    elements.dropZone.classList.add("dragover");
  });
  elements.dropZone.addEventListener("dragleave", () => elements.dropZone.classList.remove("dragover"));
  elements.dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    elements.dropZone.classList.remove("dragover");
    chooseFile(event.dataTransfer.files[0]);
  });
  elements.fileInput.addEventListener("change", () => chooseFile(elements.fileInput.files[0]));
  elements.removeFile.addEventListener("click", clearFile);
  elements.consent.addEventListener("change", updateAnalyseButton);
  elements.analyse.addEventListener("click", startAnalysis);
  elements.cancelAnalysis.addEventListener("click", cancelAnalysis);
  elements.retryAnalysis.addEventListener("click", retryAnalysis);
  elements.deleteButton.addEventListener("click", deleteResult);
  elements.newAnalysis.addEventListener("click", resetAnalysis);
  elements.copyResult.addEventListener("click", copyResult);
  elements.downloadResult.addEventListener("click", downloadResult);
  window.addEventListener("online", updateNetworkState);
  window.addEventListener("offline", updateNetworkState);
  window.addEventListener("beforeunload", clearPreviewUrl);

  selectMode(state.mode);
  updateNetworkState();
  validateStoredSession();
})();
