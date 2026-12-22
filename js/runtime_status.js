import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const stylesheet = document.createElement("link");
stylesheet.rel = "stylesheet";
stylesheet.href = new URL("./runtime_status.css", import.meta.url).href;
document.head.append(stylesheet);

function mountStatus(node) {
    if (node.telaRuntimePanel) return node.telaRuntimePanel;

    const card = document.createElement("section");
    card.className = "tela-runtime-card";
    card.dataset.state = "idle";
    card.innerHTML = `
        <strong data-role="title" role="status" aria-live="polite">Not checked</strong>
        <progress data-role="progress" aria-label="Runtime check progress" hidden></progress>
        <p data-role="phase" hidden></p>
        <div data-role="transfer" class="tela-runtime-build-controls" hidden>
            <button type="button" data-role="stopDownload">Cancel download</button>
            <span data-role="cancelError" role="alert"></span>
        </div>
        <p data-role="summary" hidden></p>
        <div data-role="media" hidden>
            <p data-role="mediaStatus"></p>
            <div data-role="mediaActions" hidden>
                <div class="tela-runtime-build-controls">
                    <button type="button" data-role="mediaInstall">Install FFmpeg</button>
                    <button type="button" data-role="mediaImport">Import FFmpeg…</button>
                    <input type="file" data-role="mediaFile" hidden>
                </div>
                <p>Includes ffmpeg and ffprobe. Download on this server or import the
                    <a data-role="mediaLink" target="_blank" rel="noopener noreferrer">original archive</a>.</p>
            </div>
        </div>
        <div data-role="processes" class="tela-stale-processes" hidden>
            <p data-role="processesTitle"></p>
            <ul data-role="processesList"></ul>
        </div>
        <div data-role="notices" class="tela-engine-notices" hidden>
            <p data-role="noticesTitle"></p>
            <ul data-role="noticesList"></ul>
        </div>
        <div data-role="preview" class="tela-change-preview" hidden>
            <p><b>Current version</b><span data-role="current"></span></p>
            <p><b>Target version</b><span data-role="target"></span></p>
            <p data-role="prompt"></p>
            <div class="tela-runtime-build-controls">
                <button type="button" data-role="cancel">Cancel</button>
                <button type="button" data-role="confirm"></button>
            </div>
        </div>
        <div data-role="builds" class="tela-update-options" hidden>
            <p data-role="notice" hidden></p>
            <div data-role="managed">
                <div class="tela-runtime-build-controls">
                    <button type="button" data-role="install">Install / update</button>
                    <select aria-label="CUDA build" data-role="build"></select>
                </div>
                <p>For a first install or a regular update. Tela downloads automatically for the selected CUDA build.</p>
                <p data-role="driver"></p>
                <p data-role="buildReason" hidden></p>
            </div>
            <div data-role="offline">
                <div class="tela-runtime-build-controls">
                    <button type="button" data-role="archive">Import archive…</button>
                    <a data-role="official" target="_blank" rel="noopener noreferrer">Official download</a>
                    <input type="file" data-role="file" accept=".zip,.tar.gz" hidden>
                </div>
                <p>Already downloaded Tela? Select the original ZIP or TAR.GZ. The server detects its version and CUDA build.</p>
            </div>
            <div data-role="custom">
                <div class="tela-runtime-build-controls">
                    <button type="button" data-role="pick"></button>
                    <button type="button" data-role="disconnect" hidden>Disconnect</button>
                </div>
                <p data-role="pickHelp"></p>
            </div>
        </div>`;
    const details = document.createElement("details");
    details.hidden = true;
    details.innerHTML = '<summary>Details</summary><pre data-role="details"></pre>';
    card.append(details);
    const panel = Object.fromEntries(
        Array.from(card.querySelectorAll("[data-role]"), item => [item.dataset.role, item])
    );
    panel.card = card;
    panel.diagnostic = details;
    panel.install.addEventListener("click", () => checkRuntime(node, "update", panel.build.value));
    panel.archive.addEventListener("click", () => panel.file.click());
    panel.mediaInstall.onclick = () => checkRuntime(node, "media_install");
    panel.mediaImport.onclick = () => panel.mediaFile.click();
    panel.mediaFile.onchange = () => {
        const file = panel.mediaFile.files[0];
        panel.mediaFile.value = "";
        if (file) checkRuntime(node, "media_archive", null, file);
    };
    panel.file.addEventListener("change", () => {
        const file = panel.file.files[0];
        panel.file.value = "";
        if (file) checkRuntime(node, "archive", null, file);
    });
    panel.pick.addEventListener("click", () => checkRuntime(node, "pick"));
    panel.disconnect.addEventListener("click", () => checkRuntime(node, "disconnect"));
    node.telaRuntimePanel = panel;
    node.addDOMWidget("Tela runtime status", "tela-runtime-status", card, {
        serialize: false,
        hideOnZoom: false,
        getMinHeight: () => {
            if (!panel.transfer.hidden) return 112 + panel.transfer.offsetHeight;
            const extras = panel.notices.hidden ? 0 : panel.notices.offsetHeight;
            if (!panel.processes.hidden) return 135 + panel.processes.offsetHeight + extras + (panel.media.hidden ? 0 : panel.media.offsetHeight);
            if (!panel.notices.hidden) return 135 + extras + (panel.media.hidden ? 0 : panel.media.offsetHeight);
            if (!panel.media.hidden) return 135 + panel.media.offsetHeight;
            if (!panel.preview.hidden) return Math.max(215, panel.preview.offsetHeight + 55);
            return panel.builds.hidden ? 125 : Math.max(215, panel.builds.offsetHeight + 55);
        },
    });
    const [width, height] = node.computeSize();
    node.setSize([Math.max(345, width), height]);
    return panel;
}

function setState(node, state, title, details = "") {
    const panel = mountStatus(node);
    panel.card.dataset.state = state;
    panel.title.textContent = title;
    panel.progress.hidden = state !== "checking";
    panel.phase.hidden = state !== "checking" && state !== "error";
    panel.progress.removeAttribute("value");
    panel.phase.textContent = state === "error" ? details : "";
    panel.summary.hidden = true;
    panel.media.hidden = true;
    panel.notices.hidden = true;
    panel.processes.hidden = true;
    panel.details.textContent = details;
    panel.diagnostic.hidden = !details || state === "error";
    panel.diagnostic.open = false;
    panel.builds.hidden = true;
    panel.preview.hidden = true;
    panel.transfer.hidden = true;
    panel.stopDownload.onclick = null;
    return panel;
}

function showResult(node, result) {
    const panel = setState(node, result.runtime_ready ? "ready" : "missing",
        result.runtime_ready ? "Runtime ready" : "Runtime unavailable", result.status);
    if (result.summary || (!result.runtime_ready && !result.download)) {
        panel.summary.hidden = false;
        panel.summary.textContent = result.summary ?? result.status;
        if (!result.summary) panel.diagnostic.hidden = true;
    }
    if (result.download) {
        panel.summary.hidden = false;
        panel.summary.textContent = "No usable runtime found. Open Update Tela to choose an installation method.";
        if (result.partial_download) panel.summary.textContent += " A partial download ("
            + (result.partial_download.received / (1024 * 1024)).toFixed(1) + " MiB) is kept and resumes there.";
    }
    const media = result.media;
    if (media) {
        panel.media.hidden = false;
        const missing = Object.keys(media.errors);
        if (result.runtime_ready && !media.ready) {
            panel.card.dataset.state = "missing";
            panel.title.textContent = "Tela ready · Media tools unavailable";
        }
        panel.mediaStatus.textContent = ["ffmpeg", "ffprobe"]
            .map(tool => missing.includes(tool) ? "⚠ " + tool + " unavailable" : "✓ " + tool).join(" · ");
        if (!media.ready) panel.mediaStatus.textContent +=
            ". First/last frames and some media operations require both tools."
            + (media.install_supported === false
                ? " Automatic installation is available on Windows and Linux x86_64 only. Install ffmpeg and ffprobe manually on the ComfyUI server."
                : media.package ? "" : " Check paths and permissions in Details.");
        panel.mediaActions.hidden = !media.package;
        if (media.package) {
            panel.mediaFile.accept = media.package.name.endsWith(".zip") ? ".zip" : ".xz";
            panel.mediaLink.href = media.package.url;
            panel.mediaLink.title = media.package.name;
        }
    }
    const leftovers = (result.tela_processes ?? []).filter(item => !item.owned);
    if (leftovers.length) {
        panel.processes.hidden = false;
        panel.processesTitle.textContent = `Leftover Tela processes (${leftovers.length}) not started by this ComfyUI. `
            + "End one only if no other ComfyUI or Tela job is using it.";
        panel.processesList.replaceChildren(...leftovers.map(item => {
            const entry = document.createElement("li");
            const label = document.createElement("span");
            const vram = item.vram_mb == null ? "" : ` · ${(item.vram_mb / 1024).toFixed(1)} GiB VRAM`;
            label.textContent = `pid ${item.pid} · ${item.name} · started ${formatStart(item.started)}${vram}`;
            label.title = item.command ?? "";
            const button = document.createElement("button");
            button.type = "button";
            button.textContent = "End process";
            button.onclick = () => endProcess(node, panel, item, button);
            entry.append(label, button);
            return entry;
        }));
    }
    const notices = result.engine_notices ?? [];
    if (notices.length) {
        panel.notices.hidden = false;
        panel.noticesTitle.textContent = `Recent Tela notices (${notices.length} this session)`;
        panel.noticesList.replaceChildren(...notices.slice(-5).reverse().map(item => {
            const entry = document.createElement("li");
            entry.dataset.level = item.level;
            entry.textContent = (item.count > 1 ? `×${item.count} ` : "") + item.text + (item.job ? ` · ${item.job}` : "");
            return entry;
        }));
    }
    if (node.telaRollbackButton) {
        node.telaRollbackButton.disabled = Boolean(result.external);
        const previous = [result.previous_version, result.previous_build].filter(Boolean).join(" ");
        node.telaRollbackButton.name = previous ? `Restore Tela ${previous}` : "Restore Previous Version";
    }
    node.setSize([node.size[0], node.computeSize()[1]]);
    node.setDirtyCanvas(true, true);
}

function formatStart(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? (value || "unknown time") : date.toLocaleString();
}

// Two clicks within six seconds end a leftover process; the server checks the id and start time again.
async function endProcess(node, panel, item, button) {
    if (button.dataset.armed !== "1") {
        button.dataset.armed = "1";
        button.textContent = `Confirm: end pid ${item.pid}`;
        setTimeout(() => { button.dataset.armed = ""; button.textContent = "End process"; }, 6000);
        return;
    }
    button.disabled = true;
    try {
        const query = new URLSearchParams({action: "end_process", pid: item.pid, started: item.started ?? ""});
        const response = await api.fetchApi(`/mie/tela/check-runtime?${query}`, {
            method: "POST", headers: {"X-Mie-Tela-Local": "1"}, signal: AbortSignal.timeout(20000),
        });
        const data = await response.json().catch(() => null);
        if (!response.ok) throw new Error(data?.status ?? `HTTP ${response.status}`);
        panel.processesTitle.textContent = `Ended pid ${item.pid}. Checking the runtime again…`;
        checkRuntime(node);
    } catch (error) {
        button.disabled = false;
        button.dataset.armed = "";
        button.textContent = "End process";
        panel.processesTitle.textContent = `Could not end pid ${item.pid}: ${error.message}`;
    }
}

function previewChange(node, panel, event) {
    panel.title.textContent = event.action.startsWith("media_") ? "Confirm FFmpeg installation" : "Confirm runtime change";
    const mediaChange = event.action.startsWith("media_");
    panel.current.parentElement.hidden = mediaChange;
    panel.target.previousElementSibling.textContent = mediaChange ? "FFmpeg package" : "Target version";
    panel.phase.hidden = panel.progress.hidden = true;
    panel.current.textContent = event.current ?? "No usable version detected";
    panel.target.textContent = event.target;
    const actions = {
        update: "Install",
        rollback: "Restore",
        archive: "Import",
        pick: "Activate",
        media_install: "Install",
        media_archive: "Import",
    };
    panel.confirm.textContent = actions[event.action];
    panel.prompt.textContent = event.message || (event.current === event.target
        ? "This version and build are already active."
        : "This changes sampling on this server. The request expires in 3 minutes.");
    panel.preview.hidden = panel.confirm.disabled = panel.cancel.disabled = false;
    const decide = async action => {
        panel.confirm.disabled = panel.cancel.disabled = true;
        try {
            const response = await api.fetchApi(`/mie/tela/check-runtime?action=${action}`, {
                method: "POST", headers: {"X-Mie-Tela-Token": event.token}, signal: AbortSignal.timeout(10000),
            });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
        } catch (error) {
            if (panel.preview.hidden) return;
            panel.prompt.textContent = "No confirmation received. Retry. " + error.message;
            panel.confirm.disabled = panel.cancel.disabled = false;
        }
    };
    panel.confirm.onclick = () => decide("confirm");
    panel.cancel.onclick = () => decide("cancel");
    node.setSize([node.size[0], node.computeSize()[1]]);
    node.setDirtyCanvas(true, true);
}

function downloadControl(node, panel, event) {
    const visible = Boolean(event.token && ["connecting", "download"].includes(event.phase));
    if (visible === !panel.transfer.hidden) return;
    panel.transfer.hidden = !visible;
    panel.cancelError.textContent = "";
    const button = panel.stopDownload;
    button.disabled = false;
    button.textContent = "Cancel download";
    button.onclick = visible ? async function cancel() {
        button.disabled = true;
        button.textContent = "Cancelling…";
        panel.cancelError.textContent = "";
        try {
            const response = await api.fetchApi("/mie/tela/check-runtime?action=cancel_download", {
                method: "POST", headers: {"X-Mie-Tela-Token": event.token}, signal: AbortSignal.timeout(10000),
            });
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
        } catch (error) {
            if (button.onclick !== cancel) return;
            panel.cancelError.textContent = "Cancellation unconfirmed. Retry. " + error.message;
            button.disabled = false;
            button.textContent = "Cancel download";
        }
    } : null;
    node.setSize([node.size[0], node.computeSize()[1]]);
    node.setDirtyCanvas(true, true);
}

function showProgress(panel, event) {
    panel.preview.hidden = true;
    panel.phase.hidden = panel.progress.hidden = false;
    const messages = {
        waiting: "Waiting for the initiating user to confirm…",
        connecting: "Connecting to the download server…",
        cancelling: "Cancelling download… the partial file stays in .runtime for the next attempt.",
        picker: "Select bin/tela.exe or bin/tela on the ComfyUI server desktop and confirm the trusted build…",
        checksum: "Verifying archive SHA-256…",
        cuda: "Starting Tela and checking CUDA…",
        release: "Checking approved Tela versions…",
        extract: "Extracting the verified runtime…",
        verify: "Checking the executable and H3 library…",
        rollback: "Restoring the previous Tela version…",
        media_extract: "Extracting ffmpeg and ffprobe…",
        media_verify: "Testing ffmpeg and ffprobe…",
        publish_retry: "Windows blocked the folder move. Retrying…",
        publish_copy: "Copying files and verifying SHA-256 checksums…",
    };
    panel.progress.removeAttribute("value");
    if (event.phase === "download" || (event.phase === "extract" && event.received != null)) {
        const mib = bytes => (bytes / (1024 * 1024)).toFixed(1);
        const activity = event.phase !== "download" ? "Extracting Tela… "
            : event.resumed ? "Resuming download… " : "Downloading… ";
        panel.phase.textContent = activity + mib(event.received) + " MiB"
            + (event.total ? " / " + mib(event.total) + " MiB" : "");
        if (event.total) {
            panel.progress.max = event.total;
            panel.progress.value = event.received;
        }
    } else {
        panel.phase.textContent = messages[event.phase] ?? "Checking runtime files on this ComfyUI server…";
    }
}

async function readEvents(response, onProgress, onActivity) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let pending = "";
    try {
        for (;;) {
            const {value, done} = await reader.read();
            if (done) break;
            onActivity();
            pending += decoder.decode(value, {stream: true});
            const lines = pending.split("\n");
            pending = lines.pop();
            for (const line of lines) {
                if (!line.trim()) continue;
                const event = JSON.parse(line);
                if (event.event === "cancelled") return null;
                if (event.event === "error") throw new Error(event.status);
                if (event.event === "result") return event;
                if (event.event === "progress") onProgress(event);
            }
        }
        throw new Error("ComfyUI closed the check without returning a result.");
    } finally {
        await reader.cancel().catch(() => {});
    }
}

async function chooseRuntimeBuild(node) {
    if (node.telaRuntimeChecking) return;
    node.telaRuntimeChecking = true;
    setState(node, "checking", "Checking CUDA builds");
    let result;
    try {
        const response = await api.fetchApi("/mie/tela/check-runtime?action=builds", {
            method: "POST", signal: AbortSignal.timeout(10000),
        });
        if (!response.ok) throw new Error(`Runtime options returned HTTP ${response.status}.`);
        result = await response.json();
    } catch (error) {
        setState(node, "error", "Could not check CUDA builds", error.message ?? String(error));
        return;
    } finally {
        node.telaRuntimeChecking = false;
        node.setDirtyCanvas(true, true);
    }
    if (result.busy) return checkRuntime(node, "status");
    const panel = setState(node, "choice", "Choose how to install or update Tela");
    const manual = result.source === "manual";
    const override = result.source === "TELA_EXECUTABLE";
    const executable = result.executable ?? "tela.exe";
    const notices = {
        manual: "Using a local program. Disconnect to restore automatic selection without deleting files. Reopen Update Tela to update or import an archive.",
        shared: "Update the shared runtime in its own folder or choose a local program.",
        TELA_EXECUTABLE: "TELA_EXECUTABLE controls this runtime. Unset it and restart ComfyUI to switch.",
    };
    panel.notice.hidden = result.choices.length > 0;
    panel.notice.textContent = notices[result.source] ?? result.reason;
    panel.managed.hidden = panel.offline.hidden = !result.choices.length;
    panel.custom.hidden = override;
    panel.disconnect.hidden = !manual;
    panel.pick.disabled = panel.disconnect.disabled = result.local === false;
    panel.pick.textContent = `Choose ${executable}…`;
    panel.pickHelp.textContent = `For an extracted or self-built runtime, select bin/${executable}. Keep the folder in place and update it manually.`;
    if (result.local === false && !override) {
        panel.pickHelp.textContent += " Open localhost on the server desktop or set TELA_EXECUTABLE.";
    }
    panel.build.replaceChildren(...result.choices.map(choice => {
        const option = new Option(`Tela ${choice.version} · ${choice.build}`, choice.build);
        option.disabled = !choice.enabled;
        return option;
    }));
    const selected = result.choices.find(choice => choice.build === result.active_build && choice.enabled)
        ?? result.choices.find(choice => choice.enabled);
    panel.build.value = selected?.build ?? "";
    panel.install.disabled = !selected;
    panel.driver.textContent = result.driver_cuda
        ? `Driver supports CUDA ${result.driver_cuda}.`
        : "NVIDIA driver capability unavailable.";
    panel.build.onchange = () => {
        const url = result.choices.find(choice => choice.build === panel.build.value)?.url;
        panel.official.hidden = !url;
        if (url) panel.official.href = url;
    };
    panel.build.onchange();
    const reason = result.choices.find(choice => choice.reason)?.reason;
    panel.buildReason.textContent = reason ?? "";
    panel.buildReason.hidden = !reason;
    panel.builds.hidden = false;
    node.setSize([node.size[0], node.computeSize()[1]]);
    node.setDirtyCanvas(true, true);
}

async function checkRuntime(node, action = "check", build, file) {
    if (node.telaRuntimeChecking) return;
    node.telaRuntimeChecking = true;
    const controller = new AbortController();
    let timeout;
    let limit = file ? 900 : 95;
    const titles = {check: "Checking runtime", update: "Updating Tela", rollback: "Restoring Tela", status: "Checking runtime update",
        pick: "Choose a trusted Tela build", disconnect: "Restoring automatic selection", archive: "Importing local archive",
        media_install: "Installing FFmpeg", media_archive: "Importing FFmpeg"};
    const phases = {check: "runtime", update: "release", rollback: "rollback", status: "runtime", pick: "picker"};
    const watch = () => {
        clearTimeout(timeout);
        timeout = setTimeout(() => controller.abort(), limit * 1000);
    };
    try {
        const panel = setState(node, "checking", titles[action]);
        showProgress(panel, {phase: phases[action]});
        if (file) panel.phase.textContent = `Uploading ${file.name} (${(file.size / 1048576).toFixed(1)} MiB)…`;
        watch();
        const query = new URLSearchParams({action});
        if (build) query.set("cuda", build);
        const url = `/mie/tela/check-runtime?${query}`;
        const options = {method: "POST", signal: controller.signal};
        if (["archive", "pick", "disconnect", "media_install", "media_archive"].includes(action)) options.headers = {"X-Mie-Tela-Local": "1"};
        if (file) options.body = file;
        const response = await api.fetchApi(url, options);
        limit = 95;
        watch();
        if (response.status === 404) {
            throw new Error("The check endpoint is unavailable. Restart ComfyUI after updating the plugin.");
        }
        if (!response.ok) {
            const data = await response.json().catch(() => null);
            throw new Error(data?.status ?? "Unexpected response from ComfyUI (HTTP " + response.status + ").");
        }
        const result = await readEvents(response, event => {
            if (event.phase === "confirm") return previewChange(node, panel, event);
            panel.title.textContent = titles[action];
            showProgress(panel, event);
            downloadControl(node, panel, event);
        }, watch);
        if (!result) {
            setState(node, "idle", "Cancelled. Runtime unchanged.");
            node.setSize([node.size[0], node.computeSize()[1]]);
            return;
        }
        showResult(node, result);
    } catch (error) {
        const reason = controller.signal.aborted ? `No response from ComfyUI within ${limit} seconds.` : error.message ?? error;
        const media = action.startsWith("media_");
        const panel = setState(node, "error", media ? "FFmpeg installation failed" : `Runtime ${action} failed`, String(reason));
        if (media && panel.mediaLink.hasAttribute("href")) {
            panel.media.hidden = panel.mediaActions.hidden = false;
            panel.mediaStatus.textContent = "Check the error above before retrying installation.";
            node.setSize([node.size[0], node.computeSize()[1]]);
        }
    } finally {
        clearTimeout(timeout);
        node.telaRuntimeChecking = false;
        node.setDirtyCanvas(true, true);
    }
}

app.registerExtension({
    name: "Mie.TelaCheckRuntime",
    beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== "MieTelaCheckRuntime") return;

        const onNodeCreated = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function () {
            const result = onNodeCreated?.apply(this, arguments);
            const button = this.addWidget("button", "Check Runtime", null, () => checkRuntime(this), {serialize: false});
            button.serialize = false;
            const update = this.addWidget("button", "Update Tela", null, () => chooseRuntimeBuild(this), {serialize: false});
            update.serialize = false;
            this.telaRollbackButton = this.addWidget("button", "Restore Previous Version", null,
                () => checkRuntime(this, "rollback"), {serialize: false});
            this.telaRollbackButton.serialize = false;
            mountStatus(this);
            return result;
        };

        const onExecuted = nodeType.prototype.onExecuted;
        nodeType.prototype.onExecuted = function (output) {
            onExecuted?.apply(this, arguments);
            if (this.telaRuntimeChecking) return;
            if (Array.isArray(output?.tela_runtime) && output.tela_runtime[0]) {
                showResult(this, output.tela_runtime[0]);
            } else if (Array.isArray(output?.text)) {
                const status = output.text.join("\n");
                showResult(this, { runtime_ready: status.startsWith("Runtime ready:"), status });
            }
        };
    },
});
