# DMZ 3.0 (alpha) commands and permissions

Only for patrons, testers and staff. In 3.0 every command lives under one root, `/dmz <subcommand>`. The 2.2 names (`/dmzreload`, `/dmzconfig`, `/dmzrestoreupdate`, `/dmzdebug`) don't exist in 3.0.

- `/dmz reload [config|content|all]`: reload the server config and/or the content (races, story, techniques...).
- `/dmz config [<section>.<key> [value]]`: list the config sections, show a key, or set it (shows an error and changes nothing if the value is invalid).
- `/dmz config content <file> [<key> [value]]`: list the keys of a content file in the config folder, show one, or set it (the content reloads by itself).
- `/dmz content diff <file>`: list the values of a config/content file that differ from the mod's defaults.
- `/dmz restoreupdate`, then confirm within 15 seconds: restores the default story and wishes folders.
- `/dmz storage status|save`: the storage backend status, or save now.
- `/dmz ap get|set|add <players> [amount]`, `/dmz zeni get|set|add <players> [amount]`: Attribute Points and Zeni.
- `/dmz report`: writes a debug report file and prints its path in chat.
- `/dmz debug ...`: debug tools.

Permissions are nodes under `dragonminez.command.<area>` (e.g. `dragonminez.command.reload.config`, `...config.view`, `...config.set`, `...ap.set`). Without a permissions mod they need op level 2 (game master); with a permissions mod, grant the node.

Keywords: commands, /dmz, dmz reload, dmz config, dmz restoreupdate, dmz content diff, dmz storage, dmz ap, dmz zeni, dmz report, permissions, permission nodes, luckperms, op level, dmzreload 3.0, dmzconfig 3.0, no permission
