"""/dnd: staff mark themselves as not available; a member who pings them gets a short notice, nothing else."""

import logging

import discord
from discord.ext import commands

from bulmaai.services import staff_dnd
from bulmaai.utils.i18n import described, reader_language, t, table
from bulmaai.utils.permissions import has_staff_rank, in_main_guild, pinged_staff_ids

log = logging.getLogger(__name__)

NOTICE_SECONDS = 7
NOTICE = (
    "-# 🔕 You've pinged a staff member who is on **Do Not Disturb**, so they may not be available right now. "
    "Please don't ping them again, they'll get to you as soon as they can. Thank you!\n"
    "-# *Has mencionado a alguien del staff que está en No molestar; puede que no esté disponible. "
    "Por favor, no vuelvas a mencionarle.*\n"
    "-# *Você marcou alguém da staff que está em Não perturbe; pode não estar disponível. "
    "Por favor, não marque de novo.*"
)

TEXT = table({
    "en": {
        "staff_only": "Only staff can use this.",
        "failed": "Couldn't change it right now.",
        "on": "🔕 Do Not Disturb is **on**. Members who ping you get a short notice asking them not to ping again. Run `/dnd` again to turn it off.",
        "off": "🔔 Do Not Disturb is **off**.",
    },
    "es": {
        "staff_only": "Solo el staff puede usar esto.",
        "failed": "No pude cambiarlo ahora.",
        "on": "🔕 No molestar está **activado**. Quien te mencione recibirá un aviso breve pidiéndole que no vuelva a hacerlo. Usa `/dnd` otra vez para desactivarlo.",
        "off": "🔔 No molestar está **desactivado**.",
    },
    "pt": {
        "staff_only": "Só a staff pode usar isso.",
        "failed": "Não consegui mudar isso agora.",
        "on": "🔕 Não perturbe está **ativado**. Quem te marcar recebe um aviso curto pedindo para não marcar de novo. Use `/dnd` de novo para desativar.",
        "off": "🔔 Não perturbe está **desativado**.",
    },
})
DESC = table({
    "en": {"dnd": "Staff: turn Do Not Disturb on or off (members who ping you get a notice)"},
    "es": {"dnd": "Staff: activa o desactiva No molestar (quien te mencione recibe un aviso)"},
    "pt": {"dnd": "Staff: ativa ou desativa Não perturbe (quem te marcar recebe um aviso)"},
})


class StaffDndCog(commands.Cog):
    def __init__(self, bot: discord.Bot):
        self.bot = bot

    @discord.slash_command(name="dnd", **described(DESC, "dnd"))
    async def dnd(self, ctx: discord.ApplicationContext):
        settings = self.bot.settings
        member = ctx.author
        language = reader_language(ctx, settings)
        if not (isinstance(member, discord.Member) and in_main_guild(member, settings) and has_staff_rank(member, settings)):
            return await ctx.respond(t(TEXT, "staff_only", language), ephemeral=True)
        try:
            on = await staff_dnd.toggle(member.id)
        except Exception:
            log.warning("/dnd failed", exc_info=True)
            return await ctx.respond(t(TEXT, "failed", language), ephemeral=True)
        await ctx.respond(t(TEXT, "on" if on else "off", language), ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        """Bots can't whisper to a plain message, so this is a reply nobody is pinged by, gone after a bit."""
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return
        settings = self.bot.settings
        if not settings.moderation_block_staff_ping:
            return
        staff_ids = pinged_staff_ids(message, settings)
        if not staff_ids:
            return
        try:
            if not await staff_dnd.any_on(staff_ids):
                return
            await message.reply(
                NOTICE,
                delete_after=NOTICE_SECONDS,
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            pass
        except Exception:
            log.warning("DND notice failed", exc_info=True)


def setup(bot: discord.Bot) -> None:
    bot.add_cog(StaffDndCog(bot))
