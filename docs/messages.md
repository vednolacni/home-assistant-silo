# On-screen messages

Part of the [Silomatic documentation](../README.md#documentation).

You can put a text on a screen **while something is playing or paused on it**. There
are two ways:

- **Notify entities**, with Home Assistant's own action `notify.send_message`. This is
  the simple way and works wherever Home Assistant offers a notification target.
- **`silomatic.send_message`**, which targets media players and can
  [tell you](actions.md#silomaticsend_message) whether the message arrived.

```yaml
action: notify.send_message
target:
  entity_id: notify.silomatic_all_screens
data:
  title: Front door
  message: Somebody is at the door.
```

| Target | Reaches | When nothing is playing there |
|---|---|---|
| **Message to all screens** | Every session whose app can take a message | Nothing happens, and no error |
| **Message to *profile*** | Every session of that profile | An error: "Nothing is playing on …" |
| **Message** of a playback device | Every session on that device | An error: "Nothing is playing on …" |

The difference is on purpose: an automation that announces the doorbell should not
fail because all televisions are off.

If a message reaches the same session in two ways, for example through the profile and
through the device, it is shown once. The same text to the same session counts as a
repeat for two seconds after it was delivered.

**What the viewer sees** is up to the Silo app: it decides how the message looks and how
long it stays. Some apps do not show the title, so put what matters in the message.

**Which apps can receive one.** The app needs a live control connection to the server.
Silo has one for its own players. Its app for Android TV has confirmed messages from
Silomatic; the others have not been tried. Apps that connect to Silo as Jellyfin apps never
have one. They appear as media players and can be stopped, but they cannot be paused and
cannot show a message. While something plays, the attribute `can_show_messages` of the
media player tells you whether a message is expected to arrive.

## A text box in the interface

Home Assistant has no input box for a notify entity. A script with `fields` gives you
one: open the script in the interface, and its dialog shows the fields and a button to
run it.

```yaml
script:
  message_to_a_screen:
    alias: Message to a screen
    icon: mdi:message-text
    fields:
      screen:
        name: Screen
        required: true
        default: notify.silomatic_all_screens
        selector:
          entity:
            filter:
              - integration: silomatic
                domain: notify
      message:
        name: Message
        required: true
        selector:
          text:
            multiline: true
    sequence:
      - action: notify.send_message
        target:
          entity_id: "{{ screen }}"
        data:
          message: "{{ message }}"
```

[docs/examples.md](examples.md#4-a-text-box-that-writes-to-one-screen) shows how
to put a text box on a dashboard.

![The message box of the now playing card: a text to send, and the note that it was shown](images/message.webp)

The card **Silomatic: now playing** has such a box built in: switch on its option
`show_message`, and it also tells you whether the message arrived. See
[docs/cards.md](cards.md#silomatic-now-playing).
