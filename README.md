# Tidewater Toolkit

The small shared kit under the Tidewater tools (Tidewater Buckets first; the Redshift and EC2
tools next). It has no AWS service of its own: each tool keeps its recipe, its plan's fields and its
read-back, and takes from the kit only what every tool needs, so a reader who knows one tool knows
them all.

Free to use, with the source code open to read and change, under the Functional Source License (FSL-1.1-ALv2). The one
limit: you may not offer it, or something much like it, to others as a competing commercial product or service. Two
years after its release, each version also becomes available under the Apache License 2.0.

| Module | What it does |
|---|---|
| `tidewater_toolkit.plan` | `Call` (service, operation, exact parameters, purpose); a checksum over the canonical JSON; sealed plan files (a file edited after it was made, cut short, too large or from another version is refused in plain words); the account placeholder filled in at apply |
| `tidewater_toolkit.apply` | Makes a plan's calls in order, records each result, skips calls already done on a resume, retries only the error codes the tool names, stops at the first failure |
| `tidewater_toolkit.aws` | One session, clients per service and region. The person's own AWS sign-in, or a switch to the tool's narrow role (`role_arn`), whose keys renew themselves before their hour runs out. Every client refuses any operation outside the tool's allow-list before anything is sent |
| `tidewater_toolkit.settings` | One TOML file (flat or grouped in tables) plus environment overrides (`PREFIX_SETTING`), type-checked from the tool's settings dataclass, then the tool's own checks; plain error messages |
| `tidewater_toolkit.cli` | `--json`, `--settings`, `--profile` on every command; JSON or text output; exit codes 0 ok, 1 refused or failed, 2 wrong usage, 3 differences found; the name typed back before a removal |
| `tidewater_toolkit.serve` | The `/v1/` web service of the console plug-in contract (standard library only): health, plugin.json, openapi.json, status, needs and answers, agents, pages, forms, plan, apply; the calls of a files page for a tool that has their methods (start, finish, stop, download, and one piece of a file as bytes, up to 8 MB). Checks the signed person header (`X-Tidewater-Person`, HMAC-SHA256 with the shared token, five minutes at most); `open` mode for lab use on loopback only; plain errors (401, 403, 404, 422 with problems per field, never a stack trace); the token file (owner-only, made once); the OpenAPI 3.1 document; a manifest check |
| `tidewater_toolkit.pages` | Pages as data in the kinds summary, list, detail, form and files (a folder's files with Upload and Download buttons, for a console that says it draws it) with cards, rows, facts, actions (ask first, undo, name typed back) and fields; the Now box line, Needs you items (2 to 4 choices, the suggested one first) and agent rows |
| `tidewater_toolkit.schedule` | A systemd user timer or a cron line, daily or every few minutes, written out with the install steps; never installed for you. Or the exact calls for a small cloud function (AWS Lambda started by EventBridge Scheduler), for a preview |
| `tidewater_toolkit.strict_json` | A request's body read strictly: a name given twice, NaN, a number too large, deep nesting and text that is not UTF-8 are refused in one plain line each; a tool can give its own sentences |
| `tidewater_toolkit.tags` | Shared tag rules for every tool: required and suggested keys, each with optional allowed values, in one file (below); checked the same way by the command line, the API and the console |
| `tidewater_toolkit.windows_access` | Who may open a file on Windows, read from its access list; `serve.read_token` refuses a token file others can open |
| `tidewater_toolkit.naming` | The shared naming rule (below): who it is for (project, or a person's short name), environment, short region, random code; a pattern per service in one file; an adapter per service (S3 buckets, Redshift schemas, EC2 servers) that writes and checks names within that service's limits |
| `tidewater_toolkit.files` | Files saved whole or not at all: written aside, then renamed, so a full or read-only disk leaves the old file as it was and nothing beside it, with one plain line saying why. A check before an apply that its undo file can be saved |
| `tidewater_toolkit.cells` | Text in a CSV file that a spreadsheet must not run as a formula: `harmless(text)` for the way out, `as_typed(cell)` for the way back in |
| `tidewater_toolkit.plan_words` | A plan shown in plain words, one line per call (no API names, no JSON), then **Details**: the exact calls in order with operation, recorded reason, service and parameters. The plan file is not changed, so saved plans still verify. Secrets are shown as `(hidden)` |
| `tidewater_toolkit.plan_changes` | Before and after: every difference between two states in one plain line each ("Versioning: from off to on"), a tool's own labels and words, long values folded to the part that differs and whole under Details |
| `tidewater_toolkit.money` | Money in one format (below): the figure, a cost with its period, before and after, a list price in full |
| `tidewater_toolkit.measure` | Sizes, counts and durations in one format (below): units, rounding, the noun that agrees, estimates marked |
| `tidewater_toolkit.costs` | What AWS says was spent, from Cost Explorer: by day, service, tool and tag, with credits, refunds and tax told apart, and "No tag" always shown. An account sees only its own costs. Each request costs $0.01: this month is asked at most once a day, never because a page opens, and nothing more is asked at a monthly limit ($3 unless set). Recent figures are marked not final. Idle things from the tools, added up |
| `tidewater_toolkit.dates` | Dates, times and periods in one format (below): days, months, "last night", ranges, the zone always named |
| `tidewater_toolkit.hide` | Keeps secrets out of what people are shown, by the setting's name or the look of the text (passwords, tokens, keys, signed addresses); the plan itself keeps the real values |
| `tidewater_toolkit.s3compat` | One engine for any S3-compatible storage (below): providers as data (profiles), clients for a provider's address behind the engine's allowed-calls list, read back, check, plan (create, change, delete) and apply, the shared pages, and a stand-in that answers as a provider would (tests, sample mode) |
| `tidewater_toolkit.console` | `console ensure`, the installer step every tool shares: makes the token file, finds the free console (`TIDEWATER_CONSOLE_URL`, default `http://127.0.0.1:21090`), starts it with its own command when none answers, writes the tool's plug-in file (aside, then renamed; owner-only). A console in a container on this machine: the file goes to the local folder mounted into it (`TIDEWATER_CONSOLE_PLUGINS_DIR`, else `~/.config/tidewater-console/plugins.d`) and a copy of the token is kept in its `tokens/` folder, named by the console's own path. Dry run unless asked; a second run changes nothing |
| `tidewater_toolkit.deb` | `tw-deb`: one Debian package per tool, all made the same way ([docs/deb-packages.md](docs/deb-packages.md)): its own Python, a service with its own user, settings and data kept on upgrade and remove. Plans first; installs and publishes nothing. `build --tidy` leaves out what is not for the people who install it, `search` looks for private names in a finished package |
| `tidewater_toolkit.release` | `tw-release`: the next version and its notes from the changelog, cut only with `--apply`, and a check that a set of versions fits together (below) |
| `tidewater_toolkit.precheck` | The check before each save: `python -m tidewater_toolkit.precheck [FOLDER]` reads every file git would save for private details and secrets; prints where, never the value |
| `tidewater_toolkit.private_names` | `python -m tidewater_toolkit.private_names`: looks for private names and details in every file a public copy of a repository would hold, or in a package; prints the kind and the place, never what stands there |
| `tidewater_toolkit.staged` | The version of a file that git add took, where the file was changed since: what a commit saves, for `precheck` and `private_names` |
| `tidewater_toolkit.tool_page` | a tool's own page, shown before the install: the check that the build and the console share |
| `tidewater_toolkit.unused` | What a tool hands over as not in use, for Costs: a tool with an `unused` method answers `GET /v1/unused` with one list from what it has kept, never by asking AWS. `check` holds the fixed fields; `same_as` makes the fingerprint by which two lists that name one AWS thing are told, without an account number; with a key the console brings, the service changes it so that nobody can try account numbers against it (`with_key`); `account_mark` lets a list say which account it is from, and `same_account` tells whether that is the one asked about, without the number |
| `tidewater_toolkit.tags_used` | The tags on the things a tool sees: a tool with a `tags_used` method answers `GET /v1/tags`. `answer` counts, `check` holds the fixed fields ([docs/tags.md](docs/tags.md)) |
| `tidewater_toolkit.needs` | What a tool says for the console's messages: its kinds of things that need somebody (`needs_you` in the manifest), and the answer when the console asks by itself, while no page is open. A tool with a `needs_alone` method answers `GET /v1/needs` to the console's own signed header (`serve.sign_alone`), which opens no other address. The answer says whether giving it called AWS and when the last reading was |
| `tidewater_toolkit.fields` | The checks shared by the lists a tool hands to the console (`catalog`, `unused`, `tags_used`): the same fields, texts and times, each list with its own error |
| `tidewater_toolkit.catalog` | What a tool hands over for the Catalog, its tables, buckets or databases: a tool with a `catalog` method answers `GET /v1/catalog` in parts, from what it has kept, never by asking AWS. `check` holds the fixed fields of a part and `size` measures it. Only the console itself and its admins get it. Example parts: [tests/catalog_examples](tests/catalog_examples) |
| `tidewater_toolkit.setup` | The setup of a tool from its page in the console, once for every tool: a tool hands in its names, levels, permissions and a small test; this makes the setup file, checks what AWS gives back, keeps the connection, changes the level, turns off and disconnects ([docs/shared-setup.md](docs/shared-setup.md)) |
| `tidewater_toolkit.can_use` | What a person can use, worked out once for every tool: one kept reading of AWS, whether a role's rules allow an action on a thing (yes, no, not sure), the person's own groups, and the answer's shape ([docs/can-use.md](docs/can-use.md)) |
| `tidewater_toolkit.source_lines` | The lines of a Python source where a pattern is found, for `by_hand` in `money`, `measure` and `dates` |
| `tidewater_toolkit.testing` | Stubbed AWS clients (botocore's Stubber) behind the tool's allow-list; the standalone check (imports and words); the scrub check (account IDs, email addresses, access key IDs, private network addresses) |

## Money in one format

Every tool writes money with `tidewater_toolkit.money`, so pages, plans and command output agree.

| Rule | Reads | Call |
|---|---|---|
| Cents below 20, whole units from 20 up; a bill keeps its cents (`cents=True`) | $4.80, $35, $1,240 | `amount(4.8)` |
| A cost says its period: a month, an hour, a day, a year or once. There is no default | $4.80 a month, $0.40 once | `cost(4.8, "month")` |
| An estimate is marked | about $35 a month | `cost(34.5, "month", estimate=True)` |
| A cost that is there never reads as nothing; one with no figure is said in words | under $0.01 a month, cost not known | `cost(None, "month")` |
| Before and after | from $4.80 to $35 a month | `cost_change(4.8, 35, "month")` |
| A list price is shown in full | $0.006 | `price(0.006)` |
| A price for a period keeps its decimals, where a cost is to the cent | $0.0416 an hour | `price(0.0416, "hour")` |
| A price that was worked out has no stray digits (a float is read to 15 digits; round it yourself for fewer) | $0.30 | `price(0.1 + 0.2)` |
| A figure with no period can be an estimate too | about $35, estimated under $0.01 | `amount(34.5, estimate=True)` |
| Dollars have their sign, other currencies their code; nothing is converted | EUR 4.80 | `amount(4.8, currency="EUR")` |

`pages.money_card` is a card in this format. `money.by_hand(source)` gives the lines of a Python file that format
dollars themselves; a tool's test can use it to stay on the one format.

## Sizes, counts and durations in one format

Every tool writes them with `tidewater_toolkit.measure`, from bytes, a number and seconds.

| Rule | Reads | Call |
|---|---|---|
| A size has at most three figures up to 999 and no zeros at the end; 1,024 of one unit is the next, as on the AWS bill | 1.81 TB, 9.4 GB, 540 GB, 512 bytes | `size(n)`, or `size(gb * GB)` |
| A count has commas and its noun agrees; from a million it is short, unless `exact=True` | 1 bucket, 1,234 buckets, 2.4 M objects | `count(n, "bucket")`, `count(n, "policy", "policies")` |
| A duration has its two largest units in words, hours up to 48; `units=1` keeps one | 2.5 seconds, 2 hours 5 minutes, 3 days | `duration(seconds)` |
| An estimate is marked; a measured number that is only rounded is not | about 1.4 GB | `size(n, estimate=True)` |
| What is there never reads as nothing; no number is said in words | under 0.1 seconds, not known | `duration(0.02)`, `size(None)` |
| A change has its sign | +1.4 GB, no change | `size(n, signed=True)` |

`pages.size_card` is a card in this format. `measure.by_hand(source)` gives the lines of a Python file that format
these themselves; a tool's test can use it to stay on the one format.

## Dates and periods in one format

Every tool writes them with `tidewater_toolkit.dates`, from a datetime, a date or ISO text. It is the console's own
format. Where a page's data has a field for a time (`at`, `last_run`, a chart's points), send ISO instead: the console
shows it in the viewer's own zone.

| Rule | Reads | Call |
|---|---|---|
| A day has its year only when it is over 180 days away | Dec 17, Dec 17 2025 | `day(at)` |
| A month is named whole, by the same rule; `short=True` for an axis | December, December 2025, Dec | `month("2026-12")` |
| A moment has a 24-hour clock and always its zone | Dec 17 09:05 ET | `when(at)` |
| Near now it is said in words; last night is 20:00 to 05:00 | last night 02:30 ET, yesterday 18:12 ET | `recent(at)` |
| How long ago, in one whole unit, never rounded up; hours up to 48, then days | just now, 3 hours ago, 94 days ago | `ago(at)` |
| A range includes both ends and says what they share once | Dec 1 to 15, Nov 28 to Dec 4, Dec 17 09:05 to 11:30 ET | `span(start, end)` |
| A range of whole months | October to December | `months("2026-10", "2026-12")` |
| In a plan a moment is exact, in UTC | Dec 17 2026 09:05:07 UTC | `exact(at)` |
| No date is said in words | not known | `day(None)` |

`tz` is the zone to show (this machine's own when left out) and `now` is for tests. A moment that names no zone is UTC; a
plain date is the same day in every zone. `dates.by_hand(source)` gives the lines of a Python file that write dates
themselves; a tool's test can use it to stay on the one format.

## Shared tag rules

Every tool reads the same rules from one file, so a resource made from the command line, the API
or the console must carry the same tags. The file is `TIDEWATER_TAGS_FILE`, else
`~/.config/tidewater/tags/tags.toml`; the console's Settings > Tags page edits it (a console in a
container needs the folder `~/.config/tidewater/tags` mounted at the same place under its own home, or
`TIDEWATER_TAGS_FILE` set to where it is mounted).

```toml
version = 1

[[tag]]
key = "Owner"
rule = "required"      # required: every new resource carries it with a value; suggested: offered first
values = []            # allowed values; empty for any
help = "Who is responsible for it"
```

With no file, a tool's own `required_tags` setting is the rule (the fallback). The first tool's
installer starts the file with Owner, Project and Environment required (`seed_rules`). `check_tags` says what is wrong with a set of tags, for something
new and for a change; it and `GET /v1/tags` are in [docs/tags.md](docs/tags.md). A file that cannot be read is refused
in plain words, never skipped. Tags may be sent in any shape: rows of key and value, a mapping, or
`key=value` text one per line or with commas; a bare word, like `test`, is a key with an empty value.

## Shared naming rule

Names say who a thing is for and where it runs, the same way in every service: Redshift schemas follow
the rule S3 buckets have. The parts:
`{scope}` (the project's name, or for Personal the person's short name), `{environment}`,
`{region_short}` (us-east-1 is use1) and `{code}` (4 random letters and digits). Each service has
a pattern and an adapter that knows its limits:

| Service | Default pattern | Example | The adapter checks |
|---|---|---|---|
| `s3` | `{scope}-{environment}-{region_short}-{code}` | crm-dev-use1-a7f3 | lowercase, digits, single hyphens; 3 to 63; S3's kept prefixes and suffixes; a pattern needs `{code}` or `{account}` |
| `redshift_schema` | `{scope}_{environment}` | crm_dev, ana_ruiz_dev | lowercase, digits, underscores, a letter first; at most 127; no reserved word, `pg_`, `public` or `information_schema` |
| `ec2_server` | `{scope}-{environment}-{region_short}-{code}` | crm-dev-use1-a7f3 | lowercase, digits, single hyphens, a letter first; 3 to 63, so it also fits as a host name; a pattern needs `{code}` |

The patterns live in one file, `TIDEWATER_NAMING_FILE`, else
`~/.config/tidewater/naming/naming.toml`; the console's Settings > Naming page edits it (a console in a
container needs the folder `~/.config/tidewater/naming` mounted at the same place under its own home).

```toml
version = 1

[s3]
pattern = "{scope}-{environment}-{region_short}-{code}"

[redshift_schema]
pattern = "{scope}_{environment}"

[ec2_server]
pattern = "{scope}-{environment}-{region_short}-{code}"
```

A service the file does not name uses the tool's own setting (S3's `name_pattern`), else the default.
A broken file is refused in plain words. Names already made never change. A table for a service the toolkit does
not know is ignored, and kept when the file is saved, so a misspelled table name is not reported. A toolkit before
0.9 without this fix refuses such a file, so add `ec2_server` only when every tool on the machine has it.

Each tool ships `scripts/check.sh` (tests, then `precheck`), `hooks/pre-commit` (runs it before each
save once `git config core.hooksPath hooks` is set) and the same CI. Licence:
[LICENSE](LICENSE), [NOTICE](NOTICE); changes in [CHANGELOG.md](CHANGELOG.md).

## S3-compatible storage (s3compat)

One engine for AWS S3, LocalStack and other storage that speaks the S3 API, each described by a profile. Built in
tidewater-s3 (plan G4) and moved here as it is in 0.6.0, so every tool that uses it has the same copy.

- `profiles`: a provider as data: address, regions, what it offers (`FEATURES`), prices as settings, how
  keys are given. Built in: `AWS` and `LOCALSTACK`; a plug-in loads its own with `load_profile` (TOML;
  anything that looks like a key is refused).
- `addresses`: `check_endpoint` allows https, or plain http only to this machine; no user or password.
- `access`: `EndpointAccess` makes clients for the profile's address, each behind `ENGINE_ALLOWED`.
- `engine`: `Engine` lists, reads back, checks, plans (`plan_create`, `plan_change`, `plan_delete`) and
  applies; `EnginePlan` is a sealed plan file (kind `tidewater-s3compat-plan`). A feature a provider lacks
  is said as "not on this provider"; a guardrail it cannot hold is named as a provider limit.
  A plan that deletes old versions or files sooner than the bucket's own rules do is applied only with the bucket's name
  typed back, like a delete. Answer a plan with `plan.answer()`: its `confirm_name` is the name to ask for, or null.
  A create that was cut off is finished with a change plan, or removed with a delete plan. If it stopped before the
  bucket had its tags, apply the same plan with `resume=True`; a bucket in use is refused. A plan saved by 0.6.0 sets
  its tags last: its own access and clear-up rules on the bucket do not count as in use.
  Object lock is asked for with `Recipe(object_lock=True)`, off unless asked, and only `plan_create` sets it (in
  `CreateBucket`): it can never be turned off, and the engine does not set it on a bucket already made. Apply reads
  it back as one more check. A plan's Details say "S3 API calls" for a provider with its own address, "AWS calls" for
  AWS.
- `pages`: Overview, bucket list, bucket page, New bucket form and the provider page, from a profile.
- `standin`: `StandInS3` and `StandInAccess` answer as a provider with that profile would (no network).

## Use

Replace the `tidewater-kit` dependency with `tidewater-toolkit` and change Python imports
from `tidewater_kit` to `tidewater_toolkit`, for example `from tidewater_toolkit.plan import Call`.
The new distribution includes the old import paths and `python -m tidewater_kit.precheck`
for one release. Remove the old distribution to avoid overlapping files.

For a sibling checkout, configure uv in the consuming project.

```toml
[tool.uv.sources]
tidewater-toolkit = { path = "../tidewater-toolkit", editable = true }
```

## Upgrading

**You use a Tidewater tool:** there is nothing to do here. The toolkit comes inside each tool, so a new toolkit
reaches you when you upgrade the tool or the release set. The steps are in the tool's own README, or in the console's
for tools installed from the console.

**You write a tool on the toolkit:** you choose when to move. Nothing updates by itself.

1. Read [CHANGELOG.md](CHANGELOG.md) from your version to the new one, above all the Breaking entries. Before 1.0 a
   minor version (0.6 to 0.7) may change how things work; a patch (0.6.0 to 0.6.1) only fixes.

2. In your tool's `pyproject.toml`, move the range and the release tag together. uv does not check the range against
   a Git source, so the tag is what decides the version you get. OWNER is the GitHub account you take the toolkit from:

   ```toml
   dependencies = ["tidewater-toolkit>=0.7,<0.8"]

   [tool.uv.sources]
   tidewater-toolkit = { git = "https://github.com/OWNER/tidewater-toolkit.git", tag = "v0.7.1" }
   ```

3. Take the new version:

       uv lock --upgrade-package tidewater-toolkit
       uv sync

4. See that it is the one you meant, then run your tool's own tests and try it in sample mode:

       uv run python -c "import tidewater_toolkit; print(tidewater_toolkit.__version__)"

To go back, restore `pyproject.toml` and `uv.lock` from your last commit and run `uv sync` again.

Do not take 0.7.0 for a tool that runs on Windows: with Python 3.11 or 3.12 it cannot save over a file there. 0.7.1 can.
Security fixes: [SECURITY.md](SECURITY.md).

## Public helpers

Import each group from the corresponding module under `tidewater_toolkit`.

### Build and run a plan

- **settings** — Use `load` for defaults, file values and environment overrides in that order.
  For individual steps, `kinds` describes the dataclass fields, `read_toml` parses a file,
  `flatten` removes grouping tables, `from_env` collects overrides and `coerce` checks types.
  `from_dict` applies checked values to defaults or a base instance and can run validation.
  `to_dict` prepares JSON output. Catch `SettingsError` for invalid settings: one plain line with the fix.
  When you rename or drop a setting, pass `old_names={"old": "new", "gone": "why it went"}` so people are told.
  For another TOML file, `toml_table` (with `home_path`) raises `TomlProblem` in words that follow the file's name;
  `near`, `shown`, `shown_path` and `type_words` help word a message safely.
- **files** — `write_whole` saves a tool's own file (a result, an undo file) in one step and `make_folder` makes its
  folder. Both raise `NotSaved`, a system error (OSError) whose text is one plain line; `reason` gives those words for any
  such error.
  Call `check_save` before the first change when that change must leave a file behind.
  `write_private` saves a key or other state owner-only, at that very name; its error, and whether to wait for the disk, are options.
- **plan** — Build a `Call`, use `to_dict` for storage and `shown` for display, then
  restore it with `Call.from_dict`. `canonical` produces stable JSON for `checksum`.
  Pass the result of `seal` to `write_file`. After `read_file`, run `check_header` and
  `check_checksum` with the checksum of the rebuilt body. `check_account_id` validates
  the format. `fill_account` substitutes `ACCOUNT_PLACEHOLDER` or returns None for an
  existing match. Invalid plans raise `PlanError`; a plan file that cannot be saved raises `PlanNotSaved`, which is one too. `check_header` runs `check_plain`, which refuses
  what no plan holds (deep nesting, broken text, odd numbers). `shows_plainly` finds text that hides
  or reverses itself, `short` cuts a plan's text for a message, and `json_or_text` shows a policy.
  The checksum catches a change but is not a signature: check a plan's own fields before applying it.
- **plan_changes** — `changes(before, after, labels=..., words=...)` gives a `Change` per difference (`label`, `line`,
  `before`, `after`, `folded`; a label over 60 characters keeps its end, the setting's name). Pass them to `plan_words.plan_lines(changes=...)`, or use `change_lines` and
  `full_lines` (`plan_words.before_and_after` and `plan_words.long_values` add the headings). For a console's plan card, put
  the lines in the answer's `summary`.
- **hide** — `masked` copies a value with its secrets hidden and `mask_text` does one text; `secret_name` and
  `secret_keys` say which names count. Only for showing: `plan.Call.shown` and `plan_words` use it, apply never does.
  A secret under an ordinary name that looks like ordinary text cannot be told apart, so never put one there.
- **aws** — `AwsAccess` caches the `session`, its `account_id` and a `client` per service
  and region. Supply allowed operations to enable `GuardedClient`. `allow_list` converts
  operation names to method names. A refused operation raises `CallRefused`. With a role,
  `role_keys` switches to it and `refreshing_botocore_session` renews its keys before they
  run out, reading your own sign-in again each time (`own_session`); a failed switch raises `RoleSwitchFailed`. `sign_in_trouble` puts a missing or
  expired sign-in, a refused key or no network into plain words (None for anything else);
  `aws_trouble` also covers a missing permission and AWS too slow or busy (`trouble_words` for
  an error code kept in a plan's results).
  `causes` goes through an error and what caused it. `every_page` reads each page of a list call and stops with
  `RepeatedPage` when AWS gives the same page twice.
- **measure**, **money**, **dates**, **plan_words** — For sentences: `counted` (a number with its word), `and_words` ("a, b and c"),
  `dollars` (a plain sum), `day_words`, `storage_words`; `read_kept` reads a time a tool kept back, None for a damaged one.
- **strict_json** — `read_object` reads a request's body and refuses what is not strictly JSON; `serve.json_body` is the same with
  the service's own error.
- **tags** — `load_rules` gives the `TagRules` in force (the shared file at `rules_path`, else
  `fallback_rules` from the tool's settings); a broken file raises `TagRulesError`. A `TagRule`
  has `key`, `rule` (`REQUIRED` or `SUGGESTED`), `values` and `help`. `TagRules.problems` (or
  `check`, raising `TagProblem`) names the field for `missing` keys and values `not_allowed`.
  `parse_tags` and `tags_dict` read tags as people type them (`key_problem`, `value_problem`).
  `parse_rules`, `rules_text` and `save_rules` read and write the file; `seed_rules` starts it.
  `check_tags`, `check_list`, `bring_in_once`, `mark` and `made_by` are in docs/tags.md. `rule_rows` gives a form's locked rows; `missing_words` and
  `choices_words` the plain words.
- **naming** — `load_naming` gives the `NamingRules` in force (the shared file at `naming_path`, else
  the tool's own pattern as `fallback`, else the adapter's default); a broken file raises `NamingError`
  (`problems` per field). `NamingRules.pattern`, `source` and `suggest`. An `Adapter` (`S3`,
  `REDSHIFT_SCHEMA`, `EC2_SERVER`, `adapter(service)`) has `part`, `render`, `suggest`, `problem`, `check`,
  `pattern_problem` and `describe`. `region_short`, `new_code`, `short_name`; `parse_naming`,
  `naming_text` and `save_naming` read and write the file.
- **apply** — `method_name` converts one operation name and `error_code` extracts a failure
  code. `make_call` runs one call with optional retries. `run_calls` returns a `CallRun`
  with ordered results and an `ok` property. A call whose reply was lost (timed out, dropped) may have been made all
  the same: its entry and the run say so in `unknown` (`may_be_made` decides). It is not tried again unless the
  tool's retry rule names its code; `NO_REPLY` lists them, for calls that do no harm when made twice. `CallRun.touched(calls)`
  gives the calls an undo must cover. When `on_call` cannot write its progress down (a full disk), the run goes
  on, keeps every result and says why in `unsaved`.
- **cli** — Add `common_arguments` to each command. `account` resolves the caller or raises
  `NoAws`. Use `Refused` for field problems and `ask_typed_name` for confirmation input.
  Format plans with `calls_text` and outcomes with `result_text`. Use `emit` for output,
  `fail` for errors and `apply_exit` for the result code. The exit constants are
  `EXIT_OK`, `EXIT_FAILED`, `EXIT_USAGE` and `EXIT_DIFFERS`.

### Serve a plug-in and connect it to the console

- **pages** — Compose a `summary` with `card`, `chart`, `check` and `event`. Use `row` in
  `list_page`, `fact` in `detail` and `field` in `form`. Attach an `action` to offer a plan
  or open a form. Build a `files` page from `sign_in`, `upload`, `download` and
  `row(file=True)`. Build the Now box with `status_line`, pending items with `need` and
  `choice`, and run information with `agent`.
- **serve** — Implement the `Tool` methods `manifest`, `status`, `needs`, `answer`, `agents`,
  `page`, `form`, `plan` and `apply`. Validate metadata with `check_manifest` and describe
  endpoints with `openapi`. `Service.handle` routes a request without sockets.
  `make_server` exposes it over HTTP, and answers a broken request (a bad request line, a body in
  chunks, a body too large or one that stalls) in the same plain JSON. `is_loopback` checks the bind
  address for open mode. Open mode also refuses what a web page sends: a Host that is not this computer or
  `Service.listens_on`, another site's Origin, and a POST that is not JSON.
  Raise `NotFound` for missing resources or `HttpError` for other errors. Its `doc` method
  builds the error response. A tool with a files page is a `FilesTool`: it adds `file_start`, `file_part`,
  `file_finish`, `file_stop` and `file_download`, and `page_with_headers`, called instead of `page` with the
  request's headers. `FILE_CALLS` maps each address to its method. `Service.body_limit` gives the largest body of a
  request.
- **serve** — `make_server(service, host, port, Door(...))` takes a tool's own choices for its web server: count the changes under way and
  refuse new ones while it stops (`changes`), tell a slow caller so (`answer_slow`), its own sentences (`words`) and log line (`log`), and a few
  more. Without a `Door` nothing changes.
- **serve** — A tool that feeds the console's My access page is a `MyAccessTool`: its manifest says
  my_access is true and it adds the method `my_access`, called for the addresses in `SELF_SERVICE_PATH` and `MY_ACCESS_PATH` (the earlier one) with an `AwsPerson`
  (the person's AWS sign-in name, their group ids, and whether that is every group). `read_aws_person` reads it from
  the signed header. No other call gets it. In a test, `sign_person` signs one.
- **serve** — A tool with tables or buckets for the Catalog is a `CatalogTool`: it adds `catalog(person, after)`, called for
  `CATALOG_PATH`. The second value is None for the first part, then the next of the part before; the last part has next null. A
  part has at most 200 things and 1,000,000 bytes (`catalog.size`). Raise `HttpError(409, ...)` when the list was read again
  in between. Clean names and comments first: a line break, an ARN or a text too long refuses the whole part.
- **serve** — Use `make_token_file` and `read_token` for the shared credential. `read_token` refuses a file
  that others can read: by its mode on Linux and macOS, by its access list on Windows.
  `sign_person` creates a caller header and `read_person` verifies it. `Service.person`
  resolves the caller from headers or open mode. Use `Person.has_any` to check roles
  and `Person.to_dict` for JSON.
- **console** — Pass a `PlugIn` to `ensure` for a dry run or explicit setup. Format the
  returned `EnsureResult` with `steps_text`. The result, each `Step` and the registration
  support `to_dict`. For discovery, `console_url` resolves the address, `find_console`
  probes it and `start_console` runs the supplied command. Catch `ConsoleError` for an
  incompatible response.
- **console** — `local_plugins_dir` resolves the override. `plug_in_folders` returns
  `Folders` when a local destination is available; a folder outside the person's own settings only when the override names it. If `in_container` is true,
  `token_copy` gives both paths and `write_token_copy` creates the owner-only copy.
  `plug_in_text` renders the registration and `write_plug_in` saves it.
- **schedule** — `parse_time` checks the daily time and `check_every` the minutes between runs
  (`EVERY_MINUTES`). Generate a timer and service with `systemd_units`, a long-running service
  with `service_unit` or a cron entry with `cron_line` (each daily `at` or `every_minutes`).
  `schedule_expression` and `cloud_function` give the exact calls for a small cloud function.
  `write_files` saves generated files and `install_steps` returns installation commands as a list.

### Check a plug-in offline

- **testing** — `FakeAws` provides `account_id`, a stubbed `client` and its `stubber`.
  If using `stub_client` directly, attach and activate a Stubber before making calls.
  `console_header` signs a test request. Inspect imports with `imports_of` and
  `import_problems`, check wording with `word_problems` and scan files with
  `scrub_problems` and `secret_problems`. `closed_modules` and `closed_words` give what an open tool
  may not import or name.
- **precheck** — `files_in` selects text files, `problems` combines the scans and
  `main` returns 0 for a clean check or 1 for findings. `too_large` names the text files that were not searched.
- **staged** — `staged_versions` gives the versions git add took, where the file was changed since.

## Tests

```
uv run --group dev pytest -q
```

A tool built in this repository, in a folder of `tools/`, has tests of its own; `scripts/check.sh` runs those too. Offline only: no
test reaches AWS.

## Preparing a Python release

From the repository root, run `tw-release plan` or `tw-release cut` for an offline
preview. Both show the proposed version, notes, files and tag. Neither changes anything.

Start CHANGELOG.md with `## Unreleased` above earlier versions. Under each heading
write one bullet per change with a dash and a space. Indent continuation lines by
two spaces. Describe what users can do or what they need to change. Leave out job names
and test counts. Omit empty headings. The largest change wins.

| Heading | Version change |
| --- | --- |
| `### Breaking` | Major, or minor before 1.0 |
| `### Added` | Minor |
| `### Fixed` | Patch |

Only `tw-release cut --apply` writes. It requires a clean branch with an origin,
tracked release files and an unused tag. It dates the notes, leaves an empty Unreleased
section, updates the static project version, the package's `__version__` literal (under
`src/` or, as in the console, beside `pyproject.toml`) and the uv lock entry when present,
and commits. Then it runs the whole of `scripts/check.sh` on that release commit, and pushes it
only if the check passed, so a test that names the old version is found before the push, not
after. Settings that skip a part of the check (`TIDEWATER_CHECK_*`) are ignored. With no
`scripts/check.sh`, a failed check, or a branch or origin that moved on meanwhile, nothing is
pushed and the release commit is taken back (if your branch itself moved, it is left for you to
look at). It pushes the release commit to a new branch `release/X.Y.Z` and to the current branch,
together. A failed push leaves the local commit and prints the push to try again. No release
assets or packages are uploaded by this command.

It makes no tag. The check here covers one system; GitHub's covers them all. The push to
`release/X.Y.Z` starts a run of its own that later saves to main cannot cancel (the CI file must
list `release/**` under `push`). Once that run is green on every system, tag that same commit
with the two commands `cut` printed. If it is red, make no tag: fix it on main and cut the next
patch version.

In this repository, the tag starts `.github/workflows/release.yml`: it refuses a tag that does
not match the version, runs the check, builds the wheel and attaches it with its sha256 to
the tag's GitHub Release, with the changelog section as its notes. `tw-release notes vX.Y.Z`
prints those notes, and exits with code 2 when the tag, `pyproject.toml`, the package's
`__version__` or the changelog disagree.

### Checking a candidate offline

`tw-release check-set candidate.json` checks compatibility before running tests.
Include the requirements from the selected versions alongside the parts in the set.
The following is the minimum compatibility input while the console set format evolves.

```json
{
  "contract": "v1",
  "parts": {"tidewater-console": "0.9.0", "tidewater-toolkit": "0.6.1", "tidewater-s3": "0.7.0"},
  "requires": {
    "tidewater-console": {"contracts": ["v1"]},
    "tidewater-s3": {"contract": "v1", "toolkit": ">=0.6,<0.7"}
  }
}
```

Every plug-in must match the selected contract and accept the selected toolkit.
The console must support the contract and may also constrain the toolkit.
Comma-separated comparisons all apply (`<`, `<=`, `==`, `!=`, `>=`, `>`).
Missing trailing components in bounds mean zero. Missing declarations or incompatible
versions exit with code 2. This check covers compatibility only, leaving asset
integrity and release gates to the console.
