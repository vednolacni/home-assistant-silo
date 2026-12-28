# Examples

Part of the [Silomatic documentation](../README.md#documentation).

Automations and scripts to copy. They assume the server is named "Silo", which gives
entity IDs that start with `silomatic_`. Replace these names with yours:

| In the examples | Is |
|---|---|
| `media_player.silomatic_living_room_tv`, `notify.silomatic_living_room_tv` | A playback device called "Living room TV" |
| `media_player.silomatic_anna` | A profile called "Anna" |
| `button.silomatic_scan_library_movies` | A library called "Movies" |
| `light.living_room`, `binary_sensor.front_door_bell`, `notify.mobile_app_my_phone` | Things from your own home |

**Automations:** create a new automation, choose **Edit in YAML** from its menu, and paste
the example. **Scripts** work the same way: paste the part below the script's name, without
the first two lines. In `configuration.yaml`, a script goes in as shown.

What each entity, action and event offers is in [Entities](entities.md),
[Actions](actions.md) and [Events](events.md).

1. [Lights that follow one TV](#1-lights-that-follow-one-tv)
2. [Tell me when somebody starts watching](#2-tell-me-when-somebody-starts-watching)
3. [Show the doorbell on every screen](#3-show-the-doorbell-on-every-screen)
4. [A text box that writes to one screen](#4-a-text-box-that-writes-to-one-screen)
5. [Dinner is ready, and a fallback to the phone](#5-dinner-is-ready-and-a-fallback-to-the-phone)
6. [Announce new films](#6-announce-new-films)
7. [A button that scans one library](#7-a-button-that-scans-one-library)
8. [Pause everything at bedtime](#8-pause-everything-at-bedtime)
9. [Search the library from a script](#9-search-the-library-from-a-script)

## 1. Lights that follow one TV

Off when playback starts, dimmed when it pauses, on when it ends. The device's media player
is used, so it does not matter who is watching.

```yaml
alias: Living room lights follow the TV
mode: restart
triggers:
  - trigger: state
    entity_id: media_player.silomatic_living_room_tv
    from:
      - idle
      - paused
    to: playing
    id: playing
  - trigger: state
    entity_id: media_player.silomatic_living_room_tv
    from: playing
    to: paused
    id: paused
  - trigger: state
    entity_id: media_player.silomatic_living_room_tv
    from:
      - playing
      - paused
    to: idle
    id: ended
conditions:
  - condition: sun
    after: sunset
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: playing
        sequence:
          - action: light.turn_off
            target:
              entity_id: light.living_room
            data:
              transition: 3
      - conditions:
          - condition: trigger
            id: paused
        sequence:
          - action: light.turn_on
            target:
              entity_id: light.living_room
            data:
              brightness_pct: 25
      - conditions:
          - condition: trigger
            id: ended
        sequence:
          - action: light.turn_on
            target:
              entity_id: light.living_room
            data:
              brightness_pct: 70
```

The `from` lists keep the lights as they are when Home Assistant restarts or the server was
unreachable for a while. `after: sunset` is true until midnight; add a condition of your own
if you watch longer.

With [live updates](keys.md#why-two-keys) the lights react at once, without them within
the update interval (10 seconds by default).

## 2. Tell me when somebody starts watching

```yaml
alias: Somebody started watching
mode: queued
triggers:
  - trigger: event
    event_type: silomatic_event
    event_data:
      type: playback_started
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.profile_name != 'Anna' }}"
actions:
  - action: notify.mobile_app_my_phone
    data:
      title: Silo
      message: >-
        {{ trigger.event.data.profile_name or trigger.event.data.username or 'Somebody' }}
        started {{ trigger.event.data.title or 'something' }}
        on {{ trigger.event.data.client_name or 'an unknown app' }}
```

The condition leaves out your own profile. Remove it to hear about everybody.

To hear only about streams that leave your home network, use this condition instead:

```yaml
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.stream_location == 'remote' }}"
```

## 3. Show the doorbell on every screen

```yaml
alias: Doorbell on every screen
mode: single
triggers:
  - trigger: state
    entity_id: binary_sensor.front_door_bell
    from: "off"
    to: "on"
actions:
  - action: notify.send_message
    target:
      entity_id: notify.silomatic_all_screens
    data:
      title: Front door
      message: Somebody is at the front door.
```

If nobody is watching, nothing happens and the automation does not fail. Some apps do not
show the title, so the message makes sense without it.

## 4. A text box that writes to one screen

This needs a helper that holds the text. Create it under **Settings > Devices & services >
Helpers > Create helper > Text**, name it "TV message" and set the maximum length to 255,
the most a helper can hold.

Then add this script:

```yaml
script:
  send_tv_message:
    alias: Send to the TV
    icon: mdi:send
    sequence:
      - condition: template
        value_template: "{{ states('input_text.tv_message') | trim | length > 0 }}"
      - action: notify.send_message
        target:
          entity_id: notify.silomatic_living_room_tv
        data:
          message: "{{ states('input_text.tv_message') }}"
      - action: input_text.set_value
        target:
          entity_id: input_text.tv_message
        data:
          value: ""
```

And this card to a dashboard:

```yaml
type: entities
title: Write on the TV
entities:
  - entity: input_text.tv_message
  - entity: script.send_tv_message
```

Type the text, then run the script. If nothing is playing on the TV, the script stops with an
error, which you find in its traces, and the text stays in the box.

If you would rather choose the screen each time, use the
[script with fields](messages.md#a-text-box-in-the-interface) from the page about
on-screen messages.

## 5. Dinner is ready, and a fallback to the phone

`silomatic.send_message` can tell what became of the message. This script writes to the TV, and
to a phone if the TV did not confirm it.

```yaml
script:
  dinner_is_ready:
    alias: Dinner is ready
    icon: mdi:silverware-fork-knife
    sequence:
      - action: silomatic.send_message
        target:
          entity_id: media_player.silomatic_living_room_tv
        data:
          message: Dinner is ready.
        response_variable: result
      - if:
          - condition: template
            value_template: >-
              {{ result['media_player.silomatic_living_room_tv'].acknowledged == 0 }}
        then:
          - action: notify.mobile_app_my_phone
            data:
              message: Dinner is ready.
```

`acknowledged` is 0 when nothing is playing, when the message failed, and when the app did not
confirm it in time. In the last case it may have been shown after all, so you may get it
twice. The script stops with an error if the media player is unavailable, for example because
Silo is down.

## 6. Announce new films

```yaml
alias: New films in Silo
mode: queued
triggers:
  - trigger: event
    event_type: silomatic_event
    event_data:
      type: library_item_added
      media_type: movie
    id: one
  - trigger: event
    event_type: silomatic_event
    event_data:
      type: library_items_added
    id: many
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: one
        sequence:
          - action: notify.mobile_app_my_phone
            data:
              title: New film
              message: >-
                {{ trigger.event.data.title }}
                {% if trigger.event.data.year is defined %}({{ trigger.event.data.year }}){% endif %}
      - conditions:
          - condition: trigger
            id: many
        sequence:
          - action: notify.mobile_app_my_phone
            data:
              title: New in Silo
              message: "{{ trigger.event.data.count }} new films and episodes"
```

The second trigger is for large imports: more than ten new items at once come as one event that
names only their number and up to 50 IDs, films and episodes together.

A new film can take a while to be announced. The page about events explains
[when and why](events.md#when-a-library-event-is-late-or-missing).

## 7. A button that scans one library

Each library has a button entity already, so a card is enough:

```yaml
type: tile
entity: button.silomatic_scan_library_movies
name: Scan movies
tap_action:
  action: perform-action
  perform_action: button.press
  target:
    entity_id: button.silomatic_scan_library_movies
```

In a script or an automation, use the action. It also takes a type instead of a name, for
several libraries at once:

```yaml
action: silomatic.scan_library
data:
  library_id: Movies
```

Both need an administrator's key without scopes. In Home Assistant, only administrators
can use them, and automations can.

## 8. Pause everything at bedtime

This pauses everything that can be paused. It picks one media player for each session,
because the same session shows on the player of the profile and on that of the device.

```yaml
alias: Pause everything at bedtime
mode: single
triggers:
  - trigger: time
    at: "23:00:00"
variables:
  players: >-
    {% set ns = namespace(players=[], sessions=[]) %}
    {% for player in integration_entities('silomatic') | sort %}
      {% if player.startswith('media_player.') and is_state(player, 'playing') %}
        {% set session = state_attr(player, 'session_id') %}
        {% set features = state_attr(player, 'supported_features') | int(0) %}
        {% if session not in ns.sessions and features | bitwise_and(1) %}
          {% set ns.players = ns.players + [player] %}
          {% set ns.sessions = ns.sessions + [session] %}
        {% endif %}
      {% endif %}
    {% endfor %}
    {{ ns.players }}
conditions:
  - condition: template
    value_template: "{{ players | count > 0 }}"
actions:
  - action: media_player.media_pause
    target:
      entity_id: "{{ players }}"
```

- `bitwise_and(1)` is true for a player that offers pause. Apps without a live control
  connection, such as Jellyfin apps, do not and are left alone.
- To end those as well, use `bitwise_and(4096)`, which stands for stop, and
  `media_player.media_stop`.
- If an app does not confirm the pause within 10 seconds, Silo ends its session.

For one person only, no template is needed:

```yaml
alias: Pause Anna at bedtime
triggers:
  - trigger: time
    at: "21:00:00"
conditions:
  - condition: state
    entity_id: media_player.silomatic_anna
    state: playing
actions:
  - action: notify.send_message
    target:
      entity_id: notify.silomatic_anna
    data:
      message: Time for bed. This pauses in one minute.
    continue_on_error: true
  - delay: "00:01:00"
  - condition: state
    entity_id: media_player.silomatic_anna
    state: playing
  - action: media_player.media_pause
    target:
      entity_id: media_player.silomatic_anna
```

## 9. Search the library from a script

A script with a text field that shows the best matches as a notification in Home Assistant.

```yaml
script:
  search_silo:
    alias: Search Silo
    icon: mdi:movie-search
    fields:
      query:
        name: Search text
        required: true
        selector:
          text:
    sequence:
      - action: silomatic.search
        data:
          query: "{{ query }}"
          media_type: video
          limit: 5
        response_variable: found
      - action: persistent_notification.create
        data:
          title: "Silo: {{ query }}"
          message: |-
            {% for item in found['items'] -%}
            - {{ item.title }}{% if item.year is defined %} ({{ item.year }}){% endif %}
            {% else -%}
            Nothing found.
            {% endfor %}
```

`media_type: video` finds movies and series. Write `found['items']`, not `found.items`: the
latter is a function of the template language.
