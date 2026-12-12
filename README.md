# Sonos S1 Web Remote

A lightweight web remote for **Sonos S1** systems that play a **local music library** (a shared folder on a PC).
Open it in Safari or Chrome on any phone, tablet or computer on your home Wi-Fi: nothing to install on the phone,
and it can be added to the home screen like an app.

Not affiliated with or endorsed by Sonos. It uses the open-source [SoCo](https://github.com/SoCo/SoCo) library.

## Features

- Whole library as a grid of **album covers** (from `folder.jpg`/`cover.jpg` or embedded artwork), A–Z headers
- Search by album or artist, sort by album or artist, adjustable cover size
- Album page: **Play album**, or start from any track
- Play/pause, previous/next, volume, mute, progress bar
- **Now Playing**: position slider, queue (tap to jump)
- **EQ**: bass, treble, loudness
- **Update music library index** button: a banner follows the Sonos indexing and the album list reloads when done
- Interface in **English or French**, chosen automatically from the phone's or browser's language

## How it works

A small Python server (Flask + SoCo) runs on the PC that hosts your music share. It only **sends commands**
to the Sonos player and reads album covers from disk. The Sonos players still stream the files from the
network share themselves, exactly as with the Sonos app. Audio never goes through this app.

## Requirements

- Sonos S1 system with a music library on a network share hosted by a **Windows PC that stays on**
  (it should work on macOS/Linux too, without the .bat/.vbs helpers; not tested)
- **Python 3.10+** from python.org: tick **"Add python.exe to PATH"** during installation
- The PC and the phones on the **same local network** as the Sonos players

## Installation

1. Download this folder (or clone it) somewhere on the PC, e.g. `C:\SonosRemote`.
2. Open a command prompt in that folder and install the dependencies:
   ```
   python -m pip install -r requirements.txt
   ```
3. Open `sonos_remote.py` in a text editor and set, at the top (`SETTINGS`):
   - `MUSIC_ROOT`: the folder **on this PC** that you shared with Sonos, e.g. `r"D:\Music"`.
     It is only used to show album covers.
   - `SONOS_IP` (optional): the IP address of one of your players, used if automatic discovery fails.
     It is shown in the Sonos app under *Settings > System > About My System*.
   - `SONOS_ROOM` (optional): the room to control if you have several. Empty = the first room found.
   - `PORT` (optional): 8000 by default.
4. Double-click **`Start-Remote.bat`**. A window shows the Sonos player found, the number of albums and the
   address to use on your phone, e.g. `http://192.168.1.20:8000`. The page also opens in your browser.
5. Allow access from your phone through Windows Firewall, **local network only**:
   right-click PowerShell > *Run as administrator*, go to the folder and run
   ```
   powershell -ExecutionPolicy Bypass -File .\allow-firewall.ps1
   ```
   Your home network must be set to **Private** in Windows (Settings > Network > Wi-Fi/Ethernet > Network profile).
6. On the phone, open the address shown in step 4. On iPhone: Share button > **Add to Home Screen**.

### Start automatically with Windows (no window)

Press `Win+R`, type `shell:startup`, Enter, and put a **shortcut to `start-hidden.vbs`** in that folder.
The remote then runs in the background whenever the PC is on (log: `cache\remote.log`).
To stop it: `Stop-Remote.bat`.

## Security

- Meant for your **home network only**. There is **no password**: anyone on your Wi-Fi can control the music.
- **Never** port-forward it or expose it to the Internet.
- `allow-firewall.ps1` restricts access to the local subnet and to private networks.

## Troubleshooting

- **"Sonos not reachable yet"**: check the PC is on the same network as the players; set `SONOS_IP`.
- **No covers (grey placeholders)**: `MUSIC_ROOT` must be the local folder behind the share that Sonos indexes
  (the first share listed in Sonos is used). Covers are cached in `cache\`; delete that folder to rebuild them.
- **Phone can't open the page** but the PC can: firewall (step 5), or the network is set to *Public* in Windows.
- **The PC's address changed** (after a router restart): open the menu ⋮ on the PC page to see the new address,
  and recreate the home-screen icon. A DHCP reservation on your router avoids this.

## License

MIT, see `LICENSE`. Built with the help of an AI assistant (Claude).

Shared as is, for the community: no support is provided, and issues are disabled. Feel free to fork it and adapt it.
