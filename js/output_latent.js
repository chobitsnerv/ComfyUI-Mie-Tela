import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const TYPES = new Set(["MieTelaLoadLatentFromOutput", "MieTelaLoadAVLatent"]);

async function refresh(node) {
    const type = node.type;
    const response = await api.fetchApi("/object_info/" + type, { cache: "no-store" });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const data = (await response.json())[type].input.required.latent;
    const choices = Array.isArray(data[0]) ? data[0] : data[1].options;
    // Refresh both halves of a saved AV pair without changing the user's take.
    for (const other of node.graph?._nodes ?? [node]) {
        if (other.type !== type) continue;
        const widget = other.widgets.find(w => w.name === "latent");
        if (!widget) continue;
        const selected = widget.value;
        widget.options.values = [...choices];
        widget.value = selected;
        other.setDirtyCanvas(true, true);
    }
    return choices.length - 1;
}

app.registerExtension({
    name: "Mie.Tela.OutputLatent",
    beforeRegisterNodeDef(nodeType, nodeData) {
        if (!TYPES.has(nodeData.name)) return;
        const created = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function (...args) {
            const result = created?.apply(this, args);
            addRefresh(this);
            return result;
        };
    },
});

function addRefresh(node) {
    const button = node.addWidget("button", "Refresh Latents", null, async () => {
        if (button.disabled) return;
        button.disabled = true;
        try {
            const count = await refresh(node);
            button.label = count ? `Refresh Latents (${count})` : "Refresh Latents (no files)";
        } catch (error) {
            console.error("[Mie-Tela] Failed to refresh output latents", error);
            button.label = "Refresh failed — retry";
        } finally {
            button.disabled = false;
            node.setDirtyCanvas(true, true);
        }
    }, { serialize: false });
    button.serialize = false;
}
