import { app } from "../../scripts/app.js";

const viggle = new Set(["MieTelaViggleRemake", "MieTelaViggleRemakeV2"]);
// Nodes with the Viggle size controls (Megapixels, Match Source, Custom, Tela Default) and no legacy size field.
const sized = new Set(["MieTelaDubVideo"]);
const modes = new Set(["Megapixels", "Match Source", "Custom"]);

// Keep every published input in place. Only change which widgets are visible.
// Removing and recreating size inputs can disconnect the following Autogrow group.
function setupSize(node, kind) {
    const isViggle = kind === "viggle";
    const field = name => node.widgets?.find(w => w.name === name);
    const mode = field("size_mode");
    if (!mode) return;
    const linked = name => node.inputs?.some(p => p.name === name && p.link != null);
    function refresh() {
        const legacy = isViggle && (linked("size") || !!field("size")?.value?.trim());
        if (isViggle) {
            field("size").hidden = !legacy;
            mode.hidden = legacy;
        }
        if (kind !== "ideogram") field("megapixels").hidden = legacy || mode.value !== "Megapixels";
        const dimensions = !legacy && mode.value === (kind === "ideogram" ? "custom" : "Custom");
        for (const key of ["width", "height"]) field(key).hidden = !dimensions;
        node.setSize([node.size[0], node.computeSize()[1]]);
        node.setDirtyCanvas(true, true);
    }
    function after(obj, key) {
        const prev = obj[key];
        obj[key] = function (...args) {
            const result = prev?.apply(this, args);
            refresh();
            return result;
        };
    }
    after(mode, "callback");
    if (isViggle) after(field("size"), "callback");
    after(node, "onConfigure");
    after(node, "onConnectionsChange");
    refresh();
}

function upgradeControls(node) {
    const v = node.widgets_values;
    if (!Array.isArray(v)) return;
    if (node.type === "MieTelaIdeogramImageV2") {
        if (v.length === 5 && v[1] === "match first picture") v.splice(2, 0, 1024, 1024);
        if (v.length === 7) {
            const [prompt, size_mode, width, height, steps, seed, control_after_generate] = v;
            node.widgets_values_named = { prompt, size_mode, width, height, steps, seed, control_after_generate };
        }
        return;
    }
    if (!viggle.has(node.type)) return;
    const v2 = node.type.endsWith("V2");
    const index = v2 ? 1 : 6;
    const oldLength = v2 ? 5 : 13;
    if (v.length < oldLength || v.length >= oldLength + 4) return;
    let mode = "Tela Default", mp = 0.5, width = 960, height = 544;
    const size = String(v[index] ?? "").trim();
    const dims = /^(\d+)x(\d+)$/i.exec(size);
    const pixels = /^(\d*\.?\d+)mp$/i.exec(size);
    if (modes.has(size)) {
        mode = size;
        const extra = mode === "Custom" ? 2 : mode === "Megapixels" ? 1 : 0;
        if (v.length !== oldLength + extra) return;
        const [, a, b] = v.splice(index, 1 + extra, "");
        if (mode === "Custom") [width, height] = [a, b];
        if (mode === "Megapixels") mp = a;
    } else if (!node.inputs?.some(p => p.name === "size" && p.link != null)) {
        if (dims && dims.slice(1).every(n => +n >= 32 && +n <= 8192 && +n % 32 === 0)) {
            mode = "Custom";
            [width, height] = dims.slice(1).map(Number);
            v[index] = "";
        } else if (pixels && +pixels[1] >= 0.01 && +pixels[1] <= 16) {
            mode = "Megapixels";
            mp = Number(pixels[1]);
            v[index] = "";
        }
    }
    v.push(mode, mp, width, height);
    const names = v2 ? ["prompt"] : ["checkpoint", "text_encoder", "video_vae", "audio_vae", "task_type", "prompt"];
    names.push("size", "frames", "seed", "control_after_generate");
    if (!v2) names.push("pins", "knots", "vram_budget");
    names.push("size_mode", "megapixels", "width", "height");
    node.widgets_values_named = Object.fromEntries(names.map((name, i) => [name, v[i]]));
}

app.registerExtension({
    name: "Mie.TelaStructuredInputs",
    beforeConfigureGraph(graph) {
        for (const node of graph.nodes ?? []) upgradeControls(node);
        for (const subgraph of graph.definitions?.subgraphs ?? []) {
            for (const node of subgraph.nodes ?? []) upgradeControls(node);
        }
    },
    beforeRegisterNodeDef(nodeType, nodeData) {
        const kind = viggle.has(nodeData.name) ? "viggle" : sized.has(nodeData.name) ? "sized"
            : nodeData.name === "MieTelaIdeogramImageV2" ? "ideogram" : null;
        if (!kind) return;
        const created = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function (...args) {
            const result = created?.apply(this, args);
            setupSize(this, kind);
            return result;
        };
    },
});
