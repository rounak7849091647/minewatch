# Running the demonstration yourself

One script. You do not need to understand the stack to show it.

```bash
./demo.sh start
```

First run takes about **8 minutes** — it builds the images and seeds the
database. Later runs take about **90 seconds**. When it finishes it prints the
URL and the logins.

---

## Before the first run

**Install Docker Desktop** — <https://www.docker.com/products/docker-desktop/>
Start it and wait for the whale icon to stop animating. Nothing else needs
installing: Python, PostgreSQL, Java and Node all run inside containers.

**Install VS Code** — <https://code.visualstudio.com/>
Open this folder with **File → Open Folder**, then open a terminal inside it
with **Terminal → New Terminal** (`` Ctrl+` ``). Every command below is typed
there.

---

## The four commands

| Command | What it does |
|---|---|
| `./demo.sh start` | Brings everything up, configures it, and checks it answers |
| `./demo.sh status` | Is it running, and is it answering? Prints the logins again |
| `./demo.sh stop` | Stops it. The data stays. `start` brings it back in ~90 s |
| `./demo.sh reset` | Deletes the database and starts clean. Asks you to confirm |

If something looks wrong: `./demo.sh logs api` (or `postgis`, `keycloak`,
`kong`, `web`). `Ctrl+C` stops watching the logs; it does not stop the stack.

---

## Showing it

Open **<http://localhost:5173>** and sign in.

| Sign in as | Password | Sees |
|---|---|---|
| `executive` | `exec` | Every district, and the sensitive layers |
| `area.officer` | `area` | One district, sensitive layers allowed |
| `field.officer` | `field` | One district, no sensitive layers |

A sequence that holds together, roughly 10 minutes:

1. **Sign in as `executive`.** The map, the layer list down the left, click a
   mine for its panel.
2. **Compliance analysis → "Pit beyond sanctioned boundary."** The platform
   found it; the figures are in hectares and decompose into their inputs.
3. **Map layers → the ▤ button** on any layer. The attribute table behind the
   shapes — sort a column, filter it, click *Show* to fly to one.
4. **File tab → Document.** Upload any PDF. It lands *awaiting a decision*.
5. **File tab → Approvals.** Clear the document you just filed. Note that it
   records who decided, as what role, with the note.
6. **File tab → Export.** Download a GeoPackage and open it in QGIS, if you
   have it. One file, no conversion.
7. **Sign out. Sign in as `field.officer`.** The same screens. Fewer mines.
   That difference is enforced by the database, not by the browser.

**Say this once, early:** every figure is synthetic. The satellite imagery and
the mining geography are real; the operators, the production and the rupees
are invented. Nothing here is a statutory record.

---

## If something goes wrong

**"Docker is not running."** Start Docker Desktop and wait for the whale to
settle.

**"A port the SIGN-IN depends on is taken."** Something else on your machine
holds 5173, 8081 or 8002, and those three cannot move — the sign-in redirect
is pinned to them. Find it:

```bash
lsof -nP -iTCP:5173 -sTCP:LISTEN
```

If it is another Docker project: `docker ps`, then `docker stop <name>`.

The *other* ports — PostgreSQL, GeoServer, the API — move by themselves if
something already holds them, and the choice is written to
`coalfield-platform/.env`. You do not need to stop your own PostgreSQL.

**The portal loads but everything is empty, or 404.** The gateway lost its
configuration — it holds it in memory, so restarting that container alone
wipes it. `./demo.sh start` puts it back; it is safe to run at any time.

**The map is blank but the data is there.** GeoServer has no layers. Run
`./demo.sh start` again, and if it still complains look at
`/tmp/minewatch-geoserver.log`.

**It was working yesterday and now it is not.** `./demo.sh start`. If that
does not fix it, `./demo.sh reset` — but that deletes anything filed during
previous demonstrations.

---

## Before a demonstration that matters

Run it **the day before, on the machine and the network you will use.**

```bash
./demo.sh reset     # clean database, nothing from previous run-throughs
./demo.sh status    # confirm it answers
```

Then walk the sequence above once. The first run after a `reset` is the slow
one; do not discover that in the room.

The demonstration runs entirely on your machine. It does not need the
internet, except for the **Real data** tab, which fetches live satellite
imagery from AWS and Microsoft's Planetary Computer.
