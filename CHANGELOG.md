# Changelog

Tidewater kit. Versions follow [semantic versioning](https://semver.org).

## Unreleased

## 0.9.5 (2026-12-28)

### Breaking

- S3-compatible storage: a change plan that has the provider delete earlier versions or files sooner than the bucket's own rules do
  is applied only with the bucket's name typed back, as a delete is; a plan file saved before is refused too. A plug-in's page
  and commands must ask for it: `EnginePlan.answer()` gives the page the name as `confirm_name`, and `plan.confirm` has it.
- S3-compatible storage: a change plan that writes tags, access rules or clear-up rules is refused when the bucket's own changed since the plan
  was made, so nothing newer is overwritten. The plan file says what it found (`found`); one saved before does not, and is refused: make it again.

### Added

- `python -m tidewater_toolkit.private_names`: the search for private names, for every tool. What is a repository's own stands in its
  `pyproject.toml` (docs/deb-packages.md).
- `tw-deb build --tidy` leaves out what is not for the people who install a package; `tw-deb search` looks for private names in a finished one.
- `plan_words`: `rule`, `storage_line` and `field_of`, for a tool with rules of its own.
- `serve`: `sign_claims`, `to_base64url` and `from_base64url` are public. The old names `_sign`, `_b64` and `_unb64` still work for now.
- Shared functions that several tools had a copy of: `measure.counted` and `and_words`, `money.dollars`, `dates.day_words` and
  `read_kept`, `aws.causes` and `every_page`, `files.write_private`, `strict_json`, `serve.json_body` and `plan_words.storage_words`.
- `serve`: a tool with `my_access` also answers `GET /v1/user-self-service`, the newer address.
- `serve.Door`: a tool's own choices for its web server, such as counting the changes under way and answering a slow caller with 408.
  Without it every tool answers as before.
- The licence is now the Functional Source License (FSL-1.1-ALv2): free to use, with the source code open to read and change. Two years after its
  release, each version also becomes available under the Apache License 2.0.
- `private_names`: the owner's line passes in `LICENSE`, `NOTICE` and a package's copyright file, whole and as `LICENSE` has it; nowhere else.
- `tw-deb`: a package's copyright file has the owner and the whole text of the tool's own licence; a tool under Apache-2.0 keeps the file it had.
- `cells`: one guard for every tool's lists against text that a spreadsheet would run as a formula.
- `serve.claims_for`: all the console signed, refused when it does not name this very tool.
- `tw-deb`: a tool's own page, `page/page.json`, goes into its package as the field `Tidewater-Page`, and its pictures into a folder for beside the package.
  `tool_page` has the check that the build and the console share (docs/deb-packages.md). A feature can say `tick` (its own tick in the setup)
  and have a short `label` of its own, and a tool can bring its own `intro` and `how`.
  With one level only, a feature may leave out its `level`.
- `setup`: the setup of a tool, once, as shared code. A tool hands in its facts only (docs/shared-setup.md).
- `can_use`: what a person can use, worked out once for every tool, for `GET /v1/user-self-service` (docs/can-use.md).
- `setup`: `denies` (what AWS must refuse at every level), `own_sign_in` (a person's own sign-in is in use) and `turn_on_step` (the manifest's step, answered).
  What the setup makes has the one mark `ManagedBy`.

- `tw-deb`: every package holds the licences of the libraries built into its Python, in `LICENSE-libraries.txt` beside Python's own.

### Removed

- `tw-deb`: Python's module `_dbm` is no longer in a package, as Berkeley DB, with a licence of its own demands, is built into it.
- `serve.SECTIONS`, kept for older tools: none of them uses it.

### Fixed

- `aws`: the same trouble with AWS has one sentence, whichever function is asked. The list `_TROUBLE` is now `_SIGN_IN`.
- `naming`: a refusal says "an S3 bucket name", not "a S3 bucket name".
- `hide`: AWS's XML, a person's AWS sign-in as the console sends it, a Slack address, a setup code, and `clientSecret:` or `DB_PASS=` right
  before their value are hidden too.
- `naming`: a save over a naming file that cannot be read as TOML first keeps that file beside it, as `naming.toml.unreadable`.
- S3-compatible storage: a change keeps what the bucket has and the plan does not speak of: a policy's Id and version, the bucket key, the blocked kinds
  of encryption, KMS's double encryption, and the choice for small files in clear-up rules. A saved plan is refused when one of them changed since.
- `aws`: one session and one client made from it at a time (`_making`), as boto3 asks of a service that answers several pages at once.
- `schedule.cron_line`: the line makes the log's folder when it is not there; without it the command never ran.
- A plan that changes something with a long name in capitals no longer hangs.
- `console`: an address with a bad port or bracket, or a program there that does not speak HTTP, is said in words.
- `schedule`: quotes, backslashes and dollar signs in a command are written the way systemd reads them; a line break is refused.
- S3-compatible storage: a region that is not a plain name is refused, as it becomes part of the address.
- `serve`: an answer that JSON cannot hold is a plain 500, not a closed connection.
- `tw-deb`: other users of the computer can no longer read a tool's settings file, on a new install and after an update; a mode someone
  chose stays. `settings`: a command they run then says "Only an administrator of this computer can do this. Run it with sudo."
- S3-compatible storage: a bucket whose tags cannot be read is not deleted, and a saved delete looks again at the bucket's mark, objects and
  unfinished uploads right before it deletes.
- S3-compatible storage: a rule that refuses plain http only for some people, actions or files no longer counts as "TLS only".
- `setup`: a certificate that has run out is made anew, not given out again; an answer that is no proper web answer at sign-in is said as no
  answer; and "Off for now" of an installed tool also stops the commands of everybody else on that computer.
- `serve`: a person header with a time without end is answered 401, not 500.
- `serve`: open mode (`--open`) no longer obeys a web page open on the same computer. It refuses a `Host` that is not this computer or the
  address it listens on, an `Origin` of another site, and a POST that is not `application/json`. A script of yours that posts needs that header.
- `catalog`: one line could not be read by Python 3.11, so no tool's web service started there.
- `console`: setup asks the console directly (no proxy, no redirect), and writes to a folder the console names only when it is under
  `~/.config`. For a console with its folder elsewhere, set `TIDEWATER_CONSOLE_PLUGINS_DIR`.
- `console` and `serve`: setup no longer says "ready" with a token file the tool will refuse later, and two setups at once keep one token.
  `files.write_whole` has `replace=False` for that.
- `serve`: a request whose body was cut off, or that gives one name twice, is answered 400 and does not reach the tool.
- `tags`: a hidden character in a tag's help text no longer stops the list from being saved. `settings.toml_text` writes a text for
  `tags` and `naming`.
- S3-compatible storage: the check after a plan compares with the choices the plan was made for (days, key, tags), not with the usual ones.
- `precheck`: it also searches the version `git add` took where the file was changed since, and a text file over 2,000,000 bytes is a problem
  to fix, not left out without a word.
- `tw-release`: when the check of a new version fails, edits made meanwhile to a release file are kept, and the message names the file.
- `costs`: figures that were paid for are shown when the program stopped right after the last answer, not only the next day.
- `schedule`: a percent sign in a command, a log or a settings path stays a percent sign in the timer, the service and the cron line.

## 0.9.4 (2026-12-26)

### Added

- `tw-deb`: `conflicts` and `replaces`, Debian's own fields, for a package that takes the place of an older one: installing it removes the
  old one in the same step, and the old one's settings and data stay (docs/deb-packages.md).

## 0.9.3 (2026-12-26)

### Added

- `tags`: one list for every tool. `check_tags` says in one call what is wrong with a set of tags, for something new and for a change to something
  that exists: a tag or value it already has stays allowed, and a missing required tag is offered, not forced. `new_values` on a tag and
  `other_tags` on the list let people type their own. `check_list`, `bring_in_once`, `mark` and `made_by` are new too (docs/tags.md).
- `tags_used` and `serve`: a tool with a `tags_used` method answers `GET /v1/tags` with the tags on the things it sees.

### Changed

- A new list starts with Owner, Project and Environment (dev, qa, prod), not with Owner alone. A list that is there is not changed, and an older
  file stays valid. A tool with a toolkit before 0.9.3 refuses a file with `new_values` or `other_tags` in it: update every tool before you turn one on.

## 0.9.2 (2026-12-26)

### Added

- `tw-deb`, `own_account`: a package that ran as `tidewater` takes its AWS files (`{data}/aws`) with it at the update, `before_remove` runs as
  the package's own user, the service reads the shared tag and naming rules, and it has a folder `{data}/public` for what every user of the
  computer may read (docs/deb-packages.md). `own_settings` is for a service that writes its settings file itself. The folders of the shared rules can then be read by every user of the computer.

## 0.9.1 (2026-12-26)

### Added

- `tw-deb`: a package whose service has a user of its own can say what stays in AWS: `stays_in_aws` names a short text file of the
  tool, and `apt remove` and a later `apt purge` show it (docs/deb-packages.md).
- `serve.check_manifest` knows the page kind `query`.

### Fixed

- `apply.method_name` gives the names boto3 uses for calls with several capitals in a row: ModifyDBInstance is `modify_db_instance`,
  not `modify_d_b_instance`. Names that were right before are the same.

## 0.9.0 (2026-12-24)

### Breaking

- Raise your tool's range to `>=0.9,<0.10`: a range that ends at `<0.9` does not take this release. Who only uses a tool
  has nothing to do; the toolkit comes inside it.
- A refused form says each problem once. The `message` of a 422 now only counts them, "This cannot go ahead yet: 2 things
  need changing first."; the reasons are in `problems`, by field, as before. A page or script that showed only `message`
  must show `problems` too. `serve.refused_message` gives the line. The command line's "Refused:" list is as before.
- A tool's service refuses web requests it used to misread. A body sent in chunks gets 411 (it was read as empty), two
  different lengths get 400 (one was taken), and a request that stalls for 30 seconds is dropped (it held a thread for good).
  Send a Content-Length. The other broken requests are under Fixed.
- S3-compatible storage: the plan of a provider with its own address (MinIO, R2, B2, Wasabi, LocalStack) says "Details, the
  exact S3 API calls in order:", not "AWS calls". Change a test or script that looks for the old line
  (`plan_words.DETAILS_HEAD_S3`). Plans for AWS read as before.

### Added

- A console may ask a tool what needs somebody while no page is open, with a signed header of its own that opens `GET /v1/needs` and nothing else (`serve.sign_alone`). A tool takes part with a `needs_alone` method and
  `needs_you` in its manifest, which gives each kind of thing a name; its answer says whether giving it called AWS. A tool without them refuses the header, as before (`needs`).
- An item in Needs you may carry the words of its button on Home and how serious it is: `pages.need(..., button="Start the server", tone="broken")`. At most 40 characters; `broken` or `attention`. Without them it is as before.
- Every tool's service has a memory limit: slowed above 1000 MB, stopped and started again at 1 GB. A tool gives its own number in
  `[tool.tidewater.deb.memory]`; the owner of a computer sets one with `sudo systemctl edit`, which an update keeps. The log and
  `systemctl status` say it when the limit stopped a service (`docs/deb-packages.md`, "Memory limit"). S3 with thousands of buckets needs
  a higher number than the usual one.
- Names for EC2 servers in the shared naming rule (`naming.EC2_SERVER`, the table `[ec2_server]` in the naming file): like
  buckets, crm-dev-use1-a7f3, a letter first, 3 to 63 characters, and a pattern needs `{code}`. For new names only; a
  naming file without the table works as before. A tool on a toolkit before 0.8.4 refuses a file with it,
  so add it when every tool on the machine has 0.8.4 or newer.
- See what AWS says was spent (`costs`), by day, month, service, tool and tag, with credits, refunds and tax told apart. AWS
  charges $0.01 a request, so opening a page never asks (`costs.kept`); asking is a call of its own (`costs.ask`), counted
  before it is sent and stopped at a monthly limit, $3 unless set. A day with no figure is not known, never zero. It needs
  `ce:GetCostAndUsage` (and `ce:GetCostForecast` for the forecast, which is off unless asked for); no role here has them.
- A tool can hand over what nobody uses, for Costs: `GET /v1/unused`, for a tool with an `unused` method. `unused.check`
  holds the fields and `unused.same_as` gives one AWS thing one fingerprint.
- That list can say which AWS account it is from: `account`, a mark made by `unused.account_mark`. It is not the number, and finding the
  number from it takes a very long time; `unused.same_account` only tells whether it is a given account's. The field may be left out.
- The fingerprints in that list can't be tried back to an AWS account number when the console brings a key: `list_key` in its signed note on
  `/v1/unused`. The service changes them on the way out and names the key in the list's field `key` (`unused.with_key`, `key_name`); a tool
  changes nothing. Without a key they go out as the tool made them; a damaged key gets 400.
- A tool can answer My access: `GET /v1/my-access`, for a tool with a `my_access` method and `"my_access": True` in its
  manifest. It gets the person's AWS sign-in name and groups, on that call only.
- A page of files with Upload and Download buttons (`pages.files`). Send it only to a console that says it draws it
  (`X-Tidewater-Draws: files`). The service takes a file in pieces of up to 8 MB (`PUT /v1/files/upload/part`) and has the
  calls to start, finish and stop an upload and to download (`serve.FILE_CALLS`).
- A page can read the request's headers: give the tool `page_with_headers` in place of `page`. A tool without these new methods works as
  before and answers 404 at the new addresses.
- S3-compatible storage: a new bucket can have object lock (`Recipe(object_lock=True)`, off unless asked). The plan says it
  can never be turned off, a provider without it is refused, and the lock is read back after the bucket is made. The New
  bucket form has a box for it where the provider offers it.
- `tw-deb`: a package can ship a second service that starts at the first visit (`[tool.tidewater.deb.on_demand]`,
  docs/deb-packages.md). A package without it is built as before.
- `tw-deb build --revision 13+tools1`: a number for a try, newer than 13 and older than 14.
- Say how long ago something was: `dates.ago` gives just now, 3 hours ago, 94 days ago.
- Say "about $35" and "estimated under $0.01" with `money.amount(x, estimate=True)`, and "$0.0416 an hour" with
  `money.price(x, "hour")`.
- A tool can hand over its tables or buckets for the Catalog: `GET /v1/catalog`, in parts, for a tool with a `catalog`
  method. `catalog.check` holds the fields. Only the console itself and its admins get the list.
- That list takes databases too (`kind` `database`), for Glue. A tool that sends none changes nothing.
- A tool's Debian package can run its service as a user of its own: `own_account = true` (docs/deb-packages.md). The other
  tools' services then cannot open its files. It needs a console that takes such a tool. Without it a package is as before.

### Changed

- The help of the Owner tag, in the rules a first install starts with and in the forms for S3-compatible storage, is now "Who is responsible
  for it", not "Who looks after it". A rules file with the old words stays valid and shows them until somebody changes them.
- S3-compatible storage: the box of the form for a new bucket is now "Keep earlier versions for (days)", and the line of a change plan
  "Earlier versions removed". They said "old versions". Plan files are as before.
- `testing`: the lists of what an open tool may not name or import are `closed_words()` and `closed_modules()`. The old names
  still work, imported or as `testing.` and the name. Names that belong to one owner are no longer in the package: they are read
  from `~/.config/tidewater/private-names.txt`, or the file `TIDEWATER_PRIVATE_NAMES` names. Without that file a test of the
  wording does not look for them; an import of such a module is refused as before.

### Fixed

- The sentences about the limit for paid cost questions (`costs`) write their amounts as all other money: $1,240.00 with its comma, and
  $0 for nothing. Other amounts read as before.
- A tool started without `--open` can start on Windows. The token file's access list is read there, and anyone on it but its
  owner, the person running the tool, the system and administrators is refused, with the command that mends it.
- A tool's service answers every broken web request with a status and one plain line in JSON. Before, some got no answer and
  some an HTML page: an address or length that cannot be read is 400, an address too long 414, headers too large 431,
  another method 501, HTTP 2 505. A person header with characters outside ASCII is 401, not 500.
- Two callers' lines in a tool's log no longer run together when they come at the same moment.
- Before and after: a label too long for its line keeps its end, the setting's name, and loses its start.
- A create plan for S3-compatible storage saved by 0.6.0 can go on (`resume=True`) when it was cut off before its tags.
- An instance's `HttpTokens` setting is shown, not `(hidden)`: it says required or optional and is never a token.
- `money.price` of a number that was worked out has no stray digits: $0.30, not $0.30000000000000004.

## 0.8.4 (2026-12-24)

### Added

- A purge ends with what stays, in the install message's look: the system user `tidewater` (with `sudo userdel tidewater`
  once no Tidewater package is left) and anything the tool made in AWS.

### Fixed

- The shared naming file may hold a table for a service this toolkit does not know, such as another tool's on a newer toolkit: it
  is ignored, and `save_naming` keeps it value for value. Before, the tool refused the whole file. A misspelled table name is
  therefore ignored too; a mistake inside a table the toolkit knows is refused as before.

## 0.8.2 (2026-12-22)

### Fixed

- The check for private details lets through `packages@tidewater.tools`, the public address on Tidewater's own packages.

## 0.8.1 (2026-12-22)

### Added

- `tw-deb`: `before_remove` names a command of the tool that says what stays behind; `apt remove` and `apt purge` show its words
  (docs/deb-packages.md).

### Changed

- Comments in the shipped code no longer name the internal work queue.
- CI: the full checks run on release branches, once a week and by hand, not on every save to main or pull request.

## 0.8.0 (2026-12-22)

### Added

- `tw-deb`: every tool's package needs `tidewater-console` (Depends), unless its table names it in `depends` or says
  `needs_console = false`. `depends` takes package names and version rules only.
- `tw-deb`: a `console_plugin` table plugs the tool into the console at install, in either order, with no command;
  remove takes it out (docs/deb-packages.md).
- `tw-deb`: settings are readable by everyone (0644), and each tool has `/var/lib/tidewater/people/<tool>` (1777,
  root) for each person's own undo notes. The token stays owner-only; nobody is added to any group.

### Fixed

- `tw-deb`: the package scripts delete plug-in files as the service's user, not as root, and pass on nothing of root's
  environment. A console call that fails or hangs no longer stops an install. The service runs with more of systemd's
  limits.

## 0.7.1 (2026-12-21)

### Fixed

- On Windows, saving over a file that is already there works again (plans, tag and naming rules): 0.7.0 stopped with
  "module 'os' has no attribute 'fchmod'" on Python 3.11 and 3.12. Files are also saved there byte for byte, without
  extra carriage returns, and a file that may not be written is refused in plain words.
- `tw-release cut --apply` runs `scripts/check.sh` on the release commit itself, after the version is set, and pushes it
  only if that passed. Before, it ran no check, so a test that named the old version could fail on a tagged release.
- `tw-release cut --apply` no longer makes the tag. It pushes the release commit to `release/X.Y.Z` and to your branch,
  and prints the commands that tag it, for when CI on that branch is green on every system. Your CI must run on
  `release/**`.

## 0.7.0 (2026-12-21)

### Added

- Preview the next version and release notes with `tw-release`, and check plug-in compatibility before upgrading.
- `tw-release cut` also sets the version in a package kept beside `pyproject.toml` rather than under `src/`, as the
  console's is, and `tw-release notes` prints a cut release's notes after checking its tag matches every version.
- Each toolkit release has its wheel attached, with its sha256, so tools can take the toolkit by version.
- See what a plan changes as before and after, one plain line per setting, with long values folded and given whole under
  Details (`plan_changes`). Plans that change a bucket on S3-compatible storage show it.
- Show money in one format (`money`, `pages.money_card`): cents below $20 and whole dollars from there, a month or once
  always named, estimates marked "about", other currencies by their code.
- Show sizes, counts and durations in one format (`measure`, `pages.size_card`): 1.81 TB, 1,234 buckets, 2 hours
  5 minutes, with estimates marked "about".
- Write dates, times and periods in one format (`dates`): Dec 17, December, last night 02:30 ET, Dec 1 to 15.
- Save a tool's own files whole or not at all (`files.write_whole`), and check before an apply that its undo file can be
  saved (`files.check_save`).
- Make a Debian package of a tool with `tw-deb`: its own Python, a system service, and settings that survive upgrades.
- Read how to move a tool to a new toolkit version, and back, under Upgrading in the README.
- Read how to report a security problem privately, and what is promised about fixes, in SECURITY.md.
- A tool that renames or drops a setting lists it in `old_names` (`settings.load`, `from_dict`): a settings file or
  variable with the old name is told what to write instead.

### Fixed

- A change whose reply was lost (timed out, connection dropped) is recorded as perhaps made (`unknown`), not as a plain
  failure, and `CallRun.touched` gives the calls an undo must cover. Before, an undo could leave it behind.
- An apply keeps its results when the connection drops between two calls, or in the look after a bucket is deleted.
  Before, they were lost with an error.
- A new bucket on S3-compatible storage gets its tags right after it is made, so one that was cut off can be finished or
  removed, and `Engine.apply(plan, resume=True)` goes on with one that has no tags yet. Before, it could be neither.
- A clock that is wrong, or is set forward or back while a service runs, no longer keeps the role's keys past their end:
  the time they have left is counted from AWS's own time. Before, AWS pages could fail until the clock caught up.
- AWS refusing a request because this machine's clock is wrong is said as that. Before, it could read "AWS did not accept
  the sign-in's secret key. Sign in again", or had no plain words.
- A person header refused for its time says to check that the console's clock and this one agree.
- A full or read-only disk never leaves half a plan, rules, token, plug-in or timer file: the file that was there stays as
  it was, and one plain line says why (`files.NotSaved`, for a plan file `plan.PlanNotSaved`). Before, a plan file was
  emptied first and could be left cut short.
- An apply whose progress cannot be written down goes on and keeps every result, with the reason in `unsaved`. Before, it
  stopped between two calls with a Python error and the results were lost.
- A service that runs for hours keeps working when the machine's own AWS sign-in is renewed on disk: each renewal of the
  role's keys reads that sign-in again. Before, AWS pages failed after about an hour until a restart.
- A failed switch to the tool's role says what to do about the sign-in, also where a plan's results keep only its code.
- A time in a plan's before and after reads "Dec 17 2026 09:05:07 UTC", not 2026-12-17T09:05:07+00:00.
- Counts agree with their noun and have commas: "1 statement", "2 rules", "1,234 buckets", not "1 statement(s)".
- A provider's list prices show at least two decimals ($0.10, not $0.1) and are never cut short.
- A password, token or key in a plan is shown as `(hidden)` in its text, its Details and `Call.shown`. Before, Details
  gave it as it was. The plan file still holds the real value, as apply needs it.
- A settings, tags, naming, provider profile or package file that is not UTF-8, is a folder, is nested too deeply or
  holds an endless number is refused in one plain line. Before, these gave a Python error.
- An unknown setting is named itself, inside a group too, with the nearest real name. A wrong type shows the right
  form, and the message names the file. The value is not shown.
- A plan file that is edited, damaged, over 5 MB, deeply nested or from an older or newer version is refused in plain
  words before any call is made. Before, some gave a Python error, and a field the tool did not know was passed over.
- An S3-compatible plan is applied only when every call is one that kind of plan makes, on the plan's own bucket and
  at the address it was made for. A delete plan always needs the bucket's name typed back.
- The service answers 400, not 500, to a request body nested too deep or holding a number too long to read.

## 0.6.0 (2026-12-18)

- `s3compat`: the S3-compatible engine (plan G4), moved here as it is from `tidewater_s3.s3compat` with its
  tests: provider profiles as data (`AWS`, `LOCALSTACK`, `load_profile`), `check_endpoint`, `EndpointAccess`
  behind `ENGINE_ALLOWED`, `Engine` (list, read back, check, plan create/change/delete, apply), `EnginePlan`
  (kind `tidewater-s3compat-plan` v1, unchanged), the shared pages and the `StandInS3` stand-in. tw-s3 and the
  provider plug-ins import it from here; their copies go.
- `plan_words`: a plan in plain words then Details (moved from tidewater-s3 with the engine, which uses it).
- `serve.check_manifest` checks `home` the way the console does since 2026-12-17: an object whose
  optional `lead` names one of the tool's own summary tabs. An address such as `"/v1/home"` is
  refused (it made the console drop Redshift from its menu).

## 0.5.0 (2026-12-15)

- `naming`: the shared naming rule. Parts `{scope}` (project, or a person's short name for
  Personal), `{environment}`, `{region_short}`, `{code}`; one pattern per service in one file
  (`TIDEWATER_NAMING_FILE`, else `~/.config/tidewater/naming/naming.toml`; the console's Settings >
  Naming edits it), the tool's own setting as the fallback. Adapters: `s3` (default
  `{scope}-{environment}-{region_short}-{code}`, same names S3 made before) and `redshift_schema`
  (default `{scope}_{environment}`; underscores, a letter first, at most 127, reserved words refused).

## 0.4.0 (2026-12-15)

- `tags`: shared tag rules for every Tidewater tool. One file (`TIDEWATER_TAGS_FILE`, else
  `~/.config/tidewater/tags/tags.toml`; the console's Settings > Tags page edits it) lists required and
  suggested keys, each with optional allowed values. `load_rules` falls back to a tool's own
  `required_tags` when there is no file and refuses a broken file in plain words; `problems`/`check`
  name the field; `seed_rules` (installer step) starts the file with Owner required; `parse_tags`
  reads tags in any shape (a bare word is a key with an empty value).
- Level with `tidewater-kit` 0.4.0 from the `tidewater` repo, so the tools still on it can move over:
  `schedule` runs every few minutes (`every_minutes`, `check_every`) and the exact calls for a small
  cloud function (`schedule_expression`, `cloud_function`); `aws.aws_trouble` and `trouble_words`
  (a missing permission, AWS too slow or busy, besides sign-in and network); the service answers such
  trouble with 503 `"error": "aws-trouble"` and plain words, and a caller who left early is one log line.

- `aws`: the role's keys (`role_arn`) renew themselves before their hour runs out, so a service
  that runs for days keeps working; clients made earlier pick up the new keys. A failed switch is
  `RoleSwitchFailed` (read as that error code by plans). `sign_in_trouble` gives plain words for a
  missing or expired sign-in, a refused key and no network; `cli.account` and the service's
  error answer (`"error": "aws-sign-in"`, still 500) use them.

- `console ensure` works with a console in a container on the same machine: the plug-in file goes to
  the local folder mounted into it (`plugins_dir`, `TIDEWATER_CONSOLE_PLUGINS_DIR`, else
  `~/.config/tidewater-console/plugins.d`); the token is copied, owner-only, to `tokens/<id>.token`
  in that folder and kept in step; the plug-in file names it by the console's own path.
- Renamed the distribution to `tidewater-toolkit`. The old `tidewater_kit` imports forward to `tidewater_toolkit` for one release.

## 0.3.0 (2026-12-15)

- `console`: `console ensure`, the installer step every tool shares: token file, the free console
  started when none answers (its own command), the tool's plug-in file written aside and renamed;
  dry run unless asked; a second run changes nothing.
- `precheck` (`python -m tidewater_kit.precheck`): the check before each save, over every file git
  would save: the scrub check plus a new secret check (private keys, AWS secret keys and session
  tokens, GitHub, Slack and API tokens, passwords in the text). Prints where, never the value.
- `schedule.service_unit`: a systemd user unit that keeps a tool's service running.
- Licence and notice files.

## 0.2.0 (2026-12-15)

- `serve`, `pages`, `schedule`.

## 0.1.0 (2026-12-15)

- `plan`, `apply`, `aws`, `settings`, `cli`, `testing`.
