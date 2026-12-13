# DMZ 3.0 (alpha/beta) "not allowed to play this Beta/Alpha version" kick

Builds whose version contains `-alpha` or `-beta` check every player on join against the beta whitelist. A player who isn't on it is disconnected with "You are not allowed to play this Beta/Alpha version", their Minecraft nickname and a "Verify here" button.

- The check is online: the whitelist is fetched from our server, so the mod itself says an active internet connection is required, even in singleplayer.
- Only the Minecraft username is checked, nothing else.
- Fix for patrons: Contributor and Benefactor tiers have beta access. Link Patreon to Discord, then run `/patreon beta-access username:<exact Minecraft name>` in the server (or use "Verify here" on the kick screen).
- After being whitelisted, just join again: no game restart needed.
- The name must match the account being played, spelled exactly. A gifted slot (`/patreon gift`) only whitelists that Minecraft name.
- If the username is right, the pledge is active and it still refuses after a rejoin, open a Patreon & Beta Access ticket.

Keywords: not allowed to play, beta alpha version, kicked on join, whitelist, beta whitelist, verify here, early access, can't join, disconnected, internet connection required, singleplayer, patreon beta access, allowed_betatesters, beta-access
