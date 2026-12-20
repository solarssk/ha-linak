# Changelog

## Unreleased

## 0.2.2

### ⚠️ Before you update

- Restart Home Assistant after updating. Keep your existing desk entry and Bluetooth pairing.

### 🔧 Improvements

- Space out saved-position reads after repeated timeouts to reduce Bluetooth interruptions. The wait starts at five minutes and grows to 30 minutes until a complete read succeeds.
- Include control writes, raw position and speed readings, and time without progress in movement debug logs.

### 🐛 Fixes

- Retry an ESPHome pairing timeout once during idle wake, within the original 20-second deadline. An authentication rejection or unconfirmed disconnect ends the request.

### 📌 Known limitations

- Supervise desk movement. The reported [DPG1C02 movement failure](https://github.com/solarssk/ha-linak/issues/101) remains under investigation. A completed Bluetooth write does not confirm physical movement.

## 0.2.1

### ⚠️ Before you update

- Restart Home Assistant after updating. Keep your existing desk entry and Bluetooth pairing.

### 🐛 Fixes

- Close a dropped Bluetooth client once, even when the adapter reports the loss twice or Home Assistant reconnects during cleanup.
- Respect a manual disconnect while Home Assistant waits for the previous Bluetooth session to close.

### 📌 Known limitations

- Supervise desk movement. The cleanup fix was tested with simulated Bluetooth clients. See the [hardware results](docs/hardware-results.md) for the limits of physical testing.

## 0.2.0

Add the LINAK Desk card from the dashboard picker, choose a Bluetooth adapter and decide when the desk should disconnect. This release packages the same integration code as 0.2.0-rc.10.

### ⚠️ Before you update

- Restart Home Assistant after installing the update. Keep the existing desk entry, pairing and measured height limits.
- Leave routing on **Auto** to let Home Assistant select an adapter. If you switch to an ESPHome proxy, pair through that proxy. A local bond does not transfer.

### ✨ New

- Configure saved positions, the height slider and optional wake on view in the English or Polish card editor.
- Enable **Disconnect when idle** to release Bluetooth after 1 to 120 minutes. The default interval is five minutes.
- Check **Connection** for the last wake result and elapsed time. After an idle restart, use **Refresh readings** to check the height without moving the desk.

### 🔧 Improvements

- Keep last known readings visible with `stale: true` while disconnected. A height or preset request checks fresh readings before travel.
- Retry eligible connection or read failures once within the 20-second wake deadline. Stop cancels a pending wake. Reconnection never replays a movement command.

### 🐛 Fixes

- Keep a working session when Bluetooth advertisements disappear. Retry unexpected disconnections even without a new advertisement.
- Preserve the previous readings if the wake identity check fails. Confirm travel decisions with direct position reads.

### 📌 Known limitations

- Local adjustments remain invisible until the next successful read. A fixed adapter cannot fall back to another radio.
- Supervise travel. Short preset tests on one DPG1C do not establish overnight reliability, full-range accuracy or physical stopping distance. See [hardware evidence](docs/hardware-results.md#pairing-and-idle-wake-through-a-fixed-proxy).

## 0.2.0-rc.10

A single height or preset request can recover from a stalled Bluetooth read before the desk moves. The integration never retries a movement command.

### 🐛 Fixes

- Keep the previous readings until the wake identity check and final height read succeed.
- Check the client identity during wake and retry a stalled initial read once within the existing 20-second deadline.
- Show a sleep icon for Disconnect when idle.

## 0.2.0-rc.9

You can now add the LINAK Desk card from the dashboard picker. The integration also retries stalled connections sooner when you select an ESPHome proxy.

### ✨ New

- Choose a desk, name saved positions and configure the height slider in the English or Polish visual editor.
- Enable wake on view if you want the card to read the height when opened. New cards leave this off by default.

### 🔧 Improvements

- Keep status updates in the header and show the last known height while the desk sleeps.
- Show a wake in progress across views and keep preview controls inactive.
- Fit controls to narrow columns and respect reduced motion when highlighting a pressed position.
- Connect directly through a known, manually selected ESPHome proxy and retry within the existing wake deadline.

## 0.2.0-rc.8

- Explain separate ESPHome proxy pairing during setup and adapter changes.
- Recheck a nonzero speed reading after successful target or memory travel.
- In Auto mode, alternate between a bonded adapter and Home Assistant selection during background recovery.

## 0.2.0-rc.7

- Prefer a bonded Bluetooth adapter for the first idle wake attempt in Auto mode.

## 0.2.0-rc.6

- Retry a timed-out Bluetooth connection once during idle wake, within the existing 20-second deadline.

## 0.2.0-rc.5

You can choose how long each desk stays connected between requests and see how much time a wake takes.

### ⚠️ Before you update

- Restart Home Assistant after installation. The existing idle switch is now called **Disconnect when idle**. Its unique ID and your on/off setting stay the same.

### 🔧 Improvements

- Request a short active scan on HA scanners in Auto mode when waking a disconnected desk. Fixed adapter choices still apply to the connection.
- Set **Bluetooth idle timeout** per desk from 1 to 120 minutes. The default stays at five minutes. Longer sessions avoid repeated connection delays between requests and may keep the display on longer.
- Check **Connection** for the most recent wake result and elapsed time, including the Bluetooth connection phase when available.

### 📌 Known limitations

- Active scanning can help discover a sleeping panel, but a cold connection can still approach the 20-second wake deadline. A longer idle timeout helps only while the link stays open.

## 0.2.0-rc.4

You can choose which Bluetooth adapter connects to each desk. If the connection drops while reading a sleeping desk, LINAK can retry the read before starting travel.

### ⚠️ Before you update

- Restart Home Assistant after installation. Existing desks keep automatic routing unless you select a specific adapter. Changing radios may require pairing again.
- Before rolling back to RC.3, record the fixed adapter, turn off **Keep connected** and confirm disconnection. RC.3 ignores the selection and saving a travel range can erase it. Stay disconnected until you reinstall RC.4 and verify the adapter. See the [rollback steps](docs/onboarding.md#rolling-back-a-fixed-adapter-to-rc3).

### ✨ New

- Choose a local Bluetooth adapter or active proxy during setup or in **Configure → Bluetooth adapter**. Return to **Auto** to let Home Assistant choose again.

### 🐛 Fixes

- Retry a lost Bluetooth link once during the wake read, within the original 20-second limit. Stop cancels pending travel. The integration checks the height reference and saved positions again before a preset move and never replays movement.

### 📌 Known limitations

- A fixed adapter disables fallback. If it cannot reach the desk or has no free slot, select another adapter or return to **Auto**.
- A sleeping panel can still take several seconds to connect or time out. Receiving advertisements through a proxy does not guarantee a connection.

## 0.2.0-rc.3

Desks using idle disconnect can now restart offline and show their last stationary readings without opening Bluetooth.

### ⚠️ Before you update

- Restart Home Assistant after installation. If you previously turned off **Keep connected**, turn it on first to reconnect. Press **Refresh readings** once to seed the local snapshot if no readings are available.

### 🔧 Improvements

- Restore height, offset, valid stored positions and reminder readings with `stale: true`. Show the measurement timestamp and compare height on reconnection.
- Refresh without travel or request a target or preset with fresh validation. An unsuccessful idle wake waits for another request.

### 📌 Known limitations

- Local adjustments while disconnected are only observable on a successful read. The time of an adjustment and intermediate heights are unknown.

## 0.2.0-rc.2

The integration can release Bluetooth between requests while keeping the last readings visible.

### ⚠️ Before you update

- Restart Home Assistant after installation. Enable **Disconnect after 5 minutes idle** to opt in.

### 🔧 Improvements

- Target and memory commands can wait up to 20 seconds for fresh readings. Stop cancels a pending command during reconnection. Failed commands are never replayed.
- If the last sample still shows movement after idle time, the integration checks speed again before disconnecting.

### 📌 Known limitations

- During idle release, readings have `stale: true` and local adjustments remain invisible until reconnection. Test under supervision. Panel sleep and physical stopping behavior depend on hardware.

## 0.2.0-rc.1

This release candidate improves automatic Bluetooth recovery and keeps the last measured values visible while the desk is offline.

### ⚠️ Before you update

- Restart Home Assistant after installation. Keep your existing pairing, configuration entry and measured height limits.
- Check the connection sensor and the `stale` attribute before relying on a reading. Controls require a fresh connection. Reconnecting never replays movement.

### 🔧 Improvements

- Load registered desks before Bluetooth connects. Keep the last known model and firmware and mark cached height, offset, stored positions and reminder readings as stale during an outage.
- Use notifications instead of periodic reads on healthy links. Diagnostics show recovery attempts, consecutive failures and the time until the next retry.
- On recognized DPG panels using local BlueZ, request a four-second supervision timeout to tolerate brief radio gaps. Persistent link loss can take longer to detect.

### 🐛 Fixes

- Retry even when Home Assistant delivers no new advertisement. Startup and sustained failures use delays of 30, 60, 120 and then 300 seconds. A new advertisement can bring a retry forward.
- After unexpected local BlueZ loss, wait one second for advertising to resume. After link loss, limit the first connection phase to 20 seconds and retry once after one second if recovery fails.
- Recover from invalid height notifications with a read-only refresh. Allow immediate recovery after a queued attempt is cancelled.
- Remove use of the deprecated Home Assistant `UNDEFINED` alias.

### 📌 Known limitations

- Recovery time depends on the panel, adapter and radio conditions. Reliable wake after prolonged sleep, power-loss recovery and proxy failover remain unverified across hardware.
- A successful Stop response cannot confirm physical braking distance. See the [hardware acceptance matrix](docs/hardware-results.md#hardware-acceptance-matrix).

## 0.2.0-beta.1

This prerelease improves Bluetooth session retention and read-only reconnect recovery. It is intended for supervised testing before 0.2.0.

### ⚠️ Before you update

- This is a beta, not the stable 0.2.0 release. Restart Home Assistant after installing it. No movement or panel-setting write is replayed after restart.
- Automatic recovery after a power loss remains unverified. Keep existing pairing and measured travel bounds; do not delete/re-add the desk or reset the panel as part of the update.

### 🐛 Fixes

- Keep a healthy Bluetooth session when the desk disappears from Home Assistant's discovery cache. Reads still validate the live connection; missing advertisements alone no longer disconnect it.
- Run a read-only refresh after an unexpected Bluetooth disconnect instead of waiting for the next poll. Recovery waits for control cleanup and remains owned until its read finishes, including after rapid repeated drops, so release and unload can stop it; it never resumes movement. These lifecycle fixes do not establish recovery after a power loss on physical hardware.

### 📌 Known limitations

- Connection establishment timeouts and ESPHome GATT error 133 observed on one DPG1C are not established as fixed by this beta. Software tests cover the lifecycle changes; physical reconnect and startup-order acceptance remain pending. See [connection evidence](docs/hardware-results.md#local-and-proxy-connection-establishment).

## 0.1.1

LINAK 0.1.1 shows desk faults and panel movements in Home Assistant and keeps the Bluetooth link when the desk reverses on its own.

### ⚠️ Before you update

- Restart Home Assistant after updating an already loaded integration. The desk reconnects with fresh reads and no movement is replayed.
- The Operation sensor now also changes state for movements started on the desk panel, not only for requests from Home Assistant. Automations that trigger on `moving`, `completed` or `failed` can now fire for panel movements and desk faults. Check the new `source` attribute (`home_assistant` or `panel`) to tell them apart.

### ✨ New

- Movements started on the desk panel appear in the Operation sensor with `source: panel` and no requested height. They end as `completed` after about one second without movement.
- When the desk reports a fault on its error characteristic, Operation shows `failed` with reason `desk_error` and the raw frame in `error_code`. On the tested DPG1C the frame `01 00 5d` appeared with the panel code E54 when the desk stopped against an obstruction, and the desk then backed away by itself. The frame is not decoded or named a collision; [see the observed pairing](docs/hardware-results.md#desk-error-frames).

### 🔧 Improvements

- A movement requested from Home Assistant that the desk reverses on its own, for example with its own collision protection, now returns an error that names a possible obstruction and points you to the panel display. The generic failure text stays for other failures.
- The desk's own retreat after a fault no longer replaces the reported fault in the Operation sensor, and the next panel movement is followed once the desk has stopped.
- Explain an unreachable desk in the log with Home Assistant's own Bluetooth reachability diagnostics, once per outage, and in the setup retry message. It names causes such as a scanner that cannot connect or a proxy without free connection slots.

### 🐛 Fixes

- Keep the Bluetooth link after a requested movement ends with `reverse_motion` and the final Stop was delivered. Before, the integration closed the session and reconnected.
- Do not report a failure when the Bluetooth link drops during a movement that was only observed from the desk panel. A requested movement still fails with `link_lost`.
- Close the Bluetooth client the desk dropped, so its private D-Bus connection and notification registrations no longer pile up until Home Assistant restarts.

### 📌 Known limitations

- Panel movements are inferred from height feedback. Stopping and then moving the other way counts as a new movement, so a reversal that comes with a stop is reported only through the desk's error frame. The meaning of other error frames is not established.
- Evidence covers one DPG1C and one displayed code (E54). In the author's setup connecting to the desk after a Home Assistant restart took from about a minute to more than ten minutes, with a signal of about -70 dBm, and the link dropped more often through a local BlueZ adapter than through an ESPHome proxy. This release adds log diagnostics but does not change it. An ESPHome Bluetooth proxy close to the desk is the best-supported remedy, and Shelly gateways cannot carry a connection. See the [0.1.0 limitations](#010) for startup, recovery and hardware acceptance.

## 0.1.0

LINAK brings DPG1C desk readings, centimeter controls and selected panel settings directly into Home Assistant over Bluetooth. No phone app or separate bridge is needed.

### ⚠️ Before you update

- Use **Home Assistant 2026.11.0 or newer**. Add this repository through **Settings → Marketplace → Add from link**. HA migrates existing HACS installations; restart HA after updating an already loaded integration.
- Enter your measured minimum and maximum desktop heights before using target or saved-position travel. Favorites are not physical limits. Stop does not require configured bounds.
- Disable an IKEA Idasen Desk entry for the same desk and disconnect competing desk apps. Keep existing pairing, entity IDs and custom names when updating a development installation.
- Initial control tests require someone at the desk and physical stopping access. Bluetooth loss can prevent remote Stop; unattended movement is not validated.

### ✨ New

- Read desktop height, available saved heights, the active reminder profile and sitting/standing durations. Check connection state and optional Bluetooth diagnostics.
- Move with a **Target height** slider in 1 cm steps, **Position 1–4** buttons and **Stop** within your measured range. Stored height sensors only show saved heights; Operation shows the request's phase and result, not independent proof of physical arrival.
- Choose monitoring-only setup or prepare controls through guided configuration. Check and correct the measured height reference without moving the desk.
- Select Off or a reminder profile, edit an inactive profile's sitting/standing durations in 1–60 whole minutes, or explicitly set profile 1 sitting time to 55 minutes. All six duration inputs and the standard-time button are disabled by default for new entities; enable only those you need. Existing registry choices are preserved.
- Choose the stored Metric/Inch panel preference independently of Home Assistant's centimeter readings.
- Optionally enable **Keep connected** to deliberately release the link and suspend polling until connection is requested again. Connection intent survives restart; reconnection uses fresh reads and never replays a movement.
- Use English or Polish setup and entity labels. Administrators can explicitly request a read-only protocol inventory on an existing ready connection; review raw research responses privately before sharing.

### 🔒 Security

- The integration ZIP attached to a GitHub Release includes a SHA-256 checksum and a Sigstore-backed build attestation. Verify both before installing; GitHub-generated source archives are not covered. See the [release artifact verification guide](docs/release-integrity.md).

### 📌 Known limitations

- Hardware evidence covers one DPG1C, not every function or firmware. Other panel variants, fresh unbonded onboarding and proxy-only/mixed-backend control acceptance remain unverified. Default-catalog acceptance is not claimed.
- Bluetooth startup and recovery can be slow or fail, including after enabling Keep connected. Long-term reliability, complete travel, measured Stop accuracy and repeatable physical-panel handback remain unverified.
- Reminder profiles and durations have only partial hardware coverage. The 1–60-minute input range is product policy, not medical guidance or a firmware limit. Saved-position editing is unavailable.
- Metric cannot distinguish physical CM from MM. Immediate OLED unit redraw, sleep behavior and power-cycle persistence remain unverified. See the [hardware evidence](docs/hardware-results.md) and [remaining acceptance gates](docs/roadmap.md#evidence-and-release-gates).
