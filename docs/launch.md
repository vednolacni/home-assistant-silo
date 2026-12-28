# Start a title on a TV

Part of the [Silomatic documentation](../README.md#documentation).

Silomatic can start a movie, an episode or a series on a TV: from an automation, from
Home Assistant's media browser, and from the library card.

> **This is an experiment. It has worked on one Android TV so far**, with version 1.2.0
> of Silo's app, through Android TV Remote and through Android Debug Bridge. Nobody has
> tried an Apple TV or a Roku yet. The form of those two commands was worked out by
> reading the source code of Home Assistant and of the Silo apps.

Silo's server cannot start anything on a device by itself. So Silomatic takes a detour:
it asks the integration that already controls the TV in Home Assistant to open the
title in the Silo app. Then it watches the server to see whether the title plays.

| Integration of the TV | What it is told | Seen working on a real device |
|---|---|---|
| Android TV Remote | Open the link `silo://play/<id>` | yes, on one TV |
| Android Debug Bridge | Open the same link in the Silo app, with a command | yes, on one TV |
| Apple TV | Open the link `silo://play/<id>` | not yet |
| Roku | Start the Silo app with the ID of the title | not yet |

Other TVs, phones, tablets and browsers cannot be paired. If you try it on a TV,
please tell us in an issue what happened, with the integration and the model of the TV.

## What you need

- The Silo app on the TV, signed in to this server.
- One of the four integrations, set up for the same TV.
- The TV as a device in Silomatic. It appears once it has played something from Silo,
  as long as the entities for playback devices are turned on in the options.
- For series and for the media browser, an API key that may read the library
  (`catalog:read`), and a profile that is released in the options, as described
  [below](#whose-library-is-used). A movie or an episode starts by its ID without
  either.

## Pair a TV

1. Open **Settings → Devices & services → Silomatic → Configure** and choose
   **Play on a TV (experimental)**.
2. Under **Playback device**, choose the device as Silo knows it.
3. Under **Media player of the same TV**, choose the player that the other
   integration made for that TV. Silomatic suggests one if exactly one of
   the four integrations has the network address from which the device played last.
   Check the suggestion.
4. For a Roku, enter the **App ID** of the Silo app. To find it, open the app on the Roku and
   read the attribute `app_id` of the Roku's media player under **Developer tools →
   States**.

To end the pairing, open the same form, empty the field and save. Pair the TV again
after you rename the entity of its media player.

## Before you start something

- **It plays as the profile that is open on the TV**, whoever starts it and whichever
  profile a card shows. What is watched counts for that profile. Silomatic cannot choose
  another one.
- **The profile picker stops it.** If the app asks who is watching, nothing plays
  until somebody chooses.
- **It interrupts the TV.** Whatever plays there ends, without a question.
- **A title that plays there already is left alone**, and a paused one goes on. Silo's
  app for Android TV froze when it was sent the title that it was playing.
- **It does not turn the TV on.** Do that first, for example with the TV's own
  integration.

## From an automation

A paired TV takes Home Assistant's own action `media_player.play_media`. Use the media
player that Silomatic made for the device, not the one of the other integration:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.silomatic_living_room_tv
data:
  media_content_type: movie
  media_content_id: "4f1c2a"
```

- `media_content_id` is Silo's ID of the title. You get it from the action
  `silomatic.search` or from the attribute `media_content_id` of a player that plays the
  title. A link such as `silo://play/<id>` or `silo://item/<id>` works, too.
- `media_content_type` is `movie`, `episode` or `series`. For `movie` and `episode`
  Silomatic reads nothing in the library. For any other word it looks the title up.
- **For a series** Silomatic starts the episode that is next for the profile
  [whose library is used](#whose-library-is-used). If there is none, the action fails.
  Name a movie or an episode yourself then.
- The options `enqueue` and `announce` have no effect.

The action ends when Silo sees the title play on the TV. With Silo's app open, that
took a second or two on the TV it was tried on. The action fails after 20 seconds
without it, and Silomatic does not try again by itself. In an automation that should go on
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
      entity_id: media_player.silomatic_living_room_tv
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

![The details of a title with the button "Play on ...", and the choice between several TVs](images/launch.webp)

**Every signed-in user of Home Assistant can browse the library of a paired player**,
also one who may not use that player: Home Assistant does not check rights for browsing.
So the media browser shows only the library of a profile that you released.

Whoever starts a title needs the right to control both players, Silomatic's and the other
integration's.

## Whose library is used

The media browser, and the search for the next episode of a series, read the library as
one profile. It has to be among the "Profiles for the dashboard" in the
[options](setup.md#options), as for the library card:

1. the profile that watched on this TV last, if it belongs to the account of your API key
   and is released;
2. otherwise the profile that Silomatic works as, if that one is released.

If neither is, the media browser shows an error instead of a library. Before you save the
options for the first time, every profile without a PIN is released. A profile that gets its
PIN later is hidden until you select it again, where the options mark it "(PIN)". A choice
counts only for the account whose key reads the library.

## When it does not work

| Message | What to do |
|---|---|
| The TV was told to play the title, but Silo saw nothing start | Look at the TV. The profile picker may be waiting, the app may be missing or signed out, or the TV may be asleep. |
| The TV cannot be reached | The other integration's player is unavailable. Turn on the TV and check that integration. |
| The media player that this TV is paired with no longer exists or cannot start apps | It was removed or renamed. Pair the TV again. |
| The ID of the Silo app is missing | Pair the Roku again and enter the ID. |
| The TV could not be told to play the title | The other integration refused. Its own words follow in the message. |
| This is not the ID of a title in Silo | Check the ID. Silomatic passes on letters, digits, hyphens and similar signs only, never a whole command. |
| The item is neither a movie nor a series | Books and music do not play on a TV this way. |
| Silo names no episode to play next | Choose an episode yourself. |
| The library is not shown here, or the title has to be looked up, but no profile is released | Release one of the two profiles [named above](#whose-library-is-used) under "Profiles for the dashboard" in the options of Silomatic. To start a title without that, use the ID of a movie or an episode with `movie` or `episode`. |
| The API keys cannot browse the library | Use a key with `catalog:read` whose account has a profile. |

## Limits

- An Apple TV that is not connected ignores the command without an error. You then see
  the message that nothing started.
- What plays on the TV is what Silo says. If the TV was switched off in the middle of
  a title, Silo notices it after about a minute. Until then the same title counts as
  playing, and is not opened again.
- Some apps report a different ID for what they play. Then the message may say that
  nothing started although it did. Please report this as well.
- Silomatic knows the last network address of a TV only since its last start. If it
  suggests nothing, play something on the TV and open the form again.
