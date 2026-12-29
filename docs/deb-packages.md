# Debian packages

`tw-deb` makes one `.deb` per Tidewater tool, all the same way. The toolkit has no
package of its own: it ships inside each tool's. Nothing here publishes or signs; that is the apt repository's job.

## In a tool's repository

Add a table to `pyproject.toml` (made-up values):

```toml
[tool.tidewater.deb]
summary = "Safe S3 buckets with an exact preview of every change"  # one line, at most 80 characters
maintainer = "Example Packager <packages@example.com>"             # apt shows this to everyone
commands = ["tw-s3"]                   # linked in /usr/bin; every script when left out
serve = ["tw-s3", "serve"]             # what the service runs

[tool.tidewater.deb.environment]       # for the service; {etc} and {data} are filled in
TW_S3_SETTINGS = "{etc}/settings.toml"
TW_S3_STATE_DIR = "{data}/state"
TW_S3_TOKEN_FILE = "{data}/console.token"

[tool.tidewater.deb.console_plugin]    # plugs the tool into the console at install (below)
id = "buckets"                         # the console's name for it; default the tool's folder name
base_url = "http://127.0.0.1:21101"    # where the service listens, on this machine
```

Also: `tool` (the folder name, else the package name without `tidewater-`), `settings` (a starter settings file in
the repository), `depends` (more Debian packages), `conflicts`, `replaces`, `needs_console`, `homepage`, `before_remove`, `own_account`, `own_settings`, `stays_in_aws`, `memory`. The repository needs a `uv.lock`: the
package holds exactly what it names.

**`depends`** is a list of Debian dependencies, each a package name with at most one version rule
(`"tidewater-console (>= 1.4.0)"`), alternatives joined by ` | `. Nothing else is accepted. **Every tool needs the
console**: a package that is not `tidewater-console` gets `tidewater-console` in its Depends, unless `depends`
already names it (with a version rule, say) or the table says `needs_console = false`.

**`conflicts`** and **`replaces`** are Debian's own fields: lists of package names, each with at most one version rule, no alternatives. A package that
takes the place of an older one names it in both, `conflicts = ["tidewater-old"]` and `replaces = ["tidewater-old"]`: installing the new one
removes the old one in the same step, and the two never run together. That is a remove, not a purge: the old one's settings and data stay.

**`before_remove`** is one of the package's commands with its arguments, like `["tw-s3", "uninstall", "--stays-in-aws"]`,
that says what stays behind when the package goes. A remove runs it first, as the service's user, for at most 30 seconds, and shows its
words after apt's own. A purge long after the remove shows them again, before the data goes. When it fails, nothing is
shown and the package goes all the same.

**`own_account = true`** runs the service as a user of its own, named like the package. Without it, a service runs as `tidewater`, as the
console does, and who breaks into the tool can act as the console.

- The service keeps everything in `{data}/state`, which only its user can open, and can write nowhere else but `{data}/public`, also not in its
  settings or the shared tag and naming rules. `{etc}`, the settings file and `{data}` are root's.
- `{data}/public` is for what every user of the computer may read, such as a mark that the tool is off for now.
- It reads the shared tag and naming rules. For that its install opens their two folders for reading to every user of the computer.
- The secret is there twice, each copy readable by one user only: `{data}/console.token` for the console and
  `{data}/state/console.token` for the service, which `serve` must name. Each install makes the second from the first.
- The plug-in file says `"account": "<package>"`. The console must take a port held by that user; one that does not know the
  field refuses every call, so `depends` must ask for one that does.
- A package that ran as `tidewater` before can switch: at the update `{data}/state` is copied to the new user, and the old
  folder is deleted once the copy is whole. `{data}/aws` goes to `{data}/state/aws` the same way, with a link in its old place. Links are
  copied as links, and a `state` that is itself a link stops the update. If the move fails, the update stops and nothing is deleted. Anything
  else in `{data}` stays as it was. There is no way back to a package from before the switch, except by a purge.
- For the switch, a tool's table needs: `{data}/state/console.token` as its token file (as an environment value, as an older settings file names
  the console's copy), `{data}/state/aws` in the two AWS values, and `depends` with `tidewater-console-tools (>= 4)`.
- **`own_settings = true`** beside it is for a service that writes its settings file itself (S3's setup does): `{etc}` and the file are then the
  service's own and it may change them. Leave it out when the tool keeps what its pages save in `{data}/state`.
- Purge deletes the user too. Not possible for the console.
- It does not hide what the service answers: whoever can read the console's copy of the secret can still ask it. Today that is
  every service that runs as `tidewater`.

**`stays_in_aws`** is for a package with `own_account` and without `before_remove`: a text file in the repository, like `"packaging/stays-in-aws.txt"`, that says what
stays in AWS when the package goes and how to delete it.

- `apt remove` shows it after apt's own words; a purge long after the remove shows it again. An update shows nothing.
- It is put into the package's script when the package is made. No command of the tool runs, so it cannot say what is there now:
  write "if there is a stack ...".
- Plain ASCII, at most 40 lines of 78 characters. The message at the end of a purge points at it as "the list above", so name each
  part and how to delete it.

**`memory`** gives the service its own memory limit; without it: `max` 1G (see "Memory limit" below).

```toml
[tool.tidewater.deb.memory]
max = "4G"        # stopped and started again here; a whole number with M or G
# high = "4072M"  # slowed above here; left out: 24 MB below max. Keep the two close together
```

**`page/page.json`** (a file, not a setting) is the tool's own page, which the console shows before the install. Without it a tool builds as before.

- It holds `v` (1), `name`, `title`, `lead`, `color`, `shots`, `groups`, `levels` and `which`. A picture in `shots` is
  `{"name": "servers", "label": "Your servers", "alt": "..."}`, and its file is `page/shots/servers.png`.
- A feature has `title`, `text` and `level`, one of the `levels`. `"off": true` says it is off until someone turns it on in Settings;
  `"tick": true` says the setup has a tick of its own for it, and such a feature may leave out `level`.
  When `levels` has one level only, every feature may leave it out, and the page then draws no level label.
  `"label": "Fixed size only"` is a short text of the tool's own, shown beside the level; it may be left out, and an older console passes it over.
- Two parts may be left out: `intro` (a text), the line about the labels, and `how` (`{"title": ..., "text": ...}`), the start of the last
  card. They are for a tool that has no levels; without them the console says its own.
- `tw-deb build` checks it all and stops at a wrong value. It adds each picture's path, checksum and size, and puts the page in the package
  as the field `Tidewater-Page`, on one line. `apt-cache show PACKAGE` gives it before the install.
- The pictures go to `pages/<package>/<version>/` in the `--out` folder. Publish that folder beside the packages.
- The limits: 3 pictures of 400 KB (PNG), 8 groups of 12 features, 300 characters a text, 30 a feature's label, 32 KB in all. Plain text, no HTML, no links.
- A console reads the field with `tidewater_toolkit.tool_page.read(field, package, version)`, which gives None for a page it must not use,
  and checks a fetched picture with `picture_matches(data, shot)`.

**`on_demand`** adds a second service that its socket starts at the first visit. The table names two unit files in the
repository, shipped as they are:

```toml
[tool.tidewater.deb.on_demand]
service = "packaging/sample/tidewater-s3-sample.service"
socket = "packaging/sample/tidewater-s3-sample.socket"
```

- Both have one name, the package's with a word behind it. The service starts one of the package's commands by its full
  path, `/opt/tidewater/<tool>/bin/<command>`.
- Its user and folders are the unit's own: `DynamicUser=yes` (a user made for each run) and, if it writes,
  `RuntimeDirectory=` (in memory, gone at each stop). A fixed user or a folder that stays is refused, so remove and
  purge have nothing of it to delete.
- Install enables and starts the socket only; one that someone disabled stays disabled. A socket that cannot start (its
  port is taken, say) never stops the install. Upgrade and remove stop the socket and the service; purge forgets that
  the socket was enabled.
- The memory limit below is not added to it: write `MemoryHigh=` and `MemoryMax=` in its unit file.
- The socket needs `[Install]` with `WantedBy=sockets.target`. Write each setting on one line.

**A purge ends with what stays**, in the install message's look (a banner of `#`, numbered parts, a line of `-`; plain
ASCII, 64 columns): the system user `tidewater`, with `sudo userdel tidewater` (once no Tidewater package is left; while
another is, it says to wait), and that nothing in AWS is deleted, pointing at the list above it when the tool gave one, or
at the README's Uninstall part. A remove and an upgrade show no such message.

**`console_plugin`** (`id`, `base_url`, `manifest`, `token_file`) is the console's plug-in file for the tool, in the
console's own format (its `docs/console-plugins.md`, "Registration"). `base_url` is `http://` on this machine
(`127.0.0.1`, `localhost` or `[::1]`) and a port; `manifest` defaults to `/v1/plugin.json`; `token_file` to
`{data}/console.token` and must stay under `{data}` or `{etc}`. The console's own package cannot have one.

    uv run tw-deb plan                               # what the package will be; builds nothing
    uv run tw-deb build --arch amd64 --arch arm64    # into dist/deb
    uv run tw-deb check dist/deb/*.deb               # lintian; an error or a warning fails

The build needs `uv`, `nfpm` and the network (Python and the locked packages); the check needs `lintian`. Both
architectures build on one machine. The same commit gives the same file, byte for byte. `--revision 2` is for a
change to the packaging only. `--revision 13+tools1` is a try package: apt takes it as newer than 13 and older than 14,
and `13+tools2` as newer still.

## Looking for private names

| Command | What it does |
|---|---|
| `tw-deb build --tidy` | builds, and leaves out what is not for the people who install it. The short text comes from `summary` in `[tool.tidewater.deb]` |
| `tw-deb search FILE.deb` | searches the finished package |
| `python -m tidewater_toolkit.private_names` | searches the repository, before each save |

What is a tool's own goes into its `pyproject.toml`; leave out what it does not need:

```toml
[tool.tidewater.private-names]
notes = ["docs/wording/"]          # more working notes that no public copy holds
not-a-name = ["Mark saved."]       # sentences that read like a first name
jobs = ["athena"]                  # more first words of its jobs' names
addresses = ["pyproject.toml"]     # files that must hold the repository's address
```

## What is installed

| Where | What |
|---|---|
| `/opt/tidewater/<tool>/` | The program, its own Python and the locked dependencies; owned by root |
| `/usr/bin/<command>` | A link to the command |
| `<package>.service` | The service, as the user `tidewater` (no login); it can write only to the next three rows |
| `/etc/tidewater/<tool>/` | Settings. Made at install, never changed by an upgrade, deleted only by purge |
| `/var/lib/tidewater/<tool>/` | Data, and the token the console and the tool share (`console.token`). Deleted only by purge |
| `/var/lib/tidewater/people/<tool>/` | Each person's own undo notes. Deleted only by purge |
| `/etc/tidewater/console/plugins.d/<id>.json` | The tool plugged into the console (only with `console_plugin`). Taken out by remove |
| `/etc/tidewater/tags/`, `naming/` | The shared tag and naming rules. Deleted with the last tool's purge |

- Nothing is kept in a person's home folder. Who may touch what:

  | Path | Owner, group, mode | So |
  |---|---|---|
  | `/etc/tidewater/<tool>/` and `settings.toml` | `tidewater`, `tidewater`, `0711` and `0640` | nobody else can list the folder or read `settings.toml`, which may name an account, a role or buckets; a command that needs it says `settings.ADMIN_ONLY` ("Run it with sudo.") |
  | `/var/lib/tidewater/<tool>/` | `tidewater`, `tidewater`, `0711` | nobody else can list it; what the service writes there (state, AWS files) is its own, as it runs with `UMask=0077` |
  | `/var/lib/tidewater/people/` | `root`, `root`, `0755` | only root can move or replace a tool's folder in it |
  | `/var/lib/tidewater/people/<tool>/` | `root`, `root`, `1777` | each person's own undo notes, like `/tmp`: the command makes a private folder per person in it |
  | `.../console.token` | `tidewater`, `tidewater`, `0600` | the tool and the console (both run as `tidewater`) only; the console refuses a token others can read |
  | `/etc/tidewater/console/plugins.d/` and its files | `tidewater`, `tidewater`, `2750` and `0600` | the console only; `2750` on every system, as GNU and uutils `install` treat the setgid bit of the folder above differently |

  The package adds no one to any group.
- **Plugged into the console with no command**, in either order. A tool with `console_plugin` ships its plug-in file
  in `/usr/share/tidewater/console-plugins/<id>.json`. Its install copies it (as `tidewater`, written aside and
  renamed) to `/etc/tidewater/console/plugins.d/<id>.json` when the console is there; the console's own install
  copies every tool's that is already installed, so a tool installed first is plugged in when the console comes. An
  upgrade writes it again. The console is not restarted: it reads its folder again by itself. Remove takes the file
  out; purging the console takes the whole folder, and installing it again puts every installed tool's file back.
- Root never writes or deletes inside a folder the service's user owns, except to purge: the scripts
  do it as `tidewater`, with an empty environment. The console's two calls (`prepare`, `setup-code`) get 60 seconds each
  and never stop an install.
- Installing starts the service and reaches nothing in AWS. Purge deletes files on this machine only.
- Remove keeps settings and data; purge deletes the tool's settings and data (and the shared tag and naming rules with
  the last tool). Modes are set when a folder or file is made; an upgrade changes only
  a tool's settings and data folders that are still `0755`, as older versions made them, to `0711`, and in such a settings
  folder a `settings.toml` that is still `0644` to `0640`. It does that once: a mode someone sets later stays.
- An upgrade stops the service, changes the files and starts it again. A service someone disabled stays disabled.
- `/opt/tidewater/<tool>/service.env` holds the service's environment, so a tool's setup can run with the same.
- Commands ignore the person's own Python packages and `PYTHON*` variables.
- A security fix in Python itself means a new `PYTHON` version in `tidewater_toolkit/deb/__init__.py` and a new
  toolkit version; the tools' next packages then carry it.

**The licence.** `tw-deb` writes the package's copyright file from the tool's own `license` and `LICENSE`. A tool under Apache-2.0 is
only named so, as every Debian has that text. For any other licence the whole `LICENSE` goes in, with its line "Copyright 2026 Name". While
that line still says `${licensor name}`, only a try is built (`--revision 1+try1`).

## Memory limit

So that a service that runs away cannot take the computer down, it is slowed above 1000 MB (`MemoryHigh`) and stopped and started
again at 1024 MB (`MemoryMax`). A tool may ship other numbers (`memory` above); `systemctl status` shows the ones in use.

**To set another value** on a computer:

    sudo systemctl edit tidewater-s3

Write these lines, then save. Keep `MemoryHigh` about 24 MB below `MemoryMax`:

    [Service]
    MemoryHigh=2024M
    MemoryMax=2G

Then start the service again:

    sudo systemctl restart tidewater-s3

An update keeps it: `systemctl edit` writes in `/etc/systemd/system/tidewater-s3.service.d/`, which no Tidewater package touches.
`sudo systemctl revert tidewater-s3` goes back to the package's numbers.

**When the limit stopped a service**, the log (`journalctl -u tidewater-s3`) says "tidewater-s3 was stopped because it reached its memory
limit of 1024 MB (MemoryMax). It starts again by itself.", and `systemctl status tidewater-s3` has, until its next stop, the line
"Status: Started again after it reached its memory limit of 1024 MB (MemoryMax) at ...". When the whole computer ran out of memory
instead, neither is said.

**Where 1 GB comes from** (2026-12-24): each service in sample mode in a memory group of its own, every page once, then ten askers at once
for a minute. Highest use, in MB:

| Service | Highest | | Service | Highest |
|---|---|---|---|---|
| Catalog | 27 | | S3, the sample's own buckets | 66 |
| Bedrock | 37 | | S3, 200 more buckets | 115 |
| Redshift | 60 | | **S3, 1,000 more buckets** | **424** |
| EC2 | 62 | | **S3, 5,000 more buckets** | **2,260** |
| Costs | 77 | | | |

- 1 GB is over four times the highest of an ordinary account (115). **S3 with thousands of buckets needs more: S3 must give its own number.**
  With 5,000 and one asker it was 902.
- Sample mode does not load AWS's own library. That adds about 60 MB with clients for 17 regions.
- **Why the two numbers are close:** a service that runs away is slowed so hard above `MemoryHigh` that it hardly grows any more. Tried here with
  a stand-in: with 24 MB between the two it was stopped after 10 seconds and served again; with 64 MB after 86 seconds; with 512 MB it still
  stood still, not serving and not started again, after 200 seconds.
- Swap has no limit of its own.

## On purpose, against lintian's advice

`templates/lintian-overrides` lists them: a tool from outside Debian lives in `/opt`; it carries its own Python, as
that project builds it; that Python is compiled ahead, because the service cannot write there; commands have
`--help`, not a manual page. Anything else lintian finds fails the check.
