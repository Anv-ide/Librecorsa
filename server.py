#!/usr/bin/env python3
"""
LibreCorsa phone controller - laptop side.

Serves controller.html over HTTPS (needed for the phone's motion sensors),
receives steering / pedals / paddles over a WebSocket and feeds them into a
virtual Xbox 360 gamepad that the browser (and LibreCorsa) sees as a real pad.

  Windows : pip install aiohttp cryptography vgamepad qrcode   (+ ViGEmBus driver)
  Linux   : pip install aiohttp cryptography evdev qrcode      (+ access to /dev/uinput)
"""
import asyncio
import datetime
import ipaddress
import json
import os
import socket
import ssl
import sys
import time
from pathlib import Path

from aiohttp import web, WSMsgType

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get("PORT", "8443"))
ZERO = {"s": 0.0, "t": 0.0, "b": 0.0, "u": False, "dn": False, "h": False,
        "m": False, "c": False, "lay": "gt"}
LAYS = ("gt", "gtClassic", "f1", "forza", "bumper")


class BasePad:
    name = "none"

    def apply(self, d):
        pass

    def neutral(self):
        self.apply(ZERO)


class LinuxPad(BasePad):
    name = "Linux uinput virtual Xbox 360 pad"

    def __init__(self):
        from evdev import UInput, AbsInfo, ecodes as e

        self.e = e
        stick = AbsInfo(0, -32768, 32767, 16, 128, 0)
        trig = AbsInfo(0, 0, 255, 0, 0, 0)
        hat = AbsInfo(0, -1, 1, 0, 0, 0)
        cap = {
            e.EV_KEY: [e.BTN_SOUTH, e.BTN_EAST, e.BTN_NORTH, e.BTN_WEST, e.BTN_TL,
                       e.BTN_TR, e.BTN_SELECT, e.BTN_START, e.BTN_MODE,
                       e.BTN_THUMBL, e.BTN_THUMBR],
            e.EV_ABS: [(e.ABS_X, stick), (e.ABS_Y, stick), (e.ABS_Z, trig),
                       (e.ABS_RX, stick), (e.ABS_RY, stick), (e.ABS_RZ, trig),
                       (e.ABS_HAT0X, hat), (e.ABS_HAT0Y, hat)],
        }
        # Present as a genuine Xbox 360 pad so browsers use the "standard" mapping.
        self.ui = UInput(cap, name="Microsoft X-Box 360 pad",
                         vendor=0x045E, product=0x028E, version=0x0110)
        # shift buttons per in-game layout (game's PAD_LAYOUTS); gtClassic pulses the triggers
        self.shifts = {"gt": (e.BTN_SOUTH, e.BTN_WEST),
                       "f1": (e.BTN_SOUTH, e.BTN_WEST),
                       "forza": (e.BTN_EAST, e.BTN_WEST),
                       "bumper": (e.BTN_TR, e.BTN_TL)}

    def apply(self, d):
        e, ui, lay = self.e, self.ui, d.get("lay", "gt")
        old = getattr(self, "last_lay", None)
        if old and old != lay:  # drop the previous layout's shift buttons
            for code in (self.shifts.get(old) or ()):
                ui.write(e.EV_KEY, code, 0)
        self.last_lay = lay
        ui.write(e.EV_ABS, e.ABS_X, int(d["s"] * 32767))
        if lay == "gtClassic":
            ui.write(e.EV_ABS, e.ABS_RY, int((d["b"] - d["t"]) * 32767))  # pedals: stick up = throttle, down = brake
            ui.write(e.EV_ABS, e.ABS_Z, 255 if d["dn"] else 0)           # LT = shift down
            ui.write(e.EV_ABS, e.ABS_RZ, 255 if d["u"] else 0)          # RT = shift up
            extra = ()
        else:
            ui.write(e.EV_ABS, e.ABS_Z, int(d["b"] * 255))              # left trigger  = brake
            ui.write(e.EV_ABS, e.ABS_RZ, int(d["t"] * 255))            # right trigger = throttle
            ui.write(e.EV_ABS, e.ABS_RY, -int(d["c"] * 32767))         # clutch = right stick up (bind in-game)
            up, dn = self.shifts.get(lay, self.shifts["gt"])
            extra = (("u", up), ("dn", dn))
        for key, code in extra + (("h", e.BTN_EAST), ("m", e.BTN_START)):
            ui.write(e.EV_KEY, code, 1 if d[key] else 0)
        ui.syn()


class WindowsPad(BasePad):
    name = "Windows ViGEm virtual Xbox 360 pad"

    def __init__(self):
        import vgamepad as vg

        self.vg = vg
        self.pad = vg.VX360Gamepad()
        B = vg.XUSB_BUTTON
        # shift buttons per in-game layout; gtClassic shifts ride on the trigger button parts
        self.shifts = {"gt": (B.XUSB_GAMEPAD_A, B.XUSB_GAMEPAD_X),
                       "f1": (B.XUSB_GAMEPAD_A, B.XUSB_GAMEPAD_X),
                       "forza": (B.XUSB_GAMEPAD_B, B.XUSB_GAMEPAD_X),
                       "bumper": (B.XUSB_GAMEPAD_RB, B.XUSB_GAMEPAD_LB)}
        self.buttons = (("h", B.XUSB_GAMEPAD_B), ("m", B.XUSB_GAMEPAD_START))
        self.held = set()

    def apply(self, d):
        p, lay = self.pad, d.get("lay", "gt")
        old = getattr(self, "last_lay", None)
        if old and old != lay:  # drop the previous layout's shift buttons
            for btn in (self.shifts.get(old) or ()):
                if btn in self.held:
                    p.release_button(button=btn)
                    self.held.discard(btn)
        self.last_lay = lay
        p.left_joystick_float(x_value_float=d["s"], y_value_float=0.0)
        if lay == "gtClassic":
            p.right_joystick_float(0.0, d["b"] - d["t"])  # pedals: up = throttle, down = brake
            p.left_trigger_float(value_float=1.0 if d["dn"] else 0.0)
            p.right_trigger_float(value_float=1.0 if d["u"] else 0.0)
            shift = ()
        else:
            p.left_trigger_float(value_float=d["b"])
            p.right_trigger_float(value_float=d["t"])
            p.right_joystick_float(0.0, -d["c"])         # clutch = right stick up (bind in-game)
            up, dn = self.shifts.get(lay, self.shifts["gt"])
            shift = (("u", up), ("dn", dn))
        for key, btn in shift + self.buttons:
            if d[key] and btn not in self.held:
                p.press_button(button=btn)
                self.held.add(btn)
            elif not d[key] and btn in self.held:
                p.release_button(button=btn)
                self.held.discard(btn)
        p.update()


def make_pad():
    try:
        if sys.platform.startswith("linux"):
            return LinuxPad()
        if sys.platform == "win32":
            return WindowsPad()
        print("! macOS has no virtual gamepad support here - running in dry-run mode.")
    except Exception as exc:  # missing driver / permissions
        print(f"! Could not create virtual gamepad: {exc}")
        if sys.platform.startswith("linux"):
            print("  Try:  sudo chmod 666 /dev/uinput   (then run again)")
        elif sys.platform == "win32":
            print("  Install the ViGEmBus driver: https://github.com/nefarius/ViGEmBus/releases")
        print("  Continuing in dry-run mode (UI works, nothing is sent to the game).")
    return BasePad()


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def make_cert(ip):
    cert, key = HERE / f"cert-{ip}.pem", HERE / f"key-{ip}.pem"
    if cert.exists() and key.exists():
        return cert, key
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "LibreCorsa Controller")])
    now = datetime.datetime.now(datetime.timezone.utc)
    c = (x509.CertificateBuilder()
         .subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(days=1))
         .not_valid_after(now + datetime.timedelta(days=825))
         .add_extension(x509.SubjectAlternativeName(
             [x509.IPAddress(ipaddress.ip_address(ip)), x509.DNSName("localhost")]),
             critical=False)
         .sign(k, hashes.SHA256()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM,
                                    serialization.PrivateFormat.TraditionalOpenSSL,
                                    serialization.NoEncryption()))
    return cert, key


def clean(d):
    def f(v, lo, hi):
        try:
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return 0.0
    return {"s": f(d.get("s"), -1, 1), "t": f(d.get("t"), 0, 1), "b": f(d.get("b"), 0, 1),
            "u": bool(d.get("u")), "dn": bool(d.get("dn")),
            "h": bool(d.get("h")), "m": bool(d.get("m")), "c": bool(d.get("c")),
            "lay": d.get("lay") if d.get("lay") in LAYS else "gt"}


def main():
    pad = make_pad()
    ip = os.environ.get("LIBRECORSA_IP", lan_ip())
    cert, key = make_cert(ip)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)

    app = web.Application()
    app["last"], app["active"] = time.monotonic(), False

    async def index(_):
        return web.FileResponse(HERE / "controller.html",
                                headers={"Cache-Control": "no-store"})

    async def ws_handler(request):
        ws = web.WebSocketResponse(heartbeat=5)
        await ws.prepare(request)
        print("+ phone connected")
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                data = clean(json.loads(msg.data))
            except Exception:
                continue
            app["last"], app["active"] = time.monotonic(), True
            pad.apply(data)
        pad.neutral()
        print("- phone disconnected")
        return ws

    async def watchdog(app):
        async def loop():
            while True:  # failsafe: release everything if the phone goes silent
                await asyncio.sleep(0.2)
                if app["active"] and time.monotonic() - app["last"] > 0.6:
                    pad.neutral()
                    app["active"] = False
        task = asyncio.create_task(loop())
        yield
        task.cancel()

    async def pro(_):
        return web.FileResponse(HERE / "pro.html",
                                headers={"Cache-Control": "no-store"})

    app.router.add_get("/", index)
    app.router.add_get("/pro", pro)
    app.router.add_get("/ws", ws_handler)
    app.cleanup_ctx.append(watchdog)

    url = f"https://{ip}:{PORT}"
    print(f"\nGamepad : {pad.name}")
    if os.environ.get("LIBRECORSA_IP"):
        print(f"Open on your phone: {url}   (Pro controller: {url}/pro)\n")
    else:
        print(f"Open on your phone (same Wi-Fi): {url}\nPro controller: {url}/pro\n")
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except Exception:
        pass
    print("\nPhone will warn about the certificate - tap Advanced > Proceed.\n")
    web.run_app(app, host="0.0.0.0", port=PORT, ssl_context=ctx, print=None)


if __name__ == "__main__":
    main()
