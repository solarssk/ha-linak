import assert from "node:assert/strict";
import test from "node:test";
import { Window } from "happy-dom";

const window = new Window();
const { document, customElements } = window;
Object.assign(globalThis, {
  window,
  document,
  customElements,
  HTMLElement: window.HTMLElement,
  CustomEvent: window.CustomEvent,
  IntersectionObserver: window.IntersectionObserver,
});
await import("../../custom_components/ha_linak/frontend/linak-desk-card.js");
const Card = customElements.get("recmedia-linak-desk-card");

function edit(form, patch) {
  form.dispatchEvent(
    new CustomEvent("value-changed", {
      detail: { value: { ...form.data, ...patch } },
    }),
  );
}

function fixture(...devices) {
  const states = {},
    entities = {},
    calls = [];
  for (const device_id of devices) {
    function add(domain, translation_key, state) {
      const entity_id = domain + "." + device_id + "_" + translation_key;
      states[entity_id] = { state, attributes: { min: 70, max: 110, step: 1 } };
      entities[entity_id] = {
        entity_id,
        device_id,
        translation_key,
        platform: "ha_linak",
      };
    }
    add("sensor", "height", "78");
    add("binary_sensor", "connection", "on");
    add("sensor", "operation", "idle");
    add("number", "target_height", "78");
    add("button", "stop", "unknown");
    add("button", "read_now", "unknown");
    for (let i = 1; i <= 4; i++) {
      add("sensor", "memory_" + i, String(75 + i));
      add("button", "go_to_memory_" + i, "unknown");
    }
  }
  return {
    states,
    entities,
    calls,
    connected: true,
    language: "pl",
    callService: (...args) => calls.push(args),
  };
}

test("picker and editor resolve one desk without sending commands", async () => {
  const h = fixture("one");
  assert.equal(window.customCards[0].name, "LINAK Desk");
  const config = Card.getStubConfig(h);
  assert.equal(config.device_id, "one");
  assert.equal(config.wake_on_view, false);
  const editor = Card.getConfigElement();
  editor.setConfig(config);
  editor.hass = h;
  await new Promise((resolve) => setImmediate(resolve));
  const root = editor.shadowRoot;
  const form = root.querySelector("ha-form");
  assert.equal(
    form.schema.find((field) => field.name === "memory").label,
    "Zapamiętane pozycje",
  );
  let result;
  editor.addEventListener("config-changed", (e) => {
    result = e.detail.config;
    editor.setConfig(result);
  });
  edit(form, { title: "Desk" });
  assert.equal(result.title, "Desk");
  edit(form, { show0: false, name0: "Sit" });
  assert.equal(result.presets[0].hidden, true);
  assert.equal(result.presets[0].label, "Sit");
  edit(form, { show_slider: false, theme: "pine", wake_on_view: true });
  assert.equal(result.theme, "pine");
  assert.equal(result.wake_on_view, true);
  assert.equal(result.show_slider, false);
  assert.deepEqual(h.calls, []);
});

test("multiple desks require explicit selection using registry fallback", async () => {
  const h = fixture("one", "two");
  h.language = "en";
  const entries = Object.values(h.entities);
  h.entities = {};
  h.callWS = async () => entries;
  const editor = Card.getConfigElement();
  const config = Card.getStubConfig(h);
  assert.equal(config.device_id, undefined);
  editor.setConfig(config);
  editor.hass = h;
  await new Promise((resolve) => setImmediate(resolve));
  const select = editor.shadowRoot.querySelector("ha-form");
  let result;
  editor.addEventListener("config-changed", (e) => {
    result = e.detail.config;
  });
  edit(select, { device: "two" });
  assert.equal(result.stop, "button.two_stop");
  assert.equal(result.presets[0].button, "button.two_go_to_memory_1");
  assert.deepEqual(h.calls, []);
});

test("preview blocks actions and live Stop can interrupt a preset", async () => {
  const h = fixture("one");
  const card = new Card();
  const config = Card.getStubConfig(h);
  card.preview = true;
  card.setConfig(config);
  card.hass = h;
  document.body.append(card);
  const root = card.shadowRoot;
  const stop = root.querySelector("#stop");
  assert.ok(stop.hidden);
  assert.equal(root.querySelector("#message").textContent, "");
  const press = () => root.querySelector(".preset").click();
  press();
  root.querySelector("#refresh").click();
  assert.deepEqual(h.calls, []);
  card.preview = false;
  card.hass = h;
  assert.ok(stop.hidden);
  stop.click();
  assert.deepEqual(h.calls, []);
  press();
  assert.equal(stop.hidden, false);
  assert.deepEqual(
    [...root.querySelectorAll(".preset.selected")],
    [root.querySelector(".preset")],
  );
  stop.click();
  assert.equal(root.querySelector(".preset.selected"), null);
  assert.deepEqual(
    h.calls.map((args) => args[2].entity_id),
    [config.presets[0].button, config.stop],
  );
  h.connected = false;
  card.hass = h;
  assert.ok(root.querySelector("#stop").disabled);
  card.remove();
});

test("slider requires confirmation and only addresses the selected desk", () => {
  const h = fixture("one");
  const config = Card.getStubConfig(h);
  const card = new Card();
  card.setConfig(config);
  card.hass = h;
  document.body.append(card);
  const find = (id) => card.shadowRoot.getElementById(id);
  find("toggle").click();
  find("slider").value = "82";
  find("slider").dispatchEvent(new window.Event("input"));
  assert.deepEqual(h.calls, []);
  find("apply").click();
  assert.deepEqual(h.calls, [
    ["number", "set_value", { entity_id: config.target, value: 82 }],
  ]);
  card.remove();
});
for (const count of [0, 1, 2, 3]) {
  test("supports " + count + " reported positions", async () => {
    const h = fixture("one");
    for (let i = count + 1; i <= 4; i++) {
      delete h.entities["sensor.one_memory_" + i];
      delete h.entities["button.one_go_to_memory_" + i];
    }
    const config = Card.getStubConfig(h);
    assert.equal(config.presets.length, count);
    const editor = Card.getConfigElement();
    editor.setConfig(config);
    editor.hass = h;
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(
      !editor.shadowRoot
        .querySelector("ha-form")
        .schema.some((field) => field.name === "memory"),
      count === 0,
    );
    const card = new Card();
    card.setConfig(config);
    card.hass = h;
    assert.equal(card.shadowRoot.querySelectorAll(".preset").length, count);
    assert.equal(
      card.shadowRoot.querySelector("#targetpanel").hidden,
      count !== 0,
    );
    assert.deepEqual(h.calls, []);
  });
}

test("Stop follows the HA operation and stays hidden in preview", () => {
  const h = fixture("one");
  const config = Card.getStubConfig(h);
  const card = new Card();
  card.setConfig(config);
  const stop = card.shadowRoot.querySelector("#stop");
  const toggle = card.shadowRoot.querySelector("#toggle");
  for (const phase of [
    "idle",
    "preparing",
    "moving",
    "stopping",
    "completed",
    "interrupted",
    "failed",
  ]) {
    h.states[config.operation].state = phase;
    card.hass = h;
    const active = ["preparing", "moving", "stopping"].includes(phase);
    assert.equal(stop.hidden, !active);
    assert.equal(toggle.hidden, active);
    assert.equal(stop.disabled, !active);
    card.preview = true;
    assert.ok(stop.hidden);
    assert.ok(stop.disabled);
    assert.equal(card.shadowRoot.querySelector("#message").textContent, "");
    card.preview = false;
  }
  h.states[config.connection].state = "off";
  h.states[config.stop].state = "unavailable";
  card.hass = h;
  assert.ok(stop.hidden);
  assert.deepEqual(h.calls, []);
});

test("the editor, preset highlight and slider share centimeter values", async () => {
  const h = fixture("one");
  const config = Card.getStubConfig(h);
  h.states[config.height] = {
    state: "0.78",
    attributes: { unit_of_measurement: "m" },
  };
  h.states[config.presets[0].height] = {
    state: "30.71",
    attributes: { unit_of_measurement: "in" },
  };
  const card = new Card();
  card.setConfig(config);
  card.hass = h;
  const root = card.shadowRoot;
  assert.equal(root.querySelector("#height").textContent, "78cm");
  assert.equal(root.querySelector("#slider").value, "78");
  assert.ok(root.querySelector(".preset").classList.contains("active"));
  const editor = Card.getConfigElement();
  editor.setConfig(config);
  editor.hass = h;
  await new Promise((resolve) => setImmediate(resolve));
  const memory = editor.shadowRoot
    .querySelector("ha-form")
    .schema.find((f) => f.name === "memory");
  assert.match(memory.schema[0].schema[0].label, /78 cm/);
  assert.deepEqual(h.calls, []);
});

test("refresh, standby and errors use the existing header", () => {
  const h = fixture("one");
  const config = Card.getStubConfig(h);
  const card = new Card();
  card.setConfig(config);
  card.hass = h;
  const surface = card.shadowRoot.querySelector("ha-card");
  assert.ok(surface.lastElementChild.classList.contains("actions"));
  const header = card.shadowRoot.querySelector(".header");
  const message = header.querySelector("#message");
  const status = header.querySelector("#connection");
  card._preparing = true;
  card.hass = h;
  assert.match(status.textContent, /Odświeżanie/);
  assert.equal(message.textContent, "");
  card._preparing = false;
  h.states[config.connection].state = "off";
  h.states[config.stop].state = "unavailable";
  Object.assign(h.states[config.height].attributes, {
    stale: true,
    last_measured_at: "2026-01-01",
  });
  card.hass = h;
  assert.equal(status.textContent, "Czuwanie");
  assert.equal(message.textContent, "");
  card._message = "A long error ".repeat(20);
  card.hass = h;
  assert.equal(message.title, card._message);
  assert.equal(message.tabIndex, 0);
  card.preview = true;
  assert.equal(message.textContent, "");
  assert.equal(message.tabIndex, -1);
});

test("a newly opened card reflects an ongoing wake without sending a second request", () => {
  const h = fixture("one");
  h.language = "en";
  const config = Card.getStubConfig(h);
  const link = h.states[config.connection];
  link.state = "off";
  link.attributes.waking = true;
  h.states[config.refresh].state = "unavailable";
  Object.assign(h.states[config.height].attributes, {
    stale: true,
    last_measured_at: "2026-01-01",
  });
  const card = new Card();
  card.setConfig(config);
  card.hass = h;
  const root = card.shadowRoot;
  const status = root.querySelector("#connection");
  assert.equal(status.textContent, "Connecting…");
  assert.equal(root.querySelector("#heightlabel").textContent, "Last known");
  assert.ok(root.querySelector(".preset").disabled);
  link.state = "on";
  card.hass = h;
  assert.ok(root.querySelector(".preset").disabled);
  link.attributes.waking = false;
  h.states[config.height].attributes.stale = false;
  card.hass = h;
  assert.equal(status.textContent, "Connected");
  assert.ok(root.querySelector("#heightlabel").hidden);
  assert.equal(root.querySelector(".preset").disabled, false);
  assert.deepEqual(h.calls, []);
});

const settle = () => new Promise((resolve) => setImmediate(resolve));

test("an empty card and editor distinguish missing desks from registry failures", async (t) => {
  t.mock.getter(globalThis, "navigator", () => ({ language: "" }));
  const h = fixture();
  delete h.language;
  const card = new Card();
  card.setConfig({});
  card.hass = h;
  assert.match(card.shadowRoot.textContent, /Select a desk/);
  assert.equal(card.getCardSize(), 5);
  assert.deepEqual(card.getGridOptions(), {
    columns: 12,
    min_columns: 6,
    rows: "auto",
  });
  for (const fail of [false, true]) {
    h.callWS = async () => {
      if (fail) throw new Error("offline");
      return [];
    };
    const editor = Card.getConfigElement();
    editor.setConfig({});
    editor.hass = h;
    await settle();
    assert.match(
      editor.shadowRoot.textContent,
      fail ? /Could not load/ : /Add a LINAK/,
    );
  }
});

test("legacy refresh resolves the matching desk and reports read failures", async () => {
  const h = fixture("one");
  const { refresh, ...config } = Card.getStubConfig(h);
  const card = new Card();
  card.setConfig(config);
  card.hass = h;
  card.hass = h;
  await settle();
  const root = card.shadowRoot;
  const read = root.querySelector("#refresh");
  read.click();
  read.click();
  await settle();
  assert.deepEqual(h.calls, [["button", "press", { entity_id: refresh }]]);
  h.callService = async () => {
    throw new Error("offline");
  };
  read.click();
  await settle();
  assert.match(root.querySelector("#message").textContent, /odczytać/);
  root.querySelector(".preset").click();
  await settle();
  assert.match(root.querySelector("#message").textContent, /offline/);
  assert.equal(root.querySelector(".selected"), null);
});

test("Escape discards the slider draft and invalid limits block adjustment", () => {
  const h = fixture("one");
  const config = Card.getStubConfig(h);
  const card = new Card();
  card.setConfig(config);
  card.hass = h;
  const root = card.shadowRoot;
  root.querySelector("#toggle").click();
  const panel = root.querySelector("#targetpanel");
  assert.equal(panel.hidden, false);
  panel.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Escape" }));
  assert.equal(panel.hidden, true);
  h.states[config.target].attributes = {};
  card.hass = h;
  assert.equal(root.querySelector("#min").textContent, "—");
  assert.equal(root.querySelector("#max").textContent, "—");
  assert.deepEqual(h.calls, []);
});

test("wake on view retries one read, cancels on exit and never requests movement", async (t) => {
  let visible;
  t.mock.method(
    globalThis,
    "IntersectionObserver",
    class {
      constructor(callback) {
        visible = (ratio) => callback([{ intersectionRatio: ratio }]);
      }
      observe() {}
      disconnect() {}
    },
  );
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const h = fixture("one");
  const config = Card.getStubConfig(h);
  h.states[config.connection].state = "off";
  h.states[config.stop].state = "unavailable";
  Object.assign(h.states[config.height].attributes, {
    stale: true,
    last_measured_at: "2026-01-01",
  });
  const card = new Card();
  card.setConfig(config);
  card.hass = h;
  document.body.append(card);
  t.after(() => card.remove());
  visible(1);
  t.mock.timers.tick(400);
  assert.deepEqual(h.calls, []);
  card.editMode = true;
  card.setConfig({ ...config, wake_on_view: true });
  t.mock.timers.tick(400);
  assert.deepEqual(h.calls, []);
  card.editMode = false;
  t.mock.timers.tick(349);
  assert.deepEqual(h.calls, []);
  t.mock.timers.tick(1);
  await settle();
  const read = ["button", "press", { entity_id: config.refresh }];
  assert.deepEqual(h.calls, [read]);
  h.callService = async (...args) => {
    h.calls.push(args);
    throw new Error("offline");
  };
  for (const cancel of [true, false]) {
    visible(0);
    visible(1);
    t.mock.timers.tick(350);
    await settle();
    if (cancel) visible(0);
    t.mock.timers.tick(1000);
    await settle();
    assert.equal(h.calls.length, cancel ? 2 : 4);
  }
  assert.deepEqual(h.calls, [read, read, read, read]);
  assert.match(
    card.shadowRoot.querySelector("#message").textContent,
    /Bluetooth/,
  );
});
