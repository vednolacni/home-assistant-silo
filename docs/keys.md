# API keys

Part of the [ha-silo documentation](../README.md#documentation).

An API key is a text that starts with `sa_`. It always acts for the Silo account
it belongs to and can never do more than that account may.

## Which key do I need?

**You administer the server and want everything.** Create one key **without
scopes** in Silo and enter it. ha-silo then offers to create the second key it needs
for live updates. Accept, and you are done.

**You administer the server and do not want to hand out full access.** Create one
key with the five scopes listed [below](#what-each-scope-is-for). You get
everything except library scans, metadata refreshes, the library size, backups,
deciding media requests and the release calendar.

**You are not an administrator.** A key with the scopes `catalog:read` and
`watch:write` gives you the library, but not who is watching. In the
[library card](cards.md#ha-silo-library), choose the entity **Library**. The other
two cards need the players, and those need an administrator's key.

## What each key gives

| | Administrator, no scopes | Administrator, five scopes | Not an administrator, `catalog:read` |
|---|:---:|:---:|:---:|
| Media players, stream sensors, playback events | yes | yes | no |
| Pause, resume, stop, messages, end session | yes | yes | no |
| Server health, media requests, number of users | yes | yes | no |
| Open problem reports, watch time and plays today | yes | yes | no |
| Approve and decline media requests | yes | **no** | no |
| Backups | yes | **no** | no |
| Release calendar | yes | **no** | no |
| **Live updates** | **no** | yes | library only |
| Library counts, latest items, search, item details | yes | yes | yes |
| Mark as watched, set favorite | yes | yes | with `watch:write` |
| Library card | yes | yes | yes |
| Event when the end credits begin, start a title on a paired TV | yes | yes | no |
| Events for added movies and episodes | yes, up to 15 minutes later | yes | yes |
| Events for removed items | no | yes | no |
| Library size | yes | no | no |
| Scan libraries | yes | **no** | no |
| Refresh metadata | yes | **no** | no |

ha-silo does not ask what kind of key it was given. It tries what the key can do
and creates only the entities the key can serve.

## Why two keys?

No single key covers the whole table. Silo opens its live event stream only for a
key **with** scopes, and allows scans and metadata refreshes only for a key
**without** them. ha-silo can therefore use two keys together and picks the right
one for each request. If both can do something, the first one does it. Watched marks
and favorites belong to a person, so they are only ever written with a key of the
account whose key reads the library.

One key is enough to start. You can add the second later by reconfiguring the
integration.

## What each scope is for

| Scope | What ha-silo uses it for |
|---|---|
| `admin:monitor:read` | Who is watching, live updates, server health, users, devices, media requests, problem reports, watch time |
| `admin:sessions:control` | Pause, resume, stop, messages, end session. Needs `admin:monitor:read` as well, to find the sessions |
| `catalog:read` | Library counts, latest items, search, item details, the library card, the media browser, the event when the end credits begin |
| `watch:write` | Mark as watched, set favorite |
| `watch:read` | Not used by this version, but part of the key ha-silo creates |

The two `admin:` scopes only work in a key that belongs to an administrator
account.

## Where to create a key

- **Administrators:** in Silo's web app, on the API keys page of the
  administration (`/admin/api-keys`).
- **Other accounts:** on the **API Keys** page of the account settings. The page is
  there once an administrator has turned on **Let users create API keys**, on the
  **Sign-in** page of the administration. Such a key always has at least one scope.

Silo shows the full key only once, so copy it right away.

## The key ha-silo creates

If you enter an administrator's key without scopes, the next step offers
**Create the second key for me**. You get the same offer when you reconfigure an
integration that has only such a key. ha-silo then creates a key named
"Home Assistant (ha-silo)" with the five scopes above. It creates nothing unless you
turn this on.

ha-silo deletes that key from Silo again when:

- you remove the integration;
- you replace the second key with another one, or remove it;
- you close the setup before it is finished, or paste a key of your own after all.

It needs a first key with full access to do so. If the deletion fails, the Home
Assistant log says so and names the label of the key, and you have to delete it in
Silo yourself. The same is true if Home Assistant stops while the setup is still
open: then the key stays, and nothing reports it.

ha-silo never deletes a key you created yourself.

## What you hand over

- **A key without scopes on an administrator account can do nearly everything that
  administrator can.** Treat it like a password.
- **A key can act as every profile of its account, also one that is protected by a
  PIN.** Administrators of your Home Assistant, and every automation, can search the
  library and change watched marks and favorites as any of those profiles. Other users
  can do that only as the profiles that are
  [released for the dashboard](setup.md#options). A key that was created for a single
  profile acts only as that profile and has no administrator access.
- ha-silo sends the keys only to the server address you entered. If that address
  redirects, it follows only the step from `http` to `https` on the same host.
