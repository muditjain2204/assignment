const STANDARD_CHARS = [
  ..."abcdefghijklmnopqrstuvwxyz",
  ..."ABCDEFGHIJKLMNOPQRSTUVWXYZ",
  ..."0123456789",
  ".", ",", "?", "!", ":", ";", "'", '"', "-", "(", ")", "/", "&", "+", "=", "%", "@", "#", "*", "_"
];

const SAMPLE_TEXT = `4. Effect of increasing stride
Reduces the size of the feature map.
Reduces the number of mathematical operations.
Reduces computational cost and memory usage.
Increases processing speed.
A very large stride may result in loss of important features.

Ex: For a given convolution layer
Stride 1: 30 x 30 x 16
Stride 2: 15 x 15 x 16
Stride 3: 10 x 10 x 16

5. Why is dropout applied during training but not testing?
During training:
Randomly deactivates neurons
Prevents overfitting
Reduces dependency on particular neurons
Improves the generalization ability of the model.

During testing:
All neurons remain active
Dropout is disabled to produce stable and consistent prediction.`;

const state = {
  profiles: [],
  activeProfileId: null,
  inspectProfileId: null,
  inputMode: "text",
  paper: "lined",
  ink: "#162e84",
  pages: [],
  currentPage: 0,
  pdfUrl: null,
  zoomed: false,
  lastExtractedProfileId: null,
};

const el = (id) => document.getElementById(id);

function showToast(msg, duration = 2600) {
  const t = el("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => t.classList.add("hidden"), duration);
}

function switchTab(tabName) {
  document.querySelectorAll(".nav-tab").forEach((b) => {
    const active = b.dataset.tab === tabName;
    b.classList.toggle("active", active);
    b.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });
  if (tabName === "profiles") {
    renderProfileInspector();
  }
}

async function fetchProfiles(preferId = null) {
  try {
    const res = await fetch("/profiles");
    const data = await res.json();
    state.profiles = data.profiles || [];

    const select = el("profileSelect");
    select.innerHTML = "";
    if (!state.profiles.length) {
      select.innerHTML = `<option value="">No profiles yet — add one first</option>`;
      el("profileMeta").textContent = "Go to 'Add Handwriting' to upload your sheet.";
      state.activeProfileId = null;
      return;
    }

    for (const p of state.profiles) {
      const opt = document.createElement("option");
      opt.value = p.profile_id;
      const tag = p.is_builtin ? " (built-in)" : "";
      opt.textContent = `${p.name}${tag} — ${p.unique_chars} chars`;
      select.appendChild(opt);
    }

    const wanted = preferId || state.activeProfileId;
    const found = state.profiles.find((p) => p.profile_id === wanted);
    state.activeProfileId = found ? found.profile_id : state.profiles[0].profile_id;
    select.value = state.activeProfileId;
    if (!state.inspectProfileId || !state.profiles.find((p) => p.profile_id === state.inspectProfileId)) {
      state.inspectProfileId = state.activeProfileId;
    }
    updateProfileMeta();
    renderProfileChips();
  } catch (err) {
    el("profileMeta").textContent = "Could not load profiles from backend.";
  }
}

function updateProfileMeta() {
  const p = state.profiles.find((x) => x.profile_id === state.activeProfileId);
  if (!p) {
    el("profileMeta").textContent = "";
    return;
  }
  el("profileMeta").textContent = `${p.unique_chars} unique chars • ${p.total_glyphs} total glyphs • mode: ${p.mode}`;
}

async function loadSequenceGuide() {
  try {
    const res = await fetch("/sequence/guide");
    const data = await res.json();
    const lines = data.rows.map(
      (r, idx) => `Row ${idx + 1} (${String(r.length).padStart(2, " ")}):   ${r.split("").join("   ")}`
    );
    el("sequenceGuideBox").textContent = lines.join("\n");
  } catch {
    el("sequenceGuideBox").textContent = "Could not load sequence guide.";
  }
}

function bindDropzone(zoneId, inputId, labelId, onFile, multiple = false) {
  const zone = el(zoneId);
  const input = el(inputId);
  const label = el(labelId);

  const updateLabel = (files) => {
    if (!files || !files.length) return;
    label.textContent = files.length === 1 ? files[0].name : `${files.length} files selected (${Array.from(files).map((f) => f.name).join(", ")})`;
  };

  input.addEventListener("change", () => {
    if (input.files?.length) {
      updateLabel(input.files);
      onFile?.(input.files[0]);
    }
  });

  ["dragenter", "dragover"].forEach((ev) => {
    zone.addEventListener(ev, (e) => {
      e.preventDefault();
      zone.classList.add("dragover");
    });
  });

  ["dragleave", "drop"].forEach((ev) => {
    zone.addEventListener(ev, (e) => {
      e.preventDefault();
      zone.classList.remove("dragover");
    });
  });

  zone.addEventListener("drop", (e) => {
    const files = e.dataTransfer?.files;
    if (files?.length) {
      const dt = new DataTransfer();
      const limit = multiple ? files.length : 1;
      for (let i = 0; i < limit; i++) dt.items.add(files[i]);
      input.files = dt.files;
      updateLabel(input.files);
      onFile?.(input.files[0]);
    }
  });
}

function updatePreviewPage() {
  if (!state.pages.length) return;
  const img = el("previewImage");
  img.src = state.pages[state.currentPage];
  img.classList.remove("hidden");
  el("emptyPreview").classList.add("hidden");

  const multi = state.pages.length > 1;
  el("prevPageBtn").classList.toggle("hidden", !multi);
  el("nextPageBtn").classList.toggle("hidden", !multi);
  el("pageIndicator").classList.toggle("hidden", !multi);
  el("zoomToggleBtn").classList.remove("hidden");

  el("pageIndicator").textContent = `Page ${state.currentPage + 1} / ${state.pages.length}`;
  el("prevPageBtn").disabled = state.currentPage <= 0;
  el("nextPageBtn").disabled = state.currentPage >= state.pages.length - 1;
}

async function generatePreview() {
  const errBox = el("studioError");
  const missBox = el("missingBanner");
  errBox.classList.add("hidden");
  missBox.classList.add("hidden");

  if (!state.activeProfileId) {
    errBox.textContent = "Please select or upload a handwriting profile first.";
    errBox.classList.remove("hidden");
    return;
  }

  const fd = new FormData();
  fd.append("profile_id", state.activeProfileId);

  if (state.inputMode === "file") {
    const f = el("assignmentFile").files?.[0];
    if (!f) {
      errBox.textContent = "Please select a .txt, .md, .pdf, or .docx file to render.";
      errBox.classList.remove("hidden");
      return;
    }
    fd.append("file", f);
  } else {
    const text = el("assignmentText").value;
    if (!text.trim()) {
      errBox.textContent = "Please enter some text (or click 'Load sample').";
      errBox.classList.remove("hidden");
      return;
    }
    fd.append("text", text);
  }

  fd.append("paper", state.paper);
  fd.append("paper_color", state.paper === "warm" ? "warm" : "white");
  fd.append("paper_grain", String(el("grainToggle").checked));
  fd.append("ink", state.ink);
  fd.append("cursive_connect", String(el("cursiveToggle").checked));
  fd.append("char_gap", el("charGapRange").value);
  fd.append("word_space", el("wordSpaceRange").value);
  fd.append("overlap", el("overlapRange").value);
  fd.append("jitter", el("jitterRange").value);
  fd.append("text_size", el("textSizeRange").value);
  fd.append("line_spacing", el("lineSpacingRange").value);
  fd.append("draw_missing_placeholder", "false");
  fd.append("seed", "15");

  const btn = el("renderBtn");
  const spinner = el("renderSpinner");
  btn.disabled = true;
  spinner.classList.remove("hidden");
  btn.querySelector(".btn-label").textContent = "Rendering...";

  try {
    const res = await fetch("/render/preview", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Rendering failed");
    }

    state.pages = data.page_urls;
    state.currentPage = 0;
    state.pdfUrl = data.pdf_url;

    const dl = el("downloadPdfBtn");
    dl.href = data.pdf_url;
    dl.classList.remove("disabled");

    const missingKeys = Object.keys(data.missing_chars || {});
    el("renderStats").innerHTML = `
      <span class="stat-pill good">${data.total_pages} page${data.total_pages === 1 ? "" : "s"}</span>
      <span class="stat-pill">${data.total_words_rendered} words</span>
      <span class="stat-pill">${data.total_chars_rendered} chars</span>
      ${
        missingKeys.length
          ? `<span class="stat-pill warn">${missingKeys.length} missing char${missingKeys.length === 1 ? "" : "s"}</span>`
          : `<span class="stat-pill good">0 missing</span>`
      }
    `;

    if (missingKeys.length) {
      const formatted = missingKeys.map((k) => `'${k}' (×${data.missing_chars[k]})`).join(", ");
      missBox.textContent = `Characters not found in this profile (skipped cleanly): ${formatted}`;
      missBox.classList.remove("hidden");
    }

    updatePreviewPage();
    showToast("Rendered preview ready");
  } catch (err) {
    errBox.textContent = err.message || "Unexpected rendering error.";
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    spinner.classList.add("hidden");
    btn.querySelector(".btn-label").textContent = "Generate Preview";
  }
}

async function uploadCapture(endpoint, fileInputId, nameInputId, extraFields = {}, multi = false) {
  const files = el(fileInputId).files;
  if (!files?.length) {
    showToast("Choose an image, PDF, or DOCX first");
    return;
  }
  const fd = new FormData();
  if (multi) {
    for (const f of files) fd.append("files", f);
  } else {
    fd.append("file", files[0]);
  }
  fd.append("name", el(nameInputId).value.trim() || "My Handwriting");
  for (const [k, v] of Object.entries(extraFields)) {
    fd.append(k, String(v));
  }

  const card = el("extractResultCard");
  showToast("Extracting handwriting...");

  try {
    const res = await fetch(endpoint, { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Extraction failed");

    state.lastExtractedProfileId = data.profile_id;
    await fetchProfiles(data.profile_id);

    card.classList.remove("hidden");
    el("extractResultTitle").textContent = `Extracted "${data.name}"`;
    el("extractStats").innerHTML = `
      <span class="stat-pill good">${data.unique_chars} unique chars</span>
      <span class="stat-pill">${data.extracted_count} glyphs</span>
      ${
        data.detected_rows !== undefined
          ? `<span class="stat-pill">${data.detected_rows}/${data.expected_rows} rows</span>`
          : `<span class="stat-pill">rotated ${data.rotation_applied_deg || 0}°</span>`
      }
    `;

    const warnBox = el("extractWarnings");
    const warns = data.warnings || [];
    if (warns.length) {
      warnBox.innerHTML = warns
        .map((w) => (typeof w === "string" ? `• ${w}` : `• Cell ${w.cell_index} (${w.char}): ${w.reasons.join(", ")}`))
        .join("<br>");
      warnBox.classList.remove("hidden");
    } else {
      warnBox.classList.add("hidden");
    }

    el("extractContactImg").src = `/profiles/${data.profile_id}/contact-sheet?t=${Date.now()}`;
    const dbgWrap = el("extractDebugWrap");
    if (data.has_debug_overlay) {
      el("extractDebugImg").src = `/profiles/${data.profile_id}/debug-overlay?t=${Date.now()}`;
      dbgWrap.classList.remove("hidden");
    } else {
      dbgWrap.classList.add("hidden");
    }

    card.scrollIntoView({ behavior: "smooth", block: "start" });
    showToast("Profile extracted!");
  } catch (err) {
    showToast(`Error: ${err.message}`, 4000);
  }
}

function renderProfileChips() {
  const wrap = el("profileChips");
  wrap.innerHTML = "";
  for (const p of state.profiles) {
    const btn = document.createElement("button");
    btn.className = `profile-chip ${p.profile_id === state.inspectProfileId ? "active" : ""}`;
    btn.innerHTML = `<span>${p.name}</span><span class="chip-count">${p.unique_chars}</span>`;
    btn.addEventListener("click", () => {
      state.inspectProfileId = p.profile_id;
      renderProfileChips();
      renderProfileInspector();
    });
    wrap.appendChild(btn);
  }
}

function renderProfileInspector() {
  const p = state.profiles.find((x) => x.profile_id === state.inspectProfileId);
  const insp = el("profileInspector");
  const delBtn = el("deleteProfileBtn");
  if (!p) {
    insp.classList.add("hidden");
    delBtn.classList.add("hidden");
    return;
  }
  insp.classList.remove("hidden");
  delBtn.classList.toggle("hidden", !!p.is_builtin);

  const avail = new Set(p.available_chars || []);
  const vCounts = p.variant_counts || {};
  el("inspectorStats").innerHTML = `
    <span class="stat-pill good">${p.unique_chars} unique chars</span>
    <span class="stat-pill">${p.total_glyphs} total glyphs</span>
    <span class="stat-pill">${p.is_builtin ? "Built-in demo profile" : "Uploaded profile"}</span>
    <span class="stat-pill">Mode: ${p.mode}</span>
  `;

  const grid = el("charCoverageGrid");
  grid.innerHTML = "";
  for (const ch of STANDARD_CHARS) {
    const cell = document.createElement("div");
    const count = vCounts[ch] || (avail.has(ch) ? 1 : 0);
    cell.className = `char-cell ${count > 0 ? "present" : "missing"}`;
    cell.innerHTML = count > 1 ? `<span>${ch}</span><span class="v-badge">${count}×</span>` : `<span>${ch}</span>`;
    cell.title = count > 0 ? `Present: ${ch} (${count} variant${count === 1 ? "" : "s"})` : `Missing: ${ch}`;
    grid.appendChild(cell);
  }

  el("inspectContactImg").src = `/profiles/${p.profile_id}/contact-sheet?t=${Date.now()}`;
  const dbgWrap = el("inspectDebugWrap");
  if (p.has_debug_overlay) {
    el("inspectDebugImg").src = `/profiles/${p.profile_id}/debug-overlay?t=${Date.now()}`;
    dbgWrap.classList.remove("hidden");
  } else {
    dbgWrap.classList.add("hidden");
  }
}

function init() {
  // Tabs
  document.querySelectorAll(".nav-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  el("goToCaptureBtn").addEventListener("click", () => switchTab("capture"));

  // Profile select
  el("profileSelect").addEventListener("change", (e) => {
    state.activeProfileId = e.target.value;
    state.inspectProfileId = state.activeProfileId;
    updateProfileMeta();
  });

  // Input mode toggle
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.inputMode = btn.dataset.inputMode;
      document.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      el("inputTextWrap").classList.toggle("hidden", state.inputMode !== "text");
      el("inputFileWrap").classList.toggle("hidden", state.inputMode !== "file");
    });
  });

  // Sample text
  el("loadSampleBtn").addEventListener("click", () => {
    el("assignmentText").value = SAMPLE_TEXT;
    if (state.inputMode !== "text") {
      document.querySelector('.seg-btn[data-input-mode="text"]').click();
    }
    showToast("Sample assignment loaded");
  });

  // Paper style
  document.querySelectorAll(".paper-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.paper = btn.dataset.paper;
      document.querySelectorAll(".paper-btn").forEach((b) => b.classList.toggle("active", b === btn));
      if (state.paper === "warm") {
        el("grainToggle").checked = true;
      }
    });
  });

  // Ink color swatches & picker
  const setInk = (hex) => {
    state.ink = hex.toLowerCase();
    el("customInk").value = state.ink;
    el("inkHexLabel").textContent = state.ink;
    document.querySelectorAll(".ink-swatch").forEach((s) => {
      s.classList.toggle("active", s.dataset.ink.toLowerCase() === state.ink);
    });
  };
  document.querySelectorAll(".ink-swatch").forEach((s) => {
    s.addEventListener("click", () => setInk(s.dataset.ink));
  });
  el("customInk").addEventListener("input", (e) => setInk(e.target.value));

  // Sliders live labels
  const rangeBindings = [
    ["charGapRange", "charGapVal", (v) => Number(v).toFixed(2)],
    ["wordSpaceRange", "wordSpaceVal", (v) => Number(v).toFixed(2)],
    ["overlapRange", "overlapVal", (v) => Number(v).toFixed(1)],
    ["jitterRange", "jitterVal", (v) => Number(v).toFixed(2)],
    ["textSizeRange", "textSizeVal", (v) => `${v} px`],
    ["lineSpacingRange", "lineSpacingVal", (v) => `${v} px`],
  ];
  for (const [rId, vId, fmt] of rangeBindings) {
    const r = el(rId);
    const v = el(vId);
    r.addEventListener("input", () => (v.textContent = fmt(r.value)));
  }

  // Render button & Ctrl/Cmd+Enter shortcut
  el("renderBtn").addEventListener("click", generatePreview);
  el("assignmentText").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      generatePreview();
    }
  });

  // Pagination & zoom
  el("prevPageBtn").addEventListener("click", () => {
    if (state.currentPage > 0) {
      state.currentPage--;
      updatePreviewPage();
    }
  });
  el("nextPageBtn").addEventListener("click", () => {
    if (state.currentPage < state.pages.length - 1) {
      state.currentPage++;
      updatePreviewPage();
    }
  });
  el("zoomToggleBtn").addEventListener("click", () => {
    state.zoomed = !state.zoomed;
    el("previewImage").classList.toggle("zoomed", state.zoomed);
    el("zoomToggleBtn").textContent = state.zoomed ? "Fit" : "100%";
  });

  // Dropzones
  bindDropzone("textDropzone", "assignmentFile", "textFileLabel");
  bindDropzone("seqDropzone", "seqFile", "seqFileLabel");
  bindDropzone("tplDropzone", "tplFile", "tplFileLabel", null, true);

  // Capture buttons
  el("seqUploadBtn").addEventListener("click", () =>
    uploadCapture("/profiles/extract-sequence", "seqFile", "seqProfileName", {
      remove_ruled_lines: el("seqRemoveLines").checked,
    })
  );
  el("tplUploadBtn").addEventListener("click", () =>
    uploadCapture("/profiles/extract", "tplFile", "tplProfileName", {}, true)
  );
  el("useExtractedBtn").addEventListener("click", () => {
    if (state.lastExtractedProfileId) {
      state.activeProfileId = state.lastExtractedProfileId;
      el("profileSelect").value = state.activeProfileId;
      updateProfileMeta();
      switchTab("studio");
    }
  });

  // Delete profile
  el("deleteProfileBtn").addEventListener("click", async () => {
    const id = state.inspectProfileId;
    if (!id) return;
    if (!confirm("Delete this handwriting profile?")) return;
    const res = await fetch(`/profiles/${id}`, { method: "DELETE" });
    if (res.ok) {
      showToast("Profile deleted");
      state.inspectProfileId = null;
      await fetchProfiles();
      renderProfileInspector();
    }
  });

  // Pre-fill sample text and load data
  el("assignmentText").value =
    "Name: Mudit Jain\nVIT Bhopal University\n\nI am Mudit Jain Btech undergraduate in VIT Bhopal University pursuing computer science engineering specialisation in artificial intelligence and machine learning and passionate about building AI agent and software applications.\n\nQuick Check:\n0 1 2 3 4 5 6 7 8 9\n10 + 20 = 30   50% @ #1 & (ok)? *";

  Promise.all([fetchProfiles(), loadSequenceGuide()]).then(() => {
    if (state.activeProfileId) {
      generatePreview();
    }
  });
}

document.addEventListener("DOMContentLoaded", init);
