"""Tidewater kit: the shared parts every Tidewater tool is built on.

- plan:     Call, a checksum over the canonical JSON, sealed plan files (an edited file is refused)
- apply:    run a plan's calls in order, record each result, retry only what is safe to retry
- aws:      sessions and clients per region; the person's own sign-in or the tool's narrow role;
            an allow-list that refuses any call outside it before it is sent
- settings: one TOML file plus environment overrides, checked at start, plain error messages
- cli:      --json on every command, dry run by default, typed confirmation for removals
- serve:    the small /v1/ web service of the console plug-in contract, with the signed person check
- pages:    pages as data in the contract's kinds (summary, list, detail, form, files), needs items, agent rows
- schedule: runs daily or every few minutes as a systemd user timer or a cron line, written out, never
            installed; or the exact calls for a small cloud function (AWS Lambda and EventBridge Scheduler)
- tags:     shared tag rules for every tool (required and suggested keys, allowed values), one file
- naming:   the shared naming rule (scope, environment, short region, code) with an adapter per
            service (S3 buckets, Redshift schemas, EC2 servers), one file of patterns
- plan_words: a plan in plain words, one line per call, then the exact calls under Details
- plan_changes: what a plan makes different, before and after, one plain line each
- money: money in one format (currency, cents, a month or once, estimates marked)
- measure: sizes, counts and durations in one format (units, rounding, estimates marked)
- dates: dates, times and periods in one format (days, months, "last night", ranges, the zone named)
- costs: what AWS says was spent, by day, service, tool and tag, kept for a day; idle things added up
- files: files saved whole or not at all, with plain words when the disk is full or read-only
- hide: keeps secrets out of what people are shown
- s3compat: one engine for S3-compatible storage (AWS S3, LocalStack, other providers through their
            plug-ins): profiles, allowed calls, read back, check, plan, apply, shared pages, stand-in
- testing:  stubbed AWS clients, a fake console header, the standalone check, the scrub check

Each tool keeps what is its own (its recipe, its plan's fields, its read-back); the kit holds only
what every tool needs, so a reader who knows one tool knows them all.
"""

__version__ = "0.9.5"
