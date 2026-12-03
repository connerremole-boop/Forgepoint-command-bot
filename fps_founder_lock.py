"""Founder-only #leadership access with a named member denied.
Only the requested text channel is modified. Preview before explicit apply.
Discord Administrators/server owner bypass channel permission overwrites.
"""
import asyncio
import logging

import discord
from discord import app_commands

from fps_channel_lock import WRITE_FLAGS

log = logging.getLogger("fps.founder_lock")
ALLOWED_FOUNDER_NAMES = {"founder", "fps founder"}


def copy_overwrite(overwrite):
    return discord.PermissionOverwrite.from_pair(*overwrite.pair())


def new_leadership_overwrites(channel, guild, founder, excluded):
    """Only Founder and the bot can normally view/write; Jadon is explicitly denied."""
    result = {target: copy_overwrite(ow) for target, ow in channel.overwrites.items()}
    visibility_and_chat = ("view_channel", "read_message_history") + WRITE_FLAGS
    base = result.get(guild.default_role, discord.PermissionOverwrite())
    for flag in visibility_and_chat:
        setattr(base, flag, False)
    result[guild.default_role] = base

    # Remove existing explicit allows on roles and individuals (e.g. FPS Command,
    # FPS Team Leader, or member-specific exceptions) that could reveal the chat.
    protected_ids = {guild.default_role.id, founder.id, excluded.id}
    if guild.me:
        protected_ids.add(guild.me.id)
    for target, ow in result.items():
        if target.id in protected_ids:
            continue
        for flag in visibility_and_chat:
            if getattr(ow, flag) is True:
                setattr(ow, flag, None)

    allowed = result.get(founder, discord.PermissionOverwrite())
    for flag in visibility_and_chat:
        setattr(allowed, flag, True)
    result[founder] = allowed

    # An explicit member denial wins against all ordinary role allows, even
    # if the excluded member later receives the Founder role.
    denied = result.get(excluded, discord.PermissionOverwrite())
    for flag in visibility_and_chat:
        setattr(denied, flag, False)
    result[excluded] = denied

    if guild.me:
        bot_ow = result.get(guild.me, discord.PermissionOverwrite())
        bot_ow.view_channel = True
        bot_ow.read_message_history = True
        bot_ow.send_messages = True
        bot_ow.send_messages_in_threads = True
        bot_ow.embed_links = True
        bot_ow.use_application_commands = True
        result[guild.me] = bot_ow
    return result


def register_founder_lock(bot, is_admin, reply, guild_id=0):
    lock = asyncio.Lock()

    @bot.tree.command(
        name="lock_leadership",
        description="Preview or restrict #leadership to a Founder role, excluding a named member",
    )
    @app_commands.guild_only()
    @app_commands.describe(
        founder="Select the existing Founder role that should have access",
        excluded="Select Jadon (the exact Discord member to deny)",
        confirm="False previews only; True applies #leadership access restrictions",
    )
    async def lock_leadership(
        interaction: discord.Interaction,
        founder: discord.Role,
        excluded: discord.Member,
        confirm: bool = False,
    ):
        guild = interaction.guild
        if guild is None or (guild_id and guild.id != guild_id):
            return await reply(interaction, "Run this in the configured FPS server.")
        if not is_admin(interaction):
            return await reply(interaction, "Only a Discord server administrator may lock #leadership.")
        if founder.name.casefold().strip() not in ALLOWED_FOUNDER_NAMES:
            return await reply(interaction, "Select your role named Founder or FPS Founder. Nothing changed.")
        if founder.id == guild.default_role.id or (guild.me and excluded.id == guild.me.id):
            return await reply(interaction, "Invalid Founder role or excluded member. Nothing changed.")
        channel = discord.utils.get(guild.text_channels, name="leadership")
        if channel is None:
            return await reply(interaction, "Couldn't find the existing #leadership text channel. Nothing changed.")

        if excluded.id == guild.owner_id or excluded.guild_permissions.administrator:
            return await reply(
                interaction,
                "Cannot guarantee exclusion: this member is the server owner or has "
                "Administrator permission. Remove that access first. No changes made."
            )

        already_founder = founder in excluded.roles
        preview = (
            "**FOUNDER-ONLY LEADERSHIP PREVIEW**\n"
            "Channel: {}\nAllowed role: {} (ID {})\n"
            "Excluded account: {} (ID {})\n"
            "Access: @everyone denied; unrelated role/member allows cleared; "
            "Founder allowed; the selected member explicitly denied; bot retained.\n"
            "Excluded account currently has Founder: **{}**.\n"
            "Server owner and other Administrators always bypass this restriction.\n"
            "No other channels, roles, or messages will be modified."
        ).format(channel.mention, founder.mention, founder.id,
                 discord.utils.escape_markdown(str(excluded)), excluded.id,
                 "yes (but the member-specific denial takes precedence)" if already_founder else "no")
        if not confirm:
            return await reply(interaction, preview + "\n\nUse the same options with `confirm:true` to apply.")

        me = guild.me
        if me is None or not (me.guild_permissions.manage_channels and
                              me.guild_permissions.manage_roles and
                              channel.permissions_for(me).manage_channels):
            return await reply(interaction, "Bot needs Manage Channels and Manage Roles to edit #leadership.")
        async with lock:
            try:
                overwrites = new_leadership_overwrites(channel, guild, founder, excluded)
                if len(overwrites) > 100:
                    return await reply(interaction, "Too many Discord permission overrides. No changes made.")
                if channel.overwrites != overwrites:
                    await channel.edit(
                        overwrites=overwrites,
                        sync_permissions=False,
                        reason="FPS founder-only leadership; explicitly exclude member {}".format(excluded.id),
                    )
                current = guild.get_channel(channel.id) or channel
                blocked = not current.permissions_for(excluded).view_channel
                allowed = current.permissions_for(founder).view_channel
                if blocked and allowed:
                    return await reply(
                        interaction,
                        "✅ #leadership restricted to {} and the bot; {} explicitly denied. "
                        "Verified their effective channel access. "
                        "Other Discord Administrators/server owner retain bypass access."
                        .format(founder.mention, discord.utils.escape_markdown(str(excluded))),
                    )
                return await reply(
                    interaction,
                    "⚠️ #leadership permissions were updated, but the effective access check "
                    "was inconclusive (Founder permitted: {}; excluded blocked: {}). "
                    "Inspect the live channel permissions immediately."
                    .format(allowed, blocked),
                )
            except discord.Forbidden:
                return await reply(interaction, "Discord denied the permission update. Check the bot's role and channel rights.")
            except discord.HTTPException:
                log.exception("Failed to lock #leadership")
                return await reply(interaction, "Discord failed to apply the leadership privacy settings. No success confirmed.")
