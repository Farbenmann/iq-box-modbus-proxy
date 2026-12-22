# iq-box-modbus-proxy

A small Modbus TCP proxy that sits between an **IQ box** (KiwiGrid energy manager, as shipped with EKD / AMPERE
storage systems) and a **SAJ hybrid inverter**. It passes all reads through and records every write the box sends,
optionally blocking them.

It is meant as a **diagnostic tool**: to find out what the box (and the cloud behind it) actually writes to the
inverter, for example during a grid charge or after changing the mode in the EKD app. It came out of preparing for the
EKD insolvency and is shared on request in the [OpenAmpere](https://github.com/Gr33ndev/OpenAmpere) discussion
[#763](https://github.com/Gr33ndev/OpenAmpere/discussions/763). It is not a way to run the box and another controller
side by side permanently.

*Deutsche Kurzfassung: [unten](#deutsch).*

## What it does

```
IQ box  ──►  modbus_proxy.py (e.g. :1502)  ──►  SAJ inverter (:502)
```

- Function codes 1–4 (reads) are forwarded unchanged.
- Everything else counts as a write and is appended to `data/writes.jsonl`:
  `{"time": "...", "mode": "log", "unit": 1, "fc": 16, "register": "0x8300", "values": [3, 2, 5000], "ok": true}`
- Mode, read from the file `data/mode` on every write (switch without restart):
  - `log` (default, also when the file is missing): writes are executed – the proxy behaves like a plain cable.
  - `block`: writes are **not** executed, but the box gets a normal success response.
- All clients share one connection to the inverter, and requests are sent one at a time.
- A read is retried once after a lost connection; a write is never retried.
- If the inverter does not answer, the client gets Modbus exception 0x0B (gateway target failed to respond).
- Standard library only, Python 3.8+ (`summarize_log.py --tz` needs 3.9+). About 170 lines.

The log contains no client addresses. Connection events (with client IP) only go to stdout.

## Run it

Environment variables:

| Variable | Default | |
|---|---|---|
| `TARGET_HOST` | – (required) | address of the inverter |
| `TARGET_PORT` | `502` | |
| `LISTEN_HOST` / `LISTEN_PORT` | `0.0.0.0` / `1502` | where the box connects to |
| `ALLOWED` | empty = everyone | comma-separated client IPs, e.g. only the box |
| `DATA_DIR` | `./data` | `mode` and `writes.jsonl` |

Plain Python:

```sh
TARGET_HOST=<inverter-ip> ALLOWED=<box-ip> python3 -u modbus_proxy.py
```

Docker Compose: see [`docker-compose.example.yml`](docker-compose.example.yml).

Then, in the box's local setup page (`http://<box-ip>/em-setup/`), open the inverter device and change its **host** to
the machine running the proxy and its **port** to `1502`. Leave the unit ID as it is. Note down the original values
first – on our box the host was the inverter's `.local` name and the port `502`. To undo, set them back.

Check that the proxy log shows `connected: <box-ip>` and that the box keeps showing live values.

## Things we observed (one SAJ type 0x005E, H2 family)

- The inverter accepted **exactly two** persistent Modbus TCP connections; a third client got its TCP connection but
  every request was reset. The proxy uses one of the two (for the box), so there is still a second one for your own
  reader.
- The box kept its devices and counters after the address change, and did not switch back on its own in the first days.
- With the EKD app on "Solarbasiert" (solar-based), the box sent **no writes at all** for days.
- Every night around 00:33–00:42 local time the inverter stops answering for one to a few minutes, with or without the
  proxy. You will see a few `inverter not responding` lines and reconnects then.

Your device may behave differently – please report what you see.

## Sharing results

`summarize_log.py` turns the log into Markdown you can paste into a discussion:

```sh
python3 summarize_log.py data/writes.jsonl --tz Europe/Berlin
python3 summarize_log.py data/writes.jsonl --tz Europe/Berlin --since 2026-12-20T13:00 --until 2026-12-20T16:00 --timeline
```

It prints one row per register (count, first/last time, values seen, failed writes) and, with `--timeline`, every write in
order. Particularly interesting for OpenAmpere's open questions (`docs/devices/topics/iq-box.md`):

- what the box writes when a **grid charge** is requested, and whether the block **0x8300–0x8306** ends by itself,
- what it writes in the **other modes of the EKD app**.

The output contains no addresses or serial numbers. Read it anyway before posting.

## Caution

- **Do not use `block` blindly.** If the box has put the battery into a special state (passive mode, a grid charge,
  a raised minimum SOC) and you then block the write that would end it, the inverter can stay in that state. Before
  switching to `block`, make sure no such state is active. Do not stop the proxy or switch modes in the middle of a grid
  charge.
- The box may react to blocked writes by retrying them, by reporting an error to the cloud, or in other ways nobody
  has tested yet.
- This changes how your storage system is controlled. Check what your contracts, warranty and grid operator
  arrangements (e.g. §14a EnWG controllable devices) say. Use at your own risk.
- Not affiliated with SAJ, KiwiGrid, EKD or AMPERE.

## Tests

```sh
python3 -m unittest discover -s tests
```

The tests use a simulated inverter, so you do not need a device.

## License

MIT, see [LICENSE](LICENSE).

---

## Deutsch

Ein kleiner Modbus-TCP-Proxy zwischen **IQ-Box** (KiwiGrid-Energiemanager der EKD-/AMPERE-Speicher) und
**SAJ-Wechselrichter**. Lesen geht unverändert durch, jeder Schreibbefehl der Box landet in `data/writes.jsonl`. Im Modus
`block` (Datei `data/mode`) werden Schreibbefehle nicht ausgeführt, die Box bekommt trotzdem eine Erfolgsmeldung.
Gedacht zum **Beobachten**: Was schreibt die Box bei einer Netzladung, in den Modi der EKD-App, nach Ende der Cloud?
Entstanden bei der Vorbereitung auf die EKD-Insolvenz, geteilt auf Wunsch in der OpenAmpere-Diskussion #763.

Kurzanleitung:

1. Proxy starten (`TARGET_HOST=<IP des Wechselrichters> python3 -u modbus_proxy.py` oder per Docker, siehe oben).
2. In der lokalen Einrichtungsseite der Box (`http://<IP der Box>/em-setup/`) beim Wechselrichter Host und Port auf den
   Proxy umstellen (Port 1502), alte Werte vorher notieren.
3. Im Log muss `connected: <IP der Box>` stehen. Die Box zeigt weiter Live-Werte.
4. Auswerten mit `python3 summarize_log.py data/writes.jsonl --tz Europe/Berlin [--timeline]` und die Ausgabe gern in
   der Diskussion posten. Sie enthält keine Adressen oder Seriennummern, trotzdem vorher lesen.

Vorsicht mit `block`: Hat die Box den Akku gerade in einen Sonderzustand gesetzt (Passivmodus, Netzladung,
angehobener Mindest-SOC), bleibt er dort, wenn der beendende Schreibbefehl gesperrt wird. Nie mitten in einer Netzladung
umschalten oder den Proxy anhalten. Verträge, Garantie und §14a-Vereinbarungen prüfen. Nutzung auf eigene Gefahr.
