"""Search public Telegram groups and read their last message date, through the user's own account.

Read only: it never joins, never sends, and keeps nothing from a message except its date.
"""
import asyncio
from datetime import date

from telethon import TelegramClient, errors, functions

from .links import TELEGRAM, GroupLink, normalize

DELAY = 2.0  # seconds between searches


class Reader:
    def __init__(self, session, api_id: str, api_hash: str, log=print):
        self.log, self.stopped = log, False
        self.entities = {}  # groups returned by a search can be read without another lookup
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        # Limits are reported to us instead of being waited out silently.
        self.client = TelegramClient(str(session), int(api_id), api_hash, loop=self.loop,
                                     flood_sleep_threshold=0, receive_updates=False)

    def _do(self, coroutine):
        return self.loop.run_until_complete(coroutine)

    def connect(self) -> bool:
        """True if an earlier login is still valid."""
        self._do(self.client.connect())
        return self._do(self.client.is_user_authorized())

    def login(self) -> None:
        """Ask for phone, code and (if set) password in this window."""
        self._do(self.client.start())

    def close(self) -> None:
        self.client.disconnect()  # Telethon waits for it by itself while the loop is idle
        self.loop.close()

    def search(self, query: str) -> list[tuple[GroupLink, str]]:
        """Public groups and channels as (link, title)."""
        if self.stopped:
            return []
        try:
            self._do(asyncio.sleep(DELAY))
            result = self._do(self.client(functions.contacts.SearchRequest(q=query, limit=50)))
        except errors.FloodWaitError as exc:
            self._flood(exc)
            return []
        except (errors.RPCError, ConnectionError):
            return []
        found = []
        for chat in result.chats:
            link = normalize(f"t.me/{chat.username}") if getattr(chat, "username", None) else None
            if link:
                self.entities[link.uid] = chat
                found.append((link, chat.title))
        return found

    def _flood(self, exc) -> None:
        self.stopped = True
        self.log(f"   ALERT: Telegram asked us to wait {exc.seconds // 60 + 1} minutes; "
                 "the bot will not use it again in this run.")

    def last_activity(self, link: GroupLink) -> date | None:
        """None if unknown. Invite links (+code) would need joining, so they are not read."""
        if self.stopped or link.platform != TELEGRAM or not link.uid.startswith("@"):
            return None
        try:
            messages = self._do(self.client.get_messages(self.entities.get(link.uid, link.uid), limit=20))
        except errors.FloodWaitError as exc:
            self._flood(exc)
            return None
        except (errors.RPCError, ValueError, ConnectionError):
            return None  # private, removed, or temporarily unreachable
        # "X joined the group" is a service message, not activity.
        dates = [m.date for m in messages if m.action is None]
        return max(dates).astimezone().date() if dates else None
