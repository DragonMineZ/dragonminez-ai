# DMZ 3.0 (alpha) requirements and dependencies

Needs Minecraft 1.21.1 and Java 21, with Fabric or NeoForge. One jar per loader: `dragonminez-fabric-<version>.jar` or `dragonminez-neoforge-<version>.jar`. Use the one that matches the installed loader; the other one won't load.

- Fabric: Fabric Loader 0.20.1+ and Fabric API 0.116.17+1.21.1 or newer.
- NeoForge: 21.1.x (built on 21.1.264).
- Required on both: Player Animation Library 1.1.6+, GeckoLib 4.9.3+, TerraBlender 4.1.0.8+ and vparser 1.0.0+. All for 1.21.1. A missing or outdated one stops the game at startup and the error names it.
- DragonMineZ FX (`dmzfx`, the effects engine) is bundled inside the DMZ jar: players don't install it. Server and client must run the same DMZ build, because the effects network protocol must match exactly.
- Optional: Accessories (Fabric and NeoForge), Curios (NeoForge), Trinkets (Fabric), plus EMI and JEI recipe viewers.
- If Epic Fight or Better Combat is installed, DMZ's own melee combat turns itself off and lets them handle melee.
- vparser is a separate library mod that is not bundled in the DMZ jar. Its CurseForge page is https://www.curseforge.com/minecraft/mc-mods/vparser (download the build for 1.21.1 and the player's loader).

Keywords: requirements, dependencies, java 21, java 17, 1.21.1, fabric loader, fabric api, neoforge, geckolib, terrablender, player animation library, pal, vparser, dmzfx, missing dependency, mod won't load, which jar, wrong loader, curios, accessories, trinkets, emi, jei, epic fight, better combat
