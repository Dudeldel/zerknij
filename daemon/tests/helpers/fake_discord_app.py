"""Discord application stand-in as a separate process (Discord task D2).

Started by `FakeDiscordApp` (`tests/helpers/fake_dbus.py`) with the command
`sys.executable -I <this file> <bus address>`. It first sets the process name (`comm`) to
`Discord`, so the daemon recognizes it via `/proc/<pid>/comm` like the real application. Then it
connects to the bus and prints `{"name": <unique name>}`.

Commands are JSON lines on stdin; each is answered with one JSON line on stdout:
- `{"cmd": "notify", "summary": …, "body": …, "replaces_id": …}` → `{"id": <notification id>}`;
- `{"cmd": "close", "id": …}` → `{}`;
- `{"cmd": "launcher", "count": …, "visible": …}` → `{}`;
- `{"cmd": "quit"}` → `{}` and the process ends.

The file imports nothing from the repo (`-I`), only the standard library and dbus-fast.
"""

import asyncio
import ctypes
import json
import sys
from typing import Any

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

PR_SET_NAME = 15
COMM = b"Discord"
APP_URI = "application://discord_discord"
LAUNCHER_PATH = "/com/canonical/unity/launcherentry/1234567890"


def set_comm() -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NAME, ctypes.c_char_p(COMM), 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NAME)")


def reply(data: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data) + "\n")
    sys.stdout.flush()


async def notify(bus: MessageBus, summary: str, body: str, replaces_id: int) -> int:
    message = Message(
        destination="org.freedesktop.Notifications",
        path="/org/freedesktop/Notifications",
        interface="org.freedesktop.Notifications",
        member="Notify",
        signature="susssasa{sv}i",
        body=["discord", replaces_id, "", summary, body, [], {}, -1],
    )
    answer = await bus.call(message)
    if answer is None or answer.message_type != MessageType.METHOD_RETURN:
        raise RuntimeError("Notify without a reply")
    return int(answer.body[0])


async def close(bus: MessageBus, notification_id: int) -> None:
    message = Message(
        destination="org.freedesktop.Notifications",
        path="/org/freedesktop/Notifications",
        interface="org.freedesktop.Notifications",
        member="CloseNotification",
        signature="u",
        body=[notification_id],
    )
    await bus.call(message)


async def launcher(bus: MessageBus, count: int, visible: bool) -> None:
    properties = {"count": Variant("x", count), "count-visible": Variant("b", visible)}
    await bus.send(
        Message.new_signal(
            LAUNCHER_PATH,
            "com.canonical.Unity.LauncherEntry",
            "Update",
            "sa{sv}",
            [APP_URI, properties],
        )
    )


async def main(address: str) -> None:
    bus = await MessageBus(bus_address=address).connect()
    reply({"name": bus.unique_name})
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    while line := await reader.readline():
        command = json.loads(line)
        kind = command["cmd"]
        if kind == "notify":
            notification_id = await notify(
                bus, command["summary"], command["body"], command["replaces_id"]
            )
            reply({"id": notification_id})
        elif kind == "close":
            await close(bus, command["id"])
            reply({})
        elif kind == "launcher":
            await launcher(bus, command["count"], command["visible"])
            reply({})
        elif kind == "quit":
            bus.disconnect()
            reply({})
            return
    bus.disconnect()


if __name__ == "__main__":
    set_comm()
    asyncio.run(main(sys.argv[1]))
