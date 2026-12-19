![LINAK](docs/assets/linak-logo.svg)

# LINAK for Home Assistant

Control a height-adjustable desk with a LINAK **DPG1C** panel from Home Assistant over Bluetooth. Set the height in centimeters, use saved positions and check reminder settings.

🇬🇧 **English** · 🇵🇱 [Polski](README.pl.md)

[![Home Assistant](https://img.shields.io/badge/Home_Assistant-2026.11.0%2B-41BDF5?logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Marketplace](https://img.shields.io/badge/Marketplace-Custom-41BDF5?logo=homeassistant&logoColor=white)](https://www.home-assistant.io/blog/2026/11/04/release-202611/#custom-repositories)
[![CI](https://github.com/solarssk/ha-linak/actions/workflows/ci.yml/badge.svg)](https://github.com/solarssk/ha-linak/actions/workflows/ci.yml)
[![MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/solarssk/ha-linak/blob/main/LICENSE)

## 🪑 Supported devices

| Series | Model | Support | Hardware tested |
| --- | --- | :---: | :---: |
| DPG | DPG1C | ✓ | ✓* |
| DPG | DPG1M | ? | – |
| DPG | DPG1B | ? | – |
| DPG | DPG1I | ? | – |
| DPI | DPI1C | ✗ | – |

**✓** available or tested · **?** compatibility unconfirmed · **✗** unsupported · **–** not tested.

\* DPG1C was checked on one panel within the [documented test scope](docs/hardware-results.md). This does not mean every function and device version has been fully validated.

**0.1.1 is for supervised use on DPG1C.** Hardware acceptance is not complete:

- Full-range arrival, physical stopping accuracy and repeatable panel handback remain unverified.
- Local BlueZ recovery waits one second for advertising to resume. After a live link drops, the first BLE connection phase has a 20-second limit. A failed recovery retries once after one second. Startup and later failures retry after 30, 60, 120 and then 300 seconds while Keep connected is on. A new advertisement can accelerate recovery. Long-term Bluetooth reliability and recovery from panel sleep remain unverified.

Before using automations, read the [release notes](CHANGELOG.md) and [remaining hardware tests](docs/hardware-results.md#hardware-acceptance-matrix).

Check the model on the panel label. [Testing another model](docs/device-support.md#test-another-panel) has its own guide.

## 🏠 Your desk on the dashboard

After setting up the integration, refresh the page. Choose **Edit dashboard → Add card → LINAK Desk**, select your desk and save. Expand **Appearance**, **Saved positions** or **Connection** to customize the card. **Stop** replaces the height control while a move is being prepared or executed. The card comes with the integration. No separate resource or YAML is required.

Add **Height** to a standard Home Assistant card to see the desk's current position. Use the height slider to choose a working height, or a stored-position button to switch between sitting and standing.

The integration runs directly on your Home Assistant host over Bluetooth. You don't need a phone app, Mac or separate bridge.

## 📊 Home Assistant entities

### Sensors

View these desk readings:

- 📏 **Height** (`sensor`): measured desktop height in centimeters. A temporary Bluetooth interruption keeps the last reading with `stale: true`.
- 🔖 **Stored height 1–4** (`sensor`): heights saved on the panel, with one sensor per available slot
- 🔔 **Active reminder profile** (`sensor`): the selected reminder profile
- ⏱️ **Profile 1–3 sitting time** and **standing time** (`sensor`): the durations configured on the panel
- 🧭 **Operation** (`sensor`): follow preparation, movement, stopping and the result of your request

Reminder durations are settings, not elapsed-time counters. Viewing a stored height does not move the desk.

**Operation** returns to idle about 10 seconds after showing the result. Its `last_result` attribute keeps that result for automations. It describes the integration's request; it doesn't independently verify physical arrival.

### Controls

Use these controls from the device page, dashboard or an automation:

- 🎚️ **Target height** (`number`): choose a height with the centimeter slider
- ⏹️ **Stop** (`button`): stop the current movement
- 🔖 **Position 1–4** (`button`): move to a position saved on the panel; **Stored height 1–4** sensors only show its height

The slider uses 1 cm steps within your measured range. It updates after a move finishes; **Height** shows the changing position during travel. Wait for a move to finish or press **Stop** before choosing another target. Requests aren't queued.

Bluetooth notifications update height. The integration reads settings on connection, on demand and when an operation requires them. During a temporary disconnect, read-only sensors keep their last values with `stale: true`.

### Configuration

- 🔔 **Reminder profile** (`select`): choose Off or Profile 1/2/3, preserving the intervals
- 📏 **Preferred panel units** (`select`): choose Metric or Inch for the panel, independently of Home Assistant
- ⏱️ **Profile 1 sitting time** (`number`): optional 1–60 whole-minute input for an inactive profile, disabled by default
- ⏱️ **Profile 1 standing time** and **Profile 2–3 sitting/standing time** (`number`): optional 1–60-minute inputs, disabled by default
- ↩️ **Profile 1: use standard time** (`button`): optional, disabled by default; set only its sitting time to 55 minutes, not a factory reset
- **Refresh readings** (`button`) Read the current height without moving the desk after an idle restart.
- **Disconnect when idle** (`switch`) Release Bluetooth when stationary. Travel requires a fresh reading. If connecting takes more than nine seconds or the link drops during the wake read, one more read can run within the same 20 seconds. Movement is never replayed.
- **Bluetooth idle timeout** (`number`) 1 to 120 minutes, default 5. A longer delay lets requests reuse the link and may keep the display lit longer. On wake, the integration requests a brief active scan on all HA scanners in Auto mode. A fixed connection still uses the selected adapter.
- 🔌 **Keep connected** (`switch`): release the Bluetooth connection on purpose, then reconnect when needed

**Keep connected** is disabled by default. Enable it in the entity settings to show the switch. Turning the switch off stops automatic reconnection until you turn it on, including after a restart. During movement, it stops the desk first.

Choose **Metric** or **Inch** in **Preferred panel units**. This doesn't change units in Home Assistant. The Metric option doesn't let you choose between centimeters and millimeters.

The panel may still display the previous unit after saving. Don't move the desk just to refresh its display. [How to change panel units](docs/controls.md#choose-panel-units).

### Diagnostics

Use these entities when checking the connection or height calibration:

- 🔗 **Connection** (`binary_sensor`): whether the desk is connected and its readings are available
- 📐 **Height offset** (`sensor`): the height reference saved on the panel
- 📶 **Bluetooth signal strength** (`sensor`): the latest signal received by Home Assistant
- 🛠️ **Bluetooth backend** (`sensor`): whether the connection uses a local adapter or proxy

Signal strength and backend are optional. Enable them under **Settings → Devices & services → Entities**, showing disabled LINAK entities.

## 📋 What you need

Prepare these before installation:

- **Home Assistant 2026.11.0 or newer**
- A **DPG1C** panel within Bluetooth range
- A local Bluetooth adapter or compatible active **ESPHome Bluetooth proxy** with pairing support

## 🚀 Install and connect

1. Open **Settings → Marketplace → Add from link**, connect your GitHub account when prompted and enter `https://github.com/solarssk/ha-linak`.
2. Install **LINAK**. A first installation with this config flow does not require a restart. Updating an already loaded integration still requires one.
3. Disable any IKEA Idasen Desk integration using this same desk. Disconnect another desk app if one is connected.
4. Enable **Bluetooth pairing** on the panel.
5. Open **Settings → Devices & services → Add integration**, search for **LINAK** and choose your desk. You can also use its discovery card.
6. Follow the setup screens to name the desk, check its connection and configure the height range.

During setup or under **Configure → Bluetooth adapter**, leave **Auto** selected for Home Assistant routing or choose a specific adapter or active proxy. After idle release, Auto first tries an adapter with a saved BlueZ bond if available. Home Assistant selects the route on retry. If the selected adapter cannot reach the desk, switch back to **Auto**. When switching to an ESPHome proxy, pair the panel through that proxy. A local Bluetooth pairing does not transfer. Put the panel in pairing mode for the first connection, then verify **Refresh readings** after idle release without pressing Bluetooth again.

**Before rolling back to RC.3**, record the selected adapter name and identifier. With the desk stationary, turn off **Keep connected** and confirm the desk disconnects. If the switch is hidden, enable the entity in its settings. Leave the switch off throughout RC.3. That version selects a radio automatically and saving the travel range can erase the adapter choice. After reinstalling RC.4, verify or reselect the adapter in **Configure → Bluetooth adapter**. Only then turn **Keep connected** on and check the actual route in the Bluetooth log.

Choose **Monitoring only** in setup if you want readings without preparing movement controls. You can add the measured height range later through **Configure**.

Allow up to **60 seconds** for connection and another **10 seconds** to release a failed attempt. If setup fails, follow the displayed message and retry. [Manual installation](.github/README.md#installation).

Marketplace replaces HACS in HA 2026.11 and migrates existing installations. Add this project from its link; default-catalog acceptance and a pre-installation icon are not guaranteed. Installed views can use the bundled images. See [branding details](docs/hacs-presentation.md#name-and-catalog-icon).

**HA below 2026.11.0 is unsupported**, including manual installations. A manual or default-branch install may not enforce that minimum.

## ⚙️ Adjust the desk settings

Open **Settings → Devices & services → LINAK → Configure** to change the name shown in HA, set the measured travel range or check the height calibration.

If the panel shows the wrong height, measure from the floor to the top of the desktop. Enter that value in **Height measured with a tape**, then review and confirm the correction. Saving the correction doesn't move the desk.

Height displays use whole centimeters; calibration keeps your measurement precision. Saved-position editing is unavailable.

For reminders, use the device page's **Configuration** section:

1. Select **Off** or another profile before editing a profile's duration.
2. Enable the sitting/standing input you need in its entity settings.
3. Enter **1–60 whole minutes**. Only that duration changes; the other durations and settings are preserved.

All six inputs and the standard-time button are disabled by default for new entities. Existing names and enablement choices are preserved; read-only duration sensors stay enabled. **Profile 1: use standard time** sets only its sitting time to **55 minutes**, not a factory reset.

Reminder writes need an active client, valid readings and a stationary desk; they do not activate or move it. Profile 1/2 selection still needs hardware acceptance. Duration hardware evidence covers only 50/55 sitting minutes in inactive profile 1; other fields have simulated coverage. The input range is integration policy, not medical guidance or a firmware limit. See the [reminder procedure](docs/controls.md#edit-one-reminder-duration) for recovery and out-of-range readings.

Empty memory slots do not block setup. Unreadable memory/reminder groups can be unavailable while height still works. A timed-out group waits five minutes before retry; Position buttons need a complete valid memory read.

## 🛠️ Get help

Start with **Connection** and the error shown by Home Assistant. The reporting guide explains how to collect and redact diagnostics.

- [Configuration and first control test](docs/controls.md)
- [Troubleshooting and reporting](docs/diagnostics.md#prepare-a-bug-report)
- [Optional help drafting a report with AI](docs/diagnostics.md#prepare-a-report-with-ai)
- [Report a bug](https://github.com/solarssk/ha-linak/issues/new?template=bug.yml)

## 📚 Technical documentation

For testing another model or contributing to the integration:

- [Documentation index](docs/README.md)
- [Device families and tester guide](docs/device-support.md)
- [Hardware test coverage and known limits](docs/hardware-results.md)
- [Changelog](CHANGELOG.md) · [Roadmap](docs/roadmap.md) · [Contributing](CONTRIBUTING.md)

Independent community project, not affiliated with LINAK or IKEA. Code is MIT licensed; LINAK artwork belongs to its owner. [Branding and sources](docs/branding.md).
