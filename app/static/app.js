// Sections
const configSection = document.getElementById("configSection");
const recordingSection = document.getElementById("recordingSection");
const generateSection = document.getElementById("generateSection");
const progressSection = document.getElementById("progressSection");
const resultSection = document.getElementById("resultSection");
const errorSection = document.getElementById("errorSection");

// Elements
const configForm = document.getElementById("configForm");
const startBtn = document.getElementById("startBtn");
const stopBtn = document.getElementById("stopBtn");
const captureBtn = document.getElementById("captureBtn");
const generateBtn = document.getElementById("generateBtn");
const captureCount = document.getElementById("captureCount");
const totalCaptures = document.getElementById("totalCaptures");
const statusText = document.getElementById("statusText");
const progressBar = document.getElementById("progressBar");
const downloadLink = document.getElementById("downloadLink");
const errorText = document.getElementById("errorText");
const newRecordingBtn = document.getElementById("newRecordingBtn");
const retryBtn = document.getElementById("retryBtn");
const logContainer = document.getElementById("logContainer");

let currentRecordingId = null;
let pollingInterval = null;

function showSection(section) {
  [configSection, recordingSection, generateSection, progressSection, resultSection, errorSection]
    .forEach(s => s.classList.add("hidden"));
  section.classList.remove("hidden");
}

function showError(message) {
  errorText.textContent = message;
  showSection(errorSection);
}

function addLog(message) {
  if (!logContainer) return;
  const time = new Date().toLocaleTimeString();
  const entry = document.createElement("div");
  entry.className = "log-entry";
  entry.innerHTML = `<span class="log-time">${time}</span> ${message}`;
  logContainer.appendChild(entry);
  logContainer.scrollTop = logContainer.scrollHeight;
}

// ---- Phase 1: Start Recording ----
configForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  startBtn.disabled = true;
  startBtn.textContent = "Abriendo navegador...";

  const url = document.getElementById("url").value;
  const body = { url };

  try {
    addLog("Iniciando grabación...");
    const res = await fetch("/api/recording/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      const data = await res.json();
      throw new Error(data.detail || `Error HTTP: ${res.status}`);
    }

    const data = await res.json();
    currentRecordingId = data.recording_id;
    addLog(`Grabación iniciada (ID: ${data.recording_id.substring(0, 8)}...)`);

    showSection(recordingSection);
    captureCount.textContent = "0";
    startPollingCaptures();
  } catch (err) {
    showError(err.message);
  } finally {
    startBtn.disabled = false;
    startBtn.textContent = "Iniciar Grabación";
  }
});

// ---- Phase 2: Polling captures during recording ----
function startPollingCaptures() {
  pollingInterval = setInterval(async () => {
    try {
      const res = await fetch("/api/recording/status");
      const data = await res.json();
      captureCount.textContent = data.captures;

      if (!data.active && currentRecordingId) {
        clearInterval(pollingInterval);
        addLog("Navegador cerrado, guardando capturas...");

        try {
          const stopRes = await fetch("/api/recording/stop", { method: "POST" });
          const stopData = await stopRes.json();
          addLog(`Grabación detenida: ${stopData.captures} capturas guardadas`);
          onRecordingStopped(stopData.captures);
        } catch (stopErr) {
          addLog("Guardando capturas disponibles...");
          onRecordingStopped(data.captures);
        }
      }
    } catch (err) {
      // Ignore polling errors
    }
  }, 1000);
}

// ---- Phase 2: Manual Capture ----
captureBtn.addEventListener("click", async () => {
  captureBtn.disabled = true;
  captureBtn.textContent = "Capturando...";
  try {
    const res = await fetch("/api/recording/capture", { method: "POST" });
    const data = await res.json();
    captureCount.textContent = data.captures;
    addLog("Captura manual tomada");
  } catch (err) {
    addLog("Error al tomar captura manual");
  } finally {
    captureBtn.disabled = false;
    captureBtn.textContent = "Captura Manual";
  }
});

// ---- Phase 2: Stop Recording ----
stopBtn.addEventListener("click", async () => {
  stopBtn.disabled = true;
  stopBtn.textContent = "Deteniendo...";
  clearInterval(pollingInterval);
  addLog("Deteniendo grabación...");

  try {
    const res = await fetch("/api/recording/stop", { method: "POST" });

    if (!res.ok) {
      const data = await res.json();
      throw new Error(data.detail || "Error al detener");
    }

    const data = await res.json();
    addLog(`Grabación detenida: ${data.captures} capturas`);
    onRecordingStopped(data.captures);
  } catch (err) {
    showError(err.message);
  } finally {
    stopBtn.disabled = false;
    stopBtn.textContent = "Detener Grabación";
  }
});

function onRecordingStopped(numCaptures) {
  totalCaptures.textContent = numCaptures;
  if (numCaptures === 0) {
    showError("No se capturaron screenshots. Intenta de nuevo.");
    return;
  }
  showSection(generateSection);
}

// ---- Phase 3: Generate Manual ----
generateBtn.addEventListener("click", async () => {
  generateBtn.disabled = true;
  generateBtn.textContent = "Enviando...";

  const body = {
    recording_id: currentRecordingId,
    export_format: document.getElementById("export_format").value,
    manual_title: document.getElementById("manual_title").value,
  };

  addLog(`Generando manual (recording: ${currentRecordingId?.substring(0, 8)}...)`);

  try {
    const res = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

    const data = await res.json();

    if (!res.ok) {
      throw new Error(data.detail || `Error HTTP: ${res.status}`);
    }

    addLog(`Job creado: ${data.job_id.substring(0, 8)}... — Analizando con IA...`);
    showSection(progressSection);
    statusText.textContent = "Iniciando análisis con IA...";
    progressBar.style.width = "5%";
    pollJob(data.job_id);
  } catch (err) {
    addLog(`ERROR: ${err.message}`);
    showError(err.message);
  } finally {
    generateBtn.disabled = false;
    generateBtn.textContent = "Generar Manual con IA";
  }
});

// ---- Phase 4: Poll job progress ----
function pollJob(jobId) {
  const interval = setInterval(async () => {
    try {
      const res = await fetch(`/api/jobs/${jobId}`);
      const job = await res.json();

      // Update visual progress
      const msg = job.progress_message || job.status;
      if (statusText.textContent !== msg) {
        statusText.textContent = msg;
        addLog(msg);
      }

      const pct = job.progress_pct ?? { pending: 5, analyzing: 50, assembling: 80, exporting: 90, completed: 100 }[job.status] ?? 0;
      progressBar.style.width = `${pct}%`;

      if (job.status === "completed") {
        clearInterval(interval);
        addLog("Manual generado exitosamente");
        downloadLink.href = `/api/jobs/${jobId}/download`;
        showSection(resultSection);
      } else if (job.status === "failed") {
        clearInterval(interval);
        addLog(`ERROR: ${job.error}`);
        showError(job.error || "Error desconocido");
      }
    } catch (err) {
      clearInterval(interval);
      showError("Error al consultar el estado");
    }
  }, 2000);
}

// ---- Reset ----
newRecordingBtn.addEventListener("click", () => {
  currentRecordingId = null;
  if (logContainer) logContainer.innerHTML = "";
  showSection(configSection);
});

retryBtn.addEventListener("click", () => {
  currentRecordingId = null;
  if (logContainer) logContainer.innerHTML = "";
  showSection(configSection);
});

// ---- Debug AI ----
const debugAiBtn = document.getElementById("debugAiBtn");
const debugResult = document.getElementById("debugResult");
const debugOutput = document.getElementById("debugOutput");

debugAiBtn.addEventListener("click", async () => {
  debugAiBtn.disabled = true;
  debugAiBtn.textContent = "Probando...";
  debugResult.classList.remove("hidden");
  debugOutput.textContent = "Conectando con el proveedor de IA...";
  addLog("Probando conexión con IA...");

  try {
    const res = await fetch("/api/ai/debug", { method: "POST" });
    const data = await res.json();
    debugOutput.textContent = JSON.stringify(data, null, 2);

    if (data.ok) {
      addLog(`IA OK — ${data.provider} (${data.model}) en ${data.call_time_s}s`);
    } else {
      addLog(`IA ERROR — ${data.provider}: ${data.error}`);
    }
  } catch (err) {
    debugOutput.textContent = `Error: ${err.message}`;
    addLog(`Error al probar IA: ${err.message}`);
  } finally {
    debugAiBtn.disabled = false;
    debugAiBtn.textContent = "Probar conexión IA";
  }
});

// ---- Re-evaluate recordings ----
const showRecordingsBtn = document.getElementById("showRecordingsBtn");
const recordingsListSection = document.getElementById("recordingsListSection");
const recordingsList = document.getElementById("recordingsList");

showRecordingsBtn.addEventListener("click", async () => {
  showRecordingsBtn.disabled = true;
  showRecordingsBtn.textContent = "Cargando...";
  recordingsListSection.classList.remove("hidden");
  recordingsList.innerHTML = "<p>Buscando grabaciones...</p>";

  try {
    const res = await fetch("/api/recordings");
    const data = await res.json();

    if (!data.recordings.length) {
      recordingsList.innerHTML = "<p>No hay grabaciones anteriores.</p>";
      return;
    }

    recordingsList.innerHTML = data.recordings.map(r => `
      <div class="recording-item">
        <span class="recording-info">${r.recording_id.substring(0, 8)}... — ${r.captures} capturas</span>
        <button class="tool-btn reevaluate-btn" data-id="${r.recording_id}" data-captures="${r.captures}">
          Reevaluar
        </button>
      </div>
    `).join("");

    // Attach click handlers
    recordingsList.querySelectorAll(".reevaluate-btn").forEach(btn => {
      btn.addEventListener("click", () => reevaluateRecording(btn.dataset.id, btn.dataset.captures));
    });
  } catch (err) {
    recordingsList.innerHTML = `<p>Error: ${err.message}</p>`;
  } finally {
    showRecordingsBtn.disabled = false;
    showRecordingsBtn.textContent = "Reevaluar grabaciones";
  }
});

async function reevaluateRecording(recordingId, numCaptures) {
  addLog(`Reevaluando grabación ${recordingId.substring(0, 8)}... (${numCaptures} capturas)`);
  recordingsListSection.classList.add("hidden");

  const exportFormat = document.getElementById("export_format")?.value || "pdf";
  const manualTitle = document.getElementById("manual_title")?.value || "Manual de Usuario";

  try {
    const res = await fetch(`/api/recordings/${recordingId}/reevaluate?export_format=${exportFormat}&manual_title=${encodeURIComponent(manualTitle)}`, {
      method: "POST",
    });
    const data = await res.json();

    if (!res.ok) {
      throw new Error(data.detail || "Error al reevaluar");
    }

    currentRecordingId = recordingId;
    addLog(`Job de reevaluación creado: ${data.job_id.substring(0, 8)}...`);
    showSection(progressSection);
    statusText.textContent = "Reevaluando capturas con IA...";
    progressBar.style.width = "5%";
    pollJob(data.job_id);
  } catch (err) {
    addLog(`ERROR: ${err.message}`);
    showError(err.message);
  }
}
