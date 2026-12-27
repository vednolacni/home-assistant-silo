# Looking after the server

Part of the [SiloHA documentation](../README.md#documentation).

Besides playback and the library, SiloHA shows two things an administrator of a
Silo server wants to know: whether the backups work, and whether viewers have
reported problems.

> **Only read on a real Silo server so far.** The counters of problem reports
> and the list of backups were read from one real server, and a key with scopes
> was refused the backups there, as expected. No backup was started on it. The
> entities and the button have only run against a stand-in for the server. If
> something behaves differently, please
> [report it](https://github.com/vednolacni/SiloHA/issues).

## What you need

| Part | API key of an administrator |
|---|---|
| Backups | Without scopes. Silo has no scope for backups. |
| Problem reports | Without scopes, or with the scope `admin:monitor:read`. |

The entities appear under the device of the server, and only if a key may read
what they show.

## Backups

| Entity | What it shows |
|---|---|
| **Last successful backup** (`sensor.siloha_last_backup`) | When the last backup that succeeded was finished. Unknown if there has never been one. |
| **Backup problem** (`binary_sensor.siloha_backup_problem`) | On when somebody should look at the backups. |
| **Back up now** (`button.siloha_backup_now`) | Starts a backup. |

### When there is a problem

**Backup problem** is on when Silo gives a warning, or when the last backup
failed or was interrupted. Its attributes tell more:

| Attribute | Content |
|---|---|
| `warnings` | The codes of Silo's warnings, listed below. |
| `last_run_status` | `complete`, `complete_with_warnings`, `failed` or `interrupted`. |
| `last_run_finished` | When the last backup ended. |

| Code | Meaning |
|---|---|
| `no_recent_backup` | No backup was completed in the last 48 hours. |
| `destination_unavailable` | The place where backups are stored cannot be reached. |
| `no_backups_at_destination` | The place was changed, and the new one holds no backup yet. |
| `backup_unreadable` | Some of the stored backups could not be read. |
| `key_not_confirmed` | The key that encrypts the backups was not confirmed in Silo. Backups are paused until it is. |
| `pg_dump_missing`, `pg_dump_too_old` | The program that saves the database is missing or too old. |
| `sqlite_user_store` | The server keeps its users in a database that the backups do not support. |
| `disabled` | The nightly backups are switched off. |

A later version of Silo may have other codes. They count as a problem too.

**Backups you switched off are not a problem.** If the nightly backups are
switched off in Silo, somebody decided that, perhaps because the server is saved
in another way. The sensor then stays off, although `warnings` still lists
`disabled` and usually `no_recent_backup`. Only a backup that somebody started
by hand and that failed turns it on. If you want to be told about switched off
backups as well, use the attribute:

```yaml
alias: Tell me when Silo's backups are switched off
triggers:
  - trigger: template
    value_template: >-
      {{ 'disabled' in (state_attr('binary_sensor.siloha_backup_problem', 'warnings') or []) }}
actions:
  - action: persistent_notification.create
    data:
      title: Silo
      message: The nightly backups are switched off.
```

### Starting a backup

Press **Back up now**, or use the button in an automation. This one makes a
backup every Sunday and tells you if something is wrong an hour later:

```yaml
alias: Back up Silo every Sunday
triggers:
  - trigger: time
    at: "04:30:00"
conditions:
  - condition: time
    weekday:
      - sun
actions:
  - action: button.press
    target:
      entity_id: button.siloha_backup_now
  - delay: "01:00:00"
  - condition: state
    entity_id: binary_sensor.siloha_backup_problem
    state: "on"
  - action: persistent_notification.create
    data:
      title: Silo
      message: Something is wrong with the backups of the server.
```

If a backup or a restore is already running, the button fails with a message
that says so. If Silo refuses for another reason, the message names it.

Only administrators of Home Assistant can press the button, and automations can.
For anybody else it fails.

## Problem reports

Viewers can report a problem with a title in Silo, such as a missing subtitle.
**Open problem reports** (`sensor.siloha_open_problem_reports`) counts those
nobody has dealt with yet. It is read once a minute.

The sensor exists only if problem reports are switched on in Silo. After
switching them on or off, reload the integration.

```yaml
alias: Tell me about new problem reports
triggers:
  - trigger: state
    entity_id: sensor.siloha_open_problem_reports
    not_from:
      - unknown
      - unavailable
    not_to:
      - unknown
      - unavailable
conditions:
  - condition: template
    value_template: "{{ trigger.to_state.state | int(0) > trigger.from_state.state | int(0) }}"
actions:
  - action: persistent_notification.create
    data:
      title: Silo
      message: "Open problem reports: {{ trigger.to_state.state }}"
```

## Limits and honest notes

- **Backups are read every half hour**, and every minute while the server is
  working on one. After an hour of work the reading goes back to every half
  hour, so the end of a very long backup shows up later.
- **A refused press still shows a time.** Home Assistant notes when a button was
  last pressed before SiloHA can check who pressed it. If somebody who is not an
  administrator tries, the time changes and no backup is started.
- **Restoring, deleting and downloading backups** is not possible from Home
  Assistant. Use Silo for that.
- **Silo's own texts for warnings are not shown**, only the codes. The texts
  are English and may name folders of your server.
- **Problem reports are only counted.** What they say and who wrote them stays
  in Silo.
