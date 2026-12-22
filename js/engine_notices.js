import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

// Warnings and errors that Tela wrote to its log, and the plugin's own render warnings, arrive as
// mie_tela_engine_notice events while the job runs. Performance hints stay in the console and in
// Tela Check Runtime, which lists the notices of the whole ComfyUI session.
const SEVERITY = { error: "error", warning: "warn" };

app.registerExtension({
    name: "Mie.TelaEngineNotices",
    setup() {
        api.addEventListener("mie_tela_engine_notice", ({ detail }) => {
            const severity = SEVERITY[detail?.level];
            if (!severity) return;
            const summary = detail.source === "plugin" ? "Mie-Tela" : "Tela";
            const text = detail.job ? `${detail.text} (${detail.job})` : detail.text;
            const toast = app.extensionManager?.toast;
            if (toast?.add) {
                toast.add({ severity, summary, detail: text, life: severity === "error" ? 12000 : 8000 });
            } else {
                console.warn(`[Mie-Tela] ${text}`);
            }
        });
    },
});
