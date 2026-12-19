/* Original desk graphics from https://github.com/IhorSyerkov/linak-desk-card (src/table_top.png, table_middle.png, table_bottom.png).
MIT License
Copyright (c) 2020 Custom cards for Home Assistant
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
const cardType = "recmedia-linak-desk-card";
const editorType = cardType + "-editor";
const pl = (hass) =>
  (
    hass?.language ||
    hass?.locale?.language ||
    navigator.language ||
    ""
  ).startsWith("pl");
const lengthFactors = new Map(
  Object.entries({
    mm: 0.1,
    cm: 1,
    m: 100,
    km: 100000,
    in: 2.54,
    ft: 30.48,
    yd: 91.44,
    mi: 160934.4,
    nmi: 185200,
  }),
);
function centimeters(sensor) {
  if (!sensor || sensor.state === null || String(sensor.state).trim() === "")
    return null;
  const value =
    Number(sensor.state) *
    lengthFactors.get(sensor.attributes?.unit_of_measurement ?? "cm");
  return Number.isFinite(value) ? Math.round(value) : null;
}
const slots = [0, 1, 2, 3];
const readyConfig = (c) =>
  c.height &&
  c.connection &&
  c.target &&
  c.operation &&
  c.stop &&
  Array.isArray(c.presets) &&
  c.presets.length <= 4 &&
  c.presets.every((p) => p?.height && p?.button);
const palette = {
  ocean: ["#174661", "#15364b", "#192e3e"],
  pine: ["#13554d", "#123e40", "#102c33"],
  ink: ["#394358", "#222e44", "#172035"],
};
const titleFor = (h, id) => {
  const device = h.devices?.[id];
  const area = h.areas?.[device?.area_id]?.name;
  return [device?.name_by_user || device?.name || "LINAK", area]
    .filter(Boolean)
    .join(" · ");
};
function desks(h, entries) {
  const groups = new Map();
  for (const entry of entries) {
    if (
      entry.platform !== "ha_linak" ||
      !entry.device_id ||
      !entry.translation_key ||
      entry.disabled_by ||
      !h.states[entry.entity_id]
    )
      continue;
    if (!groups.has(entry.device_id)) groups.set(entry.device_id, new Map());
    groups.get(entry.device_id).set(entry.translation_key, entry.entity_id);
  }
  return [...groups].map(([device_id, g]) => {
    const id = (type, key) =>
      g.get(key)?.startsWith(type + ".") ? g.get(key) : undefined;
    return {
      device_id,
      connection: id("binary_sensor", "connection"),
      height: id("sensor", "height"),
      operation: id("sensor", "operation"),
      target: id("number", "target_height"),
      stop: id("button", "stop"),
      refresh: id("button", "read_now"),
      presets: slots
        .map((i) => ({
          height: id("sensor", "memory_" + (i + 1)),
          button: id("button", "go_to_memory_" + (i + 1)),
        }))
        .filter((p) => p.height && p.button),
    };
  });
}
async function registry(h) {
  const entries = Object.values(h.entities || {});
  if (
    entries.some(
      (e) => e.platform === "ha_linak" && e.translation_key === "target_height",
    )
  )
    return entries;
  return h.callWS({ type: "config/entity_registry/list" });
}
class DeskEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
  }
  setConfig(c) {
    this.c = c;
    this.update();
  }
  set hass(h) {
    this.h = h;
    if (!this.loading) {
      this.loading = true;
      registry(h)
        .then((entries) => {
          this.list = desks(this.h, entries);
          this.update();
        })
        .catch(() => {
          this.error = true;
          this.list = [];
          this.update();
        });
    }
    this.update();
  }
  update() {
    if (!this.h || !this.c) return;
    const t = (a, b) => (pl(this.h) ? a : b);
    if (!this.list) {
      this.shadowRoot.textContent = t("Szukam biurek…", "Finding desks…");
      return;
    }
    const choices = this.list.filter(readyConfig);
    if (!choices.length && !readyConfig(this.c)) {
      this.shadowRoot.textContent = this.error
        ? t("Nie udało się pobrać biurek.", "Could not load desks.")
        : t(
            "Dodaj biurko w integracji LINAK i włącz sterowanie.",
            "Add a LINAK desk and enable its controls.",
          );
      return;
    }
    if (!this.form) {
      this.form = document.createElement("ha-form");
      this.form.computeLabel = (field) => field.label;
      this.form.computeHelper = (field) => field.helper;
      this.form.addEventListener("value-changed", (event) => {
        event.stopPropagation();
        this.change(event.detail.value);
      });
      this.shadowRoot.replaceChildren(this.form);
    }
    const current = choices.find((d) => d.height === this.c.height);
    const options = choices.map((d) => ({
      value: d.device_id,
      label: titleFor(this.h, d.device_id),
    }));
    const schema = [
      {
        name: "device",
        label: t("Biurko", "Desk"),
        required: true,
        selector: { select: { options, mode: "dropdown" } },
      },
    ];
    const data = { device: current?.device_id };
    if (readyConfig(this.c)) this.options(schema, data, current, t);
    this.form.hass = this.h;
    const key = JSON.stringify(schema);
    if (key !== this.layout) {
      this.layout = key;
      this.form.schema = schema;
    }
    this.form.data = data;
  }
  options(schema, data, current, t) {
    const c = this.c;
    const sliderOnly = c.presets.every((p) => p.hidden);
    Object.assign(data, {
      title: c.title ?? "",
      theme: c.theme ?? "ocean",
      show_slider: sliderOnly || c.show_slider !== false,
      wake_on_view: c.wake_on_view ?? !c.device_id,
    });
    schema.push({
      name: "title",
      label: t("Nazwa karty", "Card title"),
      selector: { text: { maxlength: 40 } },
    });
    const group = (name, label, icon, fields) => ({
      type: "expandable",
      name,
      label,
      icon,
      flatten: true,
      schema: fields,
    });
    const options = Object.keys(palette).map((value, i) => ({
      value,
      label: t(["Ocean", "Las", "Grafit"][i], ["Ocean", "Forest", "Slate"][i]),
    }));
    schema.push(
      group("appearance", t("Wygląd", "Appearance"), "mdi:palette-outline", [
        {
          name: "theme",
          label: t("Kolor karty", "Card colour"),
          selector: { select: { options, mode: "dropdown" } },
        },
        {
          name: "show_slider",
          label: t("Pokaż suwak wysokości", "Show height slider"),
          disabled: sliderOnly,
          selector: { boolean: {} },
        },
      ]),
    );
    if (c.presets.length) {
      const fields = c.presets.map((p, i) => {
        const show = "show" + i,
          name = "name" + i;
        data[show] = !p.hidden;
        data[name] = p.label ?? "";
        const value = centimeters(this.h.states[p.height]);
        const height = value !== null ? " · " + value + " cm" : "";
        return {
          type: "grid",
          name: "slot" + i,
          flatten: true,
          column_min_width: "min(100%, 138px)",
          schema: [
            {
              name: show,
              label: String(i + 1) + height,
              selector: { boolean: {} },
            },
            {
              name,
              label: t("Nazwa ", "Name ") + (i + 1),
              disabled: !!p.hidden,
              selector: { text: { maxlength: 40 } },
            },
          ],
        };
      });
      schema.push(
        group(
          "memory",
          t("Zapamiętane pozycje", "Saved positions"),
          "mdi:star-outline",
          fields,
        ),
      );
    }
    if (current?.refresh || c.refresh)
      schema.push(
        group(
          "connection_settings",
          t("Połączenie", "Connection"),
          "mdi:bluetooth",
          [
            {
              name: "wake_on_view",
              label: t(
                "Połącz po otwarciu widoku",
                "Connect when the view opens",
              ),
              helper: t(
                "Może włączyć wyświetlacz biurka.",
                "This may turn on the desk display.",
              ),
              selector: { boolean: {} },
            },
          ],
        ),
      );
  }
  change(value) {
    const desk = this.list.find(
      (d) => d.device_id === value.device && readyConfig(d),
    );
    if (desk && desk.height !== this.c.height) {
      this.emit({ ...desk, wake_on_view: false });
      return;
    }
    if (!readyConfig(this.c)) return;
    const data = { ...this.form.data, ...value };
    this.emit({
      title: data.title ?? "",
      theme: data.theme,
      show_slider: data.show_slider,
      wake_on_view: data.wake_on_view,
      presets: this.c.presets.map((p, i) => ({
        ...p,
        label: data["name" + i] ?? "",
        hidden: !data["show" + i],
      })),
    });
  }
  emit(patch) {
    const desk = this.list.find(
      (d) => d.height === this.c.height && this.c.height,
    );
    const config = {
      ...this.c,
      ...(desk
        ? {
            device_id: desk.device_id,
            refresh: desk.refresh,
            wake_on_view: this.c.wake_on_view ?? !this.c.device_id,
          }
        : {}),
      ...patch,
    };
    if (config.presets?.every((p) => p.hidden)) config.show_slider = true;
    this.c = config;
    this.update();
    this.dispatchEvent(
      new CustomEvent("config-changed", {
        detail: { config },
        bubbles: true,
        composed: true,
      }),
    );
  }
}
if (!customElements.get(editorType))
  customElements.define(editorType, DeskEditor);
class RecmediaLinakDeskCard extends HTMLElement {
  static getConfigElement() {
    return document.createElement(editorType);
  }
  static getStubConfig(hass) {
    const choices = desks(hass, Object.values(hass.entities || {})).filter(
      readyConfig,
    );
    return { wake_on_view: false, ...(choices.length === 1 ? choices[0] : {}) };
  }
  get preview() {
    return this._preview;
  }
  set preview(value) {
    this._preview = !!value;
    this._render();
    this._visit();
  }
  get editMode() {
    return this._editing;
  }
  set editMode(value) {
    this._editing = !!value;
    this._render();
    this._visit();
  }
  _locked() {
    if (this.preview || this.editMode) return true;
    return this._insideEditor(this);
  }
  _insideEditor(element) {
    for (let n = element; n; n = n.getRootNode()?.host) {
      if (
        n.closest?.(
          "hui-card-preview,hui-dialog-edit-card,hui-dialog-create-card,hui-card-picker,hui-card-editor",
        )
      )
        return true;
    }
    return false;
  }
  _text(a, b) {
    return pl(this._hass) ? a : b;
  }
  _lookup() {
    if (
      !this._hass ||
      !this._config ||
      this._config.refresh ||
      this._lookupStarted
    )
      return;
    const c = this._config;
    this._lookupStarted = true;
    registry(this._hass)
      .then((entries) => {
        if (this._config !== c) return;
        this._readId = desks(this._hass, entries).find(
          (d) => d.height === c.height && d.target === c.target,
        )?.refresh;
        this._render();
        this._visit();
      })
      .catch(() => {});
  }
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._lastHeight = null;
    this._lastPresets = [];
    this._draft = null;
    this._expanded = false;
    this._pending = false;
    this._message = "";
  }
  setConfig(config) {
    clearTimeout(this._visitTimer);
    this._visitTimer = null;
    this._visitToken = null;
    this._seen = false;
    this._lookupStarted = false;
    this._readId = config.refresh;
    this._message = "";
    this._empty = !readyConfig(config);
    if (this._empty) {
      this._el = null;
      this._config = null;
      this.shadowRoot.innerHTML =
        '<ha-card style="display:block;padding:24px;text-align:center"><ha-icon icon="mdi:desk"></ha-icon><h3>LINAK Desk</h3><div id="empty"></div></ha-card>';
      this._render();
      return;
    }
    this._config = config;
    this._lastHeight = null;
    this._lastPresets = [];
    this._draft = null;
    this._expanded = false;
    this.shadowRoot.innerHTML = `
      <style>
      :host{display:block;container-type:inline-size;color:var(--primary-text-color);font-family:var(--paper-font-body1_-_font-family,inherit)}
      ha-card{display:block;border-radius:var(--ha-card-border-radius,16px);padding:14px;box-sizing:border-box;overflow:hidden;background:linear-gradient(160deg,#174661,#15364b 56%,#192e3e);color:#eaf5ff;--secondary-text-color:#b9d1e2;--primary-text-color:#eaf5ff;--card-background-color:#1b3c52;--primary-color:#a9d8ff;--divider-color:#ffffff20}
      .header,.status,.value,.target-line,.preset{display:flex;align-items:center}
      .header{justify-content:space-between;gap:8px;font-size:16px;font-weight:600}
      .status{gap:5px;font-weight:400;font-size:12px;color:var(--secondary-text-color);white-space:nowrap}
      .status ha-icon{--mdc-icon-size:16px}.status.online{color:var(--success-color,#65a978)}
      .body{display:grid;grid-template-columns:minmax(0,1.22fr) minmax(0,1fr);gap:10px;align-items:stretch;margin:8px 0 0}
      .hero{position:relative;min-width:0;align-self:stretch;margin-left:-14px;overflow:hidden;--art-size:min(300px,75cqw);height:var(--art-size);min-height:220px}
      .hero img{position:absolute;bottom:0;left:0;width:var(--art-size);height:auto;max-width:none;display:block;transition:transform .2s linear;pointer-events:none}
      .hero .art-label{position:absolute;left:calc(var(--art-size) * .08333);top:calc(100% - var(--art-size) * .8333);transition:transform .2s linear;color:#eaf5ff;white-space:nowrap;line-height:1.05;font-variant-numeric:tabular-nums}
      .art-label #height{font-size:clamp(23px,7cqw,31px);font-weight:700;letter-spacing:-.03em;display:flex;align-items:baseline;gap:5px}.art-label #height small{font-size:.64em;font-weight:500;opacity:.65;letter-spacing:0}.art-label #heightlabel{font-size:14px;font-weight:600;color:#f1f8ff;margin-top:4px}.art-label #heightlabel[hidden]{display:none}.hero .art-label[data-stale=true]{top:calc(100% - var(--art-size) * .87);left:calc(var(--art-size) * .055)}
      .desk-top{transition:transform .35s ease}.leg{transition:y .35s ease,height .35s ease}
      .value{justify-content:center;flex-direction:column;gap:4px;text-align:center;min-width:0}.height{font-size:34px;font-weight:500;line-height:1.15;font-variant-numeric:tabular-nums;white-space:nowrap}.height small{font-size:14px;color:var(--secondary-text-color);font-weight:400}
      .controls{display:grid;min-width:0}
      .controls > *{grid-area:1 / 1;min-width:0}

      .target-panel{display:flex;flex-direction:column;justify-content:center;gap:6px;padding:4px 0}
      .target-line{justify-content:space-between;flex-wrap:wrap;column-gap:8px;font-size:13px}
      .target-line span:last-child{font-variant-numeric:tabular-nums}
      input[type=range]{display:block;width:100%;margin:4px 0 9px;accent-color:var(--primary-color);height:30px;box-sizing:border-box}
      .range-labels{display:flex;justify-content:space-between;color:var(--secondary-text-color);font-size:11px;margin:-5px 0 8px}
      button{font:inherit;color:var(--primary-text-color);border:0;border-radius:12px;background:color-mix(in srgb,var(--primary-text-color) 7%,var(--card-background-color));min-height:44px;cursor:pointer;box-sizing:border-box;touch-action:manipulation}
      button:focus-visible,input:focus-visible{outline:2px solid var(--primary-color);outline-offset:2px}
      button:disabled{cursor:default;color:var(--secondary-text-color);opacity:.86}button:disabled ha-icon{opacity:.6}button:disabled .number{opacity:.9}
      button:not(:disabled):hover{filter:brightness(1.13)}
      .apply{width:100%;min-height:44px;padding:6px 8px;color:var(--primary-color);font-weight:600}
      .presets{display:flex;flex-direction:column;justify-content:space-evenly;gap:8px;min-width:0;padding:4px 0}
      .preset{min-height:44px;border-radius:999px;justify-content:center;text-align:center;gap:6px;padding:9px 12px;background:#edf7ff;color:#17384f;border:1px solid #ffffff50;box-shadow:0 3px 14px #00000028}.preset:disabled{background:#edf7ff20;color:#d0e3f0;box-shadow:none;border-color:#ffffff18}.preset ha-icon{display:none}.preset>span{display:flex;align-items:center;justify-content:space-between;gap:6px;width:100%;min-width:0}
      .preset .label{font-size:12px;color:inherit;white-space:nowrap}.preset .number{font-size:15px;font-weight:600;white-space:nowrap;font-variant-numeric:tabular-nums}
      .preset.active{background:#a9d8ff;color:#12344b;border-color:#eaf5ff}.preset.active ha-icon{color:var(--primary-color)}
      .actions{display:grid;grid-template-columns:1fr;margin-top:8px}.action{display:flex;align-items:center;justify-content:center;gap:7px;min-height:44px;font-weight:500}.action ha-icon{--mdc-icon-size:18px}.stop{color:var(--error-color,#db4437);border:1px solid color-mix(in srgb,var(--error-color,#db4437) 65%,transparent);background:transparent}.stop:disabled{color:var(--error-color,#db4437);opacity:.42}
      .stop ha-icon{--mdc-icon-size:18px}
      #title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .header{height:40px}
      .message{flex:1;min-width:0;max-height:40px;line-height:18px;font-size:13px;font-weight:500;overflow:auto;overflow-wrap:anywhere;color:#ffdbbe}
      .message:empty,.header:has(.message:not(:empty)) #title{display:none}
      .header:has(.message:not(:empty)) #connection{display:none}
      .controls > [hidden]{display:none}
      .preset .label{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
      @media (prefers-reduced-motion:no-preference){
        @keyframes preset-press{
          0%{transform:scale(1)}
          35%{transform:scale(.965)}
          100%{transform:scale(1)}
        }
        .preset.selected{animation:preset-press 180ms ease-out}
      }
      .preset.selected:disabled{background:#d7edff;color:#17384f;opacity:1}
      @media(prefers-reduced-motion:reduce){*{transition:none!important}}
      .preset .label{font-weight:500}:host([data-preview]) .preset:not(.active){background:#edf7ff;color:#17384f;opacity:1}.preset .number{font-size:14px}.header>span:first-child{min-width:0;overflow-wrap:anywhere}
      .preset[hidden],.actions [hidden],#refresh[hidden]{display:none!important}
      .preset .label{min-width:0;white-space:normal;overflow-wrap:anywhere;text-align:left;line-height:1.15}
      .preset .number{flex:none}.actions:has(#toggle[hidden]):has(#stop[hidden]){display:none}
      .action.stop:not(:disabled){background:#b72539;color:white;border:0}
      .status{flex:none}.status.online{color:#8ce5c5}
      #refresh{display:grid;place-items:center;width:40px;height:40px;min-height:40px;color:inherit;padding:0}
      #refresh ha-icon{--mdc-icon-size:19px}
      .presets{justify-content:center}.preset{min-height:48px}

      @container (max-width: 379px){
        ha-card{padding:10px}
        .header{font-size:14px;gap:4px}
        .status{gap:3px}
        .body{grid-template-columns:minmax(0,1fr);gap:6px;margin-top:4px}
        .hero{margin:0;height:38px;min-height:0}
        .hero img{display:none}
        .hero .art-label{position:static;transform:none!important;display:flex;align-items:center;gap:8px;height:100%}
        .art-label #height{font-size:26px}
        .art-label #heightlabel{font-size:14px;margin:0}
        .presets{padding:0;gap:6px}
        .preset{min-height:44px;padding:6px 12px;border-radius:14px}
        .action{font-size:13px}
        .presets:not([hidden]){display:grid;grid-template-columns:repeat(auto-fit,minmax(min(126px,100%),1fr))}
        .preset{min-width:0}
        .preset:only-child{grid-column:1/-1}
        .preset>span{flex-wrap:wrap;row-gap:2px}
        .preset .label{flex:1 1 54px}
        .preset .number{font-size:13px}
      }
      @container (max-width: 265px){
        .header{height:60px;display:grid;grid-template-columns:minmax(0,1fr) 40px;grid-template-rows:24px 32px}
        .status{display:contents}
        #bt{display:none}
        #connection{grid-column:1;grid-row:2}
        #refresh{grid-column:2;grid-row:1/3}
        .message{grid-column:1;grid-row:1/3;max-height:56px}
        .preset{padding-inline:8px}
        .art-label #heightlabel{font-size:13px;white-space:normal}
      }
      </style>
      <ha-card>
      <div class="header"><span id="title"></span><div id="message" class="message" role="status" aria-live="polite"></div><span id="status" class="status"><ha-icon id="bt" icon="mdi:bluetooth-off"></ha-icon><span id="connection" role="status">Disconnected</span><button id="refresh" type="button" hidden><ha-icon icon="mdi:refresh"></ha-icon></button></span></div>
      <div class="body">
      <div class="hero" id="hero" role="img" aria-label="LINAK adjustable desk">
        <img id="top" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAWgAAAFkCAMAAAA6+VGcAAAA8FBMVEX///////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////8AAAD////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////3cuSuAAAAT3RSTlNeJRyioV/XQuL86sep77civrj3cUcUDHsaZQT1MxdG/YiSW/uazGvxwuGA640AfB4PxGMCjO0T/o8uROOFJOgmA3K7WpX28geeCHoZ0A4B+fRSGwAAA9dJREFUeNrt3e9yTlcYxuFQ1TZaLS1ehCotik3a4FV/05KiNPv8z4YZScR367Hu5fodwZrrw9qzZ+6ZtTKppBUEoEELNGjQAg1aoEGDFmjQAg0atECDFmjQoAV6HOhrg3bzz/PrXUHP43blmqujfRt3136dL4Iu6fovoEu6dAF0ST+DLukM6Brnc6BrnBega5xBFzmDLnJemy+DLnBe/Df/BbrA+f6VqxPoAuc7D26BLnF+NIH+7JzHg+7UeTjoXp1Hg+7WeTDofp3Hgu7YeSjonp1Hgu7aeSDovp3Hge7ceRjo3p1Hge7eeRDo/p3HgA5wHgI6wXkE6AjnAaAznPOhQ5zjoVOc06FjnMOhc5yzoYOco6GTnJOho5yDobOcc6HDnGOh05xToeOcQ6HznDOhA50joROdE6EjnQOhM53zoEOd46BTndOgY53DoHOds6CDnaOgk52ToKOdg6CznXOgw51joNOdU6DjnUOg850zoAdwjoAewTkBegjnAOgxnPuHHsS5e+h3zhfjnXuH3nFexjt3Dr3rPD+ZQFc4z5ugC5yXj0GXOP/9D+gS5wl0jTPoImfQRc6gi5xBN3feeewKdGPnGwvQJc5roGucQRc5gy5yBl3kDLrIGXRT56d7zqBbOt/fmnedQbd0vvPvvAa6wPnBC9Alzo/ugW7Yy1d7OxnQ7dpYX7zfI4Fu1eb/r/Y5g27R9pnnJ08sFvudR4Ve9NLejhF0jTPopv30fi8KumE/Hv99by8Kut21cWz+4cQEum3fnz66/O7UxjQ69O1P2r1vj2zNqw/X9x9pUOj5k/bN1388+2rjwyP5YSkKNGjQoEGDBg0aNGjQoEGDBg0aNOiPAH11uQ26AHrz7OoEuj309uH5S9Dtod86H5pAN4d+6/zFBLo59CjOvUMP49w59MFhnHuEvjD/ttPrrSG+g71CHzi7O0ZYrq5MoAUaNGiBBi3QoEELNGiBBg1aoEELNGjQAg1aoEGDFmjQAg0atECDFmjQoAUatECDBi3QoAUaNGiBBi3QoEELNGiBBg1aoEELNGjQAg1aoEGDFmjQAg0atECDFmjQoAUatECDBi3QoAUaNGiBBi3QoEELNGiBBg1aoEELNGjQAg1aoEGDFmjQAg0atECDFmjQoAUatECDBi3QoAUaNGiBBi3QoEELNGiBBg1aoEELNGjQAg1aoEGDFmjQAg0atECDFmjQoAUatECDBi3QoAUaNGiBBi3QoEELNGiBBg1aoEELNGjQAg1aoEGDFmjQAg0atECDFmjQoAUatECDBi3QoAUaNGiBBi3QoMfrDUP2z5knIU7AAAAAAElFTkSuQmCC" alt="" draggable="false"/>
        <img id="middle" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAWgAAAFkCAMAAAA6+VGcAAAA1VBMVEXz8/Pk7fbj7fXw9fro7/f2+fzk7/b3+fzr8/jh7PXl7/by///j7PX////y+P/l7/bk7vbk7fX8/f7x9vr////////l7/Xw9vrj7vby+Pjl7vXt8/ro8vcAAADj7fX////l7vb////i7vXy8vj////k7vbk7fbl7/bI2+u40uXb5/LA1+jz9/pypc2Cr9OQuNf9/f630eXP3+2ox+D////4+vz+/v7i7PWMtda50uZjm8iSudiyzeT8/f6ArdKtyuLy9vqpyOD9/v6jxN5knMi40eX5+/3YocesAAAAKHRSTlMVybf6Yvuq+/i76BOzBCfkxIP++wMBgPqvJtTyYgDGCeACzSYHyNrqQBIiHQAAArNJREFUeNrt3dkyA0EUgOHY9y2EBEHsS+wtGARB3v+RpIzEC+jU1OT7r/r6q1On+u4UqupLBQSgQQs0aNACDVqgQYMWaNACDRq0QIMWaNCgBRq0QIMGLdCgBRo0aIEGLdCgQQs0aIEGDVqgQQs0aNACDVqgQYMWaNACDRq0QIMWaNCgBRq0QIMGLdCgBRo0aIEGLdCgQQs0aIEGDVqgQQs0aNACDVqgQYMWaNACDRq0QIMWaNCgBRq0QIMGLdCgBRo0aIEGLdCgQQs0aIEGDVqgQQs0aNACDVqgQYMWaNACDRq0Bg26Ul4tge5DmyEsgY5faeGuMQs6fovh9gp0/HneCo8J6OjVdsN1Ajp6K+vhOQEdp/2/59xheO04Jy3Q/9/eUe/TvL0T3hPQcZpZC9PltKnJ1sePs9URoYP211tIe7m/TJ1NdIQmbi56nf86m+gIhTPQoEGDBg0aNGjQoEGDBg0aNGjQoEGDBg0aNGjQoEGDBg0aNGjQoEGDBg0aNGjQoEGDBg0aNGjQoEGDBg0aNGjQoEGDBg0aNGjQoEGDBg0aNGjQoEGDBg0aNGjQoEGDTvtsjIPuB/RTGAXdB+hmfaMGOj50s75cqYKODt1xnq+Cjg6dD+fsQ+fEOfPQeXHOOnRunDMO/ZAb5wxCF09Puh23R/LinEHo4WLoNjaUn5O4jvuCBi3QoEEjAA1aoEGDFmjQAg0atECDFmjQoAUatECDBi3QoAUaNGiBBi3QoEELNGiBBg1aoEELNGjQAg1aoEGDFmjQAg0atECDFmjQoAUatECDBi3QoAUaNGiBBi3QoEELNGiBBg1aoEELNGjQAg1aoEGDFmjQAg0atECDFmjQoAUatECDBi3QoAUaNGiBBi3QoEELNGiBBg1aoEELNGjQAg1aoEGDFmjQAg16QPoGtWo6xokDp0oAAAAASUVORK5CYII=" alt="" draggable="false"/>
        <img id="bottom" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAWgAAAFkCAMAAAA6+VGcAAAChVBMVEX////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////////+///////////////////////////////////////////////2+fz////8/f7////9/v7////////////////////////////////////////////////////////////////////////////////////H2+z////////7/P7////////t8/j////K3ez////////////9/v7////////9/v7////////////+/v/////////////2+fz////////////9/v7////////////////////8/f7+/v7///////////////8AAAD////////////////////////r8vj+/v7////////////////////////////////6/P3////////////////////////////////u9fr////////////////////////////////////////////////////////+/v/////////////////////////a5/L///////////////////////////////////////////9vo8yFsNN1ps6wzOOHs9T////o8PejxN6HstSiw92xzeOEsNNmncnE2eqDr9OCr9OyzuR4qM9xpM1Cap+yAAAAxHRSTlMWS+AcVeoV8xIQ3xjCVsBXbFhtvm4KWW9wWnFbcnO7dF26drlfuK6tYWK2qqm1Y7RkswZmt7+9qPgxdfBlZ2jExbBqa7wXsv5g/lT9k5KVkZaPl5jvjiHoh5wJ0KEIjIVc/olp/Ksr/MH+n6ZP+H938Jkz+vqNXq/7NPua937IAfBF4/oFx9ILABt8N/6dgvz4A/kyfR+A/Tak64qxkOyLSKxrQqOUNfybeDCi2xQaew3J1ALJzgee/aekoIF6hHmGiKUETe+niAAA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" alt="" draggable="false"/>
        <div id="artlabel" class="art-label"><div id="height" aria-label="Height unavailable">– <small>cm</small></div><div id="heightlabel" hidden></div></div>
        <span id="operationlabel" hidden></span>
      </div>
      <div class="controls">
      <div id="presets" class="presets"></div>
      <div id="targetpanel" class="target-panel" hidden inert>
      <div class="target-line"><label for="slider">Target height</label><span id="draft">—</span></div>
      <input id="slider" type="range" min="0" max="1" step="1" disabled aria-label="Target desk height"/>
      <div class="range-labels"><span id="min">—</span><span id="max">—</span></div>
      <button id="apply" class="apply" disabled>Move to target</button>
      </div>
      </div>
      </div>
      <div class="actions">
      <button id="toggle" class="action" disabled aria-expanded="false" aria-controls="targetpanel"><ha-icon icon="mdi:tune-variant"></ha-icon><span>Set height</span></button>
      <button id="stop" class="action stop" hidden disabled><ha-icon icon="mdi:stop"></ha-icon><span>Stop</span></button>
      </div>
      </ha-card>`;
    this._el = {};
    for (const id of [
      "title",
      "refresh",
      "status",
      "bt",
      "connection",
      "hero",
      "top",
      "middle",
      "bottom",
      "artlabel",
      "height",
      "heightlabel",
      "operationlabel",
      "toggle",
      "targetpanel",
      "slider",
      "draft",
      "min",
      "max",
      "apply",
      "presets",
      "stop",
      "message",
    ])
      this._el[id] = this.shadowRoot.getElementById(id);
    const [a, b, d] = Array.isArray(palette[config.theme])
      ? palette[config.theme]
      : palette.ocean;
    this.shadowRoot.querySelector("ha-card").style.background =
      "linear-gradient(160deg," + a + "," + b + " 56%," + d + ")";
    this._el.title.textContent = config.title?.trim() || "LINAK Desk";
    this._el.refresh.onclick = () => {
      if (this._el.refresh.disabled || !this._readId || this._locked()) return;
      return this._refresh();
    };
    this._buttons = config.presets.map((p, i) => {
      const b = document.createElement("button");
      b.className = "preset";
      b.disabled = true;
      b.innerHTML =
        '<ha-icon icon="mdi:table-chair"></ha-icon><span><span class="label">Position ' +
        (i + 1) +
        '</span><span class="number">—</span></span>';
      b.addEventListener("click", () => this._movePreset(i));
      this._el.presets.append(b);
      return b;
    });
    this._el.toggle.addEventListener("click", () => {
      if (this._el.toggle.disabled) return;
      this._setTargetEditing(!this._expanded);
      if (this._expanded) this._el.slider.focus({ preventScroll: true });
    });
    this._el.targetpanel.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      event.stopPropagation();
      this._setTargetEditing(false);
      this._el.toggle.focus({ preventScroll: true });
    });
    this._el.slider.addEventListener("input", () => {
      this._draft = Number(this._el.slider.value);
      this._render();
    });
    this._el.apply.addEventListener("click", () => this._moveTarget());
    this._el.stop.addEventListener("click", () =>
      this._call("button", "press", this._config.stop, {}, true),
    );
    this._lookup();
    this._render();
    this._visit();
  }
  async _refresh() {
    if (
      this._preparing ||
      this._pending ||
      this._busy() ||
      this._locked() ||
      !this._available(this._readId)
    )
      return;
    this._preparing = true;
    this._message = "";
    this._render();
    try {
      await this._hass.callService("button", "press", {
        entity_id: this._readId,
      });
    } catch {
      this._message = this._text(
        "Nie udało się odczytać wysokości.",
        "Could not read the height.",
      );
    } finally {
      this._preparing = false;
      this._render();
    }
  }
  _setTargetEditing(editing) {
    this._expanded = editing;
    if (!editing) this._draft = null;
    this._render();
  }
  connectedCallback() {
    if (this._observer) return;
    this._visibility = () => this._visit();
    document.addEventListener("visibilitychange", this._visibility);
    this._observer = new IntersectionObserver(
      (entries) => {
        this._inView = entries.at(-1)?.intersectionRatio >= 0.25;
        this._visit();
      },
      { threshold: [0, 0.25] },
    );
    this._observer.observe(this);
  }
  disconnectedCallback() {
    this._observer?.disconnect();
    this._observer = null;
    document.removeEventListener("visibilitychange", this._visibility);
    this._inView = false;
    this._visit();
  }
  set hass(hass) {
    this._hass = hass;
    this._lookup();
    this._render();
    this._visit();
  }
  _visit() {
    const visible =
      !this._locked() &&
      this._inView &&
      this.isConnected &&
      document.visibilityState === "visible";
    if (!visible) {
      clearTimeout(this._visitTimer);
      this._visitTimer = null;
      this._seen = false;
      this._visitToken = null;
      return;
    }
    if (this._seen || this._visitTimer || !this._hass || !this._config) return;
    if (
      !this._readId ||
      !(this._config.wake_on_view ?? !this._config.device_id)
    )
      return;
    if (!["on", "off"].includes(this._state(this._config.connection)?.state))
      return;
    this._visitTimer = setTimeout(() => {
      this._visitTimer = null;
      if (
        !this.isConnected ||
        !this._inView ||
        document.visibilityState !== "visible"
      )
        return;
      this._seen = true;
      const token = (this._visitToken = {});
      return this._prepare(token);
    }, 350);
  }
  async _prepare(token) {
    const read = this._readId;
    const allowed = () =>
      !this._locked() &&
      this._visitToken === token &&
      this.isConnected &&
      this._inView &&
      document.visibilityState === "visible" &&
      !this._pending &&
      !this._busy() &&
      this._asleep() &&
      this._available(read);
    if (this._preparing || !allowed()) return;
    this._preparing = true;
    this._message = "";
    this._render();
    try {
      for (let attempt = 0; attempt < 2 && allowed(); attempt++) {
        try {
          await this._hass.callService("button", "press", { entity_id: read });
          return;
        } catch {
          if (attempt === 0)
            await new Promise((resolve) => setTimeout(resolve, 1000));
          else if (this._visitToken === token)
            this._message = this._text(
              "Brak połączenia Bluetooth. Biurko nie ruszyło.",
              "Bluetooth unavailable. No movement requested.",
            );
        }
      }
    } finally {
      this._preparing = false;
      this._render();
    }
  }
  getCardSize() {
    return 5;
  }
  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }
  _state(id) {
    return this._hass?.states?.[id];
  }
  _available(id) {
    const s = this._state(id);
    return (
      !!s &&
      s.state !== "unavailable" &&
      (s.state !== "unknown" || id.startsWith("button."))
    );
  }
  _connected() {
    return (
      this._hass?.connected !== false &&
      this._state(this._config.connection)?.state === "on"
    );
  }
  _operation() {
    return this._state(this._config.operation)?.state;
  }
  _busy() {
    return ["preparing", "moving", "stopping"].includes(this._operation());
  }
  _waking() {
    return (
      this._hass?.connected !== false &&
      this._state(this._config.connection)?.attributes?.waking === true
    );
  }
  _asleep() {
    const c = this._config,
      h = this._state(c.height);
    return (
      this._hass?.connected !== false &&
      !this._waking() &&
      this._state(c.connection)?.state === "off" &&
      this._available(c.target) &&
      centimeters(h) !== null &&
      h?.attributes?.stale === true &&
      !!h.attributes.last_measured_at &&
      !this._available(c.stop)
    );
  }
  _ready() {
    return (
      !this._waking() &&
      !this._preparing &&
      !this._pending &&
      ["idle", "completed", "interrupted", "failed"].includes(
        this._operation(),
      ) &&
      (this._asleep() ||
        (this._connected() && this._available(this._config.stop)))
    );
  }
  _bounds() {
    const a = this._state(this._config.target)?.attributes || {};
    return [a.min, a.max, a.step].every(
      (v) => typeof v === "number" && Number.isFinite(v),
    ) &&
      a.max > a.min &&
      a.step > 0
      ? { min: a.min, max: a.max, step: a.step }
      : null;
  }
  _render() {
    const T = (a, b) => this._text(a, b);
    if (this._empty) {
      this.shadowRoot.getElementById("empty").textContent = T(
        "Wybierz biurko w ustawieniach karty.",
        "Select a desk in the card settings.",
      );
      return;
    }
    if (!this._el || !this._hass || !this._config) return;
    const e = this._el,
      c = this._config,
      connected = this._connected(),
      operation = this._operation(),
      moving = this._busy(),
      bounds = this._bounds();
    const hs = this._state(c.height),
      height = centimeters(hs),
      fresh = height !== null && hs?.attributes?.stale !== true && connected;
    if (height !== null) this._lastHeight = height;
    const shown = height ?? this._lastHeight;
    e.status.classList.toggle("online", connected);
    const locked = this._locked();
    const state = {
      e,
      c,
      connected,
      operation,
      moving,
      bounds,
      height,
      fresh,
      shown,
      T,
      locked,
    };
    this._renderHeader(state);
    this._renderHeight(state);
    this._renderArt(e, shown, bounds, T);
    const editing = this._renderSlider(state);
    this._renderPresets({ ...state, editing });
  }
  _renderHeader({ e, connected, moving, locked, T, operation }) {
    e.bt.setAttribute(
      "icon",
      connected ? "mdi:bluetooth-connect" : "mdi:bluetooth-off",
    );
    this.toggleAttribute("data-preview", locked);
    e.refresh.hidden = !this._readId;
    e.refresh.title = T("Odśwież wysokość", "Refresh height");
    e.refresh.setAttribute("aria-label", e.refresh.title);
    e.refresh.disabled =
      locked ||
      this._pending ||
      this._preparing ||
      moving ||
      this._hass.connected === false ||
      !this._available(this._readId);
    this.shadowRoot.querySelector("label[for=slider]").textContent = T(
      "Cel",
      "Target height",
    );
    e.slider.setAttribute(
      "aria-label",
      T("Docelowa wysokość", "Target height"),
    );
    e.apply.textContent = T("Ustaw wysokość", "Move to target");
    e.connection.textContent = this._connectionLabel(connected, operation);
  }
  _connectionLabel(connected, operation) {
    if (this._waking()) return this._text("Łączenie…", "Connecting…");
    if (!connected) {
      if (this._pending || this._preparing)
        return this._text("Łączenie…", "Connecting…");
      return this._asleep()
        ? this._text("Czuwanie", "Standby")
        : this._text("Rozłączono", "Disconnected");
    }
    if (this._preparing) return this._text("Odświeżanie…", "Refreshing…");
    const labels = {
      moving: this._text("W ruchu", "Moving"),
      preparing: this._text("Przygotowanie", "Preparing"),
      stopping: this._text("Zatrzymywanie", "Stopping"),
    };
    return labels[operation] ?? this._text("Połączono", "Connected");
  }
  _renderHeight({ e, connected, operation, fresh, shown, T }) {
    e.hero.dataset.offline = String(!connected);
    e.artlabel.dataset.stale = String(!fresh);
    e.height.textContent = shown === null ? "–" : String(shown);
    const unit = document.createElement("small");
    unit.textContent = "cm";
    e.height.append(unit);
    const label = fresh
      ? T("Wysokość", "Current height")
      : T("Ostatni odczyt", "Last known height");
    e.height.setAttribute(
      "aria-label",
      shown === null
        ? T("Brak odczytu", "Height unavailable")
        : label + " " + shown + " cm",
    );
    e.heightlabel.hidden = shown === null || fresh;
    e.heightlabel.textContent =
      shown !== null && !fresh ? T("Ostatni odczyt", "Last known") : "";
    e.operationlabel.textContent =
      connected &&
      operation &&
      operation !== "unavailable" &&
      operation !== "unknown"
        ? operation.charAt(0).toUpperCase() + operation.slice(1)
        : "";
  }
  _renderArt(e, shown, bounds, T) {
    const fraction =
      shown !== null && bounds
        ? Math.max(
            0,
            Math.min(1, (shown - bounds.min) / (bounds.max - bounds.min)),
          )
        : 0.5;
    const topOffset = ((1 - fraction) * 90) / 360,
      middleOffset = ((1 - fraction) * 60) / 360;
    e.top.style.transform =
      "translateY(calc(var(--art-size) * " + topOffset + "))";
    e.middle.style.transform =
      "translateY(calc(var(--art-size) * " + middleOffset + "))";
    e.artlabel.style.transform = e.top.style.transform;
    e.hero.setAttribute(
      "aria-label",
      T("Biurko", "Desk") + ", " + e.height.getAttribute("aria-label"),
    );
  }
  _renderSlider({ e, c, locked, bounds, fresh, height, T }) {
    const targetEnabled =
      this._ready() &&
      !!bounds &&
      this._available(c.target) &&
      (fresh || this._asleep());
    if (!targetEnabled) {
      this._draft = null;
      this._expanded = false;
    }
    const onlySlider = c.presets.every((p) => p.hidden);
    const editing = this._expanded || onlySlider;
    e.toggle.hidden = onlySlider || c.show_slider === false;
    e.toggle.disabled = !targetEnabled;
    e.toggle.setAttribute("aria-expanded", String(editing));
    e.toggle.querySelector("span").textContent = editing
      ? T("Wróć", "Back")
      : T("Wysokość", "Set height");
    e.presets.hidden = e.presets.inert = editing;
    e.targetpanel.hidden = e.targetpanel.inert = !editing;
    if (bounds) {
      e.slider.min = bounds.min;
      e.slider.max = bounds.max;
      e.slider.step = bounds.step;
      e.min.textContent = bounds.min + " cm";
      e.max.textContent = bounds.max + " cm";
    } else {
      e.min.textContent = "—";
      e.max.textContent = "—";
    }
    const fallback = fresh || this._asleep() ? height : null;
    const selected = this._draft ?? fallback;
    if (bounds)
      e.slider.value =
        selected === null
          ? bounds.min
          : Math.min(bounds.max, Math.max(bounds.min, selected));
    e.draft.textContent = selected === null ? "—" : selected + " cm";
    e.slider.disabled = !targetEnabled;
    e.apply.disabled =
      locked ||
      !editing ||
      !targetEnabled ||
      this._draft === null ||
      this._draft === height;
    return editing;
  }
  _renderPresets({
    e,
    c,
    locked,
    editing,
    fresh,
    height,
    T,
    connected,
    operation,
  }) {
    c.presets.forEach((p, i) => {
      const v = centimeters(this._state(p.height));
      if (v !== null) this._lastPresets[i] = v;
      const n = v ?? this._lastPresets[i] ?? null,
        b = this._buttons[i];
      b.hidden = !!p.hidden;
      const label = p.label?.trim() || T("Pozycja ", "Position ") + (i + 1);
      b.querySelector(".label").textContent = label;
      b.title = label;
      b.querySelector(".number").textContent = n === null ? "—" : n + " cm";
      b.disabled =
        locked ||
        b.hidden ||
        !(
          this._ready() &&
          !editing &&
          (fresh || this._asleep()) &&
          v !== null &&
          this._available(p.button)
        );
      b.classList.toggle(
        "selected",
        !locked && this._pending && this._requestedButton === p.button,
      );
      b.classList.toggle("active", fresh && v !== null && height === v);
      b.querySelector("ha-icon").setAttribute(
        "icon",
        i < 2 ? "mdi:chair-rolling" : "mdi:arrow-up-bold",
      );
    });
    this._renderStop(locked, operation);
    const message = locked ? "" : this._statusMessage(connected, operation);
    if (e.message.textContent !== message) {
      e.message.textContent = message;
      e.message.title = message;
      e.message.tabIndex = message ? 0 : -1;
    }
  }
  _renderStop(locked, operation) {
    const { stop, toggle } = this._el;
    const active = !locked && (this._busy() || this._requestingMove);
    stop.hidden = !active;
    if (active) toggle.hidden = true;
    stop.disabled =
      !active ||
      this._hass.connected === false ||
      !this._available(this._config.stop);
    stop.querySelector("span").textContent =
      operation === "stopping"
        ? this._text("Zatrzymywanie…", "Stopping…")
        : "Stop";
  }
  _statusMessage(connected, operation) {
    if (this._message) return this._message;
    if (connected && operation === "failed")
      return this._text(
        "Ostatnie polecenie nie powiodło się.",
        "Last operation failed.",
      );
    return "";
  }
  _movePreset(i) {
    const p = this._config.presets[i];
    if (this._ready() && !this._buttons[i].disabled)
      return this._call("button", "press", p.button);
  }
  _moveTarget() {
    const n = this._draft,
      b = this._bounds();
    if (
      !this._ready() ||
      this._el.apply.disabled ||
      !b ||
      !Number.isFinite(n) ||
      n < b.min ||
      n > b.max ||
      Math.abs((n - b.min) / b.step - Math.round((n - b.min) / b.step)) > 1e-6
    )
      return;
    return this._call("number", "set_value", this._config.target, { value: n });
  }
  async _call(domain, service, id, data = {}, stop = false) {
    if (
      this._locked() ||
      this._hass.connected === false ||
      !this._available(id) ||
      (stop ? this._el.stop.disabled : !this._ready())
    )
      return;
    this._requestedButton = stop ? null : id;
    if (stop) this._visitToken = null;
    if (!stop) {
      this._requestingMove = true;
      this._pending = true;
      this._draft = null;
      this._expanded = false;
    }
    this._message = "";
    this._render();
    try {
      await this._hass.callService(domain, service, { entity_id: id, ...data });
    } catch (e) {
      this._requestedButton = null;
      this._message =
        this._text("Nie udało się wykonać polecenia: ", "Command failed: ") +
        (e?.message || "Home Assistant error");
    } finally {
      if (!stop) {
        this._requestingMove = false;
        setTimeout(() => {
          this._pending = false;
          this._render();
        }, 1200);
      }
      this._render();
    }
  }
}
if (!customElements.get("recmedia-linak-desk-card"))
  customElements.define("recmedia-linak-desk-card", RecmediaLinakDeskCard);
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "recmedia-linak-desk-card"))
  window.customCards.push({
    type: "recmedia-linak-desk-card",
    name: "LINAK Desk",
    description: "Live height and safe explicit desk controls",
    preview: true,
  });
