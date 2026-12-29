# Setup and options

Part of the [ha-silo documentation](../README.md#documentation).

Go to **Settings > Devices & services > Add integration** and choose **ha-silo**.

1. **Connect to Silo.** Enter:
   - **Server address**, for example `http://silo.local:8070`. Without `https://`
     at the start, `http` is used. An address with a path works too.
   - **API key**.
   - **Name**. Leave it at "Silo" if you have one server. Another name becomes part
     of the entity IDs.
   - **Verify SSL certificate**. Turn it off only for a self-signed certificate
     that you trust.
2. Depending on the key, one of these steps follows, or neither:
   - **Add live updates**, after an administrator's key without scopes. Paste a
     key in **Second API key**, turn on **Create the second key for me**, or leave
     both as they are to continue without live updates.
   - **Add a second key**, when something else is missing. Leave the field empty
     to continue with one key.
3. **Choose a profile.** Every profile in Silo has its own view of the library.
   The library sensors, searches, watched marks and favorites use the profile you
   choose here. The step is skipped if there is only one profile or the keys cannot
   read the library.

To connect several servers, add the integration once for each.

## Options

The options of the integration open with a menu. **Play on a TV (experimental)** pairs a
playback device with the media player of the same TV, as
[Start a title on a TV](launch.md) describes. **General** holds the rest:

| Option | Default | Meaning |
|---|---|---|
| **Update interval** | 10 seconds | How often ha-silo asks what is playing, from 5 to 300 seconds. With live updates it asks only once a minute while nothing plays |
| **Entities for profiles** | on | A media player and a message target for each profile. Turning it off removes them |
| **Entities for playback devices** | on | The same for each device that has played something. Turning it off removes them |
| **Profile** | chosen at setup | The profile for the library. Shown only if there is more than one |
| **Profiles for the dashboard** | all without a PIN | The profiles whose library the dashboard cards and the [media browser of a paired TV](launch.md#whose-library-is-used) may show, and which users who are not administrators can use in the [actions for the library](actions.md). "(PIN)" marks those with a PIN in Silo. Shown only if a key can read the library |
| **Profiles for the release calendars** | all without a PIN | The profiles that get a [release calendar](calendar.md). "(PIN)" marks those with a PIN in Silo. Shown only if the key for the calendars belongs to another account than the one for the library. Otherwise the profiles for the dashboard get them |
| **Address for Open in Silo** | empty | The address at which people open Silo in a browser, for example `https://silo.example.org`, if it is not the server address. Used for links only; ha-silo does not check whether it can be reached |

Saving reloads the integration.

> **Releasing a profile for the dashboard shows it to everybody.** Everyone who can open
> a dashboard in your Home Assistant sees the library, the progress and the favorites of
> that profile, and can change its watched marks and favorites if a key allows it. The PIN
> of a profile that you select does not protect it here.

How the two fields for profiles work:

- **The ticks show who is released now.** The form reads the profiles from Silo when you
  open it. If you save it unchanged, the same profiles stay released.
- **Until you save the options for the first time**, every profile without a PIN is
  released, also one that you add later. After that it is the profiles you selected.
- **A profile that gets its PIN later is hidden**, at the latest after ten minutes on the
  dashboard and after an hour in the calendar. It stays hidden until you select it again
  in the options, where it is now marked "(PIN)".
- **A choice belongs to an account.** If you replace a key with one of another account,
  the choice does not count any more, and the profiles of that account without a PIN are
  released until you save the options again.

## New keys or a new address

- **A key stopped working.** Home Assistant reports that the integration needs
  attention and leads you to the form **Renew the API keys**. Fill in only the key you
  want to replace; an empty field keeps the stored one. **Remove the second API key**
  forgets the second key. If ha-silo created that key, it is deleted in Silo as well.
- **You want to change something yourself.** Choose **Reconfigure** in the menu of
  the integration. You can change the address, both keys and the certificate check.
  The address must lead to the same Silo server as before. If the only key is an
  administrator's key without scopes, the step **Add live updates** follows; send it
  empty to go on without a second key.

## Coming from Silomatic

Version 0.1.0 was called Silomatic. ha-silo does the same, but Home Assistant takes it for
a new integration, so an update alone does not carry your setup over. Both can run side by
side until you have changed everything.

1. **Install the new version** from the Marketplace or HACS, and restart Home Assistant. Its
   files go to a folder of their own, `custom_components/ha_silo`.
2. **Add the integration ha-silo** as described at the top of this page. You can enter the same
   address and the same keys. If Silomatic created its second key itself, let ha-silo create
   one of its own, because Silomatic deletes its key when you remove it.
3. **Choose the options again**, also the pairing of a TV and the profiles for the dashboard.
4. **Change the names** in your dashboards, automations and scripts:

   | | Silomatic | ha-silo |
   |---|---|---|
   | Cards | `custom:silomatic-library-card` | `custom:ha-silo-library-card` |
   | Entities | `media_player.silomatic_anna` | `media_player.ha_silo_anna` |
   | Actions | `silomatic.send_message` | `ha_silo.send_message` |
   | Event | `silomatic_event` | `ha_silo_event` |

5. **Remove Silomatic**: delete it under **Settings > Devices & services**, delete the folder
   `custom_components/silomatic`, and restart Home Assistant.

The new entities start without a history. The history of the old ones stays under their old names.
