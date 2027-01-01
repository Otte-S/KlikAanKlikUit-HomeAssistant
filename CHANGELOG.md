# Changelog

## Unreleased

- Migrate the Home Assistant alarm PIN from plaintext to a salted password verifier. Existing backups may still contain the former plaintext PIN; older integration versions cannot read the upgraded configuration entry.
- Stop exposing type 3 actuators and type 12 remotes as controllable lights. Existing light entities for these types may become unavailable.

- Add P1 meter tariff counters and live power as sensor entities.
- Read P1 meters using the dedicated cloud status request to avoid stale live power readings.
- Match the official app's P1 tariff mapping by default, with an option to swap the high and low counters for meters that report them in reverse.
- Include P1 and Alarm modules that omit the standard device info block.
- Correct read-only alarm states using the official app: code 5 is an arming error and code 6 is an activated alarm.
- Add read-only ARC accessory entities for contact, motion, low battery, connectivity, and tamper where supported. Accessories remain attached to the Alarm Module.
- Add an opt-in, PIN-protected Alarm Module control panel for Arm Away and Disarm, with tracked gateway acknowledgements and observed-state polling.

## 3.0.1

- Update the installation instructions for the HACS catalog.

## 3.0.0

- Replace the Git-installed client with an asynchronous client using Home Assistant's HTTP session.
- Bound cloud requests to 15 seconds and send account fields in HTTPS form bodies.
- Fetch all device statuses in one request per update.
- Use separate command functions and brightness ranges for classic and Zigbee dimmers.
- Send a power-on command after setting brightness, and treat brightness zero as off.
- Preserve optimistic brightness until both power and brightness match the cloud response.
- Create type-46 temperature and humidity sensors consistently.
- Report cloud failures and missing sensor data rather than successful empty updates.
- Keep local light and gong commands available during cloud outages after initial setup.
- Correct the options flow for current Home Assistant and add reauthentication.
- Validate MAC and IPv4 addresses and match the MAC during hub discovery.
- Introduce hub-scoped entity and device identities, with migration for existing entities.
- Make momentary input states experimental and disabled by default for new installations.
- Stop treating unknown device types as controllable lights; classify type 28 as a contact sensor.
- Redact account information, addresses and device names in diagnostics.
- Add regression tests, release documentation and publication checks.
