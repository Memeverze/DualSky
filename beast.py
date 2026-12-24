"""Beast binary framing, timed cross-receiver diversity and bounded TCP fan-out."""
from dataclasses import dataclass
import collections
import heapq
import itertools
import math
import queue
import socket
import threading
import time

ESC = 0x1a
LENGTHS = {0x31: 9, 0x32: 14, 0x33: 21}  # 6 timestamp bytes + signal + payload
# dump1090's documented Beast heartbeat: type 1, nine zero bytes.
# It contains no aircraft data or timing information.
BEAST_HEARTBEAT = b'\x1a\x31' + bytes(9)

@dataclass(frozen=True)
class Frame:
    kind: int
    body: bytes

    @property
    def signal(self):
        return self.body[6]

    @property
    def dbfs(self):
        return round(20 * math.log10(max(self.signal, 1) / 255), 1)

    @property
    def payload(self):
        return self.body[7:]

    @property
    def key(self):
        return (self.kind, self.payload)

    def encode(self):
        return bytes((ESC, self.kind)) + self.body.replace(b'\x1a', b'\x1a\x1a')

class BeastParser:
    def __init__(self):
        self.kind = None
        self.body = bytearray()
        self.escape = False

    def feed(self, chunk):
        out = []
        for byte in chunk:
            if self.escape:
                self.escape = False
                if self.kind is not None and byte == ESC:
                    self.body.append(ESC)
                elif byte in LENGTHS:
                    self.kind = byte
                    self.body.clear()
                else:
                    self.kind = None
                    self.body.clear()
                    self.escape = byte == ESC
            elif byte == ESC:
                self.escape = True
                continue
            elif self.kind is not None:
                self.body.append(byte)
            if self.kind is not None and len(self.body) == LENGTHS[self.kind]:
                out.append(Frame(self.kind, bytes(self.body)))
                self.kind = None
                self.body.clear()
        return out

@dataclass
class Pending:
    deadline: float
    first_receiver: int
    best_receiver: int
    frame: Frame
    matched: bool = False

class Diversity:
    """One-to-one matching between different receivers; never eat same-source repeats.
    Clocks can be unrelated: matching uses local arrival time only, not Beast timestamps.
    """
    def __init__(self, window_ms=45, max_pending=100000, on_match=None, on_pair=None):
        self.window = window_ms / 1000.
        self.pending = collections.defaultdict(collections.deque)
        self.heap = []
        self.seq = itertools.count()
        self.max_pending = max_pending
        self.on_match = on_match
        self.on_pair = on_pair

    def flush(self, now, force=False):
        output = []
        while self.heap and (force or self.heap[0][0] <= now or len(self.heap) > self.max_pending):
            _, _, event = heapq.heappop(self.heap)
            key = event.frame.key
            items = self.pending[key]
            items.remove(event)
            if not items:
                del self.pending[key]
            output.append((event.best_receiver, event.frame, event.matched))
        return output

    def offer(self, receiver, frame, now):
        output = self.flush(now)
        if self.window <= 0:
            return output + [(receiver, frame, False)]
        entries = self.pending[frame.key]
        for event in entries:
            if not event.matched and event.first_receiver != receiver and abs(now-(event.deadline-self.window))<=self.window:
                event.matched = True
                if self.on_pair:
                    self.on_pair(event.first_receiver,event.frame,receiver,frame,now)
                if self.on_match:
                    self.on_match((now-(event.deadline-self.window))*1000*(1 if event.first_receiver==0 else -1))
                if frame.signal > event.frame.signal:
                    event.frame = frame
                    event.best_receiver = receiver
                return output
        event = Pending(now + self.window, receiver, receiver, frame)
        entries.append(event)
        heapq.heappush(self.heap, (event.deadline, next(self.seq), event))
        return output

class Fanout:
    """Each connection has its own bounded buffer and writer; slow clients are disconnected."""
    def __init__(self, name, host, port, stop):
        self.name, self.host, self.port, self.stop = name, host, port, stop
        self.lock = threading.RLock()
        self.clients = {}
        self.listener = None
        self.frames = self.byte_count = self.dropped_clients = self.heartbeats = 0
        self.error = None

    def start(self):
        if not self.port:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR if not hasattr(socket, 'SO_EXCLUSIVEADDRUSE') else socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((self.host, self.port))
            sock.listen(16)
            sock.settimeout(1)
            self.listener = sock
        except OSError as exc:
            sock.close()
            self.error = str(exc)
            raise RuntimeError(f'{self.name}: cannot bind {self.host}:{self.port}: {exc}') from exc
        threading.Thread(target=self.accept, daemon=True, name=f'{self.name}-accept').start()

    def accept(self):
        while not self.stop.is_set():
            try:
                conn, addr = self.listener.accept()
            except (TimeoutError, OSError):
                continue
            conn.settimeout(3)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self.lock:
                if len(self.clients) >= 32:
                    conn.close()
                    continue
                q = queue.Queue(4096)
                self.clients[conn] = (q, addr, time.time())
            threading.Thread(target=self.writer, args=(conn, q), daemon=True).start()

    def writer(self, conn, q):
        try:
            while not self.stop.is_set():
                try:
                    packet = q.get(timeout=1)
                except queue.Empty:
                    # Detect disconnected idle clients without writing non-Beast bytes.
                    import select
                    if select.select([conn], [], [], 0)[0]:
                        if not conn.recv(4096):
                            break
                    continue
                if packet is None:
                    break
                conn.sendall(packet)
        except OSError:
            pass
        finally:
            self.remove(conn)

    def remove(self, conn):
        with self.lock:
            item = self.clients.pop(conn, None)
            if item:
                try:
                    item[0].put_nowait(None)
                except queue.Full:
                    pass
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()

    def publish(self, frame):
        self._publish_packet(frame.encode(), heartbeat=False)

    def publish_heartbeat(self):
        self._publish_packet(BEAST_HEARTBEAT, heartbeat=True)

    def _publish_packet(self, packet, heartbeat):
        with self.lock:
            if heartbeat:
                self.heartbeats += 1
            else:
                self.frames += 1
            self.byte_count += len(packet)
            for conn, (q, _, _) in list(self.clients.items()):
                try:
                    q.put_nowait(packet)
                except queue.Full:
                    self.dropped_clients += 1
                    self.remove(conn)

    def info(self):
        with self.lock:
            return {'name': self.name, 'host': self.host, 'port': self.port,
                    'frames': self.frames, 'bytes': self.byte_count,
                    'heartbeats': self.heartbeats,
                    'clients': [{'ip': a[0], 'port': a[1], 'since': t} for _, a, t in self.clients.values()],
                    'slow_clients_disconnected': self.dropped_clients, 'error': self.error}

    def disconnect_clients(self):
        with self.lock:
            for conn in list(self.clients):self.remove(conn)

    def close(self):
        if self.listener:
            self.listener.close()
        with self.lock:
            for conn in list(self.clients):
                self.remove(conn)
