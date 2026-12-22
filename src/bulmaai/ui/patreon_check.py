"""The ticket panel's Patreon check: picking "Patreon & Beta Access" DMs the member what Patreon says about them and
the usual fix, with "Check again" (fresh Patreon data). Only after a check again that didn't fix it does the card offer
"Still need help", whose form notes the check was done."""

import discord

from bulmaai.services.patreon_members import PatreonMember, is_entitled
from bulmaai.ui.v2 import card
from bulmaai.utils.i18n import t, table

PATREON_COLOUR = discord.Colour.from_rgb(255, 85, 0)

HAS_ROLE = "has_role"
ENTITLED_NO_ROLE = "entitled_no_role"
NOT_ENTITLED = "not_entitled"
NOT_FOUND = "not_found"
DIAGNOSES = (HAS_ROLE, ENTITLED_NO_ROLE, NOT_ENTITLED, NOT_FOUND)

RECHECK_PREFIX = "patreon_recheck:"
TICKET_PREFIX = "patreon_ticket:"

TEXT = table({
    "en": {
        "title": "### 🔎 Quick Patreon check",
        HAS_ROLE: "You already have the Patreon role. For beta access, run `/patreon beta-access` with your "
        "Minecraft username, or press **Verify & Get Beta Access** on the welcome DM.",
        ENTITLED_NO_ROLE: "Patreon shows you as an active patron ({tiers}), so you're entitled to the role. The "
        "Patreon bot gives it and it usually shows up within a few minutes. Still missing after an hour? On Patreon "
        "open **Settings → Connected apps → Discord**, disconnect and connect again.",
        NOT_ENTITLED: "Your Discord account is connected on Patreon, but Patreon says **{status}**, so the role "
        "isn't due right now. It comes back on its own once a payment on an eligible tier goes through.",
        NOT_FOUND: "No Patreon account has this Discord account connected, so the Patreon bot can't give you the "
        "role. On Patreon open **Settings → Connected apps** and connect Discord (this account); the role follows "
        "within a few minutes. If you connected a different Discord account, that one has the role.",
        "footer": "-# Still not fixed? Open a ticket and the team will check.",
        "footer_first": "-# Did the steps? Press **Check again** and I'll look at Patreon again. If it's still not "
        "fixed, you can open a ticket.",
        "perks": "🎨 Your tier also includes perks (custom hairstyle, clothing, NPC skin). Press **Claim a perk** to redeem them.",
        "recheck": "Check again",
        "button": "Still need help",
        "dm_sent": "📬 I sent you the Patreon check in DMs: {url}",
        "dms_closed": "I couldn't DM you, so I can't walk you through the fix. Turn on **Direct Messages** for this "
        "server (click the server name → **Privacy Settings**), then pick **Patreon & Beta Access** again.",
        "join_first": "Join the DragonMineZ server first, then pick **Patreon & Beta Access** on the ticket panel.",
        "tiers_none": "no tier listed",
        "active_patron": "active, but on a tier without the role",
        "declined_patron": "your last payment was declined",
        "former_patron": "you're a former patron",
    },
    "es": {
        "title": "### 🔎 Revisión rápida de Patreon",
        HAS_ROLE: "Ya tienes el rol de Patreon. Para el acceso beta, usa `/patreon beta-access` con tu usuario de "
        "Minecraft, o pulsa **Verify & Get Beta Access** en el MD de bienvenida.",
        ENTITLED_NO_ROLE: "Patreon te muestra como patrocinador activo ({tiers}), así que te corresponde el rol. Lo "
        "da el bot de Patreon y suele aparecer en unos minutos. ¿Sigue sin aparecer después de una hora? En Patreon "
        "abre **Configuración → Apps conectadas → Discord**, desconéctalo y vuelve a conectarlo.",
        NOT_ENTITLED: "Tu cuenta de Discord está conectada en Patreon, pero Patreon dice **{status}**, así que el rol "
        "no corresponde ahora. Vuelve solo cuando se procese un pago en un nivel que lo incluya.",
        NOT_FOUND: "Ninguna cuenta de Patreon tiene esta cuenta de Discord conectada, así que el bot de Patreon no "
        "puede darte el rol. En Patreon abre **Configuración → Apps conectadas** y conecta Discord (esta cuenta); el "
        "rol llega en unos minutos. Si conectaste otra cuenta de Discord, esa es la que tiene el rol.",
        "footer": "-# ¿Sigue sin arreglarse? Abre un ticket y el equipo lo revisará.",
        "footer_first": "-# ¿Hiciste los pasos? Pulsa **Revisar de nuevo** y vuelvo a consultar Patreon. Si sigue "
        "sin arreglarse, podrás abrir un ticket.",
        "perks": "🎨 Tu nivel también incluye beneficios (peinado, ropa, skin de NPC). Pulsa **Reclamar un beneficio** para pedirlos.",
        "recheck": "Revisar de nuevo",
        "button": "Aún necesito ayuda",
        "dm_sent": "📬 Te mandé la revisión de Patreon por MD: {url}",
        "dms_closed": "No pude mandarte un MD, así que no puedo guiarte con el arreglo. Activa los **Mensajes "
        "directos** de este servidor (clic en el nombre del servidor → **Ajustes de privacidad**) y vuelve a elegir "
        "**Patreon & Beta Access**.",
        "join_first": "Primero únete al servidor de DragonMineZ y luego elige **Patreon & Beta Access** en el panel "
        "de tickets.",
        "tiers_none": "sin nivel",
        "active_patron": "activo, pero en un nivel sin el rol",
        "declined_patron": "tu último pago fue rechazado",
        "former_patron": "eres un ex patrocinador",
    },
    "pt": {
        "title": "### 🔎 Verificação rápida do Patreon",
        HAS_ROLE: "Você já tem o cargo do Patreon. Para o acesso beta, use `/patreon beta-access` com seu usuário do "
        "Minecraft, ou aperte **Verify & Get Beta Access** na DM de boas-vindas.",
        ENTITLED_NO_ROLE: "O Patreon mostra você como apoiador ativo ({tiers}), então o cargo é seu. Quem dá o cargo "
        "é o bot do Patreon e ele costuma aparecer em poucos minutos. Ainda não apareceu depois de uma hora? No "
        "Patreon abra **Configurações → Apps conectados → Discord**, desconecte e conecte de novo.",
        NOT_ENTITLED: "Sua conta do Discord está conectada no Patreon, mas o Patreon diz **{status}**, então o cargo "
        "não vale agora. Ele volta sozinho quando um pagamento num nível que o inclui for aprovado.",
        NOT_FOUND: "Nenhuma conta do Patreon tem esta conta do Discord conectada, então o bot do Patreon não consegue "
        "te dar o cargo. No Patreon abra **Configurações → Apps conectados** e conecte o Discord (esta conta); o "
        "cargo chega em poucos minutos. Se você conectou outra conta do Discord, é ela que tem o cargo.",
        "footer": "-# Ainda não resolveu? Abra um ticket e a equipe vai verificar.",
        "footer_first": "-# Fez os passos? Aperte **Verificar de novo** e eu olho o Patreon de novo. Se ainda não "
        "resolver, você poderá abrir um ticket.",
        "perks": "🎨 Seu nível também inclui benefícios (penteado, roupa, skin de NPC). Aperte **Resgatar um benefício** para pedir os seus.",
        "recheck": "Verificar de novo",
        "button": "Ainda preciso de ajuda",
        "dm_sent": "📬 Te mandei a verificação do Patreon por DM: {url}",
        "dms_closed": "Não consegui te mandar DM, então não posso te guiar no conserto. Ative as **Mensagens "
        "diretas** deste servidor (clique no nome do servidor → **Configurações de privacidade**) e escolha "
        "**Patreon & Beta Access** de novo.",
        "join_first": "Entre no servidor do DragonMineZ primeiro e depois escolha **Patreon & Beta Access** no "
        "painel de tickets.",
        "tiers_none": "sem nível",
        "active_patron": "ativo, mas num nível sem o cargo",
        "declined_patron": "seu último pagamento foi recusado",
        "former_patron": "você é um ex-apoiador",
    },
})


def diagnose(*, has_role: bool, member: PatreonMember | None, eligible_tier_ids) -> str:
    if has_role:
        return HAS_ROLE
    if member is None:
        return NOT_FOUND
    return ENTITLED_NO_ROLE if is_entitled(member, eligible_tier_ids) else NOT_ENTITLED


# The ticket's request card and the AI read this (English, like the form's labels), so the first answer doesn't
# repeat the steps the member already went through.
NOTE_LABEL = "Patreon check"
NOTE = "Already did the bot's Patreon check in DMs and checked again; still not fixed (result: {diagnosis})."


def recheck_custom_id(language: str) -> str:
    return f"{RECHECK_PREFIX}{language}"


def ticket_custom_id(language: str, diagnosis: str) -> str:
    return f"{TICKET_PREFIX}{language}:{diagnosis}"


def parse_ticket_custom_id(custom_id: str) -> tuple[str, str]:
    """(language, diagnosis) of a "Still need help" button; unknown parts come back empty."""
    language, _, diagnosis = custom_id.removeprefix(TICKET_PREFIX).partition(":")
    return language, diagnosis if diagnosis in DIAGNOSES else ""


def check_card(
    diagnosis: str,
    member: PatreonMember | None,
    language: str,
    *,
    rechecked: bool,
    claim_button: discord.ui.Button | None = None,
):
    """The DM card. Before a check again only "Check again"; after one, "Still need help" too."""
    tiers = ", ".join(member.tier_titles) if member and member.tier_titles else t(TEXT, "tiers_none", language)
    status = (member.patron_status if member else None) or ""
    status_text = t(TEXT, status, language) if status in TEXT["en"] else status
    body = t(TEXT, diagnosis, language, tiers=tiers, status=status_text)
    if claim_button:
        body += "\n\n" + t(TEXT, "perks", language)
    buttons = [claim_button] if claim_button else []
    buttons.append(discord.ui.Button(
        label=t(TEXT, "recheck", language), emoji="🔄", style=discord.ButtonStyle.primary,
        custom_id=recheck_custom_id(language),
    ))
    if rechecked:
        buttons.append(discord.ui.Button(
            label=t(TEXT, "button", language), emoji="🎫", style=discord.ButtonStyle.secondary,
            custom_id=ticket_custom_id(language, diagnosis),
        ))
    footer = t(TEXT, "footer" if rechecked else "footer_first", language)
    return card(t(TEXT, "title", language), body, footer, color=PATREON_COLOUR, buttons=buttons)
