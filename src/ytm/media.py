"""Media controls from outside the terminal: Bluetooth buttons and media keys.

Two D-Bus services want the same description of a player (MPRIS), so one object
is exported to both:

- **BlueZ**, on the system bus. A headset's play, pause, next and previous
  buttons go straight to the player registered with it. This works on a bare
  window manager too, with no `mpris-proxy` or key bindings.
- **the session bus**, where desktops, status bars and `playerctl` look for
  players, and where the keyboard's media keys usually end up.

BlueZ hands each button press to a single player, so the two do not add up to a
double skip. We are registered there only while a song is loaded: otherwise an
idle ytm would swallow the buttons meant for another player.

Everything here is optional. With no D-Bus (macOS), no Bluetooth or no
dbus-fast, the player simply runs without it.
"""

import asyncio
import os
from collections.abc import Callable
from dataclasses import dataclass

try:
    from dbus_fast import (
        BusType,
        DBusError,
        Message,
        MessageFlag,
        MessageType,
        NameFlag,
        PropertyAccess,
        RequestNameReply,
        Variant,
    )
    from dbus_fast.aio import MessageBus
    from dbus_fast.service import ServiceInterface, dbus_method, dbus_property
except ImportError:
    MessageBus = None

OBJECT_PATH = "/org/mpris/MediaPlayer2"
BUS_NAME = "org.mpris.MediaPlayer2.ytm"
BLUEZ = "org.bluez"
BLUEZ_MEDIA = "org.bluez.Media1"
OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
DBUS = "org.freedesktop.DBus"

BLUEZ_SIGNALS = (
    # the daemon starting, stopping or restarting
    f"type='signal',sender='{DBUS}',member='NameOwnerChanged',arg0='{BLUEZ}'",
    # an adapter being plugged in or removed
    f"type='signal',sender='{BLUEZ}',interface='{OBJECT_MANAGER}'",
)


@dataclass(frozen=True)
class Song:
    video_id: str
    title: str
    artist: str | None = None
    album: str | None = None
    duration: int | None = None  # whole seconds
    art_url: str | None = None


if MessageBus is not None:
    READ = PropertyAccess.READ

    class _Root(ServiceInterface):
        """org.mpris.MediaPlayer2: who we are."""

        def __init__(self) -> None:
            super().__init__("org.mpris.MediaPlayer2")

        @dbus_method()
        def Raise(self):
            pass

        @dbus_method()
        def Quit(self):
            pass

        @dbus_property(access=READ)
        def CanQuit(self) -> "b":
            return False

        @dbus_property(access=READ)
        def CanRaise(self) -> "b":
            return False

        @dbus_property(access=READ)
        def HasTrackList(self) -> "b":
            return False

        @dbus_property(access=READ)
        def Identity(self) -> "s":
            return "ytm"

        @dbus_property(access=READ)
        def SupportedUriSchemes(self) -> "as":
            return []

        @dbus_property(access=READ)
        def SupportedMimeTypes(self) -> "as":
            return []

    class _Player(ServiceInterface):
        """org.mpris.MediaPlayer2.Player: the song, and the buttons."""

        def __init__(self, on_command: Callable[[str], None]) -> None:
            super().__init__("org.mpris.MediaPlayer2.Player")
            self.on_command = on_command
            self.song: Song | None = None
            self.paused = False
            self.position = 0.0
            self.volume = 1.0

        @dbus_method()
        def Next(self):
            self.on_command("next")

        @dbus_method()
        def Previous(self):
            self.on_command("previous")

        @dbus_method()
        def Play(self):
            self.on_command("play")

        @dbus_method()
        def Pause(self):
            self.on_command("pause")

        @dbus_method()
        def PlayPause(self):
            self.on_command("play_pause")

        @dbus_method()
        def Stop(self):
            # mpv's stop empties the queue, a lot to lose to a headset button
            self.on_command("pause")

        # required by the interface, but switched off by CanSeek
        @dbus_method()
        def Seek(self, offset: "x"):
            pass

        @dbus_method()
        def SetPosition(self, track_id: "o", position: "x"):
            pass

        @dbus_method()
        def OpenUri(self, uri: "s"):
            raise DBusError("org.freedesktop.DBus.Error.NotSupported", "ytm cannot open URIs")

        @dbus_property(access=READ)
        def PlaybackStatus(self) -> "s":
            if self.song is None:
                return "Stopped"
            return "Paused" if self.paused else "Playing"

        @dbus_property(access=READ)
        def Metadata(self) -> "a{sv}":
            song = self.song
            if song is None:
                return {}
            # object paths allow no "-", which video ids are full of
            values = {
                "mpris:trackid": Variant("o", f"/ytm/track/{song.video_id.encode().hex()}"),
                "xesam:title": Variant("s", song.title),
            }
            if song.artist:
                values["xesam:artist"] = Variant("as", [song.artist])
            if song.album:
                values["xesam:album"] = Variant("s", song.album)
            if song.duration:
                values["mpris:length"] = Variant("x", song.duration * 1_000_000)
            if song.art_url:
                values["mpris:artUrl"] = Variant("s", song.art_url)
            return values

        @dbus_property(access=READ)
        def Position(self) -> "x":
            return int(self.position * 1_000_000)

        @dbus_property(access=READ)
        def Volume(self) -> "d":
            return self.volume

        @dbus_property(access=READ)
        def Rate(self) -> "d":
            return 1.0

        @dbus_property(access=READ)
        def MinimumRate(self) -> "d":
            return 1.0

        @dbus_property(access=READ)
        def MaximumRate(self) -> "d":
            return 1.0

        # true even on the first and last song: BlueZ turns a button the player
        # says it cannot handle into a key press, which would skip in whatever
        # other player is open
        @dbus_property(access=READ)
        def CanGoNext(self) -> "b":
            return self.song is not None

        @dbus_property(access=READ)
        def CanGoPrevious(self) -> "b":
            return self.song is not None

        @dbus_property(access=READ)
        def CanPlay(self) -> "b":
            return self.song is not None

        @dbus_property(access=READ)
        def CanPause(self) -> "b":
            return self.song is not None

        @dbus_property(access=READ)
        def CanSeek(self) -> "b":
            return False

        @dbus_property(access=READ)
        def CanControl(self) -> "b":
            return True

        def bluez_properties(self) -> dict:
            """What BlueZ reads when a player registers; later changes reach it
            as PropertiesChanged signals."""
            return {
                "Identity": Variant("s", "ytm"),
                "PlaybackStatus": Variant("s", self.PlaybackStatus),
                "Metadata": Variant("a{sv}", self.Metadata),
                "Position": Variant("x", self.Position),
                "CanPlay": Variant("b", self.CanPlay),
                "CanPause": Variant("b", self.CanPause),
                "CanGoNext": Variant("b", self.CanGoNext),
                "CanGoPrevious": Variant("b", self.CanGoPrevious),
                "CanControl": Variant("b", True),
            }


class MediaControls:
    """Lives on the interface's event loop; `on_command` is called there with
    "play", "pause", "play_pause", "next" or "previous"."""

    def __init__(self, on_command: Callable[[str], None]) -> None:
        self.player = _Player(on_command) if MessageBus is not None else None
        self.session = None
        self.system = None
        self.adapters: set[str] = set()  # the ones we are registered with
        self.lock = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        if self.player is None:
            return
        # one bus missing must not cost us the other
        await asyncio.gather(
            self._start_session(), self._start_bluetooth(), return_exceptions=True
        )

    def stop(self) -> None:
        """Dropping the connections is enough: BlueZ forgets us along with them."""
        for bus in (self.session, self.system):
            if bus is not None:
                bus.disconnect()
        self.session = self.system = None

    def update(self, song: Song | None, paused: bool, position: float, volume: float) -> None:
        """Called on every poll; only what changed goes out on the buses."""
        player = self.player
        if player is None:
            return
        old_song, old_status, old_volume = player.song, player.PlaybackStatus, player.volume
        player.song, player.paused = song, paused
        player.position, player.volume = position, volume

        changed: dict = {}
        if song != old_song:
            changed["Metadata"] = player.Metadata
            # BlueZ restarts its clock on new metadata, and the length and the
            # cover arrive with the song already under way
            changed["Position"] = player.Position
        if player.PlaybackStatus != old_status:
            changed["PlaybackStatus"] = player.PlaybackStatus
        if volume != old_volume:
            changed["Volume"] = volume
        if (song is None) != (old_song is None):
            for name in ("CanPlay", "CanPause", "CanGoNext", "CanGoPrevious"):
                changed[name] = song is not None
        if changed:
            player.emit_properties_changed(changed)
        if song != old_song:
            self._schedule_bluetooth()

    # --- session bus ------------------------------------------------------------

    async def _start_session(self) -> None:
        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        self.session = bus
        bus.export(OBJECT_PATH, _Root())
        bus.export(OBJECT_PATH, self.player)
        reply = await bus.request_name(BUS_NAME, NameFlag.DO_NOT_QUEUE)
        if reply != RequestNameReply.PRIMARY_OWNER:  # a second ytm is open
            await bus.request_name(f"{BUS_NAME}.instance{os.getpid()}")

    # --- Bluetooth --------------------------------------------------------------

    async def _start_bluetooth(self) -> None:
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        self.system = bus
        bus.export(OBJECT_PATH, self.player)
        bus.add_message_handler(self._on_system_message)
        for rule in BLUEZ_SIGNALS:
            await bus.call(
                Message(
                    destination=DBUS,
                    path="/org/freedesktop/DBus",
                    interface=DBUS,
                    member="AddMatch",
                    signature="s",
                    body=[rule],
                )
            )
        await self._sync_bluetooth()

    def _on_system_message(self, message) -> None:
        if message.message_type != MessageType.SIGNAL:
            return
        if message.member == "NameOwnerChanged" and message.body[0] == BLUEZ:
            self.adapters.clear()  # a new daemon knows nothing about us
            self._schedule_bluetooth()
        elif message.interface == OBJECT_MANAGER and BLUEZ_MEDIA in message.body[1]:
            if message.member == "InterfacesRemoved":
                self.adapters.discard(message.body[0])
            self._schedule_bluetooth()

    def _schedule_bluetooth(self) -> None:
        if self.system is None:
            return
        task = asyncio.get_running_loop().create_task(self._sync_bluetooth())
        self.tasks.add(task)  # the loop itself only keeps a weak reference
        task.add_done_callback(self.tasks.discard)

    async def _sync_bluetooth(self) -> None:
        """Be registered with every adapter while there is a song, else with none."""
        async with self.lock:
            try:
                if self.player.song is None:
                    for adapter in list(self.adapters):
                        self.adapters.discard(adapter)
                        await self._bluez(
                            adapter, BLUEZ_MEDIA, "UnregisterPlayer", "o", [OBJECT_PATH]
                        )
                    return
                reply = await self._bluez("/", OBJECT_MANAGER, "GetManagedObjects")
                if reply is None:
                    return  # no Bluetooth here; NameOwnerChanged says if it comes
                for path, interfaces in reply.body[0].items():
                    if BLUEZ_MEDIA not in interfaces or path in self.adapters:
                        continue
                    body = [OBJECT_PATH, self.player.bluez_properties()]
                    if await self._bluez(path, BLUEZ_MEDIA, "RegisterPlayer", "oa{sv}", body):
                        self.adapters.add(path)
            except Exception:
                pass  # the bus went away; playback must not care

    async def _bluez(self, path: str, interface: str, member: str, signature="", body=()):
        """One call to BlueZ, None when it fails. Never starts the daemon."""
        reply = await self.system.call(
            Message(
                destination=BLUEZ,
                path=path,
                interface=interface,
                member=member,
                signature=signature,
                body=list(body),
                flags=MessageFlag.NO_AUTOSTART,
            )
        )
        if reply is None or reply.message_type == MessageType.ERROR:
            return None
        return reply
