# Security policy

## Reporting a vulnerability

Report it privately: **Security → Report a vulnerability** on this repository.
Do not open a public issue for it.

- Include the version, what an attacker can do, and how to reproduce it.
- Do not attach diagnostics or register dumps with serial numbers or RFID
  tags.
- Expect a first answer within two weeks; fixes ship in a new release.

## Supported versions

Only the latest release gets security fixes.

## Scope

- This integration, its device library (`cfos_modbus`) and its scripts.
- Not in scope: the wallbox's and the Charging Manager's Modbus servers. Modbus
  TCP has no authentication, so anyone who reaches their ports can read and
  control the wallbox; keep it in a trusted network (see the README). Report
  firmware issues to cFos Software GmbH.
