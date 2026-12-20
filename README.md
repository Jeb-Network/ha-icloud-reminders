# iCloud Reminders for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories)
[![GitHub release](https://img.shields.io/github/v/release/DrunkRain/ha-icloud-reminders)](https://github.com/DrunkRain/ha-icloud-reminders/releases)
[![Validate](https://github.com/DrunkRain/ha-icloud-reminders/actions/workflows/validate.yml/badge.svg)](https://github.com/DrunkRain/ha-icloud-reminders/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **This is a fork** of [DrunkRain/ha-icloud-reminders](https://github.com/DrunkRain/ha-icloud-reminders)
> with fixes that are meant to go back upstream:
> - writes (tick, edit, delete) work on lists shared *with* the account, not only lists it owns;
> - a tick or edit from Home Assistant sends only the changed fields, so it cannot undo an edit made on a phone;
> - an expired iCloud web session is renewed, or Home Assistant asks for a new code, instead of failing until restart;
> - one failing list no longer makes every list unavailable; deleted lists and reminders are handled.
>
> Needs Home Assistant 2026.12 or later (pyicloud 2026.11.1 or later).

Your **Apple Reminders** lists as Home Assistant **to-do lists**, in both directions,
without a Mac and without Shortcuts. Perfect for a **shared family shopping list**:
add "milk" on the iPhone, it appears on the wall tablet — tick it on the tablet, it is
ticked on every iPhone.

[![Open your Home Assistant instance and open this repository inside HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=DrunkRain&repository=ha-icloud-reminders&category=integration)
[![Open your Home Assistant instance and start setting up iCloud Reminders.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=icloud_reminders)

- one `todo` entity per Reminders list (`Groceries` → `todo.groceries`)
- add, tick, untick, rename, delete, notes, due date or due date + time
- works with every to-do card, the `todo.*` actions, Assist and automations
- changes made on the iPhone show up within a minute (configurable)

It talks to iCloud the way icloud.com does, through
[pyicloud](https://github.com/timlaing/pyicloud) — the library Home Assistant's own
Apple iCloud integration already ships.

## Requirements

- Home Assistant 2026.1 or newer
- On the iPhone, *Settings → [your name] → iCloud*:
  - **Access iCloud Data on the Web**: on
  - **Advanced Data Protection**: off (Apple does not serve Reminders to the web otherwise)
- Your Apple Account **password** (an app-specific password is refused for Reminders)
  and a trusted device to receive the 6-digit code

## Installation

**HACS** (recommended): click the *Open in HACS* button above, or *HACS → ⋮ → Custom
repositories* → `https://github.com/DrunkRain/ha-icloud-reminders`, type *Integration*.
Install **iCloud Reminders**, then restart Home Assistant.

**Manual**: copy `custom_components/icloud_reminders` into your `config/custom_components/`,
restart Home Assistant.

Then *Settings → Devices & services → Add integration → iCloud Reminders*:
e-mail and password, the 6-digit code Apple displays on your devices, then tick the
lists to expose.

## Good to know

- **The 6-digit code comes back about every two months**: Apple ends "trusted" web
  sessions. Home Assistant then shows a *Reconfigure* notification; open it, leave the
  password empty, type the new code.
- **Shared lists**: lists *owned* by the signed-in account are available, including the
  ones you share with your family (everyone can add and tick). Lists someone else
  shared *with* you are not reachable through the web API: create the list on this
  account and share it from there.
- **Completed reminders** stay visible for 2 days (option), then are hidden here; they
  are not deleted from Apple Reminders. *Remove completed* in Home Assistant does delete
  them (they go to *Recently Deleted*).
- Not supported: moving items, subtasks nesting, tags, locations, recurrence, flags.
- This is not an Apple product and uses an undocumented Apple web API: if Apple changes
  it, the integration may stop working until pyicloud is updated.

## Options

*Settings → Devices & services → iCloud Reminders → Configure*: lists, how long completed
reminders stay visible, refresh interval (default 60 s).

---

## En français

Tes listes **Rappels** d'Apple deviennent des **listes de tâches** Home Assistant, dans les
deux sens, sans Mac ni Raccourcis. Mot de passe du compte Apple (pas un mot de passe pour
app) puis le code à 6 chiffres ; Apple redemande le code environ tous les deux mois
(notification « Reconfigurer »). Il faut activer « Accès aux données iCloud sur le web » et
désactiver la « Protection avancée des données ». Une liste partagée est accessible si elle
appartient au compte connecté : crée-la sur ce compte, puis partage-la avec la famille.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
```

Tests replace pyicloud by an in-memory fake account (`tests/fake_icloud.py`), so no Apple
credentials are needed.

License: MIT.
