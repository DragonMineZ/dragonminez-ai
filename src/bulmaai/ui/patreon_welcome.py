"""The Patreon welcome DM, per tier and per change (new patron, upgrade, downgrade), plus the DM for a role the
Patreon bot took from someone Patreon still reports as paying."""

import discord

from bulmaai.ui.patreon_views import welcome_buttons
from bulmaai.ui.v2 import card, head
from bulmaai.utils.i18n import t, table

PATREON_COLOUR = discord.Colour.from_rgb(255, 85, 0)
PATREON_APPS_URL = "https://www.patreon.com/settings/apps"
KINDS = ("new", "upgrade", "downgrade")
BETA_TIERS = ("contributor", "benefactor")
STEPS = {
    "supporter": ("step_chat", "step_upgrade", "step_help"),
    "contributor": ("step_chat", "step_verify", "step_download", "step_gift", "step_help"),
    "benefactor": ("step_chat", "step_verify", "step_download", "step_gift", "step_perks", "step_help"),
}

TEXT = table({
    "en": {
        "tier_supporter": "Supporter",
        "tier_contributor": "Contributor",
        "tier_benefactor": "Benefactor",
        "head_new": "## 🎉 Welcome to the DragonMineZ Patreon, {name}!",
        "head_upgrade": "## ⬆️ You're now {tier}, {name}!",
        "head_downgrade": "## You're now {tier}, {name}",
        "intro_new": "Thank you for supporting DragonMineZ! You now have the {role} role on our Discord.",
        "intro_upgrade": "Thank you for the upgrade! Your role is now {role}.",
        "intro_downgrade": "Thanks for staying with us! Your role is now {role}.",
        "gets": "**What {tier} gets you**",
        "perks_supporter": "• The {role} role and the patron channels\n"
        "• Beta/alpha access isn't included: it starts at **Contributor**",
        "perks_contributor": "• Beta/alpha builds and the latest dev builds\n• Beta access for 1 friend",
        "perks_benefactor": "• Beta/alpha builds and the latest dev builds\n• Beta access for 2 friends\n"
        "• 3 one-time perks made for you: a custom outfit, a hairstyle and an NPC skin",
        "downgrade_supporter": "Beta access isn't part of Supporter, so your beta whitelist and the friends you "
        "gifted it to are removed. Perks you already claimed stay yours.",
        "downgrade_other": "Perks you already claimed stay yours.",
        "steps": "**Getting started on Discord**",
        "step_chat": "Say hi to the other patrons in {chat}.",
        "step_upgrade": "Want the betas? Move up to **Contributor** on Patreon any time.",
        "step_verify": "**Get beta access:** press **{verify}** below, or run "
        "`/patreon beta-access username:<your Minecraft username>` in the server. You sign in with Patreon once and "
        "your username is whitelisted automatically.",
        "step_download": "**Download:** builds are posted in {downloads}. Press **Get download link** under one; "
        "each link works once per build.",
        "step_gift": "**Gift a friend:** `/patreon gift username:<their Minecraft username> recipient:@friend`. "
        "Leave `recipient` empty to use the slot for a second Minecraft name of your own.",
        "step_perks": "**Claim your perks:** open a ticket, pick **Patreon & Beta Access**, then **🎨 Claim a perk**. "
        "Each perk is claimed once and stays yours.",
        "step_help": "**Need help?** Open a ticket and pick **Patreon & Beta Access**.",
        "the_chat": "the patron chat",
        "the_downloads": "the downloads channel",
        "footer": "-# DragonMineZ Patreon",
        "verify": "Verify & Get Beta Access",
        "downloads": "Open Downloads Channel",
        "lost_head": "## Your Patreon role was removed",
        "lost_body": "Patreon took the {role} role away on our Discord, but your membership still shows as active "
        "and paid there, so this looks like a Patreon sync glitch.",
        "lost_beta": "Your beta access isn't affected.",
        "lost_fix": "**How to fix it:** on Patreon, open **Settings → Connected apps**, disconnect Discord and connect "
        "it again. The role usually comes back within a few minutes. Still missing after an hour? Open a ticket and "
        "pick **Patreon & Beta Access**.",
        "lost_button": "Open Patreon connected apps",
    },
    "es": {
        "tier_supporter": "Supporter",
        "tier_contributor": "Contributor",
        "tier_benefactor": "Benefactor",
        "head_new": "## 🎉 ¡Te damos la bienvenida al Patreon de DragonMineZ, {name}!",
        "head_upgrade": "## ⬆️ ¡Ahora eres {tier}, {name}!",
        "head_downgrade": "## Ahora eres {tier}, {name}",
        "intro_new": "¡Gracias por apoyar a DragonMineZ! Ya tienes el rol {role} en nuestro Discord.",
        "intro_upgrade": "¡Gracias por subir de nivel! Tu rol ahora es {role}.",
        "intro_downgrade": "¡Gracias por seguir con nosotros! Tu rol ahora es {role}.",
        "gets": "**Lo que incluye {tier}**",
        "perks_supporter": "• El rol {role} y los canales de patrons\n"
        "• No incluye acceso a las betas/alphas: empieza en **Contributor**",
        "perks_contributor": "• Las betas/alphas y las últimas builds de desarrollo\n• Acceso beta para 1 amigo",
        "perks_benefactor": "• Las betas/alphas y las últimas builds de desarrollo\n• Acceso beta para 2 amigos\n"
        "• 3 recompensas únicas hechas para ti: un atuendo, un peinado y una skin de NPC",
        "downgrade_supporter": "Supporter no incluye el acceso beta, así que se quitan tu lugar en la whitelist beta "
        "y los amigos a los que se lo regalaste. Las recompensas que ya pediste siguen siendo tuyas.",
        "downgrade_other": "Las recompensas que ya pediste siguen siendo tuyas.",
        "steps": "**Primeros pasos en Discord**",
        "step_chat": "Saluda a los demás patrons en {chat}.",
        "step_upgrade": "¿Quieres las betas? Sube a **Contributor** en Patreon cuando quieras.",
        "step_verify": "**Obtén el acceso beta:** presiona **{verify}** abajo, o usa "
        "`/patreon beta-access username:<tu usuario de Minecraft>` en el servidor. Inicias sesión con Patreon una "
        "sola vez y tu usuario entra a la whitelist automáticamente.",
        "step_download": "**Descarga:** las builds se publican en {downloads}. Presiona **Get download link** debajo "
        "de una; cada enlace funciona una vez por build.",
        "step_gift": "**Regálale el acceso a un amigo:** `/patreon gift username:<su usuario de Minecraft> "
        "recipient:@amigo`. Deja `recipient` vacío para usarlo en un segundo nombre de Minecraft tuyo.",
        "step_perks": "**Pide tus recompensas:** abre un ticket, elige **Patreon & Beta Access** y luego **🎨 Claim a "
        "perk**. Cada recompensa se pide una vez y es tuya para siempre.",
        "step_help": "**¿Necesitas ayuda?** Abre un ticket y elige **Patreon & Beta Access**.",
        "the_chat": "el chat de patrons",
        "the_downloads": "el canal de descargas",
        "footer": "-# DragonMineZ Patreon",
        "verify": "Verificar y obtener acceso beta",
        "downloads": "Abrir canal de descargas",
        "lost_head": "## Se quitó tu rol de Patreon",
        "lost_body": "Patreon te quitó el rol {role} en nuestro Discord, pero allí tu membresía sigue activa y pagada, "
        "así que parece una falla de sincronización de Patreon.",
        "lost_beta": "Tu acceso beta no se ve afectado.",
        "lost_fix": "**Cómo arreglarlo:** en Patreon, abre **Settings → Connected apps**, desconecta Discord y vuelve "
        "a conectarlo. El rol suele volver en unos minutos. ¿Sigue sin aparecer después de una hora? Abre un ticket y "
        "elige **Patreon & Beta Access**.",
        "lost_button": "Abrir apps conectadas de Patreon",
    },
    "pt": {
        "tier_supporter": "Supporter",
        "tier_contributor": "Contributor",
        "tier_benefactor": "Benefactor",
        "head_new": "## 🎉 Boas-vindas ao Patreon do DragonMineZ, {name}!",
        "head_upgrade": "## ⬆️ Agora você é {tier}, {name}!",
        "head_downgrade": "## Agora você é {tier}, {name}",
        "intro_new": "Obrigado por apoiar o DragonMineZ! Você agora tem o cargo {role} no nosso Discord.",
        "intro_upgrade": "Obrigado pelo upgrade! Seu cargo agora é {role}.",
        "intro_downgrade": "Obrigado por continuar com a gente! Seu cargo agora é {role}.",
        "gets": "**O que o {tier} inclui**",
        "perks_supporter": "• O cargo {role} e os canais de patrons\n"
        "• O acesso às betas/alphas não está incluído: ele começa no **Contributor**",
        "perks_contributor": "• As betas/alphas e as últimas builds de desenvolvimento\n• Acesso beta para 1 amigo",
        "perks_benefactor": "• As betas/alphas e as últimas builds de desenvolvimento\n• Acesso beta para 2 amigos\n"
        "• 3 recompensas únicas feitas para você: uma roupa, um penteado e uma skin de NPC",
        "downgrade_supporter": "O Supporter não inclui o acesso beta, então seu lugar na whitelist beta e os amigos "
        "que você presenteou são removidos. As recompensas que você já pediu continuam suas.",
        "downgrade_other": "As recompensas que você já pediu continuam suas.",
        "steps": "**Primeiros passos no Discord**",
        "step_chat": "Diga oi para os outros patrons em {chat}.",
        "step_upgrade": "Quer as betas? Suba para **Contributor** no Patreon quando quiser.",
        "step_verify": "**Pegue o acesso beta:** aperte **{verify}** abaixo, ou use "
        "`/patreon beta-access username:<seu usuário do Minecraft>` no servidor. Você entra com o Patreon uma vez só "
        "e seu usuário vai para a whitelist automaticamente.",
        "step_download": "**Download:** as builds são postadas em {downloads}. Aperte **Get download link** embaixo "
        "de uma; cada link funciona uma vez por build.",
        "step_gift": "**Presenteie um amigo:** `/patreon gift username:<usuário do Minecraft dele> recipient:@amigo`. "
        "Deixe `recipient` vazio para usar a vaga em um segundo nome de Minecraft seu.",
        "step_perks": "**Pegue suas recompensas:** abra um ticket, escolha **Patreon & Beta Access** e depois "
        "**🎨 Claim a perk**. Cada recompensa é pedida uma vez e fica sua.",
        "step_help": "**Precisa de ajuda?** Abra um ticket e escolha **Patreon & Beta Access**.",
        "the_chat": "o chat dos patrons",
        "the_downloads": "o canal de downloads",
        "footer": "-# DragonMineZ Patreon",
        "verify": "Verificar e pegar acesso beta",
        "downloads": "Abrir canal de downloads",
        "lost_head": "## Seu cargo do Patreon foi removido",
        "lost_body": "O Patreon tirou o cargo {role} no nosso Discord, mas lá sua assinatura continua ativa e paga, "
        "então parece uma falha de sincronização do Patreon.",
        "lost_beta": "Seu acesso beta não foi afetado.",
        "lost_fix": "**Como resolver:** no Patreon, abra **Settings → Connected apps**, desconecte o Discord e conecte "
        "de novo. O cargo costuma voltar em poucos minutos. Ainda sem ele depois de uma hora? Abra um ticket e "
        "escolha **Patreon & Beta Access**.",
        "lost_button": "Abrir apps conectados do Patreon",
    },
})


def _channel(channel_id: int | None, fallback_key: str, language: str) -> str:
    return f"<#{channel_id}>" if channel_id else t(TEXT, fallback_key, language)


def welcome_card(
    *,
    member,
    role,
    tier: str,
    kind: str,
    language: str,
    chat_channel_id: int | None,
    downloads_channel_id: int | None,
    mention: bool = False,
) -> discord.ui.DesignerView:
    """The welcome DM for a patron who just got, or moved to, `tier` (kind new / upgrade / downgrade)."""
    tier_name = t(TEXT, f"tier_{tier}", language)
    values = {"name": member.display_name, "tier": tier_name, "role": role.mention}
    fills = {
        "chat": _channel(chat_channel_id, "the_chat", language),
        "downloads": _channel(downloads_channel_id, "the_downloads", language),
        "verify": t(TEXT, "verify", language),
    }
    steps = "\n".join(
        f"{number}. {t(TEXT, key, language, **fills)}" for number, key in enumerate(STEPS[tier], start=1)
    )
    note = None
    if kind == "downgrade":
        note = t(TEXT, "downgrade_supporter" if tier == "supporter" else "downgrade_other", language)
    buttons = None
    if tier in BETA_TIERS:
        guild_id = getattr(getattr(member, "guild", None), "id", None)
        buttons = welcome_buttons(
            downloads_channel_url=f"https://discord.com/channels/{guild_id}/{downloads_channel_id}"
            if guild_id and downloads_channel_id else None,
            verify_label=fills["verify"],
            downloads_label=t(TEXT, "downloads", language),
        )
    return card(
        f"<@{member.id}>" if mention else None,
        head(
            f"{t(TEXT, f'head_{kind}', language, **values)}\n{t(TEXT, f'intro_{kind}', language, **values)}",
            member.display_avatar.url,
        ),
        discord.ui.Separator(),
        f"{t(TEXT, 'gets', language, tier=tier_name)}\n{t(TEXT, f'perks_{tier}', language, role=role.mention)}",
        note,
        f"{t(TEXT, 'steps', language)}\n{steps}",
        t(TEXT, "footer", language),
        color=PATREON_COLOUR,
        buttons=buttons,
    )


def role_lost_card(*, role, tier: str, language: str) -> discord.ui.DesignerView:
    """DM for a paying patron whose tier role the Patreon bot just removed."""
    body = t(TEXT, "lost_body", language, role=f"**{role.name}**")
    beta = t(TEXT, "lost_beta", language) if tier in BETA_TIERS else None
    return card(
        f"{t(TEXT, 'lost_head', language)}\n{body}",
        beta,
        t(TEXT, "lost_fix", language),
        t(TEXT, "footer", language),
        color=PATREON_COLOUR,
        buttons=[discord.ui.Button(label=t(TEXT, "lost_button", language), url=PATREON_APPS_URL)],
    )
