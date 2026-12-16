"""Discord の Bot としてつなぐ(discord.py)。中身の判断は discord_bridge.DiscordBridge。"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from .discord_bridge import DiscordError

log = logging.getLogger("mcsm.discord")
NONE = discord.AllowedMentions.none()


def who(u) -> dict:
    return {"id": str(u.id), "name": getattr(u, "display_name", None) or u.name, "roles": [str(r.id) for r in getattr(u, "roles", [])]}


class ConfirmView(discord.ui.View):
    """停止・再起動の前に「本当に?」と聞く(押した本人にだけ見える)。"""

    def __init__(self, bot: BotTransport, action: str, server: str) -> None:
        super().__init__(timeout=120)
        self.bot, self.action, self.server = bot, action, server
        label = {"stop": "停止する", "restart": "再起動する"}[action]
        yes = discord.ui.Button(label=label, style=discord.ButtonStyle.danger)
        no = discord.ui.Button(label="やめる", style=discord.ButtonStyle.secondary)
        yes.callback = self._yes
        no.callback = self._no
        self.add_item(yes)
        self.add_item(no)

    async def _yes(self, inter: discord.Interaction) -> None:
        await inter.response.edit_message(content="操作しています…", view=None)
        await self.bot.do(inter, self.action, self.server, followup=True)

    async def _no(self, inter: discord.Interaction) -> None:
        await inter.response.edit_message(content="やめました", view=None)


class StatusView(discord.ui.View):
    def __init__(self, bot: BotTransport, rows: list[dict]) -> None:
        super().__init__(timeout=600)
        n = 0
        for r in rows:
            if not r["power"]:
                continue
            if r["state"] in ("STOPPED", "CRASHED"):
                acts = [("start", "を起動", discord.ButtonStyle.success)]
            elif r["state"] == "RUNNING":
                acts = [("restart", "を再起動", discord.ButtonStyle.secondary), ("stop", "を停止", discord.ButtonStyle.danger)]
            else:
                acts = []
            for action, label, style in acts:
                if n >= 25:
                    return
                b = discord.ui.Button(label=(r["name"] + label)[:80], style=style)
                b.callback = bot.button(action, r["name"])
                self.add_item(b)
                n += 1


class BotTransport:
    def __init__(self, bridge, token: str) -> None:
        self.bridge = bridge
        self.token = token
        self._task: asyncio.Task | None = None
        self._make(content=True)

    # ---------------- つなぐ ----------------
    def _make(self, content: bool) -> None:
        intents = discord.Intents.default()
        intents.message_content = content  # チャットとコンソールのチャンネルを読むのに要る(開発者ページでオンにする)
        self.content = content
        self.client = discord.Client(intents=intents, allowed_mentions=NONE)
        self.tree = app_commands.CommandTree(self.client)
        self._commands()
        self.client.event(self.on_ready)
        self.client.event(self.on_guild_join)
        self.client.event(self.on_message)

    async def start(self) -> None:
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        st = self.bridge.status
        try:
            await self.client.start(self.token)
        except discord.LoginFailure:
            st.update(state="error", error="トークンが正しくありません。開発者ページでトークンを作り直して貼ってください")
        except discord.PrivilegedIntentsRequired:
            if not self.content:
                st.update(state="error", error="Discord につながりませんでした(権限)")
                return
            # Message Content Intent がオフ: 通知とスラッシュコマンドだけで動かす
            await self.client.close()
            self._make(content=False)
            st["warning"] = (
                "開発者ページの Bot の「Message Content Intent」がオフなので、Discord → マイクラのチャットと"
                "コンソールのチャンネルは使えません。オンにしたら Discord 連携をオフ → オンにしてください"
            )
            await self._run()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.exception("Discord の Bot が止まりました")
            st.update(state="error", error=f"Discord につながりませんでした: {e}")

    async def close(self) -> None:
        await self.client.close()
        if self._task:
            self._task.cancel()

    async def on_ready(self) -> None:
        st = self.bridge.status
        st.update(state="ready", error="", bot=str(self.client.user), guilds=[g.name for g in self.client.guilds])
        if self.client.user and not self.bridge.cfg.get("app_id"):
            self.bridge.set_config(app_id=str(self.client.application_id or self.client.user.id))
        for g in self.client.guilds:
            await self._sync(g)

    async def on_guild_join(self, g: discord.Guild) -> None:
        self.bridge.status["guilds"] = [x.name for x in self.client.guilds]
        await self._sync(g)

    async def _sync(self, g: discord.Guild) -> None:
        """スラッシュコマンドはサーバーごとに入れる(すぐ使えるように)。"""
        try:
            self.tree.copy_global_to(guild=g)
            await self.tree.sync(guild=g)
        except discord.HTTPException as e:
            log.warning("%s にスラッシュコマンドを入れられませんでした: %s", g.name, e)

    def catalog(self) -> dict:
        """PC の画面で選ぶチャンネルとロール。"""
        chans, roles = [], []
        for g in self.client.guilds:
            me = g.me
            for ch in g.text_channels:
                p = ch.permissions_for(me) if me else None
                if p is None or (p.view_channel and p.send_messages):
                    chans.append({"guild": g.name, "id": str(ch.id), "name": ch.name})
            for r in g.roles:
                if r.is_default() or r.managed:
                    continue
                roles.append({"guild": g.name, "id": str(r.id), "name": r.name, "color": f"#{r.color.value:06x}" if r.color.value else ""})
        return {"channels": chans, "roles": roles}

    async def guild_members(self) -> list[dict]:
        """Discord サーバーの人(Bot は除く)。Gateway の intents は変えず、HTTP で取る
        (開発者ページで Server Members Intent がオフなら Discord が断る)。"""
        out = []
        for g in self.client.guilds:
            for m in await self.client.http.get_members(g.id, 1000, None):
                u = m["user"]
                if not u.get("bot"):
                    out.append({"id": str(u["id"]), "name": m.get("nick") or u.get("global_name") or u["username"], "guild": g.name})
        return out

    async def send(self, target: str, msg: dict) -> None:
        if not self.client.is_ready():
            return
        ch = self.client.get_channel(int(target))
        if ch is None:
            ch = await self.client.fetch_channel(int(target))
        embed = None
        if msg.get("embed"):
            e = msg["embed"]
            embed = discord.Embed(title=e.get("title"), description=e.get("description"), color=e.get("color"))
        await ch.send(content=msg.get("content"), embed=embed, allowed_mentions=NONE)

    # ---------------- 書き込み ----------------
    async def on_message(self, m: discord.Message) -> None:
        if m.author.bot or m.guild is None or not m.content:
            return
        reply = await self.bridge.on_message(str(m.channel.id), who(m.author), m.content)
        if reply:
            try:
                await m.reply(reply, delete_after=8, mention_author=False)
            except discord.HTTPException:
                pass

    # ---------------- スラッシュコマンド ----------------
    async def do(self, inter: discord.Interaction, action: str, server: str, arg: str = "", followup: bool = False) -> None:
        u = who(inter.user)
        try:
            self.bridge.check(u, action, server)
        except DiscordError as e:
            if followup:
                await inter.followup.send(e.message, ephemeral=True)
            else:
                await inter.response.send_message(e.message, ephemeral=True)
            return
        if not followup:
            await inter.response.defer(thinking=True)
        try:
            text = await self.bridge.run_action(u, action, server, arg)
        except DiscordError as e:
            text = e.message
        except Exception as e:  # サービス側の失敗(起動できない など)
            text = f"できませんでした: {getattr(e, 'message', None) or e}"
        await inter.followup.send(text, allowed_mentions=NONE)

    def button(self, action: str, server: str):
        async def cb(inter: discord.Interaction) -> None:
            if action in ("stop", "restart"):
                try:
                    self.bridge.check(who(inter.user), action, server)
                except DiscordError as e:
                    await inter.response.send_message(e.message, ephemeral=True)
                    return
                word = "停止" if action == "stop" else "再起動"
                await inter.response.send_message(f"{server} を{word}しますか?", view=ConfirmView(self, action, server), ephemeral=True)
            else:
                await self.do(inter, action, server)

        return cb

    def _commands(self) -> None:
        bridge = self.bridge
        grp = app_commands.Group(name="mcsm", description="MCSM のマイクラサーバー")

        async def servers_ac(inter: discord.Interaction, current: str):
            return [
                app_commands.Choice(name=s["name"][:100], value=s["name"][:100])
                for s in bridge.visible_servers(who(inter.user))
                if current.lower() in s["name"].lower()
            ][:25]

        @grp.command(name="status", description="サーバーの状況")
        async def status(inter: discord.Interaction) -> None:
            rows = bridge.status_rows(who(inter.user))
            if not rows:
                await inter.response.send_message("見られるサーバーがありません", ephemeral=True)
                return
            lines = []
            for r in rows:
                n = f"{r['online']}/{r['max']} 人" if r["max"] else f"{r['online']} 人"
                lines.append(
                    f"**{discord.utils.escape_markdown(r['name'])}** ・ {r['state_label']}"
                    + (f" ・ {n}" if r["state"] == "RUNNING" else "")
                )
            emb = discord.Embed(title="サーバーの状況", description="\n".join(lines)[:4000], color=0x34D399)
            await inter.response.send_message(embed=emb, view=StatusView(self, rows))

        @grp.command(name="start", description="サーバーを起動する")
        @app_commands.describe(server="サーバー")
        @app_commands.autocomplete(server=servers_ac)
        async def start(inter: discord.Interaction, server: str) -> None:
            await self.do(inter, "start", server)

        @grp.command(name="stop", description="サーバーを停止する")
        @app_commands.describe(server="サーバー")
        @app_commands.autocomplete(server=servers_ac)
        async def stop(inter: discord.Interaction, server: str) -> None:
            await self.button("stop", server)(inter)

        @grp.command(name="restart", description="サーバーを再起動する")
        @app_commands.describe(server="サーバー")
        @app_commands.autocomplete(server=servers_ac)
        async def restart(inter: discord.Interaction, server: str) -> None:
            await self.button("restart", server)(inter)

        @grp.command(name="players", description="いまいるプレイヤー")
        @app_commands.describe(server="サーバー")
        @app_commands.autocomplete(server=servers_ac)
        async def players(inter: discord.Interaction, server: str) -> None:
            await self.do(inter, "players", server)

        @grp.command(name="cmd", description="サーバーにコマンドを送る")
        @app_commands.describe(server="サーバー", command="送るコマンド(/ はなくてよい)")
        @app_commands.autocomplete(server=servers_ac)
        async def cmd(inter: discord.Interaction, server: str, command: str) -> None:
            await self.do(inter, "cmd", server, command)

        @grp.command(name="link", description="MCSM のアカウントとつなぐコードを出す")
        async def link(inter: discord.Interaction) -> None:
            u = who(inter.user)
            code = bridge.make_link_code(u["id"], inter.user.name)
            await inter.response.send_message(
                f"つなぐコード: **{code}**\n10 分以内に MCSM(PC の「API & Remote > Discord」、Web版、アプリ)で入力してください。",
                ephemeral=True,
            )

        self.tree.add_command(grp)
