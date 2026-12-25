# dashboard

A Raspberry Pi touch panel for the workshop. It shows a launcher with a nav rail, a printer status strip and an E-stop. Fluidd, Home Assistant and any other web apps open inside it, and everything is configured from a web portal.

**Version 1.19.1**

## What you get

- **Launcher.** A slim nav rail of apps, each opening in a frame. Each app has a **View** setting. *Auto* lets the site pick its layout. *Mobile* shows the site's touch/phone layout with big buttons, which suits Fluidd and Mainsail. *Desktop* shows the full layout, scaled down to fit on smaller screens. Every button has a status light: green when the app answers, gray (and dimmed) when it isn't available. Apps marked *keep loaded* stay connected so switching is instant; heavy pages like webcams unload when you leave them. If an app goes offline the panel says so, and reloads it automatically when it comes back.
- **Printer strip.** Appears only while a print is running or paused, on other apps' pages (Home and the printer's own page already show it). Shows state, file, progress, ETA, layer and hotend/bed temperatures from Moonraker. Pause, resume and cancel need a press-and-hold. **E-STOP** is always on the rail and works with a single tap.
- **Printer.** The printer app opens your printer's own web UI (Fluidd/Mainsail) and defaults to the *Mobile* view for its touch layout. The same connection feeds the home-screen printer card, the progress bar shown on other pages during a print, and E-stop.
- **Pop-up keyboard.** Tap a text field in any app (Home Assistant, Fluidd, the portal pages…) and a keyboard pops up:
  - a number pad for number fields; a full keyboard otherwise, with `@` for email and `/` and `.com` for web addresses
  - it opens at the top when the field is low on the screen, so it never covers what you're typing into
  - typing never takes focus away from the field; the ⌄ key closes it

  You can turn it off under Display.
- **Screen saver.** It starts after a set idle time (Display → *Screen saver after idle*, 10 minutes by default), before the screen turns off.
  - The panel's host name is drawn in EngBook's start-up style: the touchscreen logo is sketched in, the name traced and filled, then a dimension line with `TOUCH PANEL · IP`, the version, and the time and date.
  - Behind it is a blueprint grid with crosshair targets, dimension marks, coordinates and a drawing title block.
  - It redraws in a new spot every 12 seconds and the grid shifts with it, so nothing burns in. Between redraws the screen is still, which keeps the Pi nearly idle.
  - The first touch only closes it. You can also start it from Settings → *Screen saver*.
  - Lettering is IBM Plex, bundled when the image is built, the same as EngBook.
- **Home screen.** It shows a large clock and date, the current weather and a 6-day forecast (from Home Assistant's weather entity, or Open-Meteo for a location you enter), and a printer card only while the printer is connected. Tap the card to open the printer's web UI. Home Assistant tiles appear underneath if you add any.
- **CD import.** Plug in a USB CD drive, put a disc in, and it imports by itself. See *Importing CDs*.
- **Idle behavior.** After a set time with no touches the panel goes back to the home page, then turns the screen off. It can also turn off overnight. Any touch wakes it, and that first touch only wakes the screen; it never presses a button.
- **Pop-up alerts.** Send them from Home Assistant (e.g. "Print finished").
- **Per-app health** in the Apps tab: online/offline, HTTP status, response time, and a warning when a site refuses to be shown inside the panel (X-Frame-Options / CSP). "Test now" checks a URL before you save it.
- **On-screen Settings** (the gear at the bottom of the rail):
  - update the panel software and Raspberry Pi OS from the touchscreen, with step-by-step progress and a log
  - reload, turn the screen off, restart the browser, or reboot (with hold-to-confirm)
  - scan a QR code to open the admin portal on your phone
  - see the panel's address, the admin portal link, CPU temperature and uptime
- **Remote control** in the portal's Remote tab: watch the touchscreen live and click, scroll and type on it from any browser. It's for troubleshooting; the screen stays awake while you're connected.
- **Admin portal** at `http://<panel>:8080/admin`, behind a password: apps, tiles, display, integrations, a live screenshot of the panel, reload / restart browser / reboot, update from GitHub, and backup/restore.
- **MQTT device in Home Assistant.** A *Page* selector, a *Screen* switch, and *Reload* and *Reboot* buttons.

## Hardware

- Raspberry Pi 5 (4 GB or more) with the official 27 W power supply
- An HDMI touchscreen with its **own** power supply. Check whether it supports DDC/CI if you want real backlight-off.
- An NVMe/SSD or a high-endurance SD card (see *Storage* below)

## Install

1. In **Raspberry Pi Imager**, flash **Raspberry Pi OS Lite (64-bit)**. In the Imager settings, set the hostname (e.g. `dashboard`), your user, an SSH key and Wi-Fi.
2. Boot the Pi, SSH in with the account you made, and run:

   ```bash
   sudo apt-get update && sudo apt-get install -y git
   sudo git clone https://github.com/leonidis2013/dashboard /opt/dashboard
   sudo /opt/dashboard/install.sh
   sudo reboot
   ```

   If the repo is private, clone with a GitHub personal access token (`https://<token>@github.com/...`) or a deploy key.
3. Open `http://dashboard.local:8080/admin` from your computer. On the first visit you choose the admin password. (Or set `ADMIN_PASSWORD` in `docker-compose.yml` before installing.)
4. In **Apps**, add your machines once each:
   - the printer's web UI (Fluidd/Mainsail) with **Type: Printer**
   - Home Assistant with **Type: Home Assistant**
   - anything else as **Web page**

   The panel uses those addresses for everything: the printer reaches Moonraker through the web UI address, or on port 7125 automatically, and HA's address is used for tiles, weather and auto-login. Put the HA token and the MQTT login on the **Passwords** tab.

The installer:
- installs Cage, Chromium, wlr-randr, wlopm and Docker
- creates a locked `panel` user that runs the screen
- installs two services:
  - `dashboard-hostd` (a root helper)
  - `dashboard-kiosk` (Cage + Chromium on tty1)
- starts the `dashboard` container

It's safe to run again.

## Home Assistant setup

- **Allow HA inside a frame.** Add this to `configuration.yaml`, then restart HA:
  ```yaml
  http:
    use_x_frame_options: false
  ```
- **No login screen on the panel (recommended: token).** Make a non-admin `panel` user in HA, log in as it, and create a **long-lived access token** (Profile → Security). Paste it under **Passwords → Home Assistant**, tick **Log the panel into Home Assistant with this token**, and save. (All logins — admin password, HA token, MQTT broker — live on the Passwords tab; Integrations only holds addresses.) The panel signs HA in by itself. The same token feeds the home tiles. The Home Assistant URL there must match the app's address (same IP/host and port).
- **Alternative: trusted networks.** If you'd rather not use a token, allow the `panel` user without a password from the panel's IP only:
  ```yaml
  homeassistant:
    auth_providers:
      - type: trusted_networks
        trusted_networks:
          - 192.168.x.y/32      # the panel's IP
        trusted_users:
          192.168.x.y: <panel user id>
        allow_bypass_login: true
      - type: homeassistant
  ```
  Add `?kiosk` to the HA app URL if you use the kiosk-mode card from HACS.
- **Tiles.** They use the same token from the Passwords tab.
- **MQTT.** Use the Mosquitto add-on. The panel appears automatically as a device.

**Pop-up when a print finishes** (example automation action):
```yaml
action: mqtt.publish
data:
  topic: dashboard/panel1/alert
  payload: '{"title":"Print finished","message":"The Voron is done.","level":"success","timeout":120}'
```
To switch the panel to a page, select an option on the *Page* entity, or publish the app id to `dashboard/panel1/page/set`.

## Importing CDs

Plug a USB CD drive into the Pi and open **CDs** on the rail. Put a disc in and the panel:

1. looks up the artist, album, track names and cover (MusicBrainz and the Cover Art Archive)
2. reads every track twice and compares the two, with a third read if they differ, then saves it as FLAC (16-bit / 44.1 kHz, exactly what's on the CD)
3. files them as `Artist/Album (Year)/01 - Title.flac` with `cover.jpg`, and tags every file
4. ejects the disc and says it's ready for the next one
5. copies the album to your shared folder

- **Check before sending.** Every finished album waits under *Waiting for you*, where you can edit anything before it's filed and copied to the shared folder. Meanwhile, keep feeding in discs. To let recognized albums go straight through, turn off *Let me check each album before it's sent* in the portal's **CDs** tab.
- **Needs fixing.** Discs that aren't recognized, match more than one album, or have unreadable tracks always wait there. The rip is kept, so you can go on with other discs. Tap the right album on the panel, or use the portal's **CDs** tab to search by name or barcode, type names or choose a cover picture.
- **Photos from your phone.** Scan the QR code shown next to a disc that needs a look (or the one in Settings), then use *Photo of the cover* and *Scan the back of the case*. Drag the dots to the corners and the picture is straightened. The track list is read on the panel itself (a progress bar shows each step), nothing is sent out, and titles it isn't sure of are outlined for you to check. A second photo from another angle fills in what glare hid.
- **Quality.** Scratched spots are read again until they come out right, and any that can't be fixed are listed. Turn off *Read every track twice and compare* to import in about half the time.
- **Sets.** Discs of a multi-disc album go in one folder as `1-01 - Title.flac`, `2-01 - Title.flac`, tagged with their disc number. The panel says which discs are still missing. For a set that isn't recognized, fill in *Disc* and *Discs in set* yourself, with the same artist, album and year on each disc.
- **Series.** Give an album or story a *Series* and a *Number in series*, for example *The Chronicles of Narnia*, *1*. It's separate from the disc number, so one story can still have several CDs. Files go in `Artist/Series/01 - Album (Year)`, and the songs are tagged with the series, the number and a sort name that keeps the stories in order. All discs of a story share it, and after one story the next number is suggested.
- **Grouping discs.** For a story or album on several CDs, use *Group discs…* in the portal's **CDs** tab. Tap the discs in playing order, name the story once, and they become one album in one folder with one cover. Unnamed tracks can be numbered straight through (*Part 1* to *Part 48*). Tracks that already have names keep them unless you tick *Number every track*. It works on imported and waiting discs, and again later to change the order or add a disc.
- **Suggestions.** When a disc isn't recognized, the importer guesses from what came before it: the next disc of a set that's under way (filled in for you, with the same cover, right after another disc of it), the next number of a series (*… 1* is followed by *… 2*), or a second disc of the album you just did. Tap a guess to use it. If an album turns out to have more discs, the earlier ones are renumbered to match. Artist and album boxes also complete names already in your library.
- **Speeds.** The CDs page shows reading and copying speed, time left and errors fixed. Each album keeps its numbers in the portal.
- **Shared folder (SMB).** In the portal's **CDs** tab, enter the server's IP address and the folder. The folder starts with the share's name, such as `music/CDs`. If it's password protected, its login goes on the **Passwords** tab; if not, turn off *Needs a username and password* and make sure guests can write to the folder. Save, then press **Test**. If the server is off, albums wait and copy when it's back. Files that were already in the folder are never replaced without asking.
- **Checking, and freeing space.** An album is about 300-400 MB. In the portal's *Imported* list, tick albums (or *Select all*) and choose *Check*, or *Check, then delete from the Pi*. Each song's audio is tested, then the file is read back from the shared folder and compared bit for bit. An album is deleted from the Pi only if every song matches; one that doesn't is copied again and re-checked, and otherwise stays. Turn off *Keep a copy on the panel too* to do this by itself after every copy. To rename or group an album that is only on the shared folder, tick it and choose *Bring back to the Pi* first.
- **Backup.** The portal's backup file holds settings only, not music.
- **Drive power.** Slim USB drives draw a lot when they spin up. Use the official 27 W supply, or a powered USB hub. Keep the drive off the printer's table: vibration causes read errors.

## How it fits together

```
 Pi 5
 ├─ dashboard-kiosk  (systemd, user "panel")
 │    Cage ─ Chromium --kiosk http://127.0.0.1:8080/   (DevTools on 127.0.0.1:9222 only)
 ├─ dashboard-hostd  (systemd, root, stdlib Python)
 │    touch idle timer · screen on/off · reboot · restart kiosk · git pull + rebuild
 │    unix socket /run/dashboard/host.sock
 └─ docker: dashboard  (host network, named volumes dashboard-data and dashboard-music)
      FastAPI: launcher · admin portal · websocket to the screen
      CD import: cdparanoia · FLAC · MusicBrainz · SMB copy
      Moonraker poller · HA poller · app health checks · MQTT bridge · screenshots
```

- **Idle detection is done by the host helper,** which reads the Pi's input devices directly. Touches inside an embedded site never reach the launcher page, so the browser can't tell when you've touched the screen.
- **Commands from HA or the portal go through the launcher's own websocket,** so the nav rail never disappears. The browser debugging port (localhost only) is used for screenshots, hard reloads and the Remote tab, which streams the screen and sends your mouse and keys into it. Only a logged-in admin can open the Remote tab. After an update, the Remote view reconnects to the refreshed screen by itself, and the portal reloads onto the tab you had open.
- **Access control.** The screen itself (`127.0.0.1`) is trusted. Every other device on the network has to log in to the admin portal before it can control anything.

## Storage

Settings live in the Docker named volume `dashboard-data`, and imported CDs in `dashboard-music`. **Don't turn on the read-only overlay filesystem** in `raspi-config`: Docker keeps its volumes on the root filesystem, so the overlay would wipe your settings at every reboot. Use an NVMe/SSD or a high-endurance card, and keep a backup from the portal.

## Screen notes

- **Rotation.** Set it under Display. Touch input rotates with it automatically.
- **Screen off.** The panel uses `wlopm` (Wayland power management) and also blanks itself to black. If your monitor stays lit, set a custom command such as `ddcutil setvcp D6 04` (off) / `ddcutil setvcp D6 01` (on), if the monitor supports DDC/CI. Install it with `sudo apt install ddcutil` and add the `panel` user to the `i2c` group.
- **Browser settings.** The kiosk starts Chromium's own binary with its flags listed in `kiosk/start-kiosk.sh`, so Raspberry Pi OS's desktop defaults in `/etc/chromium.d` (forced accessibility, remote extensions) don't apply and OS updates can't change them.
- **Wake on touch only.** Only real input devices (touchscreen, mouse, keyboard) wake the screen. The HDMI ports' CEC and plug/unplug devices are ignored, so a monitor that resets its link when it turns off can't wake itself.
- **Video.** The Pi 5 has no hardware H.264 decoding, so keep the webcam to 720p, or MJPEG at a modest frame rate.

## Updating

Everything is in the portal's **Updates** tab:

- **Dashboard app:** *Check for updates* lists what's new on GitHub. *Update now* downloads it, rebuilds, restarts, updates the system files if they changed, and **the panel refreshes itself**. *Reinstall* rebuilds even if nothing changed.
- **Operating system:** *Check for updates* lists the packages. *Install updates* runs a full Raspberry Pi OS upgrade (including Chromium and Docker) and refreshes the app's base image. When the browser or its graphics libraries are updated, the panel goes blank for a few minutes while they are replaced, then the dashboard comes back. If *Reboot automatically* is ticked, it reboots only when the update needs it.

Progress shows step by step with a live log. Updates run in their own background job, so closing the browser doesn't stop them. Logs are kept in `/var/log/dashboard-*.log`.

By hand on the Pi:
```bash
cd /opt/dashboard && sudo git fetch origin main && sudo git checkout -f -B main origin/main && sudo ./install.sh
```

## Troubleshooting

| Symptom | Check |
|---|---|
| Black screen after boot | `systemctl status dashboard-kiosk` and `journalctl -u dashboard-kiosk -b` |
| Portal not loading | `docker ps`, `docker logs dashboard` |
| "Host helper not running" | `systemctl status dashboard-hostd` |
| HA page blank in the panel | `use_x_frame_options: false` missing |
| Taps land in the wrong place | rotation/output setting under Display |
| Screen won't turn off | custom DDC command (see Screen notes) |
| CDs icon stays gray | the USB drive isn't seen: check `ls /sys/block` for `sr0`, and its power |
| Copying says the server refused something | press *Test* in the CDs tab: it names the folder and the step. On TrueNAS, give the user *Full Control* in the dataset's ACL and apply it recursively, so folders that already exist get it too |
| CD drive drops out while importing | not enough USB power; use a powered hub |
| Klipper "Timer too close" | make sure the panel is **not** running on the Voron's own Pi |

## License

© Jerod Ulicki
