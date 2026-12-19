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
  Option: function Option(text, value) {
    return Object.assign(document.createElement("option"), { text, value });
  },
});
await import("../../custom_components/ha_linak/frontend/linak-desk-card.js");
const Card = customElements.get("recmedia-linak-desk-card");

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
  assert.match(root.textContent, /Zapamiętane pozycje/);
  let result;
  editor.addEventListener("config-changed", (e) => {
    result = e.detail.config;
    editor.setConfig(result);
  });
  const title = root.querySelector("#title");
  title.value = "Desk";
  title.dispatchEvent(new window.Event("input"));
  assert.equal(result.title, "Desk");
  const show0 = root.querySelector("#show0");
  show0.checked = false;
  show0.dispatchEvent(new window.Event("change"));
  assert.equal(result.presets[0].hidden, true);
  const slider = root.querySelector("#slider");
  slider.checked = false;
  slider.dispatchEvent(new window.Event("change"));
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
  const select = editor.shadowRoot.querySelector("select");
  let result;
  editor.addEventListener("config-changed", (e) => {
    result = e.detail.config;
  });
  select.value = "two";
  select.dispatchEvent(new window.Event("change"));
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
  const press = () => root.querySelector(".preset").click();
  press();
  root.querySelector("#refresh").click();
  assert.deepEqual(h.calls, []);
  card.preview = false;
  card.hass = h;
  press();
  root.querySelector("#stop").click();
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
      editor.shadowRoot.querySelector("#memory").hidden,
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
