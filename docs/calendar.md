# Release calendar

Part of the [Silomatic documentation](../README.md#documentation).

Silomatic adds a calendar to Home Assistant for each released profile. It shows
which new episodes and movies are coming, among the titles that are already
known to your Silo library and that this profile follows.

> **Seen with one real Silo server so far.** Its entries stood in Home Assistant
> on the days Silo lists them under. If a date or a title looks wrong, please
> [report it](https://github.com/vednolacni/home-assistant-silo/issues).

## What is in it

| What | How it looks |
|---|---|
| An episode | "Harbor Lights S02E05 · The Lighthouse" |
| A season whose episodes have no dates yet | "Harbor Lights · Season 3" |
| A movie | Its title, on the day of its digital or disc release. The day it comes to cinemas is not shown. |
| The time | When Silo knows the time, the entry starts then and lasts half an hour. Otherwise it takes the whole day. |
| The description | What else is known: series premiere, season premiere, season finale, digital release, disc release, watched. |

A profile **follows** its favorites, its watchlist, and every series and movie
it has started to watch. Other titles of the library are left out.

An entry says when something is released, not when it is in your library.

## What it needs

- **An API key without restricted permissions.** Silo gives the calendar to no
  key whose permissions were limited, so the key that Silomatic creates for live
  updates is not enough. A normal key of any account will do, as the only key
  or as the second one.
- **A profile that is released.** These are the profiles you chose in the
  [options](setup.md#options) of Silomatic under **Profiles for the dashboard**. If
  the key of the calendar belongs to another account than the key that reads the
  library, the options have a field of their own for the profiles of that
  account, **Profiles for the release calendars**. As long as a field was never
  saved for that account, its profiles without a PIN are released. A profile
  that gets its PIN later loses its calendar until you select it again; the
  options mark it "(PIN)".
- The profile must belong to **the account of that key**. Silo does not show a
  key the calendar of somebody else.

The calendars are named after their profile, for example
`calendar.silomatic_anna`, and belong to the device of the server. A profile that
you withdraw in the options loses its calendar.

Everyone who may see the calendar entity in Home Assistant can read what the
profile follows.

## On a dashboard

```yaml
type: calendar
initial_view: listWeek
entities:
  - calendar.silomatic_anna
```

`listWeek` lists the next seven days with full titles, so it is empty when
nothing comes out in them. For a whole month choose `dayGridMonth` and give the
card room: in a section that is two columns wide, `grid_options` with
`columns: full` and `rows: 10` do well. A low card shows "+1 more" instead of a
title, and shows it so far down that it seems to belong to the week below.

Between entries the calendar is `off`, and its attributes describe the next
one. While an entry runs it is `on`.

## An evening message about a premiere

At six in the evening this automation looks at the rest of the day and sends a
message when a series or a season begins. Change the calendar and the
notification to yours.

```yaml
alias: Premiere tonight
triggers:
  - trigger: time
    at: "18:00:00"
actions:
  - action: calendar.get_events
    target:
      entity_id: calendar.silomatic_anna
    data:
      start_date_time: "{{ now().isoformat() }}"
      end_date_time: "{{ (today_at('00:00') + timedelta(days=1)).isoformat() }}"
    response_variable: answer
  - variables:
      premieres: >
        {{ answer['calendar.silomatic_anna'].events
           | selectattr('description', 'defined')
           | selectattr('description', 'search', 'premiere')
           | map(attribute='summary') | list }}
  - condition: template
    value_template: "{{ premieres | count > 0 }}"
  - action: notify.send_message
    target:
      entity_id: notify.my_phone
    data:
      title: Tonight
      message: "{{ premieres | join(', ') }}"
mode: single
```

The words in the description follow the language that Home Assistant is set to.
With Slovenian, search for `Premiera` instead of `premiere`.

## Limits and honest notes

- **Silomatic reads the calendar once an hour**, from yesterday to 29 days ahead.
  A title that is added to the watchlist can take that long to appear. After a
  failed read Silomatic tries again in five minutes, and the calendar is
  unavailable until then.
- **Other days are read when somebody looks at them** and kept for five
  minutes. One question may cover at most 366 days; a longer one is answered
  with an error.
- **The dates come from Silo**, which takes them from its sources of
  information about titles. A wrong or missing date has to be corrected there.
- **Specials are not listed.** The season finale is the last episode Silo knows
  of, so it can move when more episodes are announced.
- **Home Assistant's calendar trigger** looks for entries every 15 minutes. An
  entry that is added or moved shortly before it starts can be missed.
- **The calendar is read-only.** Entries cannot be added or changed.
