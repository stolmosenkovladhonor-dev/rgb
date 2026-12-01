"""Минимальная подделка bleak для проверки логики StripManager без Bluetooth."""
import asyncio
from types import SimpleNamespace


class FakeChar:
    def __init__(self, uuid, props):
        self.uuid, self.properties = uuid, props


class FakeService:
    def __init__(self, chars):
        self.characteristics = chars


class World:
    """Общее «радио»: список устройств в эфире, журнал записей, ручной обрыв."""
    def __init__(self):
        self.devices = {}          # addr -> name
        self.writes = {}           # addr -> [bytes]
        self.clients = {}          # addr -> FakeClient
        self.connect_delay = 0.0
        self.refuse = set()


def make_module(world: World):
    class BleakScanner:
        def __init__(self, cb):
            self.cb = cb

        async def __aenter__(self):
            for addr, name in world.devices.items():
                dev = SimpleNamespace(address=addr, name=name)
                adv = SimpleNamespace(local_name=name, rssi=-50)
                self.cb(dev, adv)
            return self

        async def __aexit__(self, *a):
            return False

    class BleakClient:
        def __init__(self, target, disconnected_callback=None):
            self.addr = getattr(target, "address", target)
            self.cb = disconnected_callback
            self.connected = False
            self.services = [FakeService([FakeChar("0000fff3-0000-1000-8000-00805f9b34fb", ["write-without-response", "write"])])]

        async def connect(self):
            await asyncio.sleep(world.connect_delay)
            if self.addr in world.refuse:
                raise RuntimeError("refused")
            self.connected = True
            world.clients[self.addr] = self

        async def disconnect(self):
            self.connected = False

        async def write_gatt_char(self, char, data, response=True):
            assert self.connected
            assert response is False
            world.writes.setdefault(self.addr, []).append(bytes(data))
            await asyncio.sleep(0.005)

        def drop(self):
            self.connected = False
            self.cb(self)

    return SimpleNamespace(BleakScanner=BleakScanner, BleakClient=BleakClient)
