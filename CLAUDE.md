# CLAUDE.md

Rules for coding sessions in this repository: the Tidewater toolkit, the small library every Tidewater tool shares.

## Rules

- **Clean-room work.** Never use, ask for, recall or reproduce any employer's code, data, names, schemas, documents
  or examples. Design from first principles and public cloud reference patterns only.
- **Shared parts only.** What is here is what the tools share: plans, a careful apply, access with an allow-list,
  settings, naming, tags, pages, packages and releases. Nothing that belongs to a product outside these tools goes
  in. A plain plan file and the `before_apply` hook are what anything else builds on.
- **Naming.** The package is `tidewater-toolkit`, imported as `tidewater_toolkit`; its commands start with `tw-`.
  Words people read are plain: say what a thing does, not how it is built.
- **Privacy, with made-up values.** No names of real people, email addresses, account IDs, network addresses, machine
  names, home folders or user names, in code, commits, docs, tests or examples. Examples use made-up values
  (`example-project`, `worker-1`) and the account IDs of AWS's own documentation. Commits use a GitHub no-reply
  address. Only the owner's line in `LICENSE` and `NOTICE` names a person.
- **No secrets.** Never print, log or commit a key, token or password.
- **Tests are offline**, with made-up data and stubbed clients. Nothing reaches a real account from a test.
- **Check before each save:** `scripts/check.sh --quick` (the code compiles, the package builds, no private details
  or secrets; no tests). `git config core.hooksPath hooks` runs it by itself before each save. The full
  `scripts/check.sh`, with the tests, runs before a release and on a release line.
- **The owner's yes** comes before anything becomes public (a release, a package, a post) and before anything
  changes a real system. A change to a cloud account is shown first, call by call, and waits.

## Where things are

- `README.md`: what the toolkit is and every public helper. `CHANGELOG.md`: what changed, for the people who use it.
- `docs/`: the guides (Debian packages, licences, the security review of the package scripts).
- `src/tidewater_toolkit`: the library. `src/tidewater_kit`: its earlier name, kept so older tools still load.
- `tests/`: the offline tests. `scripts/check.sh`: the checks.