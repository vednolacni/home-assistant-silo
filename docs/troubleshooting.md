# Troubleshooting

Part of the [ha-silo documentation](../README.md#documentation).

## Errors during setup

| Message starts with | What to do |
|---|---|
| "This is not a valid address." | Enter the address as in your browser, for example `http://silo.local:8070` |
| "No supported Silo server answers at this address." | Something answered, but not a Silo server with the API version ha-silo needs. Check the port, and update Silo if it is old |
| "This address redirects to another one." | Enter the address your browser shows once Silo has loaded. If a login page of a reverse proxy sits in front of Silo, use an address that bypasses it |
| "Silo does not accept the API key." | Copy the key again, all of it, and check that it still exists in Silo |
| "Silo cannot be reached, or is starting or overloaded." | Check that Home Assistant can reach the address. With a self-signed certificate, turn off **Verify SSL certificate**. Otherwise wait a moment and try again |
| "The API key allows neither watching streams nor browsing the library." | The key lacks a scope, or `admin:monitor:read` is on a key of an account that is not an administrator. See [API keys](keys.md) |
| "Silo did not create the second key." | Create the key in Silo yourself and paste it, or continue without live updates |
| "Silo did not confirm the new key, so it may exist already." | Look for "Home Assistant (ha-silo)" among the API keys in Silo, delete it, and try again |
| "A different Silo server answers at this address." | When reconfiguring, enter the address of the same server. Add another server as a new entry |
| "Silo gave an unexpected answer." | Look in the Home Assistant log and report the problem |

## Something is missing or does not work

- **Entities are missing.** Usually the key cannot serve them. Compare your key with the
  [table](keys.md#what-each-key-gives), then add or replace a key by reconfiguring the
  integration.
- **No player for a device.** It appears when the device plays something for the first
  time.
- **There is no player for the library card.** It does not need one. Choose the entity
  **Library**, for example `event.ha_silo_library`. Players take a key that may see who is
  watching.
- **Pause is missing on a player.** The app has no live control connection now. See
  [On-screen messages](messages.md).
- **"Live updates" does not exist.** No key can receive them. Reconfigure the integration
  and add a second key with the five scopes.
- **"Live updates" is off.** ha-silo keeps trying to connect. Behind a reverse proxy, check
  that it passes WebSocket connections on.
- **Marking as watched is refused.** No key may do it for this profile. It takes
  `watch:write` on the key that reads the library, or on a second key of the same account.
- **A scan or a backup fails with "Unauthorized".** Only administrators of Home Assistant can
  start one, and automations can.
- **The dialog of a player shows no stream details.** Reload the page, or close Home
  Assistant's app and open it again. They are only there while something plays, and only for
  the players of ha-silo. If they are still missing,
  [report it](#reporting-a-problem): Home Assistant may have changed its dialog.
- **The cards show "Configuration error" after a restart.** The page was opened while Home
  Assistant was still starting. Reload it once.

## Reporting a problem

1. **Diagnostics.** In **Settings > Devices & services > ha-silo**, open the menu of the
   server and choose **Download diagnostics**. The file describes the connection and what
   the keys can do. It leaves out the keys, the server address, the names of people and
   what they watch. It does contain the names and versions of the apps that are playing.
2. **Debug log.** Choose **Enable debug logging** in the same place, repeat the problem, and
   disable it again to get the log. Or add this to `configuration.yaml` and restart:

   ```yaml
   logger:
     logs:
       custom_components.ha_silo: debug
   ```

   Read the log before you post it: unlike the diagnostics, it can contain addresses.
3. [Open an issue](https://github.com/vednolacni/home-assistant-silo/issues) with the versions of Home
   Assistant and Silo, and the app that was playing.

## Removing the integration

Delete the server in **Settings > Devices & services > ha-silo**. If ha-silo created a key, it
deletes it in Silo. Keys you created yourself stay, so delete those in Silo when you no
longer need them.

To remove the files as well, uninstall ha-silo in the Marketplace or in HACS afterwards, and
restart Home Assistant.
