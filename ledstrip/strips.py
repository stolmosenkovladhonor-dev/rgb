"""Bluetooth-ленты: поиск, подключение, автопереподключение и отправка команд (bleak).

Весь BLE живёт в отдельном потоке с asyncio-циклом. Методы класса можно звать из любого потока.
Управляющие команды (цвет, яркость, эффект…) идут по очереди и доходят все. Поток цветов для
подсветки — «последнее побеждает»: если лента ещё занята предыдущей записью, устаревший цвет заменяется новым.
"""
from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass

from .protocol import WRITE_UUID, Cmd, looks_like_strip

CONNECTING, READY = "connecting", "ready"
SIDE_ALL, SIDE_LEFT, SIDE_RIGHT = "all", "left", "right"


@dataclass
class Found:
    addr: str
    name: str
    rssi: int = 0


class StripManager:
    def __init__(self, settings=None, bleak_module=None) -> None:
        self._settings = settings
        self._bleak = bleak_module  # для тестов; по умолчанию импортируется при первом использовании

        self.bluetooth_state = "Запуск…"
        self.scanning = False
        self.status = ""
        self.show_all = False
        self.powered = True
        self.found: dict = {}     # addr -> Found
        self.links: dict = {}     # addr -> CONNECTING | READY
        self.version = 0          # растёт при любом изменении видимого состояния

        self._lock = threading.RLock()
        self._devices: dict = {}  # addr -> BLEDevice
        self._tasks: dict = {}    # addr -> asyncio.Task сеанса
        self._queues: dict = {}   # addr -> asyncio.Queue управляющих команд
        self._slots: dict = {}    # addr -> последний цвет потока
        self._wake: dict = {}     # addr -> asyncio.Event
        self._scan_task = None

        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="ble")
        self._thread.start()
        self._submit(self._startup())

    # ------------------------------------------------------------------ настройки (имена, стороны, запомненные)

    def _get(self, key, default):
        return self._settings.get(key, default) if self._settings else default

    def _put(self, key, value) -> None:
        if self._settings:
            self._settings.set(key, value)

    @property
    def remembered(self) -> set:
        return set(self._get("strips", []))

    def _remember(self, addr: str, yes: bool) -> None:
        s = self.remembered
        s.add(addr) if yes else s.discard(addr)
        self._put("strips", sorted(s))

    def display_name(self, f: Found) -> str:
        return self._get("names", {}).get(f.addr) or f.name

    def rename(self, addr: str, name: str) -> None:
        names = dict(self._get("names", {}))
        name = name.strip()
        if name:
            names[addr] = name
        else:
            names.pop(addr, None)
        self._put("names", names)
        self._bump()

    def side(self, addr: str) -> str:
        return self._get("sides", {}).get(addr, SIDE_ALL)

    def set_side(self, addr: str, side: str) -> None:
        sides = dict(self._get("sides", {}))
        if side == SIDE_ALL:
            sides.pop(addr, None)
        else:
            sides[addr] = side
        self._put("sides", sides)
        self._bump()

    # ------------------------------------------------------------------ состояние для интерфейса

    @property
    def ready_ids(self) -> list:
        with self._lock:
            return sorted(a for a, s in self.links.items() if s == READY)

    @property
    def ready_count(self) -> int:
        return len(self.ready_ids)

    def visible(self) -> list:
        with self._lock:
            items = [f for f in self.found.values()
                     if self.show_all or looks_like_strip(f.name) or f.addr in self.links]
        return sorted(items, key=lambda f: (f.addr not in self.links, -f.rssi))

    def assign_sides_if_needed(self) -> None:
        """Первый раз в режиме «стороны»: раскидываем подключённые ленты на левую и правую."""
        ids = self.ready_ids
        if len(ids) < 2 or not all(self.side(i) == SIDE_ALL for i in ids):
            return
        for i, a in enumerate(ids):
            self.set_side(a, SIDE_LEFT if i % 2 == 0 else SIDE_RIGHT)

    def swap_sides(self) -> None:
        for a in self.ready_ids:
            s = self.side(a)
            if s == SIDE_LEFT:
                self.set_side(a, SIDE_RIGHT)
            elif s == SIDE_RIGHT:
                self.set_side(a, SIDE_LEFT)

    def _bump(self) -> None:
        self.version += 1

    def _set_status(self, text: str) -> None:
        self.status = text
        self._bump()

    # ------------------------------------------------------------------ потоковая обвязка

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def _submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def _ble(self):
        if self._bleak is None:
            import bleak
            self._bleak = bleak
        return self._bleak

    async def _startup(self) -> None:
        try:
            self._ble()
        except Exception as e:  # noqa: BLE001
            self.bluetooth_state = "Не установлен bleak"
            self._set_status(f"Ошибка: {e}")
            return
        self.bluetooth_state = "Готово"
        self._bump()
        await self._scan()
        # В Windows нельзя «отложенно» подключиться к ленте, которой сейчас нет в эфире (как в macOS),
        # поэтому пока запомненная лента не подключена, тихо пересканируем эфир.
        while True:
            await asyncio.sleep(10)
            missing = self.remembered - set(self.links) - set(self._tasks)
            if missing:
                await self._scan(8.0, silent=True)

    # ------------------------------------------------------------------ поиск

    def start_scan(self) -> None:
        self._submit(self._scan())

    def stop_scan(self) -> None:
        def cancel():
            if self._scan_task is not None:
                self._scan_task.cancel()
        self.loop.call_soon_threadsafe(cancel)

    async def _scan(self, seconds: float = 15.0, silent: bool = False) -> None:
        if self._scan_task is not None:
            return
        task = asyncio.ensure_future(self._scan_inner(seconds, silent))
        self._scan_task = task
        try:
            await task
        except asyncio.CancelledError:
            if not task.cancelled():
                raise
        finally:
            self._scan_task = None

    async def _scan_inner(self, seconds: float, silent: bool) -> None:
        if not silent:
            with self._lock:
                for a in [a for a in self.found if a not in self.links]:
                    del self.found[a]
            self.scanning = True
            self._bump()
        try:
            async with self._ble().BleakScanner(self._on_detect):
                await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            self.bluetooth_state = "Ошибка Bluetooth"
            self._set_status(self._explain(e))
        finally:
            if self.scanning:
                self.scanning = False
                self._bump()

    @staticmethod
    def _explain(e: Exception) -> str:
        text = str(e) or e.__class__.__name__
        low = text.lower()
        if "turned off" in low or "not powered" in low or "radio" in low:
            return "Bluetooth выключен — включите его в настройках Windows"
        return f"Bluetooth: {text}"

    def _on_detect(self, device, adv) -> None:
        name = getattr(adv, "local_name", None) or getattr(device, "name", None) or ""
        if not name:
            return
        addr = device.address
        with self._lock:
            self._devices[addr] = device
            f = self.found.get(addr)
            is_new = f is None
            if f:
                f.rssi = adv.rssi
            else:
                self.found[addr] = Found(addr, name, adv.rssi)
        if is_new:
            self._bump()  # новые устройства перерисовывают список, смена уровня сигнала — нет
        # Запомненные ленты подключаются сами, как только их видно.
        if addr in self.remembered and addr not in self._tasks:
            self._start_session(addr, manual=False)

    # ------------------------------------------------------------------ подключение

    def toggle(self, addr: str) -> None:
        """Клик по ленте: подключить, если свободна; иначе отключить и забыть."""
        self.loop.call_soon_threadsafe(self._toggle, addr)

    def _toggle(self, addr: str) -> None:
        if addr in self.links or addr in self._tasks:
            self._remember(addr, False)
            t = self._tasks.get(addr)
            if t:
                t.cancel()
            else:
                self.links.pop(addr, None)
            name = self.found[addr].name if addr in self.found else "Лента"
            self._set_status(f"{name}: отключена")
        else:
            self._start_session(addr, manual=True)

    def _start_session(self, addr: str, manual: bool) -> None:
        def go():
            if addr in self._tasks:
                return
            self._tasks[addr] = self.loop.create_task(self._session(addr, manual))
        self.loop.call_soon_threadsafe(go)

    def _name(self, addr: str) -> str:
        f = self.found.get(addr)
        return self.display_name(f) if f else "Лента"

    async def _session(self, addr: str, manual: bool) -> None:
        """Живёт, пока лента нужна: подключение → работа → при обрыве переподключение."""
        bleak = self._ble()
        first = True
        client = None
        try:
            while True:
                self.links[addr] = CONNECTING
                self._bump()
                lost = asyncio.Event()
                client = bleak.BleakClient(self._devices.get(addr, addr),
                                           disconnected_callback=lambda _c: self.loop.call_soon_threadsafe(lost.set))
                try:
                    await asyncio.wait_for(client.connect(), 10 if (manual and first) else 25)
                    char = self._find_write_char(client)
                    if char is None:
                        raise RuntimeError("не найдена характеристика для записи")
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001
                    await self._safe_disconnect(client)
                    if manual and first:
                        # Ручное подключение сдаётся быстро; автоматическое ждёт ленту бесконечно.
                        reason = "не ответила" if isinstance(e, asyncio.TimeoutError) else str(e) or e.__class__.__name__
                        self._set_status(f"Не удалось подключиться: {self._name(addr)} {reason}")
                        return
                    first = False
                    if addr not in self.remembered:
                        return
                    await asyncio.sleep(3)
                    continue

                first = False
                self._remember(addr, True)
                self._queues[addr] = asyncio.Queue()
                self._wake[addr] = asyncio.Event()
                # Лента помнит яркость от телефонного приложения, а окно показывает 100%: выравниваем сразу.
                self._queues[addr].put_nowait(Cmd.brightness(100))
                self._wake[addr].set()
                self.links[addr] = READY
                self._set_status(f"Подключено лент: {self.ready_count}")
                writer = self.loop.create_task(self._writer(addr, client, char))
                try:
                    await lost.wait()
                finally:
                    writer.cancel()
                    self._queues.pop(addr, None)
                    self._wake.pop(addr, None)
                    self._slots.pop(addr, None)
                    self.links.pop(addr, None)
                    self._bump()
                await self._safe_disconnect(client)
                if addr not in self.remembered:
                    self._set_status("Соединение разорвано")
                    return
                self._set_status(f"{self._name(addr)}: связь потеряна, переподключаюсь…")
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            pass
        finally:
            if client is not None:
                await self._safe_disconnect(client)
            self.links.pop(addr, None)
            self._queues.pop(addr, None)
            self._wake.pop(addr, None)
            self._slots.pop(addr, None)
            self._tasks.pop(addr, None)
            self._bump()

    @staticmethod
    def _find_write_char(client):
        """Предпочитаем FFF3 (ELK-BLEDOM), иначе первая пригодная для записи."""
        chars = [c for s in client.services for c in s.characteristics]
        for c in chars:
            if c.uuid.lower() == WRITE_UUID:
                return c
        for c in chars:
            if "write-without-response" in c.properties or "write" in c.properties:
                return c
        return None

    @staticmethod
    async def _safe_disconnect(client) -> None:
        try:
            await asyncio.wait_for(client.disconnect(), 5)
        except BaseException as e:  # noqa: BLE001
            if isinstance(e, asyncio.CancelledError):
                raise

    # ------------------------------------------------------------------ запись

    async def _writer(self, addr: str, client, char) -> None:
        no_resp = "write-without-response" in char.properties
        queue, wake = self._queues[addr], self._wake[addr]
        try:
            while True:
                await wake.wait()
                wake.clear()
                while True:
                    try:
                        data = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        data = self._slots.pop(addr, None)
                        if data is None:
                            break
                    await client.write_gatt_char(char, data, response=not no_resp)
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 — обрыв обработает disconnected_callback
            pass

    def send(self, data: bytes) -> None:
        """Управляющая команда всем готовым лентам (по порядку, ничего не теряется)."""
        self.loop.call_soon_threadsafe(self._enqueue_all, data)

    def _enqueue_all(self, data: bytes) -> None:
        for addr in list(self._queues):
            self._queues[addr].put_nowait(data)
            self._wake[addr].set()

    def stream(self, data: bytes, side: str, split: bool) -> None:
        """Быстрый поток цветов подсветки. В режиме сторон каждая лента берёт цвет только своей стороны."""
        targets = [a for a in self.ready_ids if (self.side(a) if split else SIDE_ALL) == side]
        if targets:
            self.loop.call_soon_threadsafe(self._stream_to, targets, data)

    def _stream_to(self, targets: list, data: bytes) -> None:
        for a in targets:
            if a in self._wake:
                self._slots[a] = data
                self._wake[a].set()

    def set_power(self, on: bool) -> None:
        self.powered = on
        self._bump()
        self.send(Cmd.power(on))

    def identify(self, addr: str) -> None:
        """Мигает одной лентой, чтобы понять, какая это физически."""
        async def blink():
            for on in (False, True, False, True):
                if addr in self._queues:
                    self._queues[addr].put_nowait(Cmd.power(on))
                    self._wake[addr].set()
                await asyncio.sleep(0.4)
        self._submit(blink())

    def shutdown(self) -> None:
        async def stop():
            for t in list(self._tasks.values()):
                t.cancel()
            await asyncio.sleep(0.3)
        try:
            self._submit(stop()).result(timeout=6)
        except Exception:
            pass
