# How the integration manages desk state and control

LINAK is a native Home Assistant integration for HA 2026.11.0 or newer, installed through the built-in Marketplace or copied manually. Home Assistant owns discovery and automatic adapter selection. One coordinator and one BLE client own each configured desk. The initial hardware target is DPG1C, not every LINAK actuator or product family.

## Dashboard card

When the frontend is loaded, domain setup serves a single JavaScript file and registers its content-versioned URL with Home Assistant. Desk reloads do not add resources or edit dashboards. The editor uses Home Assistant’s ha-form selectors and groups entities by device and translation key. Existing cards keep their explicit entity mappings. New cards leave wake on view off by default. Below 380 CSS pixels the card places the height above the controls and hides the illustration. Connection updates and errors share a fixed-height header. The connection sensor’s waking attribute keeps the card in the connecting state when another view has already requested a read. A single CSS animation acknowledges a position request without delaying the service call. Reduced motion keeps the highlight only.

## Component boundaries

An entity requests an operation through the coordinator. It never creates a Bluetooth connection itself.

```mermaid
flowchart TD
    accTitle: Integration component boundaries
    accDescr: HA entities share one coordinator and BLE client; protocol parsing and movement remain separate.
    UI[HA entities and configuration] --> Coordinator[LinakCoordinator]
    Coordinator --> Client[DeskClient]
    Client --> Protocol[Pure frame decoders]
    Client --> Motion[MotionController]
    Client --> Connector[HA Bluetooth and bleak-retry-connector]
    Motion --> Link[Existing BLE session]
    Connector --> Link
    Link --> Panel[DPG1C panel]
    Panel --> Feedback[Position notifications]
    Feedback --> Client
    Client --> Coordinator
```

| Component | Responsibility | Boundary |
| --- | --- | --- |
| `config_flow.py` | Discovery, setup, explicit preparation and configuration | No movement during setup; HA naming does not rename the panel |
| `setup_session.py` | One-time transfer from setup to runtime | Transfer stays in memory and expires if unconsumed |
| `coordinator.py` | Shared state, availability, refresh and HA action errors | Uses the existing client; does not resume old targets |
| `client.py` | Connection, pairing, subscriptions, serialized queries and exclusive operations | Discards ambiguous sessions rather than assigning uncertain replies |
| `protocol.py` | Frame validation and decoding | No Bluetooth I/O or setting policy |
| `calibration.py` | Measurement proposal and offset encoding | No transport or unrestricted setting-write API |
| `motion.py` | Target loop, feedback guards and Stop cleanup | Uses an already connected, exclusively owned session |
| Entity platforms | HA values, units, categories and actions | Publish measured feedback, not an assumed target result |
| `services.py` | Explicit administrator-only response action for fixed protocol research reads | Uses the existing client/query lock; no arbitrary commands, reconnect, activation, setting write or movement |

## Entity contract

Centimeters are the primary height interface. A `number` entity supports that interface without a percentage-based cover or a custom frontend card.

| HA surface | Data or action | Category |
| --- | --- | --- |
| Height sensor | Current position plus panel offset | Ordinary sensor |
| Stored-height sensors | Saved mechanism positions plus current offset | Ordinary sensors |
| Active profile and profile-duration sensors | Reminder configuration read from the panel | Ordinary sensors |
| Reminder profile select | Explicit Off/Profile 1/2/3 assignment; preserves intervals and other flags | Configuration control |
| Stored panel unit preference select | Explicit Metric/Inch flag assignment; not CM/MM discrimination or current OLED text | Configuration control |
| Profile 1 sitting time number | Typed whole-minute input, 1–60; actual state is never clipped to input bounds | Configuration control, disabled by default |
| Profile 1 standing and profiles 2–3 sitting/standing numbers | Same single-field input and availability; existing readings are not normalized | Configuration controls, disabled by default |
| Profile 1 standard-time button | Explicitly assign 55 minutes through the same interval setter; not a factory reset | Configuration control, disabled by default |
| Target height number | Whole-centimeter target within measured bounds; state follows actual feedback | Control |
| Stored-position buttons | Freshly read slot passed to the common movement controller | Controls |
| Stop button | Interrupt an active operation or send Stop while idle | Control |
| Operation sensor | Phase of the explicit request, or of a movement observed from the desk panel (`source: panel`); a settled result returns to idle after a pause and stays in the last-result attributes; never a measurement | Ordinary sensor, available without a Bluetooth link |
| Keep connected switch | The owner's intent to hold the Bluetooth link, persisted on the config entry; not the observed link | Configuration control, disabled by default, available without a Bluetooth link |
| Offset sensor | Technical reference used in height conversion | Diagnostic |
| Connection binary sensor | Current client readiness | Diagnostic, enabled by default |
| Signal strength and backend sensors | Advertisement RSSI and active backend category | Diagnostic, disabled by default |

Raw position, offset and stored positions retain their precision. Height-related sensor states and new history records use whole centimeters. Slider bounds round inward: `ceil(minimum)` and `floor(maximum)`. The slider uses 1 cm targets; stored-position buttons retain exact stored positions. Presentation rounding cannot expand the command range.

Device identity uses the `ha_linak` domain and Bluetooth address. Existing entity unique IDs remain stable. HA names and `name_by_user` belong to HA registries; they are separate from the advertised/GAP name. When the desk has not reported its model or firmware, entity setup omits those fields so the device registry retains the last reported values. Downloaded diagnostics omit those identifiers.

## State and freshness

Live height requires a validated connection and reference. Optional memories and reminders have independent response-validity metadata during setup and runtime. Calibration verifies required capabilities, reference and position without querying optional settings, and invalidates optional groups after a reference/capability change until their next successful read.

| State | Source | On disconnect | Persistence |
| --- | --- | --- | --- |
| Position and speed word | Height reads and notifications | Height retains the last valid measurement with `stale: true` during unexpected link loss. Controls still require a live link. | Idle mode persists stationary readings per entry. No target or motion replay. |
| Offset | Required serialized reference read | Last read value stays visible with `stale: true` | Controls validate a fresh reference on the live session |
| Memories and reminders | Serialized optional groups with validity and last-success age | Sensors for groups still valid at disconnect retain their last values with `stale: true`; writes require a live link | Idle mode persists valid readings per entry |
| Measured command bounds | HA options | Retained for later validation | Stored in the config entry; do not program firmware limits |
| Explicit HA name | HA entry and device registry | Retained | Stored independently of discovery metadata |
| RSSI | HA connectable advertisement cache | Can remain available independently of the session | No extra GATT request |

Config-entry setup defers radio work until HA reaches running, using HA's started-event retry. An already registered desk loads its platforms disconnected and starts one owned refresh in the background. Later attempts can follow a Bluetooth advertisement or an explicit refresh. An unregistered desk or a wizard handoff still validates its first read during setup, with the 60-second budget plus bounded cleanup.

During an established session, valid height notifications update position without issuing GATT reads. An invalid height notification marks the last reading stale and requests one read-only refresh on the existing session. Setup, reconnect and explicit Home Assistant entity refreshes also read the capabilities, reference, position, memories and reminders. Timed-out optional groups keep their retry deadlines across requests and reconnects. Movement still reads its conversion reference and selected memory under exclusive ownership.

| Freshness term | Meaning in this integration | HA behavior |
| --- | --- | --- |
| Not read | No validated value in this process/session | Unknown data is never substituted with zero |
| Valid live height | Position from this ready session plus its validated reference | Notifications publish height against the validated session reference |
| Valid last-read setting | A successfully decoded group in this ready session | Displayed until a requested refresh, reference change or disconnect; age is time since the group read, not since any notification |
| Invalid group | A matching reply failed decoding, an optional query timed out or calibration invalidated cached settings | That group's entities are unavailable; another group's valid read can remain available |
| Lost or ambiguous session | Disconnect, timeout, invalid reference or other transport failure | Read-only desk sensors preserve their last values with `stale: true`; controls require a valid session |

A memory timeout blocks another optional memory read for 5, 10, 20 and then 30 minutes on successive failures. A complete valid memory read resets the delay. Reminder timeouts keep a separate five-minute delay. Expiry does not schedule a refresh. An explicit refresh yields while control owns the client. The number entity holds its last settled height during travel while the measurement sensor stays live. All timeouts invalidate the transport generation. An optional-query timeout can recover within the same 60-second refresh deadline by reconnecting with that group excluded, with at most two extra connections. Required-data, barrier, authentication, link and recovery failures still fail the refresh.

## Operation ownership

Registered desks in idle mode restore a local snapshot without a Bluetooth lookup. The snapshot contains the address, UTC measurement time, position, offset and valid memory and reminder values. A missing or invalid snapshot leaves readings unavailable until a read. No saved state authorizes a write.

In Auto mode, background recovery starts with a bonded adapter when available. After a failure it alternates between Home Assistant selection and the bonded adapter. Manual selection stays fixed.

Optional idle release keeps the owner intent on. After the configured idle interval (1 to 120 minutes, default 5) a stationary session with no pending work releases Bluetooth. The coordinator suppresses background recovery and preserves cached readings until a target, a preset or a request for continuous connectivity arrives. A travel request has a 20-second deadline to refresh the session. A manually selected ESPHome scanner with a known desk path starts connecting directly. Other routes request an eight-second active scan from HA on explicit idle wake. This shared window covers all Auto scanners and may outlive the initiating request. Give the scheduler up to 200 ms to start before reserving a connection slot. Both scan startup and the read fit inside the same wake budget. The scan has no movement callback and does not change the fixed route. Discovery and connection latency still depend on radio reception. On the first idle wake attempt in Auto mode, prefer a scanner reporting a BlueZ bond for the desk. A retry returns to Home Assistant route selection. Manual routes stay fixed. The first transport acquisition has a 6.5-second limit on the direct ESPHome path and a nine-second limit otherwise. The connection sensor reports the first budget in `last_wake_first_budget_seconds` and the time before an actual retry in `last_wake_retry_after_seconds`. The first refresh has a ten-second budget including acquisition, subscription and initial reads. If acquisition, ESPHome pairing or a read times out, or the transport reports a lost link, the coordinator can refresh once more within the original deadline. It checks the original offset and, for presets, the original memories before dispatch. After an ESPHome pairing timeout, retry only if disconnect succeeded and the client reports a closed link. Authentication errors and expired deadlines do not trigger this retry. Stop invalidates the pending request. After a failed idle wake the integration waits for another explicit request. Explicit owner release still takes precedence.

One desk must have one active owner of its BLE connection. The [cross-integration check](onboarding.md#one-integration-per-desk) rejects known enabled IKEA entries for the same address before new LINAK I/O. Idle refresh releases our connection on conflict; Stop and cleanup retain their existing ownership rules. This registry check is not a system-wide Bluetooth mutex. The client reserves a foreground operation before awaiting I/O and uses one query lock to serialize its exchanges.

| Operation | Shared lock/ownership | Possible panel side effects |
| --- | --- | --- |
| Discovery or ordinary refresh | Serialized reads | GATT writes carrying read requests only |
| Confirmed setup preparation | Foreground preparation | Verified activation of the existing client when inactive |
| Confirmed height calibration | Calibration reservation and query lock | Verified activation and one offset correction |
| Explicit target or stored-position drive | Movement reservation and query lock | Verified client activation if needed, then wake/target/Stop |
| Stop | Separate shared Stop task; preempts motion | Control Stop and reference release when idle; no activation or height target |
| Explicit reminder selection, interval edit or stored unit preference | Shared foreground reservation and query lock; valid reminder group and active client required; a changed interval requires the edited profile to be inactive | One masked setting with ACK/barrier/readback; no activation, wake, motion or replay |
| Explicit protocol inventory | Existing client/query lock; already ready session only | Fixed GATT reads or a single product-info query behind a capabilities barrier, never setting or motion writes |
| Unload/shutdown | Waits for owned cleanup | Attempts final Stop and releases the link |

A second target or calibration cannot compete with an active operation. Cancellation and unload wait for bounded cleanup. A session failure never queues a target for later reconnect. See the [movement reference](movement.md) for the controller and the [settings reference](settings-reference.md#height-calibration-contract) for calibration.

## Connection and recovery

The [connection lifecycle](onboarding.md) defines authentication, setup transfer and retry. HA supplies current connectable device metadata. Auto delegates routing to HA. A fixed choice stores the scanner source in the entry options and restricts backend allocation to that source for this desk. It leaves other devices and existing bonds alone.

Fixed routing uses two private habluetooth client hooks in `adapter.py`. The client checks for both before connecting. Missing hooks, missing reception and exhausted slots fail the request without selecting another radio. Verify both hooks and actual routing when upgrading HA.

After an unexpected local BlueZ drop, allow one second for connectable advertising to resume before opening a new link. Five seconds after a recognized DPG session becomes ready, the integration asks the local BlueZ backend for a 60 ms connection interval, zero peripheral latency and a four-second supervision timeout. This can prevent brief radio gaps from ending a session, but may delay detection of a persistent loss. This optional request skips busy controls and proxies. It does not change application Stop deadlines or write a panel setting.

A backend disconnect cancels pending I/O and starts one bounded close for the dropped client. Duplicate notifications reuse the original loss state. Reconnect and release wait for that close before proceeding. For a loaded entry that still wants a connection, the coordinator runs one read-only recovery refresh. It waits for foreground control cleanup, coalesces repeated disconnect notifications and awaits HA's serialized `async_refresh()` until the read finishes. It does not use `async_request_refresh()` for recovery because that method may return after queuing a delayed refresh during HA's debounce cooldown. The owned recovery task must still exist when unload needs to cancel and drain connector work. After unexpected link loss, limit the first transport acquisition to 20 seconds within the 60-second refresh. Pairing and reads keep their existing deadlines. If recovery fails, retry once after one second with the normal budget, allowing HA to reassess all paths. Cleanup can extend elapsed time. At startup and after later failures, one owned timer requests another read-only attempt after 30, 60, 120 and then 300 seconds, capped at five minutes between attempts. A connectable advertisement can accelerate recovery under the existing throttle; an explicit refresh remains available. A successful session resets the backoff and cancels the timer. Healthy connected sessions receive no periodic GATT reads. Diagnostics expose background attempt and consecutive-failure counts and the remaining retry delay. A timer guarantees another attempt, not a radio connection: the panel must still accept GATT connections. Release, unload and shutdown suppress pending recovery. Ambiguous query failures still invalidate the session because some DPG replies do not identify their request. Reconnection never resumes movement; a later explicit control request must validate its own readiness and bounds.

Discovery metadata is required when establishing a new link. A ready connected client keeps reading on its existing transport even if HA no longer has an advertisement record. Those reads must still succeed; missing discovery alone neither proves a dead session nor justifies disconnecting it. No cached reading substitutes for a failed live read.

### Deliberate connection ownership

The **Keep connected** switch holds the owner's intent. It is kept apart from the observed link that the Connection sensor reports.

- The intent is stored as `keep_connected` in the config entry data. It defaults to on when the key is absent and survives a restart.
- Options flows replace only the options, so they cannot reset it. Changing it does not reload the entry.
- The switch is a configuration entity that is disabled by default, so the owner enables it on purpose.
- The stored intent applies whether or not the entity is enabled. Disabling the entity while the desk is released does not reconnect it. The owner turns it on again after re-enabling the entity.

| State | Intent | Radio activity | Readings |
| --- | --- | --- | --- |
| Connected | On | Notifications and requested reads | Live |
| Recovering | On | One refresh after an unexpected drop, then backoff, advertisement-triggered or requested refreshes | Last measured height marked stale |
| Released | Off | None: no device lookup or connection | Unavailable; the cached values are not shown as live |

```mermaid
stateDiagram-v2
    accTitle: Connection ownership
    accDescr: Turning the switch off stops any movement, drops the link and suppresses all radio activity until it is turned on and a fresh read succeeds.
    [*] --> Connected: intent on, first read succeeds
    [*] --> Released: intent off at startup
    Connected --> Recovering: link lost
    Recovering --> Connected: refresh succeeds
    Connected --> Released: switch off
    Recovering --> Released: switch off
    Released --> Connected: switch on, read succeeds
    Released --> Recovering: switch on, read fails
```

**Turning it off**

- The intent is saved first, so a restart or a refresh already in flight sees the latest choice.
- Any active movement is stopped through the normal bounded Stop. Then the link is dropped and the readings become unavailable, even when dropping the link itself fails.
- A Stop that cannot be confirmed is reported as a failed Stop. The link stays released and the intent stays off.
- A refresh already in flight is not cancelled. It finishes, is discarded because the intent changed, and the link is dropped again instead of publishing the result.

**While released**

- The client refuses to connect, so only an explicit turn-on can reconnect it.

**Turning it on**

- The client resumes and performs one normal connection and read, with the same bounded timeout.
- Every group is read afresh, because the earlier link loss invalidated them.
- It never sends a target, calibrates or activates a client.
- On failure the intent stays on, the action reports `connection_failed` and a retry timer or later connectable advertisement can trigger another attempt.

**Overlapping requests**

- Actions are serialized and the newest request wins. An earlier request that a later one superseded does nothing.
- A turn-off waits behind a running turn-on refresh, at most the 60-second refresh budget. Its intent is saved immediately and that refresh is discarded.

**Startup and scope**

- A persisted release starts without waiting for the desk or for Home Assistant's Bluetooth discovery.
- It loads the entities this entry registered earlier as unavailable, releases any link still held by the setup wizard, and adds stored-position entities that the first connection reveals.
- The IKEA conflict check is independent: it still releases only LINAK's own link and never changes another entry.
- A released desk is not evidence of panel sleep or OLED behavior. That needs a separate supervised observation.

## Supported environment and evidence

Automated tests run against HA 2026.11.0 with simulated Bluetooth. The [hardware evidence](hardware-results.md) covers one DPG1C on macOS and a Raspberry Pi 4B. Complete target arrival, physical Stop accuracy, fresh unbonded onboarding and mixed-adapter stability remain open validation work. No Home Assistant quality-scale award or HACS default-catalog acceptance is claimed.

## Proposed state and library contracts

This section defines the intended refactoring boundary, not implemented state fields or a published library API. The [delivery plan](roadmap.md#delivery-order) sequences migration and acceptance tests. Keep runtime fixes small while the contract is established.

| Model | Required information | Trust boundary |
| --- | --- | --- |
| Telemetry sample | Raw position, speed word, observation time and connection generation | A sample from a closed generation cannot become current after reconnect |
| Configuration snapshot | Reference, memories, reminders, per-group read time and validity | Last-read configuration is not permission to move; unknown/unsupported differs from a failed read |
| Connection state | Disconnected, connecting, authenticating, ready, recovering or deliberately suspended | Suspension must not trigger a background reconnect; readiness is not a movement result |
| Operation result | Operation identifier, kind, requested goal, phase, start/end time and typed outcome/reason | Reject competing goals without queueing; successful explicit Stop is interrupted rather than failed. The operation sensor implements the phase, requested goal, outcome and reason; the identifier, kind and timestamps remain proposed |
| Device capabilities | Protocol flags, implemented operations and evidence-supported model/firmware scope | An advertised bit does not establish a working setter or compatibility with another family |

A settings snapshot may be displayed as last-read data only with explicit freshness semantics. Fresh height needs a valid sample and reference for the current connection. An offset change invalidates derived height and configured control assumptions until reconciled; it must not silently reinterpret old measurements. Reconnect can recover telemetry before optional settings, but cannot authorize target travel from an uncertain reference or memory response.

```mermaid
flowchart TD
    accTitle: Proposed library and HA ownership boundary
    accDescr: HA owns discovery and entities while one injected library session owns protocol and movement.
    HA[HA discovery and adapter selection] --> Session[One injected BLE session]
    Session --> Protocol[Protocol and response correlation]
    Protocol --> State[Telemetry and settings models]
    Protocol --> Motion[Exclusive bounded movement]
    State --> Adapter[HA coordinator and entities]
    Motion --> Result[Typed operation result]
    Result --> Adapter
```

| Responsibility | Future library | HA integration |
| --- | --- | --- |
| Transport | Accept injected BLE device/connector and callbacks; own one session | Resolve HA Bluetooth candidates and connection policy; do not add a second reconnect manager |
| Protocol | Validate/decode frames, correlate requests, invalidate ambiguous generations | Translate supported data and errors into HA concepts |
| Movement | Bound targets and I/O, prioritize Stop, retain cleanup ownership | Accept explicit actions and provide translated busy/error messages |
| Settings | Separate pure preview from explicit acknowledged writes/readback | Present confirmation and persist host preferences |
| Lifetime | Explicit async connect/close, removable subscriptions and bounded cancellation | Config-entry startup/retry, unload and registry lifecycle |
| Diagnostics | Typed reasons, durations and counts with no raw private identifiers by default | HA diagnostics/redaction, repairs and diagnostic entities |
| Capabilities | Describe known protocol support without assuming every model works | Create only supported entities and preserve existing entity identity |

Start with the existing protocol/calibration models and narrow transport interfaces. Library modules must not import HA, and entities must not parse wire packets. Use typed immutable snapshots/events at the boundary rather than exporting the client's mutable state or backend exceptions as a public API. Select public method and package names in the extraction design; this table is not a promise that a `python-linak` package already exists.

Before changing the import path, run the same synthetic frame, duplicate-response, cancellation, Stop, bounds and redaction cases against the candidate library and HA adapter. The duplicate-response baseline is `tests/test_protocol_replay.py`. Keep packet-order or polling-policy changes in separate reviewed patches. Validate dependency license compatibility, source distribution, tagged version and public build/publish provenance before publishing or adding a package dependency. The [HA library requirements](https://contributors.home-assistant.io/core/integrations/api-library/) own those external acceptance rules.

## Device family boundary

The integration is named LINAK, with DPG desks as the first implemented protocol profile. The [device support reference](device-support.md) defines identity, matching, compatibility evidence and the tester path. `device_profile.py` owns pure family classification without HA or radio operations. The BLE client reads advertised standard identity fields once per session, rejects identified unsupported families before DPG commands and keeps capability responses separate from physical validation. HA entities consume recognized identity instead of declaring an exact model from the address or desk name. New families require separate command semantics and profiles; the current discovery signature is unchanged.
