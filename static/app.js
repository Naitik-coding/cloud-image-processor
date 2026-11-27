"use strict";

// ---- Configuration ---------------------------------------------------
const MAX_BYTES = 25 * 1024 * 1024; // 25 MB
const ALLOWED = ["jpg", "jpeg", "png", "webp", "bmp", "tiff", "tif", "gif"];

// ---- Element handles -------------------------------------------------
const el = (id) => document.getElementById(id);
const drop = el("drop");
const fileInput = el("file");
const browseBtn = el("browse");
const dropPrompt = el("dropPrompt");
const fileProgressCard = el("fileProgressCard");
const filenameLabel = el("filename");
const fileMetaLabel = el("fileMeta");
const removeFileBtn = el("removeFile");
const statusPct = el("statusPct");
const barFill = el("barFill");
const convertBtn = el("convert");
const convertBtnLabel = el("convertBtnLabel");
const convertHelp = el("convertHelp");
const downloadBtn = el("downloadBtn");
const message = el("message");
const historyBody = el("historyBody");
const clearBtn = el("clearBtn");

// Preview elements
const fileThumb = el("fileThumb");
const thumbFallback = el("thumbFallback");

// Tool elements
const toolPills = document.querySelectorAll("#toolPills .opt-pill");
const toolSectionConvert = el("toolSectionConvert");
const toolSectionCompress = el("toolSectionCompress");
const toolSectionPdf = el("toolSectionPdf");
const formatSel = el("format");
const qualityPills = document.querySelectorAll("#qualityPills .opt-pill");
const pagePills = document.querySelectorAll("#pagePills .opt-pill");
const summaryOutput = el("summaryOutput");
const summarySize = el("summarySize");

// State
let selectedFile = null;
let currentPreviewUrl = null;
let selectedTool = "convert"; // 'convert' | 'compress' | 'pdf'
let selectedQuality = "balanced";
let selectedPageSize = "fit";
let pollTimer = null;
const sessionJobIds = new Set();
const sessionJobOptions = new Map(); // jobId -> options for retry

// ---- Tool Selector Interaction ---------------------------------------
toolPills.forEach((pill) => {
  pill.addEventListener("click", () => {
    toolPills.forEach((p) => p.classList.remove("active"));
    pill.classList.add("active");
    selectedTool = pill.getAttribute("data-tool");

    // Toggle corresponding option sections
    toolSectionConvert.classList.toggle("hidden", selectedTool !== "convert");
    toolSectionCompress.classList.toggle("hidden", selectedTool !== "compress");
    toolSectionPdf.classList.toggle("hidden", selectedTool !== "pdf");

    if (convertBtnLabel) {
      if (selectedTool === "convert") convertBtnLabel.textContent = "Convert format";
      else if (selectedTool === "compress") convertBtnLabel.textContent = "Compress image";
      else if (selectedTool === "pdf") convertBtnLabel.textContent = "Convert to PDF";
    }

    updateSummary();
  });
});

// Quality Pills (for Compress tool)
qualityPills.forEach((pill) => {
  pill.addEventListener("click", () => {
    qualityPills.forEach((p) => p.classList.remove("active"));
    pill.classList.add("active");
    selectedQuality = pill.getAttribute("data-val");
    updateSummary();
  });
});

// Page Size Pills (for To PDF tool)
pagePills.forEach((pill) => {
  pill.addEventListener("click", () => {
    pagePills.forEach((p) => p.classList.remove("active"));
    pill.classList.add("active");
    selectedPageSize = pill.getAttribute("data-val");
    updateSummary();
  });
});

if (formatSel) {
  formatSel.addEventListener("change", updateSummary);
}

function updateSummary() {
  if (!summaryOutput) return;

  if (selectedTool === "convert") {
    const fmt = formatSel ? formatSel.value.toUpperCase() : "PNG";
    summaryOutput.textContent = fmt;
  } else if (selectedTool === "compress") {
    const qLabel =
      selectedQuality === "high" ? "High" :
      selectedQuality === "small" ? "Small file" : "Balanced";
    summaryOutput.textContent = `Compressed · ${qLabel}`;
  } else if (selectedTool === "pdf") {
    const pLabel = selectedPageSize === "a4" ? "A4 Page" : "Fit to image";
    summaryOutput.textContent = `PDF · ${pLabel}`;
  }

  if (summarySize) {
    if (!selectedFile) {
      summarySize.textContent = "--";
    } else {
      summarySize.textContent = estimateOutputSize(selectedFile.size, selectedTool);
    }
  }
}

function estimateOutputSize(bytes, tool) {
  if (!bytes) return "--";
  let factor = 1.0;

  if (tool === "compress") {
    switch (selectedQuality) {
      case "high": factor = 0.82; break;
      case "balanced": factor = 0.58; break;
      case "small": factor = 0.35; break;
      default: factor = 0.6; break;
    }
  } else if (tool === "convert") {
    const fmt = formatSel ? formatSel.value : "png";
    const inExt = selectedFile ? selectedFile.name.split(".").pop().toLowerCase() : "jpg";
    if (fmt === "webp") factor = 0.45;
    else if (fmt === "jpg") factor = inExt === "png" ? 0.4 : 0.85;
    else if (fmt === "png") factor = inExt === "jpg" ? 1.4 : 0.95;
    else if (fmt === "bmp") factor = 3.5;
    else factor = 0.9;
  } else if (tool === "pdf") {
    factor = 1.05;
  }

  const estBytes = bytes * factor;
  return `~${fmtSize(estBytes)}`;
}

// ---- File Selection & Thumbnail Preview ------------------------------
if (browseBtn) {
  browseBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
}

if (drop) {
  drop.addEventListener("click", (e) => {
    if (e.target.closest("#browse")) return;
    fileInput.click();
  });

  drop.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });

  ["dragenter", "dragover"].forEach((ev) =>
    drop.addEventListener(ev, (e) => {
      e.preventDefault();
      drop.classList.add("drag");
    })
  );

  ["dragleave", "drop"].forEach((ev) =>
    drop.addEventListener(ev, (e) => {
      e.preventDefault();
      drop.classList.remove("drag");
    })
  );

  drop.addEventListener("drop", (e) => {
    if (e.dataTransfer.files.length) chooseFile(e.dataTransfer.files[0]);
  });
}

fileInput.addEventListener("change", () => {
  if (fileInput.files.length) chooseFile(fileInput.files[0]);
});

if (removeFileBtn) {
  removeFileBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    clearSelectedFile();
  });
}

function chooseFile(file) {
  if (!file) return;
  const ext = file.name.split(".").pop().toLowerCase();
  if (!ALLOWED.includes(ext)) {
    return showMessage(`Unsupported file type. Use JPG, PNG, WebP, BMP, TIFF, or GIF.`, "error");
  }
  if (file.size > MAX_BYTES) {
    return showMessage("File exceeds the 25 MB limit.", "error");
  }

  selectedFile = file;
  filenameLabel.textContent = file.name;
  fileMetaLabel.textContent = `${fmtSize(file.size)} · Ready to process`;
  setBar(0);
  statusPct.textContent = "0%";

  // Thumbnail preview
  if (currentPreviewUrl) {
    URL.revokeObjectURL(currentPreviewUrl);
  }
  try {
    currentPreviewUrl = URL.createObjectURL(file);
    fileThumb.src = currentPreviewUrl;
    fileThumb.classList.remove("hidden");
    thumbFallback.classList.add("hidden");
  } catch (_) {
    fileThumb.classList.add("hidden");
    thumbFallback.classList.remove("hidden");
  }

  fileProgressCard.classList.remove("hidden");
  convertBtn.disabled = false;
  convertHelp.textContent = "Ready to start";
  if (downloadBtn) downloadBtn.classList.add("hidden");
  hideMessage();
  updateSummary();
}

function clearSelectedFile() {
  selectedFile = null;
  fileInput.value = "";
  if (currentPreviewUrl) {
    URL.revokeObjectURL(currentPreviewUrl);
    currentPreviewUrl = null;
  }
  fileThumb.src = "";
  fileThumb.classList.add("hidden");
  thumbFallback.classList.remove("hidden");
  fileProgressCard.classList.add("hidden");
  convertBtn.disabled = true;
  convertHelp.textContent = "Available once an image is selected";
  if (downloadBtn) downloadBtn.classList.add("hidden");
  setBar(0);
  updateSummary();
  hideMessage();
}

// ---- Clear Jobs Button -----------------------------------------------
if (clearBtn) {
  clearBtn.addEventListener("click", async () => {
    sessionJobIds.clear();
    sessionJobOptions.clear();
    historyBody.innerHTML = `<tr><td colspan="5" class="empty-state">No jobs yet.</td></tr>`;
    try {
      await postJSON("/api/jobs/clear", {});
    } catch (_) {}
  });
}

// ---- Conversion Workflow ---------------------------------------------
convertBtn.addEventListener("click", startProcessing);

async function startProcessing() {
  if (!selectedFile) return;
  convertBtn.disabled = true;
  hideMessage();
  if (downloadBtn) downloadBtn.classList.add("hidden");

  fileMetaLabel.textContent = `${fmtSize(selectedFile.size)} · Preparing upload…`;
  setBar(5);

  const options = {
    operation: selectedTool,
    format: selectedTool === "convert" ? (formatSel ? formatSel.value : "png") : undefined,
    quality: selectedTool === "compress" ? selectedQuality : undefined,
    page_size: selectedTool === "pdf" ? selectedPageSize : undefined,
  };

  try {
    // 1) Ask server for pre-signed S3 PUT URL
    const presign = await postJSON("/api/upload-url", {
      filename: selectedFile.name,
      content_type: selectedFile.type || "application/octet-stream",
      size: selectedFile.size,
    });
    if (presign.error) throw new Error(presign.error);

    const jobId = presign.job_id;
    sessionJobIds.add(jobId);
    sessionJobOptions.set(jobId, options);
    loadHistory();

    // 2) Upload file directly to S3 via pre-signed PUT
    fileMetaLabel.textContent = `${fmtSize(selectedFile.size)} · Uploading to S3…`;
    await uploadToS3(presign.upload_url, selectedFile, presign.content_type);

    // 3) Start processing job on backend
    fileMetaLabel.textContent = `${fmtSize(selectedFile.size)} · Queued for processing…`;
    setBar(10);
    const started = await postJSON(`/api/jobs/${jobId}/start`, options);
    if (started.error) throw new Error(started.error);

    // 4) Poll status until done
    poll(jobId);
  } catch (err) {
    fileMetaLabel.textContent = "Upload or processing failed";
    setBar(0);
    showMessage(err.message || "Something went wrong.", "error");
    convertBtn.disabled = false;
  }
}

function uploadToS3(url, file, contentType) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url, true);
    xhr.setRequestHeader("Content-Type", contentType);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        const pct = Math.round((e.loaded / e.total) * 100);
        setBar(pct);
        fileMetaLabel.textContent = `${fmtSize(file.size)} · Uploading to S3…`;
      }
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error(`Upload failed (HTTP ${xhr.status}). Check S3 CORS configuration.`));
    xhr.onerror = () => reject(new Error("Upload failed. Check your network or bucket CORS rules."));
    xhr.send(file);
  });
}

// ---- Polling Status --------------------------------------------------
function poll(jobId) {
  clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    try {
      const job = await getJSON(`/api/jobs/${jobId}`);
      renderCurrent(job);
      if (job.status === "COMPLETED" || job.status === "FAILED") {
        clearInterval(pollTimer);
        convertBtn.disabled = false;
        if (job.status === "COMPLETED") {
          await prepareDownload(jobId);
        } else {
          showMessage(job.error || "Image processing failed.", "error");
        }
        loadHistory();
      }
    } catch (_) {
      /* transient network hiccup */
    }
  }, 2000);
}

function renderCurrent(job) {
  if (job.status === "PROCESSING") {
    fileMetaLabel.textContent = `Processing… ${job.progress || 0}%`;
    setBar(job.progress || 40);
  } else if (job.status === "COMPLETED") {
    fileMetaLabel.textContent = `Completed in ${job.took_seconds ?? "?"}s`;
    setBar(100);
  } else if (job.status === "QUEUED") {
    fileMetaLabel.textContent = "Waiting in queue…";
    setBar(10);
  } else if (job.status === "FAILED") {
    fileMetaLabel.textContent = "Processing failed";
    setBar(0);
  }
}

async function prepareDownload(jobId) {
  try {
    const res = await getJSON(`/api/jobs/${jobId}/download`);
    if (res.download_url && downloadBtn) {
      downloadBtn.href = res.download_url;
      downloadBtn.classList.remove("hidden");
    }
  } catch (_) {}
}

// ---- Recent Jobs Table & Retry ---------------------------------------
async function loadHistory() {
  try {
    if (sessionJobIds.size === 0) {
      historyBody.innerHTML = `<tr><td colspan="5" class="empty-state">No jobs yet.</td></tr>`;
      return;
    }
    const data = await getJSON("/api/jobs");
    const allJobs = data.jobs || [];
    const jobs = allJobs.filter((j) => sessionJobIds.has(j.id));
    if (!jobs.length) {
      historyBody.innerHTML = `<tr><td colspan="5" class="empty-state">No jobs yet.</td></tr>`;
      return;
    }
    historyBody.innerHTML = jobs.map(rowFor).join("");

    // Wire up download and retry clicks
    jobs.forEach((j) => {
      if (j.status === "COMPLETED") {
        const a = document.getElementById(`dl-${j.id}`);
        if (a) {
          a.addEventListener("click", async (e) => {
            e.preventDefault();
            const res = await getJSON(`/api/jobs/${j.id}/download`);
            if (res.download_url) window.location.href = res.download_url;
          });
        }
      } else if (j.status === "FAILED") {
        const retryBtn = document.getElementById(`retry-${j.id}`);
        if (retryBtn) {
          retryBtn.addEventListener("click", async () => {
            await retryJob(j.id);
          });
        }
      }
    });
  } catch (_) {}
}

async function retryJob(jobId) {
  const options = sessionJobOptions.get(jobId) || { operation: "convert", format: "png" };
  showMessage("Retrying job…", "info");
  try {
    const res = await postJSON(`/api/jobs/${jobId}/start`, options);
    if (res.error) throw new Error(res.error);
    poll(jobId);
    loadHistory();
  } catch (err) {
    showMessage(err.message || "Retry failed.", "error");
  }
}

function rowFor(j) {
  const ext = (j.format || j.original_name.split(".").pop()).toLowerCase();
  let opts = "—";

  if (j.operation === "convert") {
    opts = `Convert · ${(j.format || "PNG").toUpperCase()}`;
  } else if (j.operation === "compress") {
    const qStr = j.quality ? (j.quality.charAt(0).toUpperCase() + j.quality.slice(1)) : "Balanced";
    let savings = "";
    if (j.status === "COMPLETED" && j.saved_percent != null) {
      savings = `<span class="savings-tag">Saved ${j.saved_percent}%</span>`;
    }
    opts = `Compress · ${qStr} ${savings}`;
  } else if (j.operation === "pdf") {
    const pStr = j.page_size === "a4" ? "A4" : "Fit";
    opts = `PDF · ${pStr}`;
  }

  const statusClass = (j.status || "").toLowerCase();
  const displayStatus =
    j.status === "COMPLETED" ? "Completed" :
    j.status === "PROCESSING" ? "Processing" :
    j.status === "FAILED" ? "Failed" : "Queued";

  const timeLabel = j.took_seconds != null ? `${j.took_seconds}s` : "Just now";

  const actionHtml =
    j.status === "COMPLETED"
      ? `<a href="#" class="btn-table-dl" id="dl-${j.id}">Download</a>`
      : j.status === "FAILED"
      ? `<button type="button" class="btn-table-retry" id="retry-${j.id}">Retry</button>`
      : `<span class="btn-table-waiting">Waiting...</span>`;

  return `<tr>
    <td class="file-cell" title="${escapeHtml(j.original_name)}">
      <span class="ext-badge ${ext}">${escapeHtml(ext.toUpperCase())}</span>
      ${escapeHtml(j.original_name)}
    </td>
    <td class="options-cell">${opts}</td>
    <td>
      <span class="status-pill ${statusClass}">
        <span class="dot"></span>
        ${displayStatus}
      </span>
    </td>
    <td class="time-cell">${timeLabel}</td>
    <td class="td-action">${actionHtml}</td>
  </tr>`;
}

// ---- Helpers ---------------------------------------------------------
function setBar(pct) {
  const clamped = Math.max(0, Math.min(100, Math.round(pct || 0)));
  barFill.style.width = `${clamped}%`;
  if (statusPct) statusPct.textContent = `${clamped}%`;
  const wrap = el("fileProgressCard")?.querySelector(".progress-bar-wrap");
  if (wrap) wrap.setAttribute("aria-valuenow", clamped);
}

function showMessage(text, kind) {
  message.textContent = text;
  message.className = "alert-message " + (kind || "info");
}

function hideMessage() {
  message.className = "alert-message hidden";
}

function fmtSize(b) {
  const mb = b / (1024 * 1024);
  return mb >= 1 ? `${mb.toFixed(1)} MB` : `${(b / 1024).toFixed(0)} KB`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function postJSON(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}

async function getJSON(url) {
  const r = await fetch(url);
  return r.json();
}

// ---- Initial Boot ----------------------------------------------------
updateSummary();
loadHistory();
