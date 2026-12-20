# Connect and configure a desk

This reference explains the configuration flow and connection lifecycle. Use the [control guide](controls.md) for owner-facing configuration steps and the [diagnostic manual](diagnostics.md) when a step fails. Discovery, Bluetooth authentication and DPG client activation are separate stages.

For the first connection, follow [installation](../README.md#-install-and-connect), then [configure the desk](controls.md#configure-the-desk-after-installation). Use this reference for lifecycle details:

| Question | Section |
| --- | --- |
| Another integration owns the desk | [One integration per desk](#one-integration-per-desk) |
| What the wizard checks | [Setup sequence](#setup-sequence) |
| Readings without movement setup | [Monitoring only](#monitoring-only) |
| Pairing and backend behavior | [Connection and authentication](#connection-and-authentication) |
| Connection deadlines and retries | [Session lifetime](#session-lifetime-and-deadlines) |
| Change an existing entry | [After installation](#changes-after-installation) |

LINAK is configured through Home Assistant config entries in **Settings → Devices & services**, not an `ha_linak:` YAML block. An unsupported YAML block is reported through Repairs and does not create a desk entry. Component setup only registers the explicit research action; Bluetooth work belongs to the entry lifecycle below.

## Product family check

Discovery finds a candidate by service UUID, not a model by MAC address. Available standard model and firmware fields are read once on connection. An identified family without a driver is rejected before DPG queries or activation; missing metadata retains the existing DPG protocol probe. See [device support](device-support.md) for matching rules, error recovery and the tester path.

## One integration per desk

LINAK checks for an enabled `idasen_desk` entry with the same Bluetooth address before connecting, preparation, calibration confirmation and setup handoff. An enabled entry still counts if its setup failed, because it can retry. Disabled/ignored entries and other desks do not block setup.

If a conflict appears:

1. Open **Settings → Devices & services → IKEA Idasen Desk**.
2. Disable its entry for this desk. This preserves the IKEA configuration.
3. Retry LINAK. To keep using IKEA instead, leave LINAK disabled.

LINAK never disables, deletes, renames or changes the other entry.

The ownership check has these boundaries:

| Situation | Behavior |
| --- | --- |
| Idle refresh detects a conflict | Release LINAK's link and report unavailable; normal retry can recover once IKEA is disabled |
| New movement or calibration | Recheck ownership before starting |
| Operation already running | Keep cleanup ownership; Stop remains available on the owned link; no automatic interruption |
| External app, unfinished IKEA wizard or concurrent enable | No Bluetooth-wide lock or registry watcher; the configured-entry check cannot arbitrate these races |

The official HA 2026.10.4 integration stores the address in `data.address`; a missing/invalid address falls back to the unique ID. Colon, hyphen, compact hexadecimal and dotted forms compare consistently.

## Setup sequence

The wizard validates the desk before creating an entry and retains a healthy connection across foreground steps. Unused memories need not be filled. Memory/reminder query timeouts discard the session and may recover fresh height on a new connection, leaving the failed group unavailable for at least five minutes. Setup can finish with unavailable optional groups; capabilities, offset and position remain required. See [failure handling](protocol.md#failure-handling-by-event).

```mermaid
flowchart TD
    accTitle: Desk configuration flow
    accDescr: Validate, prepare, measure and verify before transferring the setup connection to runtime.
    Select[Select and validate desk] --> Prepare[HA name and confirmed client preparation]
    Prepare --> Range[Measure and enter travel bounds]
    Range --> Height{Fresh height reading correct?}
    Height -->|Yes| Check[Final reference and bounds validation]
    Height -->|No| Correct[Measure; confirm correction and readback]
    Correct --> Check
    Check --> Entry[Create entry and transfer session]
```

| Step | Information or action | Result |
| --- | --- | --- |
| Selection | Choose an HA-discovered connectable device | Reserve its unique address; reject duplicates |
| Validation | Connect, pair when needed, subscribe, read settings and position | Show progress and a stage-specific failure if validation fails |
| Name/preparation | Review current height and last-read saved positions, choose a name in HA and confirm panel preparation | Preserve slot numbering and the client identifier; skip an already active client |
| Range | Review last-read saved positions and enter measured minimum and maximum desktop heights | Leave missing bounds blank; store only owner-entered host-side command bounds; do not move or program firmware limits |
| Height check | Refresh the reading after measuring the range | Use a current stationary baseline for any correction |
| Correction | Enter current tape measurement and review a separate confirmation | Write once, verify the reference and refresh dependent heights |
| Final validation | Re-read on the height-correct path or use verified calibration results | Save only bounds compatible with the current reference and position |
| Entry creation | Transfer the validated session to runtime | Load entities without an unnecessary reconnect |

An unchanged height correction sends no offset write. Calibration inputs are transient and are not replayed after restart. Failed preparation returns to its form instead of silently creating an unprepared entry.

The height-correct confirmation starts off and must be enabled deliberately after checking the measurement. An unavailable position word (`ffff`) fails the read with a specific setup error, not a large centimeter value or an inferred unit conversion. Setup can retry a read, but never substitutes an unavailable position into a calibration proposal.

### Saved positions and missing bounds

Initial validation already reads the reported memory slots with the existing serialized `89`–`8c` requests and capabilities barriers. The name step displays that snapshot before any preparation or calibration, including when the owner later chooses Monitoring only. The setup range form and Configure's Travel range show the same last-read information without adding queries, writes or a reconnect. Saved heights use `(position_raw + offset_raw) / 100` and retain two decimal places. They reflect the panel reference, not a verified tape measurement.

| Display | Meaning |
| --- | --- |
| Height in cm | Populated slot in a complete valid memory group on a ready connection |
| `-` | Explicit valid empty-slot reply |
| `?` | Unavailable group, incomplete data or no current connection |
| `n/a` | Slot not supported by the reported capabilities |

Equal heights remain separate slots. Optional timeouts and malformed replies never become empty slots or partial lists. Calibration can invalidate the group until its next successful read; cached values are not presented as current. The protocol's [late-copy correlation limit](protocol.md#the-case-a-barrier-cannot-detect) still applies.

The verified read protocol does not supply mechanical travel limits. Saved/favorite positions are not those limits and never populate bounds, define their minimum/maximum or authorize movement. Both measured bounds remain required for target and memory travel. New bounds serialize with explicit null defaults so HA leaves them blank: required number selectors without defaults otherwise initialize to zero in the frontend. Existing saved bounds and rejected submitted values stay visible without rounding or replacement.

## Monitoring only

On the name step of setup, **Monitoring only** is an optional choice. It is off by default, so the normal path with controls stays the default.

- Setup only connects and reads. It writes nothing to the panel, so it prepares no client, calibrates nothing and asks for no height range.
- The entry is created with no saved range. Native entities are still registered, but a target or stored position request is refused until a range exists. Stop and the Keep connected switch behave as for any entry without a range.
- The first explicit movement request prepares the panel client at that moment, as it does for every entry.
- To add controls later, open **Configure** and enter the measured range. Preparation and height correction are available there too. No separate upgrade step exists, because a monitoring entry is an ordinary entry without a range.

## Discovery names and identity

The discovery card uses a desk name and short address suffix, such as `Office desk (EEFF)`. Resolution checks current HA metadata, the original discovery record and BLE device names. Generic `LINAK` and address-only values do not hide a usable name.

On Linux, a two-second cached BlueZ metadata lookup can improve a fallback name without connecting or scanning. After authentication, an optional readable GAP Device Name characteristic can supply a name. Missing, denied or malformed names retain the fallback; transport failures still invalidate the attempt.

The name entered in the wizard belongs to HA, not the Bluetooth panel. Explicit HA names take priority on reload. Older address-only titles can be repaired; if the owner has released the connection, the fallback is `LINAK` and no Bluetooth lookup is made. An existing title exactly `LINAK` is not automatically assumed to be integration-owned. Device- and entity-registry IDs, manual names and enablement choices remain intact.

## Connection and authentication

Select **Auto (Home Assistant)** for normal routing. After idle release, the first attempt prefers an adapter reporting a BlueZ bond with the desk. If the adapter disappears or has no free slot, Home Assistant selects another available route immediately. A retry also uses Home Assistant routing. To test a single path, choose a local adapter or active proxy in the first form or under **Configure → Bluetooth adapter**. Only connectable scanners are offered. A previously selected offline scanner remains selectable by its identifier. Return to Auto to allow fallback.

Hearing advertisements does not guarantee a connection. Confirm the route in the HA Bluetooth connection log and verify a fresh height. Changing radios may require pairing on the new radio. The integration does not transfer or remove existing bonds.

### Rolling back a fixed adapter to RC.3

RC.3 uses Home Assistant routing even if the entry still contains a fixed adapter. Saving the travel range on RC.3 can remove that option.

1. In RC.4, record the adapter name and source identifier. Wait for the desk to stop. Enable the **Keep connected** entity if hidden, turn the switch off and verify **Connection** is off. Idle disconnect alone still allows connections on demand.
2. Keep the switch off while running RC.3. If you already downgraded, turn it off before further testing. Do not rely on the saved adapter option in RC.3.
3. Reinstall RC.4 and restart Home Assistant. With **Keep connected** still off, open **Configure → Bluetooth adapter** and reselect the recorded source if needed. If you cannot verify the selection, leave the switch off.
4. Turn **Keep connected** on and confirm the adapter in the HA Bluetooth connection log before requesting travel. If the route differs, turn the switch off again.

### Transport sequence

Each new transport follows the same read-only establishment sequence:

```mermaid
sequenceDiagram
    accTitle: Connection and authentication sequence
    accDescr: Resolve the HA device, establish and authenticate the transport, subscribe and validate readings.
    participant HA as HA Bluetooth manager
    participant Client as DeskClient
    participant OS as Bluetooth backend
    participant Desk as DPG1C
    Client->>HA: Resolve current connectable BLEDevice
    Client->>OS: Establish connection and services
    Client->>OS: Authenticate or reuse bond
    Client->>Desk: Subscribe to DPG replies
    Client->>Desk: Subscribe to height feedback
    Client->>Desk: Serialized settings queries
    Client->>Desk: Read current position
    Desk-->>Client: Validated state
```

| Backend | Authentication behavior | Boundary |
| --- | --- | --- |
| Local BlueZ | Reuse `Paired`; otherwise register a private `NoInputNoOutput` Agent1 and call Device1.Pair on the same bus | Resolve one connected Device1 matching the selected address; fail on missing/ambiguous matches |
| CoreBluetooth | Let macOS manage protected-characteristic authentication | Do not call unsupported explicit pairing |
| ESPHome/other supported backends | Use the backend pair operation | Unsupported pairing is reported, not bypassed |

An ESPHome proxy needs its own pairing. Select the active proxy, put the panel in pairing mode for the first connection and verify a fresh height. After idle release, use **Refresh readings** without touching the panel. Check that the selected proxy opened the session. Receiving advertisements alone does not establish a bond.

BlueZ associates an application agent with its caller's bus identity. Registering an agent on one bus and pairing through another can leave confirmation unavailable. The private agent handles only the selected device, rejects unrelated requests and does not request default-agent status. Closing its bus removes it on completion, failure or cancellation. It does not set `Trusted`, replace bonds or alter adapter scan mode.

Connection establishment does not activate the DPG application client. Setup preparation and explicit control use the separate [activation contract](protocol.md#protected-setting-exchanges).

## Session lifetime and deadlines

All connection retries and validation share **one 60-second refresh deadline**, not a new budget per retry. The deadline can interrupt the connector before its default retry count.

HA reevaluates paths using current adapter metadata, previous failures and available slots. LINAK keeps the installed connector's retry policy: a stronger local path can fail twice before HA prefers a working proxy. One progress task owns the attempt; revisiting a step does not start a second connection.

After an unexpected local BlueZ drop, allow one second for connectable advertising to resume before opening a new link. Five seconds after a recognized DPG session becomes ready, the integration asks the local BlueZ backend for a 60 ms connection interval, zero peripheral latency and a four-second supervision timeout. This can prevent brief radio gaps from ending a session, but may delay detection of a persistent loss. This optional request skips busy controls and proxies. It does not change application Stop deadlines or write a panel setting.

A loaded entry requests one read-only refresh when its backend unexpectedly disconnects, after any control cleanup finishes. It can also request a refresh when HA detects a connectable advertisement from the disconnected desk. The passive subscription uses existing HA scans, and starts at most one advertisement-triggered refresh every ten seconds. After unexpected link loss, limit the first transport acquisition to 20 seconds within the 60-second refresh. Pairing and reads keep their existing deadlines. If recovery fails, retry once after one second with the normal budget, allowing HA to reassess all paths. Cleanup can extend elapsed time. At startup and after later failures, schedule another read-only attempt after 30, 60, 120 and then 300 seconds, capped at five minutes between attempts. A new advertisement can accelerate a scheduled retry under the existing ten-second advertisement throttle. Only one background attempt and one retry timer are owned at a time. A successful connection cancels the timer and resets the backoff. For a manual refresh, call `homeassistant.update_entity` on the Height sensor. A healthy session can keep reading without a current discovery record. Deliberate release, unload and shutdown suppress recovery, and movement is never replayed.

| Boundary | Budget or behavior |
| --- | --- |
| Config-entry setup before HA reaches running | No radio work; HA retries on its started event |
| Registered desk without a wizard session | Load entities first, then run a bounded background refresh. After a failure, a bounded retry timer or a connectable advertisement can trigger another attempt. |
| First connection/read for an unregistered desk or a wizard handoff | 60 seconds, then bounded cleanup and HA-managed setup retry |
| Foreground wizard or later runtime read/connection attempt | 60 seconds |
| Pairing phase | 30 seconds inside the complete attempt |
| Individual ordinary I/O | 10 seconds, bounded by the outer attempt |
| DPG read/setting exchange | 8 seconds, bounded by its owning operation |
| Failed-link cleanup | Bounded disconnect cleanup; may add up to 10 seconds |
| Foreground setup idle time | Release after 300 seconds without a Bluetooth operation |
| Unconsumed setup-to-runtime transfer | Release after 60 seconds or HA shutdown |
| Abort | Cancel the progress task and drain owned cleanup |

Startup follows this sequence:

1. Before HA is running, raise `ConfigEntryNotReady` without creating a client. Retry on `HOMEASSISTANT_STARTED`; unloading the waiting entry removes that retry.
2. For a desk already registered to this entry, load its entities before the first Bluetooth attempt. The connection sensor reports off. Height and movement controls require a validated session. An enabled IKEA ownership conflict still fails setup before any Bluetooth work.
3. Start one read-only background refresh after the platforms load. Use the same 60-second attempt budget and bounded cleanup as during runtime. After a failed attempt, use the retry backoff or a connectable advertisement. Unload and deliberate release also cancel the retry timer. Unload, shutdown and deliberate release cancel the owned attempt.
4. On first setup without a registered desk, or when the wizard hands off a validated session, validate the first read before forwarding entities. Reuse the transferred link and let HA retry a failed first setup.

HA's existing Bluetooth discovery flow can accelerate entries still in `SETUP_RETRY`. A loaded entry uses the same coordinator for its initial attempt, explicit refreshes and recovery. Simulated lifecycle tests cover HA starting before the desk, device reappearance, live-session discovery loss and unexpected disconnect recovery. They do not establish unattended recovery after household power loss.

If Keep connected intent is off, skip the first read and load without waiting for discovery or the desk. Release any wizard session and connect only when the owner turns the switch on. See [deliberate connection ownership](architecture.md#deliberate-connection-ownership).

An expired idle session can be reopened when the wizard continues. Each new operation must validate fresh state. A failed preparation connection does not immediately launch another automatic read-only connection attempt. After a calibration failure beyond connection establishment, one read-only recovery may refresh the form without replaying the uncertain setting write.

Expected failures log a sanitized stage and error code. A connector `BleakNotFoundError` caused by exhausted timeouts remains a timeout, not a decode failure. Authentication failure, unavailable pairing agent, pairing timeout and unsupported pairing have distinct translated errors. See the [error table](diagnostics.md#interpret-the-failed-stage).

## Changes after installation

Configure provides focused paths for HA name, connection preparation, height correction and range. Renaming updates HA registries without reloading or reconnecting the desk.

Height correction is available before bounds exist. After verified correction, the flow requests missing bounds or revised bounds if the new reference invalidates them. This prevents a wrong panel offset from blocking the first valid range. Configure hides cached height when the latest update failed; it does not present old readings as a measurement baseline.

Changing physical devices or Bluetooth identity is not a general reconfigure workflow yet. Do not make delete/re-add, bond removal or panel reset the routine recovery path.

## Implementation and validation references

The implementation follows these HA contracts; the evidence register defines the tested hardware scope.

- [HA config flows](https://contributors.home-assistant.io/core/integrations/config-flow/)
- [HA progress steps](https://contributors.home-assistant.io/core/integrations/flow-steps/#show-progress)
- [HA Bluetooth integration APIs](https://contributors.home-assistant.io/core/integrations/bluetooth/)
- [Hardware evidence and unverified environments](hardware-results.md)
