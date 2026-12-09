# LibreCorsa phone controller

Drives a car in LibreCorsa from your phone. `server.py` (on the computer that
runs the game) serves `controller.html` over HTTPS; the phone sends
steer / pedals / paddles over a WebSocket; the server feeds a **virtual
Xbox 360 gamepad**, so the game just sees a normal pad.

Phone UI: hold the phone like a wheel (tilt = steer, or touch-drag the wheel),
slide up on the two edge panels for throttle/brake, tap the + / − paddles to
shift, plus handbrake, recenter, and menu buttons.

---

## 0. Getting the code

```bash
# clone
git clone https://github.com/Anv-ide/librecorsa.git
cd librecorsa

# no git? download the whole folder as a zip:
#   github.com/Anv-ide/librecorsa → green "Code" button → "Download ZIP"
```

Then set up your host per §1.

## 1. Host computer (runs the game + `server.py`)

### Linux

```bash
pip install aiohttp cryptography evdev qrcode
sudo chmod 666 /dev/uinput        # so the virtual pad device can be created
python server.py
```

The server auto-generates a self-signed cert for the current LAN/Tailscale IP
(first run only; cert files are gitignored — each machine keeps its own).

Permanent uinput access (instead of re-running chmod after reboot):

```bash
echo 'KERNEL=="uinput", MODE="0666"' | sudo tee /etc/udev/rules.d/99-uinput.rules
```

### Windows

```powershell
# one-time: the ViGEmBus driver (virtual gamepad bus), otherwise server.py runs dry-run
winget install --id Nefarius.ViGEmBus     # or the .exe from https://github.com/nefarius/ViGEmBus/releases
python -m pip install aiohttp cryptography vgamepad qrcode   # use `py -m pip` if `python` isn't on PATH
python server.py
```

Without ViGEmBus the server still runs but in dry-run mode (UI works, nothing
reaches the game).

### macOS

`server.py` runs and serves the phone UI, but there is no virtual-gamepad
backing here yet, so it runs in **dry-run** mode. For real input, run
`server.py` on a Windows or Linux machine that LibreCorsa runs on — macOS can
only act as the "UI host" if you point the phone at that other machine.

### All hosts

`server.py` prints the URL and a QR code. It also prints a watchdog: if the
phone goes silent for 0.6 s, all controls release automatically.

---

## 2. Phone

1. Make sure phone and host can reach each other — options:
   - same Wi-Fi (unless the router isolates clients, see Tailscale below), or
   - phone's Wi-Fi hotspot with the laptop on it, or
   - **Tailscale** (recommended, below).
2. Open the printed URL, e.g. `https://192.168.x.x:8443`.
   Phone will warn about the certificate — tap **Advanced → Proceed**
   (Chrome: "Proceed to ..."). Just add /pro at the last of the url to use the pro controller.
3. Tap **START**. Grant motion access if asked (Android 11+).
   No motion sensor? The UI auto-switches to the touch wheel.

---

## 3. Tailscale (best option — works across different Wi-Fi networks)

Tailscale builds an encrypted mesh between devices, so the phone can reach
the host laptop even if they are on different networks, carriers, or Wi-Fi.

### Install on the computer

- Linux: `sudo apt install tailscale` (or distro equivalent)
  - if the box has no systemd, run: `sudo nohup tailscaled > /tmp/tailscaled.log 2>&1 &`
- Windows / macOS: `winget install Tailscale` / `brew install --cask tailscale`,
  or the app at https://tailscale.com/download

### Connect both devices

```bash
tailscale up     # print a login URL — open it in a browser, sign in
```

On the phone: install the **Tailscale** app (Play Store / App Store) and sign
in with the **same account**. Devices joining the same tailnet are the
closed mesh; free personal plan covers 3+ devices.

### Point the server at the Tailscale IP

Restart the server with your machine's Tailscale address (find it with
`tailscale ip -4`):

```bash
LIBRECORSA_IP=<your-tailscale-ip> python server.py
```

Then open `https://<your-tailscale-ip>:8443` on the phone (same
certificate warning → Advanced → Proceed). Tailscale routes over the local
network when both devices share one, so latency stays near-Wi-Fi.

### Per-OS quick start (host + Tailscale)

**Windows 11** (PowerShell):

```powershell
winget install Tailscale.Tailscale       # on first start, sign in: system-tray icon > Sign in
pip install aiohttp cryptography vgamepad qrcode    # `py -m pip ...` if python is missing
# one-time: ViGEmBus driver (winget install --id Nefarius.ViGEmBus)
$env:LIBRECORSA_IP = $(tailscale ip -4)
python server.py
```

**macOS** (Terminal):

```bash
brew install --cask tailscale
tailscale up
python3 -m pip install aiohttp cryptography qrcode
LIBRECORSA_IP=$(tailscale ip -4) python3 server.py
```

(macOS has no virtual-gamepad backing, so this is UI-host only — see §1.)

### Running two hosts

If you switch hosts (e.g. another laptop runs LibreCorsa), copy this folder
there, run `server.py` with its own `LIBRECORSA_IP`, and open that host's URL
on the phone. The phone controls whichever host's page is open.
