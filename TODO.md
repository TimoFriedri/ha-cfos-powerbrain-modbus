# To do

## Marketplace

- [ ] Check the icon before installation; the catalog lists the integration
      since hacs/default#13875.

## Review

- [ ] The larger items of [#9](https://github.com/TimoFriedri/ha-cfos-powerbrain-modbus/issues/9).
      3.5 and 6.1 need a diagnostics download from real hardware.

## Before Home Assistant 2027.11

- [ ] Implement `async_entity_id_changed` in the sensors that override
      `async_added_to_hass`.

## Features

- [ ] Read the wallboxes and meters the Charging Manager manages (Modbus ID
      + 1).
