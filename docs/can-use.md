# What a person can use, once: tidewater_toolkit.can_use

The console's page for one person shows the buckets, servers and warehouses they can use themselves. Each tool answers for its own things under
`GET /v1/user-self-service`. **A tool hands in its things and its words; the toolkit works out the rest.** Amazon S3, EC2 and Redshift use it.

| Part | What it does |
|---|---|
| `Kept` | One reading of AWS in memory for everybody, made in the background; when to read again, when to drop it, and what to say meanwhile |
| `read_roles`, `organization_limits` | The rules of the roles the tool names, and where the organization's limits stop them |
| `Case`, `decide` | Whether a role may do one action with one thing: `YES`, `NO` or `UNSURE` with the reason (`WHY` has the sentences) |
| `match_groups`, `by_group`, `by_name`, `sources` | Which of the person's own groups an access comes from |
| `nothing`, `ready` | The answer's shape, with and without a list |

## What a tool writes

Its things, what can be done with them, whether a rule's address is one of them (`place`), and the row. For made-up queues:

```python
from tidewater_toolkit import can_use

ACTIONS = {"see": "sqs:ListQueues", "empty": "sqs:PurgeQueue"}


def verdict(role, me, account, region, queue, what, limits):
    arn = f"arn:aws:sqs:{region}:{account}:{queue}"

    def place(rule):
        here = any(can_use.covers(address, arn) for address in rule.where)
        return (can_use.YES if here != rule.elsewhere else can_use.NO), ""

    case = can_use.Case(ACTIONS[what], place, can_use.known_of(role, me.username, account, region))
    return can_use.decide(role, case, limits.get((role.name, region, ACTIONS[what]), can_use.YES))


def answer(me, reading, groups):
    mine, unmatched = can_use.match_groups(me, groups, reading.roles)
    rows = []
    for queue in reading.queues:
        for name, held in mine.items():
            sure, why, policies = verdict(reading.roles[name], me, reading.account, reading.region, queue, "empty", reading.limits)
            if sure == can_use.YES:
                rows.append({"key": queue, "name": queue, "kind": "queue", "sure": True, "level": "read_write", "can": "Empty it.",
                             "comes_from": [can_use.by_group(*group) for group in held]})
    return can_use.ready("queue", me, rows, as_of=reading.read_at, account=reading.account, unmatched=unmatched, whole=True)
```

## Rules

- Who is asking is only a `serve.AwsPerson`, never a name or group from an address, a parameter or a body.
- The two reads of permissions are made with an access of their own (`GetAccountAuthorizationDetails`, `SimulatePrincipalPolicy`). The toolkit
  adds no permission: a tool that lacks them says `needs_permission`.
- Pass `may=False` to `Kept.ask` unless the call shows that the page is on in the console: then AWS is not asked.
- Call `Kept.forget_old` before every answer of the service, so what was read does not stay when no one asks for the page again.
- An answer has only what this person can use, or might. What is left out is not counted or hinted at.
- S3 reads bucket rules and access points too, so it keeps its own way of deciding. It shares `Kept`, the groups and the answer's shape.
