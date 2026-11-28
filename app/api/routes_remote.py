"""WebSocket relay for the tablet-as-remote-control feature (see
app/static/js/remote_sync.js) — one device (the tablet, "control" role)
navigates the app normally; every navigation it makes is relayed here to
every other device in the same room (the PC, "display" role), which then
makes the exact same navigation via a real page load. Deliberately dumb
about navigation itself: this endpoint doesn't interpret domain messages
at all, just relays whatever JSON a room's controller sends to everyone
else in that room — all the actual "what does this URL mean" logic
already lives client-side (the app's own existing URL-routing/deep-link
code), reused as-is rather than re-implemented here. The one exception is
a client's own heartbeat ping (see remote_sync.js's wireHeartbeat), which
is answered directly rather than relayed — see remote_session's own
comment.

Rooms are ephemeral and in-memory only (a short, client-generated code
tying one browser tab to another for the life of that connection) — no
DB table, no persistence across a server restart, same spirit as
routes_live.py's own ConnectionManager just scoped per room instead of
global.

Roles ARE tracked (display vs. control, via the connection's own URL) --
not for the relay itself (a display never sends anything to relay), but so
GET /api/remote/rooms can list which room codes currently have a real
waiting display, letting a joining device tap one instead of typing a code
it'd have to get from the display's own screen first.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from app.api import live_send
from app.services import remote_guard, remote_network, security
from app.services.broadcast_relay import relay as broadcast_relay, bridge_legacy_socket

logger = logging.getLogger(__name__)
router = APIRouter()

# Limits (see app/services/remote_guard.py). The largest legitimate message measured is a ~2.4 MB DOM snapshot, so a frame is capped well above that; a
# controller legitimately sends a few dozen messages a second at most (fast pen drawing is ~60/s).
MAX_ROOMS = 100
MAX_MEMBERS_PER_ROOM = 8
MAX_MESSAGE_BYTES = 8 * 1024 * 1024
RATE_MESSAGES_PER_SECOND = 120
RATE_BURST = 240
MAX_DROPPED_MESSAGES = 5000        # a connection that keeps flooding past the limit is closed
# A visitor who is not on the owner's own computer or network (see security.is_trusted_network) pairs with a long random code that cannot be guessed, never
# with the short spoken one, is not told which rooms exist, and may hold only a few relay connections (a display and a controller use two each).
PUBLIC_MIN_ROOM_CODE_LENGTH = 16
_public_sockets = security.ConnectionGate(per_key=int(security.env_number("REMOTE_MAX_SOCKETS_PER_VISITOR", 8, minimum=2)), total=1_000_000)
# What one such visitor may send through the relay, counted across all their connections: enough for ordinary control of a display (a full map snapshot
# is about 2.4 MB and is sent when the view changes; the rest are small updates) and far too little to use the server as a conveyor for bulk data --
# every relayed byte is sent on to up to seven other connections and is billed as outbound traffic. Frames over the budget are dropped, like a flood.
_public_bytes = security.RateLimiter(rate=security.env_number("REMOTE_PUBLIC_BYTES_PER_SECOND", 524_288, minimum=1024),
                                     burst=security.env_number("REMOTE_PUBLIC_BYTES_BURST", 16 * 1024 * 1024, minimum=65_536))


def public_broadcast_enabled() -> bool:
    """REMOTE_PUBLIC=0 switches broadcasting off for everyone who is not on the owner's own network (the owner's own devices keep it)."""
    return security.env_flag("REMOTE_PUBLIC", True)


def broadcast_available(scope) -> bool:
    return security.is_trusted_network(scope) or security.relay_parent(scope) or public_broadcast_enabled()


def room_code_allowed(room_code: str, scope) -> bool:
    """A short code is accepted from the owner's own network only; anyone else needs a code long enough that it cannot be found by trying."""
    return security.is_trusted_network(scope) or len(room_code) >= PUBLIC_MIN_ROOM_CODE_LENGTH


class RoomManager:
    def __init__(self):
        self.rooms: dict[str, dict[WebSocket, str]] = {}  # room_code -> {ws: role}
        self.input_rooms: dict[str, dict[WebSocket, str]] = {}
        self.peer_ids: dict[WebSocket, str] = {}

    async def join(self, room_code: str, role: str, ws: WebSocket, *, channel='view', peer_id=None) -> None:
        await ws.accept()
        rooms = self.input_rooms if channel == 'input' else self.rooms
        rooms.setdefault(room_code, {})[ws] = role
        if peer_id:
            self.peer_ids[ws] = peer_id

    def has_capacity(self, room_code: str, *, channel='view') -> bool:
        """False when this would be a new room beyond MAX_ROOMS, or the room already holds MAX_MEMBERS_PER_ROOM connections."""
        rooms = self.input_rooms if channel == 'input' else self.rooms
        members = rooms.get(room_code)
        if members is None:
            return room_code in self.rooms or room_code in self.input_rooms or len(self.rooms.keys() | self.input_rooms.keys()) < MAX_ROOMS
        return len(members) < MAX_MEMBERS_PER_ROOM

    def leave(self, room_code: str, ws: WebSocket) -> None:
        self.peer_ids.pop(ws, None)
        for rooms in (self.rooms, self.input_rooms):
            members = rooms.get(room_code)
            if members:
                members.pop(ws, None)
                if not members:
                    rooms.pop(room_code, None)

    async def _drop(self, room_code, ws):
        self.leave(room_code, ws)
        # Removing membership alone leaves a socket answering heartbeats but
        # receiving no updates. Close it so the client's reconnect really runs.
        close = getattr(ws, 'close', None)
        if close:
            try:
                await asyncio.wait_for(close(code=1013), timeout=.1)
            except Exception:
                pass

    async def relay_input(self, room_code, sender, message):
        """Tiny transient states never wait behind a multi-megabyte map frame.

        One input socket per browser. Older clients fall back to their view
        socket; matching peer IDs prevent duplicate, out-of-order delivery.
        """
        view = list(self.rooms.get(room_code, {}).items())
        inputs = list(self.input_rooms.get(room_code, {}).items())
        role = dict(view + inputs).get(sender)
        if role is None:
            return
        targets = [ws for ws, other_role in inputs if other_role != role]
        served = {self.peer_ids[ws] for ws in targets if ws in self.peer_ids}
        targets.extend(ws for ws, other_role in view if other_role != role
                       and self.peer_ids.get(ws) not in served)
        dead = await live_send.send_to_all(targets, message, timeout=.4)
        await asyncio.gather(*(self._drop(room_code, ws) for ws in dead))

    async def relay(self, room_code: str, sender: WebSocket, message: dict) -> None:
        # Snapshot membership BEFORE any await -- confirmed-live bug this
        # fixes (code-bug review, 2026-10-05, B07): iterating the live
        # self.rooms dict directly while awaiting ws.send_text inside the
        # loop raised "dictionary changed size during iteration" the
        # instant a concurrent join()/leave() (another coroutine handling
        # a different socket in the same room) ran during that await.
        # The snapshot is a plain list, so a membership change after this
        # point can't affect the iteration itself; .leave() below still
        # safely no-ops on an already-removed member.
        members = list(self.rooms.get(room_code, {}).items())
        # Concurrent, one deadline each, serialized once (app/api/live_send.py): a peer that stopped reading is dropped instead of stalling the others.
        dead = await live_send.send_to_all([ws for ws, _role in members if ws is not sender], message)
        await asyncio.gather(*(self._drop(room_code, ws) for ws in dead))

    def display_room_codes(self) -> list[str]:
        """Room codes with at least one real, currently-connected display
        (see GET /api/remote/rooms) -- a room with only a control
        connection (or none at all) isn't offered as a join target, since
        there'd be nothing on the other end to actually follow along."""
        return [code for code, members in self.rooms.items() if "display" in members.values()]


manager = RoomManager()


@router.get("/api/remote/rooms")
def list_remote_rooms(request: Request):
    """Backs the tablet's one-tap "Remote" join flow (see remote_sync.js's
    connectRemote) -- lets it discover a currently-open display session
    instead of the user having to type/read a code off the PC's own
    screen. Real, live connection state only (see RoomManager.rooms) --
    never a guess, and a room that's since closed simply stops appearing
    here on its very next poll.

    Answered for the owner's own computer and network only: a room code is what lets a device take control of a display, so the list of open rooms is
    never given to a visitor from the internet (they get an empty list)."""
    if not security.is_trusted_network(request.scope):
        return {"rooms": []}
    remote = broadcast_relay.get_json('/api/remote/rooms') if broadcast_relay.public_port else None
    return {"rooms": sorted(set(manager.display_room_codes() + (remote or {}).get('rooms', [])))}


def _lan_ip() -> str | None:
    """The address this machine uses on its network (the interface the OS would send to the wider network from). A UDP "connect" only selects the route: no packet is sent."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 80))
        return probe.getsockname()[0]
    except OSError:
        return None
    finally:
        probe.close()


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"}


def _from_parent(request: Request) -> bool:
    """True in the relay process for a request from the main server, proved by the random token the main server gave the relay when it started it."""
    return security.relay_parent(request.scope)


def _page_scheme(request: Request, trusted: bool) -> str:
    """The scheme of the visitor's own page. A hosting proxy that ends HTTPS speaks plain http to this server and says so in X-Forwarded-Proto; the
    pairing link carries the room code, so for a visitor it is https whenever their page is (sent over http first, anyone on the visitor's Wi-Fi could
    read the code and take over the display). A visitor can forge the header only about their own link; the owner's own devices are never proxied."""
    if not trusted and request.headers.get('x-forwarded-proto', '').split(',')[0].strip().lower() == 'https':
        return 'https'
    return request.url.scheme


@router.get("/api/remote/join-info")
def remote_join_info(request: Request, room: str):
    """Pairing addresses and live room membership for the display's QR dialog.

    Discover Tailscale and Wi-Fi instead of assuming the default route works
    from a tablet. `reachable` is the legacy address-available flag; actual
    cross-device reachability remains unverified until a controller connects.
    """
    # In the relay process, the main server asks on a visitor's behalf (and proves it is the main server with the token the two share): it has already
    # applied the visitor rules below, and removes the private addresses from the answer itself when the visitor is not on the owner's network.
    from_parent = _from_parent(request)
    if not remote_guard.valid_room_code(room) or not (from_parent or room_code_allowed(room, request.scope)):
        raise HTTPException(status_code=400, detail="Invalid room code")
    if not broadcast_available(request.scope):
        raise HTTPException(status_code=404, detail="Broadcasting is not available on this site")
    trusted = from_parent or security.is_trusted_network(request.scope)
    scheme = _page_scheme(request, trusted)
    if broadcast_relay.public_port:
        remote = broadcast_relay.get_json('/api/remote/join-info', params={'room': room}, host=request.headers.get('host'),
                                          scheme=scheme, internal=True, timeout=3)
        if remote is not None:
            return remote if trusted else _without_private_addresses(remote, request, room, scheme)
    requested_host = request.url.hostname or ""
    if from_parent and request.headers.get('X-Relay-Proto') in ('http', 'https'):
        scheme = request.headers['X-Relay-Proto']
    local = requested_host.lower() in _LOOPBACK_HOSTS or not requested_host
    # The server's Wi-Fi and Tailscale addresses are offered to the owner's own devices only; a visitor from the internet is given the address they used.
    lan = _lan_ip() if local and trusted else None
    tailscale = remote_network.tailscale_address() if trusted else None
    port = request.url.port
    options = []

    def add(host, kind, label):
        if not host or host.lower() in _LOOPBACK_HOSTS or any(o['host'] == host for o in options):
            return
        bracketed = f'[{host}]' if ':' in host and not host.startswith('[') else host
        netloc = f'{bracketed}:{port}' if port else bracketed
        options.append({'host': host, 'kind': kind, 'label': label,
                        'url': f'{scheme}://{netloc}/?remote={room}'})

    # Preserve a deliberately used public/network address. For the ordinary
    # localhost launch, prefer the running VPN when another peer is online.
    if not local:
        add(requested_host, 'current', 'Current network address')
    if tailscale and tailscale['online_peer']:
        add(tailscale['host'], 'tailscale', 'Tailscale')
    add(lan, 'wifi', 'Same Wi-Fi')
    if tailscale:
        add(tailscale['host'], 'tailscale', 'Tailscale')
    if options:
        selected = options[0]
    else:
        selected = {'host': requested_host, 'url': str(request.base_url.replace(scheme=scheme)) + f'?remote={room}', 'kind': 'unavailable'}
    roles = list(manager.rooms.get(room, {}).values())
    return {**selected, 'reachable': bool(options), 'options': options,
            'controllers': roles.count('control'), 'display_connected': 'display' in roles,
            'reachability': 'unverified' if options else 'unavailable'}


def _without_private_addresses(info: dict, request: Request, room: str, scheme: str | None = None) -> dict:
    """The relay process's answer with every address but the visitor's own removed (it cannot tell who the original request came from)."""
    options = [o for o in info.get('options', []) if isinstance(o, dict) and o.get('kind') == 'current']
    base = request.base_url.replace(scheme=scheme) if scheme else request.base_url
    selected = options[0] if options else {'host': request.url.hostname or '', 'url': str(base) + f'?remote={room}', 'kind': 'unavailable'}
    return {**selected, 'reachable': bool(options), 'options': options, 'controllers': info.get('controllers', 0),
            'display_connected': bool(info.get('display_connected')), 'reachability': 'unverified' if options else 'unavailable'}


@router.websocket("/ws/remote/{room_code}/{role}")
async def remote_session(ws: WebSocket, room_code: str, role: str):
    channel = ws.query_params.get('channel', 'view')
    peer_id = ws.query_params.get('peer')
    if (role not in ("display", "control") or not remote_guard.valid_room_code(room_code)
            or channel not in ('view', 'input')
            or (peer_id is not None and not remote_guard.valid_room_code(peer_id))
            or (channel == 'input' and not peer_id)):
        await ws.close(code=1008)
        return
    # A page from another site must not be able to open a socket from a visitor's browser; refused before accepting.
    if not remote_guard.origin_allowed(ws.headers.get("origin"), ws.headers.get("host")):
        logger.warning("Remote relay refused a connection from origin %r", ws.headers.get("origin"))
        await ws.close(code=1008)
        return
    # (In the relay process, a connection bridged by the main server carries the shared token: the main server applied these rules to the real visitor.)
    trusted = security.is_trusted_network(ws.scope) or security.relay_parent(ws.scope)
    if not trusted and (len(room_code) < PUBLIC_MIN_ROOM_CODE_LENGTH or not public_broadcast_enabled()):
        await ws.close(code=1008)                    # a guessable code from outside the owner's network (or broadcasting is off for visitors): refused before anything is joined
        return
    visitor = None if trusted else security.client_ip(ws.scope)
    if visitor is not None and not _public_sockets.enter(visitor):
        await ws.close(code=1013)
        return
    try:
        await _remote_session(ws, room_code, role, channel, peer_id, visitor)
    finally:
        if visitor is not None:
            _public_sockets.leave(visitor)


async def _remote_session(ws: WebSocket, room_code: str, role: str, channel: str, peer_id: str | None, visitor: str | None = None):
    """`visitor` is the address of a connection from outside the owner's own network (None for the owner's devices): its frames count against that
    visitor's bandwidth budget."""
    within_budget = (lambda size: _public_bytes.allow(visitor, cost=size)) if visitor is not None else None
    if broadcast_relay.public_port:
        await bridge_legacy_socket(ws, room_code, role, allow=within_budget)
        return
    if not manager.has_capacity(room_code, channel=channel):
        await ws.close(code=1013)
        return
    await manager.join(room_code, role, ws, channel=channel, peer_id=peer_id)
    bucket = remote_guard.TokenBucket(RATE_MESSAGES_PER_SECOND, RATE_BURST)
    dropped = 0
    try:
        while True:
            if ws.application_state == WebSocketState.DISCONNECTED:
                break  # a slow peer was closed by another relay coroutine
            raw = await ws.receive_text()
            if len(raw) > (192 * 1024 if channel == 'input' else MAX_MESSAGE_BYTES):
                await ws.close(code=1009)
                return
            if not bucket.allow() or (within_budget is not None and not within_budget(len(raw))):
                dropped += 1
                if dropped > MAX_DROPPED_MESSAGES:
                    await ws.close(code=1008)
                    return
                continue
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            # json.loads happily accepts real, valid JSON that isn't an
            # object at all -- a bare number, string, list, null or bool
            # -- none of which has a real .get method. Calling
            # message.get(...) unconditionally used to raise an
            # unhandled AttributeError on any of those, which (since only
            # WebSocketDisconnect was ever caught below) escaped this
            # handler entirely and skipped manager.leave, leaking a ghost
            # member into this room forever (confirmed-live bug, B09).
            if not isinstance(message, dict):
                continue
            # Answered directly to the sender, never relayed to the rest of
            # the room -- this is remote_sync.js's own heartbeat (see its
            # wireHeartbeat), checking THIS socket's own path to the
            # server is actually alive, not something the other device
            # needs to see. A dead TCP/WireGuard path (a real, common
            # failure mode over Tailscale specifically — a NAT/relay hop
            # timing out an idle connection without ever sending a proper
            # close frame) can leave a socket sitting in the OPEN
            # readyState forever with no native close/error event ever
            # firing, which a bare WebSocketDisconnect handler alone can't
            # detect — the client-side timeout on a missing pong is what
            # actually catches that case and forces a reconnect.
            if message.get("type") == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
                continue
            if channel == 'input' and message.get('type') not in remote_guard.INPUT_MESSAGE_TYPES | {'request-hover'}:
                continue
            # Only a real "control" connection is meant to drive
            # navigation for the room -- a "display" is a passive
            # follower (see this module's own docstring). Relaying a
            # display's own message here would let it steer every other
            # device's screen too, which was never the intended real
            # role split (confirmed-live gap, B09).
            if role != "control":
                # A display never steers the room; the single exception is its payload-free request to be sent the current view again (after joining,
                # resuming from a pause or reconnecting), which the controller answers with a full sync.
                if remote_guard.validate_display_message(message):
                    if message.get('type') in remote_guard.INPUT_MESSAGE_TYPES | {'request-hover'}:
                        await manager.relay_input(room_code, ws, message)
                    elif message.get('type')=='assistant-action':
                        from app.services.features import metternich_enabled
                        if not metternich_enabled():
                            await live_send.send_to_all([ws], {'type': 'assistant-ack', 'id': message['id'],
                                'ok': False, 'message': 'The assistant is disabled.'})
                            continue
                        # Metternich on the laptop asks the controller to use
                        # the existing UI. Only the controller remains a DOM
                        # writer; normal display navigation is still refused.
                        controller=next((peer for peer,peer_role in list(manager.rooms.get(room_code,{}).items()) if peer_role=='control'),None)
                        if controller:
                            await live_send.send_to_all([controller],message)
                        else:
                            await live_send.send_to_all([ws],{'type':'assistant-ack','id':message['id'],
                                'ok':False,'message':'No broadcasting controller is connected. Pause broadcasting to use Metternich locally.'})
                    else:await manager.relay(room_code, ws, message)
                continue
            # Only the protocol's own message types, with the shape a display expects, are relayed (remote_guard.validate_control_message).
            if not remote_guard.validate_control_message(message):
                logger.debug("Remote relay dropped an invalid %r message (room=%s)", message.get("type"), room_code)
                continue
            if message.get('type') in remote_guard.INPUT_MESSAGE_TYPES:
                if message.get('type') == 'hover-sync' and peer_id and message.get('source') != peer_id:
                    continue
                await manager.relay_input(room_code, ws, message)
            else:
                await manager.relay(room_code, ws, message)
    except WebSocketDisconnect:
        pass
    except Exception:
        # Any OTHER real failure here (a malformed send, an unexpected
        # client payload shape, ...) must still clean up this room
        # membership via the real `finally` below -- previously, only
        # WebSocketDisconnect ever reached manager.leave, so a non-
        # disconnect error left a real ghost socket/member behind
        # (confirmed-live bug, B09).
        logger.exception("Unexpected error in remote_session (room=%s, role=%s)", room_code, role)
    finally:
        manager.leave(room_code, ws)
