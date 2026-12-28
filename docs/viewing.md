# Watch time, plays and end credits

Part of the [Silomatic documentation](../README.md#documentation).

This page describes two things: sensors that say how much was watched today, and
an event that tells your automations when the end credits begin.

> **Seen with one real Silo server so far.** The event for the end credits came
> there for two episodes of a series, about a second after the moment that Silo
> names. The watch time and the plays counted while something was watched.

## Watch time and plays today

| Sensor | Enabled | What it says |
|---|---|---|
| `sensor.silomatic_watch_time_today` | yes | How long everybody on the server watched today, in minutes. |
| `sensor.silomatic_plays_today` | yes | How many viewings there were today. |
| `sensor.silomatic_anna_watch_time_today` | no | The same time for one profile. |
| `sensor.silomatic_anna_plays_today` | no | The same count for one profile. |

The sensors of the profiles are created for every profile on the server and
start disabled, because they show what one person did. To enable one, open
**Settings → Devices & services → Silomatic**, choose the entities, and enable it
in the settings of the sensor.

They need a key of an administrator, or one with the permission
`admin:monitor:read`, such as the key that Silomatic creates for live updates. A
server whose statistics are switched off has no such sensors.

### What the numbers mean

- **Only finished viewings count.** A film that is still running is not in the
  number yet. It is added as a whole after it ends.
- **A play** is a viewing that lasted at least 30 seconds or reached the end.
- **A viewing belongs to the day on which it began.** What starts at 23:30 and
  ends at 01:00 counts for the first day, and by then the sensors already show
  the second one.
- **The day** is the one of the time zone that Home Assistant is set to. At
  midnight the sensors go back to zero, and the long-term statistics of Home
  Assistant know about it.
- **The numbers are read every 15 minutes**, and about ten seconds after a
  playback ends, but at most once a minute. Silo may close a viewing later than
  that, for example when a player lost its connection.

### A message after two hours

Enable the sensor of the profile first.

```yaml
alias: Two hours of watching
triggers:
  - trigger: numeric_state
    entity_id: sensor.silomatic_kids_watch_time_today
    above: 120
actions:
  - action: notify.send_message
    target:
      entity_id: notify.my_phone
    data:
      title: Silo
      message: "Kids watched for more than two hours today."
mode: single
```

The number is in minutes unless you chose another unit in the settings of the
sensor. The automation runs once, when the number passes 120.

### A limit for a child

Because a running film is not counted, a limit should add it. This template
adds the position of what is playing now:

```yaml
triggers:
  - trigger: template
    value_template: >
      {% set player = 'media_player.silomatic_kids' %}
      {% set running = (state_attr(player, 'media_position') or 0) / 60
         if states(player) in ['playing', 'paused'] else 0 %}
      {{ states('sensor.silomatic_kids_watch_time_today') | float(0) + running > 120 }}
```

The position is counted from the beginning of the title. For a film that was
continued from the middle, the sum is too high.

## When the end credits begin

For some titles Silo knows where the end credits begin. When a playback reaches
that point, Silomatic fires `silomatic_event` with the type `credits_started`, and the
entity `event.silomatic_playback` shows the same.

**Many titles have no such mark, and films have it least often.** On the one real
server that was looked at, none of the 28 newest titles had one, while episodes of
an older series did. For a title without it nothing happens.

It needs two things:

- a key that sees the playback sessions, as for the media players;
- a key that may read the library (the permission `catalog:read`), whose main
  profile may see the title. With no such key the event never comes.

The event has the same fields as the other playback events, and one more:

| Field | Meaning |
|---|---|
| `credits_start` | Where the credits begin, in seconds from the beginning of the title. |

### Raising the lights

```yaml
alias: Lights up for the credits
triggers:
  - trigger: event
    event_type: silomatic_event
    event_data:
      type: credits_started
      profile_name: Anna
conditions:
  - condition: state
    entity_id: sun.sun
    state: below_horizon
actions:
  - action: light.turn_on
    target:
      area_id: living_room
    data:
      brightness_pct: 40
      transition: 5
mode: single
```

### When it comes and when it does not

- It comes once for each time the credits are reached. It comes again only when
  the viewer went back to more than 30 seconds before them.
- It does not come while the playback is paused. When a viewer jumps into the
  credits during a pause, it comes when the playback goes on.
- It does not come when a playback begins inside the credits.

## Limits and honest notes

- **The moment is calculated.** A player reports its position only every few
  seconds, and Silomatic counts on from the last report. Expect the event to be a
  few seconds early or late.
- **The clocks of Silo and Home Assistant have to agree.** Silomatic works out from
  both how old a report is, so a difference between them shifts the event by as
  much.
- **Silomatic counts on from a report for one minute at most.** For that minute it
  takes it that the playback goes on, so the event can also come for a player
  that stopped without telling Silo less than a minute before the credits. When
  an older report says that the credits should begin now, Silomatic does not fire
  the event yet. This happens with an update interval of more than about half a
  minute, and when a player stops reporting. Silomatic then asks Silo once what is
  playing and decides by the answer, so the event comes a second or so later,
  and not at all if the playback was paused or stopped meanwhile. If the player
  has reported nothing new, Silomatic waits for its next report.
- **Without live updates a pause, its end and a jump are noticed late**, at the
  next regular read. If somebody pauses or jumps back less than a minute before
  the credits, the event can come all the same. After a pause that ended
  unnoticed, or a jump forward to shortly before the credits, the event comes
  late.
- **A title that cannot be read for the moment**, for example because Silo is
  busy, is read again after a minute, three times at most in one playback.
- **The mark can be wrong.** Silomatic uses the mark of the file that is playing,
  or else the mark of the title. It does not check either.
- **The numbers of today are no exact measurement.** They are what Silo counted,
  and Silo can correct them later.
