# KlikAanKlikUit for Home Assistant

Control [KlikAanKlikUit / Trust](https://www.klikaanklikuit.nl/) devices through an ICS-2000 hub. Setup and options are available in the Home Assistant interface.

Requires Home Assistant 2026.9.3 or newer, an ICS-2000 hub and a KlikAanKlikUit / Trust account. Authentication, device discovery and status updates require access to the Trust cloud. Commands can use the local network after authentication.

## Installation

1. In HACS, search for **KlikAanKlikUit** and download it.
2. Restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration > KlikAanKlikUit**.
4. Enter the hub MAC address and the credentials used in the KlikAanKlikUit / Trust app. You can also enter the hub IPv4 address.

Home Assistant may also offer a hub discovered through DHCP. Discovery recognizes ICS-2000 MAC ranges reported by the app and still requires your account credentials. DHCP availability depends on your network and Home Assistant setup; manual setup remains available. When an existing hub's discovered address changes, the integration reloads with the new address. A manually configured address always takes precedence; clear it in the integration options to use automatic discovery again.

If it is not available in the HACS catalog, open **Custom repositories**, add
`https://github.com/Otte-S/KlikAanKlikUit-HomeAssistant` as an **Integration**,
and then download **KlikAanKlikUit**.

The hub and its supported devices appear automatically. New devices added in the Trust app are discovered during a device-inventory refresh, at most every 15 minutes; reload the integration to sync sooner. Removed modules become unavailable after the next inventory refresh and can be deleted from their device page. The hub device itself cannot be removed this way.

## Remove the integration

In Home Assistant, go to **Settings > Devices & services**, open the KlikAanKlikUit integration, select the menu, and choose **Delete**. If it was installed through HACS, remove the integration from HACS as well, then restart Home Assistant. Review automations that reference its entities before deleting the config entry.

## Supported devices

| Device | Home Assistant entity | Support |
| --- | --- | --- |
| Classic switches and lights | Light | On/off |
| Classic dimmers, types 2 and 24 | Light | On/off and 15 brightness steps |
| Zigbee switches, types 33 and 41 | Light | On/off |
| Zigbee dimmers and lights, types 34, 35, 36 and 40 | Light | On/off and brightness |
| Gong, type 13 | Button | Send a chime command |
| Temperature and humidity, type 46 | Two sensors | Temperature and relative humidity |
| P1 meter, type 238 | Six sensors | Consumed/produced energy by tariff (kWh) and live consumption/production (W) |
| Alarm module, type 240 | Read-only enum sensor; optional alarm control panel | Alarm states; Arm Away and Disarm if enabled |
| ARC remote, type 16 | Diagnostic binary sensor | Low battery |
| ARC contact sensor, type 17 | Binary sensors | Open/closed, low battery, and connectivity |
| ARC motion sensor, type 18 | Binary sensors | Motion, low battery, connectivity, and tamper |
| ARC siren, type 20 | Diagnostic binary sensors | Low battery, connectivity, and tamper; no siren controls |
| Contact sensor, type 28 | Binary sensor | Last cloud opening state |
| Doorbell and wall transmitters, types 21, 25 and 26 | Binary sensor | Experimental last cloud state, disabled by default |

Color, color temperature, covers and unknown device types are not exposed as controls. Types 3 (actuator) and 12 (16-channel remote) are not lights and are no longer exposed as controls. Existing light entities for these types may become unavailable; review automations before removing them. Unsupported types are listed in diagnostics.

## Examples and use cases

### Energy monitoring

Add the P1 meter's four tariff energy sensors to the Home Assistant Energy dashboard. The live consumption and production sensors report power in watts and can be used in dashboards and automations.

#### Swap P1 high and low tariffs

The default follows the app's mapping. If the high- and low-tariff totals in HA are reversed compared with your meter:

1. Open **Settings → Devices & services → KlikAanKlikUit → Configure**.
2. Turn on **Swap P1 high and low tariffs** and save.
3. Compare the four HA energy totals with your meter again before assigning them to tariffs in the Energy dashboard.

The switch swaps both consumption and production tariff counters. It keeps the same entity IDs, leaves live power unchanged, and does not rewrite existing history or Energy statistics.

For example, notify when live consumption rises above 3.5 kW. Replace the example entity ID with the one created for your meter:

```yaml
alias: Notify on high P1 consumption
triggers:
  - trigger: numeric_state
    entity_id: sensor.p1_meter_power_consumption
    above: 3500
actions:
  - action: notify.notify
    data:
      message: "P1 consumption is above 3.5 kW."
mode: single
```

### Alarm-state monitoring

The Alarm state sensor is always read-only. Codes 1–4 have been observed live. The KlikAanKlikUit 5.1.2 app identifies code 5 as **arming error** and code 6 as **alarm triggered**; neither has been observed live.

ARC accessories appear under **Connected devices** on the Alarm Module. On accessories that report connectivity, readings other than connectivity are shown as unknown when the hub reports them offline or hasn't reported their connection state. Battery status is a low-battery flag, not a percentage. These entities use polled cloud snapshots: short motion or tamper events may be missed, and offline status can be delayed. Don't use these readings for safety-critical automations.

### Alarm accessory dashboard

**Quick overview:** Open the **Alarm Module** device in **Settings → Devices & services → KlikAanKlikUit**. Under **Sensors**, select **Accessory summary** and use **Add to dashboard**. The summary counts reported online, offline, and low-battery statuses. Accessories without a connection reading are counted separately from offline devices.

**Full table:** [Copy the Alarm accessories card YAML](examples/alarm-accessories-card.yaml), then choose **Edit dashboard → Add card → Manual** and paste it. Change `alarm_entity` in the YAML if your read-only Alarm state sensor has a different entity ID. Put the table below a built-in **Alarm panel** card (if controls are enabled) and the **Alarm state** sensor to mirror the app's layout.

The table updates from the devices registered under that Alarm Module. **Armed** is each accessory's own reported status, not the overall alarm mode. Low battery is marked in red; missing and unknown readings show `—`. Offline devices stay listed, but their other readings are hidden. The table itself is read-only.

### Alarm notifications

The optional [alarm notification blueprint](blueprints/automation/klikaanklikuit/alarm_notifications.yaml) sends companion-app push notifications when the hub reports an **arming error**, and runs both push and SMS actions when it reports **alarm triggered**. It uses the read-only Alarm state sensor and does not require alarm controls to be enabled.

1. Copy the blueprint file to `/config/blueprints/automation/klikaanklikuit/alarm_notifications.yaml` on Home Assistant. The integration's HACS download does not install this blueprint automatically.
2. In **Settings → Automations & scenes → Blueprints**, reload blueprints if needed and create an automation from **KlikAanKlikUit alarm notifications**. Select the Alarm Module's **Alarm state** sensor.
3. In the push actions, add a Home Assistant companion-app notification for each recipient, using `{{ alarm_message }}` as the message. Place each recipient in a separate branch of a parallel action so one failed push doesn't prevent the others from being attempted.
4. Configure an SMS provider or compatible modem separately, then add SMS notification actions for your recipients. Use `{{ alarm_message }}` as their message too. Follow your provider's setup instructions; SMS may have a cost. Save and enable the automation.

No notifications are sent until you configure the actions and enable the automation. Push and SMS are attempted independently, but Home Assistant and the providers cannot guarantee delivery. These are polled cloud snapshots: a brief event can be missed, and a connection recovery may repeat a notification. State codes 5 and 6 are mapped according to the official app but have not been observed live. Test the notification routes with safe test actions; do not rely on this automation as your sole alarm or emergency notification method.

### Optional alarm controls

Alarm controls are off by default. You can [add the accessory summary or table to a dashboard](#alarm-accessory-dashboard) without enabling controls. To set up the control panel:

1. Open **Settings → Devices & services → KlikAanKlikUit → Configure**.
2. Turn on **Enable alarm controls** and choose a **Home Assistant alarm PIN** of 4–8 digits. There is no default PIN.
3. Save, then open the control panel on the **Alarm Module** device. Enter your PIN for **Arm Away** or **Disarm**.

This is a PIN you choose for HA, not your KlikAanKlikUit password or an app PIN. It is stored with the HA integration options and never sent to the hub. Keep your HA configuration and backups protected.

To **change or reset** the PIN, enter a new one in **Configure**. Leave the field blank to keep it. Turning off alarm controls clears the PIN verifier and leaves the read-only alarm sensors in place. Keep the official app available as a fallback.

The integration stores a randomly salted PIN verifier rather than the plaintext PIN. Existing plaintext PINs are migrated automatically when the integration updates; existing PINs continue to work. A short numeric PIN can still be guessed offline if its verifier is stolen, and the PIN protects Home Assistant controls, not access through the official app or compromised hub credentials. Existing backups may still contain the former plaintext PIN; secure or remove them according to your backup policy. Avoid embedding the PIN in automations, scripts or logs. Older versions of this integration cannot read the upgraded configuration entry, so rolling back may require restoring an older backup or reconfiguring the integration.

Alarm commands require both LAN access to the hub and a cloud connection. HA reads fresh versions locally, sends one cloud request, and checks for a gateway acknowledgement. It speeds up polling of the alarm temporarily after a command without speeding up P1 and other device polling. The panel shows **Arming** during sensor checks and walkout, and reports **Armed Away** or **Disarmed** only when the hub reports that state. If a command is pending, rejected, or its outcome is unknown, check the app. HA does not automatically resend alarm commands. There are no siren controls or alternate arming modes.

If the hub reports an arming error, HA shows **Unknown** on the panel rather than claiming the alarm is armed or disarmed. The panel exposes the **Arming error** detail and raises a Home Assistant notification when it observes a new failure. Check the official app for the cause.

### Doorbells and remote controls

A cloud state is not a button-press event. Short presses can occur between polls, and some transmitters never update the cloud. Repeated presses may also leave the same stored state. Do not use these experimental entities as a reliable doorbell event source. A shorter polling interval does not remove this limitation.

A classic 433 MHz remote that sends directly to a receiver can change the physical device without changing the state known to the hub or Home Assistant.

## Local and cloud operation

The integration searches for a hub response matching the configured MAC address. A manually configured IPv4 address takes precedence, which is useful across VLANs. Allow UDP port 2012 between Home Assistant and the hub for local commands.

If no local address is available, commands go through the cloud. A local socket error also falls back to the cloud. UDP has no delivery acknowledgement, so a successful send does not prove that the hub or RF receiver received it. An unreachable hub can silently drop UDP traffic; clear or correct the manual IP if needed.

The hub device has a **Command route** diagnostic sensor. **Local UDP preferred** means a local address is configured or discovered; **Cloud only** means it is not. The `last_command_transport` attribute records the route used for the most recent command (`local_udp`, `cloud`, or `not_used`). This reports routing, not confirmed delivery.

Status always comes from the cloud. Each polling cycle uses one batch request for regular devices and a separate read-only `check` request for each P1 meter, because the batch endpoint can return stale live power readings. After a command, the light briefly shows the requested state while waiting for the cloud. During a cloud outage, local light and gong commands remain available after a successful initial setup. Light states are marked as assumed until cloud updates resume; sensors become unavailable.

## Options

Use the integration's **Reconfigure** menu to update the hub MAC address or account email without removing the config entry. Enter a new password only when changing it; leave the optional password field empty to keep the current one. Reconfiguration validates the account and only accepts the hub already associated with this entry.

Open the integration's **Configure** menu to change polling, local-network options, [P1 tariff mapping](#swap-p1-high-and-low-tariffs), or [alarm controls and PIN](#optional-alarm-controls).

| Option | Default | Meaning |
| --- | --- | --- |
| Cloud status interval | 30 seconds | Time between cloud status polls, including P1 reads; minimum 5 seconds |
| Swap P1 high and low tariffs | Off | Swap the high/low consumption and production energy counters |
| Enable alarm controls | Off | Show the Alarm Module control panel; requires a valid PIN |
| Home Assistant alarm PIN | Not set | PIN local to HA; leave blank when editing to keep the current PIN. Turning controls off clears it. |
| Hub IPv4 address | Automatic | Leave empty to discover the hub on the local network |
| Transmissions per command | 1 | Repeat the same command up to 5 times for RF reception |
| Seconds between transmissions | 3 | Delay between repeated transmissions |

These repetitions are not delivery confirmation. Repeating a gong command can ring the gong more than once.

If your account credentials change, use the reauthentication flow shown by Home Assistant.

## Upgrading from 2.x

Version 3.0 changes the API client and device identification. Existing supported entities retain their entity IDs and custom names through migration. The new internal IDs include the hub MAC address so multiple hubs cannot claim the same device.

Type 28 is a contact sensor rather than a controllable light. Type 53 is a Zigbee built-in switch recognized by the app but not yet supported here; it is not offered as a generic light. Old entities for these controls may remain unavailable in the entity registry; review any automations using them before removing them.

If HACS still lists `Otte-S/KlikAanKlikUit-HA`, replace that old repository with the URL in the installation instructions. Keep the configured KlikAanKlikUit integration in **Devices & services**. After downloading the new repository, restart Home Assistant and check that the integration loads before removing old unavailable entities.

## Troubleshooting

- **Configuration cannot load:** install the current repository URL, restart Home Assistant and check the logs. The integration no longer installs a Python library directly from Git.
- **A Zigbee dimmer shows status but does not react:** version 3 uses the Zigbee power and brightness functions instead of the classic RF functions. Check the configured local IP and UDP access, then try cloud control by removing an unreachable manual IP.
- **Sensors are unavailable:** check your cloud connection and the diagnostic status arrays. Missing or invalid status data is not presented as a successful update.
- **New devices are missing:** allow up to 15 minutes for the next inventory refresh, or reload the integration after adding them in the Trust app.

Download diagnostics from **Settings > Devices & services > KlikAanKlikUit > Download diagnostics**. Account credentials, MAC addresses, local IP addresses and device names are redacted. Include the device type, Home Assistant version and relevant logs in an issue. Never include passwords or AES keys.

## Development

```sh
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-test.txt
.venv/bin/pytest --cov=custom_components.klikaanklikuit --cov-report=term-missing --cov-precision=1 --cov-fail-under=95.1
.venv/bin/coverage json -o /tmp/klikaanklikuit-coverage.json
.venv/bin/python tools/check_coverage.py /tmp/klikaanklikuit-coverage.json
.venv/bin/mypy --strict custom_components/klikaanklikuit tools
.venv/bin/ruff check custom_components tests tools
.venv/bin/ruff format --check custom_components tests tools
```

The [offline alarm rehearsal](tests/test_alarm_control_mock.py) checks versioned Arm and Disarm packets against the format used by the 5.1.2 app. It exercises [cloud command tracking](custom_components/klikaanklikuit/tracked_gateway.py), which requires an ACK from the expected hub for the submitted ticket and never automatically resubmits. Cancellation still requires a separate disarmed status reading. A standalone live test confirmed that Arm starts the sequence and Disarm cancels walkout; the tests themselves use no real credentials or network connections.

The app copies eight home-wide version counters from gateway message headers into its control messages. These differ from the per-entity versions in cloud inventory and status calls. Alarm control uses a read-only LAN device-info query to read the counters before each command. Given a binary reply, `python3 tools/inspect_gateway_versions.py reply.bin` decodes those counters without sending anything or inspecting the payload. Light and gong commands use the original sender.

GitHub Actions runs the regression suite with an above-95% line-coverage gate for each integration module, strict typing, Hassfest and HACS validation. Config-flow completeness is tracked separately in the quality checklist. The strict-typing job checks against Home Assistant 2026.10.4. The release and HACS submission procedure is in [PUBLISHING.md](PUBLISHING.md). Release changes are in [CHANGELOG.md](CHANGELOG.md).

## Contributors

- [@bp-ouhaha](https://github.com/bp-ouhaha) — Integration maintenance and quality improvements, including dynamic device discovery and reconfiguration, P1 meter sensors, read-only alarm-state monitoring, local/cloud command-route diagnostics, and related tests, translations, and documentation.

## License

MIT. The protocol implementation builds on the ICS2000-Python projects by Stijn Jacobs and contributors. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
