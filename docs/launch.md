# Start a title on a TV

Part of the [SiloHA documentation](../README.md#documentation).

SiloHA can start a movie, an episode or a series on a TV: from an automation, from
Home Assistant's media browser, and from the library card.

> **This is an experiment. Nobody has seen it work on a real TV yet**, with none of
> the four integrations below. It was tried only against stand-ins. The form of
> each command was worked out by reading the source code of Home Assistant and of the
> Silo apps.

Silo's server cannot start anything on a device by itself. So SiloHA takes a detour:
it asks the integration that already controls the TV in Home Assistant to open the
title in the Silo app. Then it watches the server to see whether the title plays.

| Integration of the TV | What it is told | Seen working on a real device |
|---|---|---|
| Android TV Remote | Open the link `silo://play/<id>` | not yet |
| Android Debug Bridge | Open the same link in the Silo app, with a command | not yet |
| Apple TV | Open the link `silo://play/<id>` | not yet |
| Roku | Start the Silo app with the ID of the title | not yet |

Other TVs, phones, tablets and browsers cannot be paired. If you try it on a TV,
please tell us in an issue what happened, with the integration and the model of the TV.

## What you need

- The Silo app on the TV, signed in to this server.
- One of the four integrations, set up for the same TV.
- The TV as a device in SiloHA. It appears once it has played something from Silo,
  as long as the entities for playback devices are turned on in the options.
- For series and for the media browser, an API key that may read the library
  (`catalog:read`). A movie or an episode starts by its ID without that.

## Pair a TV

1. Open **Settings → Devices & services → SiloHA → Configure** and choose
   **Play on a TV (experimental)**.
2. Under **Playback device**, choose the device as Silo knows it.
3. Under **Media player of the same TV**, choose the player that the other
   integration made for that TV. SiloHA suggests one if exactly one of
   the four integrations has the network address from which the device played last.
   Check the suggestion.
4. For a Roku, enter the **App ID** of the Silo app. To find it, open the app on the Roku and
   read the attribute `app_id` of the Roku's media player under **Developer tools →
   States**.

To end the pairing, open the same form, empty the field and save. Pair the TV again
after you rename the entity of its media player.

## Before you start something

- **It plays as the profile that is open on the TV**, whoever starts it and whichever
  profile a card shows. What is watched counts for that profile. SiloHA cannot choose
  another one.
- **The profile picker stops it.** If the app asks who is watching, nothing plays
  until somebody chooses.
- **It interrupts the TV.** Whatever plays there ends, without a question.
- **It does not turn the TV on.** Do that first, for example with the TV's own
  integration.

## From an automation

A paired TV takes Home Assistant's own action `media_player.play_media`. Use the media
player that SiloHA made for the device, not the one of the other integration:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.siloha_living_room_tv
data:
  media_content_type: movie
  media_content_id: "4f1c2a"
```

- `media_content_id` is Silo's ID of the title. You get it from the action
  `siloha.search` or from the attribute `media_content_id` of a player that plays the
  title. A link such as `silo://play/<id>` or `silo://item/<id>` works, too.
- `media_content_type` is `movie`, `episode` or `series`. For any other word SiloHA
  looks the title up.
- **For a series** SiloHA starts the episode that is next for the profile that watched
  on this TV last. If your API key belongs to another account, or the profile is not
  among the "Profiles for the dashboard", it is the next one for the profile that
  SiloHA works as.
- The options `enqueue` and `announce` have no effect.

The action ends when Silo sees the title play on the TV, and fails after 20 seconds
without that. SiloHA does not try again by itself. In an automation that should go on
regardless, set `continue_on_error: true`.

Turn on the TV, wait until its media player is there, and start the next episode:

```yaml
alias: Series at eight
triggers:
  - trigger: time
    at: "20:00:00"
actions:
  - action: media_player.turn_on
    target:
      entity_id: media_player.living_room_tv
  - wait_template: "{{ not is_state('media_player.living_room_tv', 'unavailable') }}"
    timeout: "00:01:00"
    continue_on_timeout: false
  - delay: "00:00:10"
  - action: media_player.play_media
    target:
      entity_id: media_player.siloha_living_room_tv
    data:
      media_content_type: series
      media_content_id: "9b77e0"
```

## From the dashboard

- **Library card:** the details of a title have a button "Play on ...". With several
  paired TVs it opens a choice. See [the library card](cards.md).
- **Media browser:** open the paired player in Home Assistant and browse its media, or
  choose the player in the media panel. You find "Continue watching", "Recently added"
  and your libraries, down to the episodes.

![The details of a title with the button "Play on ...", and the choice between several TVs](images/launch.png)

The media browser shows the library of the profile that watched on this TV last, under
the same conditions as above, otherwise that of the profile SiloHA works as. "Continue
watching" is there only if that profile is among the "Profiles for the dashboard".
**Everybody who may use the player can look into that library.**

Whoever starts a title needs the right to control both players, SiloHA's and the other
integration's.

## When it does not work

| Message | What to do |
|---|---|
| The TV was told to play the title, but Silo saw nothing start | Look at the TV. The profile picker may be waiting, the app may be missing or signed out, or the TV may be asleep. |
| The TV cannot be reached | The other integration's player is unavailable. Turn on the TV and check that integration. |
| The media player that this TV is paired with no longer exists or cannot start apps | It was removed or renamed. Pair the TV again. |
| The ID of the Silo app is missing | Pair the Roku again and enter the ID. |
| The TV could not be told to play the title | The other integration refused. Its own words follow in the message. |
| This is not the ID of a title in Silo | Check the ID. SiloHA passes on letters, digits, hyphens and similar signs only, never a whole command. |
| The item is neither a movie nor a series | Books and music do not play on a TV this way. |
| Silo names no episode to play next | Choose an episode yourself. |
| The API keys cannot browse the library | Use a key with `catalog:read` whose account has a profile. |

## Limits

- An Apple TV that is not connected ignores the command without an error. You then see
  the message that nothing started.
- If the title plays on the TV already, that counts as started, after 20 seconds.
- Some apps report a different ID for what they play. Then the message may say that
  nothing started although it did. Please report this as well.
- SiloHA knows the last network address of a TV only since its last start. If it
  suggests nothing, play something on the TV and open the form again.
