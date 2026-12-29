# The setup of a tool, once: tidewater_toolkit.setup

Every tool is set up the same way: choose the tool and its level, check, "Let Tidewater manage <tool>" with its own stack and setup file, ready. The
console draws all of it. **A tool hands in its facts; the toolkit does the rest.** Nothing here makes or changes anything in AWS: the person does,
on AWS's own page. Status: new, not used on real AWS yet.

## What a tool writes

```python
# tidewater_glue/setup_facts.py
from tidewater_toolkit.setup import OPERATE, VIEW, Facts, Level, count, how_many


def look(aws, connection, out_of_time):
    """The test's one small question. One sentence about what it saw; what AWS raises may go through."""
    n, more = count(aws.client("glue", connection.region).get_jobs, "Jobs", out_of_time)
    return how_many(n, more, "job", "jobs", connection.region)


FACTS = Facts(
    id="glue",                          # the stack is tidewater-glue, its file tidewater-glue-setup.json, the role tidewater-glue-tool
    name="AWS Glue", short="Glue", things="jobs",
    shows="Your jobs, how their last runs went and what they cost.",
    can=(("See your jobs", "And how each run went."),),
    cannot=(("Read your data", "Not at any level."),),
    monthly="Nothing",
    stays="Your jobs stay as they are.",            # after "To undo it, delete the stack tidewater-glue in AWS."
    region_question="Which region are your jobs in?",
    region_lead="Tidewater sees the jobs of that region only, and AWS keeps the setup there.",
    levels=(                                        # from the least to the most; each has only what it adds
        Level("look", VIEW, "It sees your jobs and what they cost. It can’t change anything.",
              "The role can only look.",
              ({"Sid": "SeeJobs", "Effect": "Allow", "Action": ["glue:GetJobs"], "Resource": "*",
                "Condition": {"StringEquals": {"aws:RequestedRegion": "REGION"}}},),
              can=(("Jobs", "Every job, and when it last ran."),)),
        Level("run", OPERATE, "Everything in “View”, and it starts and stops jobs.",
              "The role can start and stop every job in this account and region.",
              ({"Sid": "RunJobs", "Effect": "Allow", "Action": ["glue:StartJobRun", "glue:BatchStopJobRun"],
                "Resource": "arn:aws:glue:REGION:ACCOUNT:job/*"},),
              can=(("Start and stop", "When you press the button."),), cost="AWS charges for each run.")),
    suggested="run",
    test_calls={"glue": ("GetJobs",)}, look=look,
    sees="Sees your jobs", not_seen="Could not read your jobs",
    ready=False)                        # True only after the owner's typed yes to the permissions: until then no file is made
```

The permissions above are an example, not a list anybody agreed to. `REGION` and `ACCOUNT` become AWS's own names for the stack's region and
account. A mistake in the facts (a text too long for the console, a Sid used twice) raises `ValueError` when the tool starts.

## What a tool puts in its service

```python
from tidewater_toolkit.serve import Service
from tidewater_toolkit.setup import Connect, Page, SetupCalls, access, in_use

class GlueService(SetupCalls, Service):         # SetupCalls first
    pass

link = in_use(FACTS, settings)                  # None: not on here. Damaged: stop, never go on with another sign-in
if link:
    aws = access(FACTS, settings, link, {"glue": ("GetJobs",)})     # the role, for these calls only; level="run" for more
service = GlueService(tool, secret=secret, tool_id="glue",
                      setup=Page(FACTS, settings, on_done=tool.use), connect=Connect(FACTS, settings, on_change=tool.reload))
```

- `settings` is the tool's own, with `state_dir`, `role_arn` and `account_id` (and `regions`, when it has them).
- The manifest says `"setup_page": True` and `"setup_steps": [turn_on_step(FACTS)]`: only then does the console send the account number that was entered.
  The step itself is answered at `/v1/setup/turn-on`: whether the tool is on, and in which account.
- A tool that also works with a person's own sign-in, or one from before this setup, gives `own_sign_in=` to `Page` and `Connect`: a call without
  arguments that says whether it does now, without asking AWS. The page then says "on". It counts no more once the setup was used, or the tool turned off.
- `on_done(link)` and `on_change()` run before the call is answered: drop the AWS access the tool holds there.

## The names

| Name | What it is |
|---|---|
| `Facts`, `Level`, `Made`, `Ask`, `Refused` | what a tool hands in (`setup/facts.py` says each field) |
| `VIEW`, `OPERATE`, `MANAGE` | the level names people read. What is stored (`Level.value`) stays the tool's own word |
| `Page(facts, settings, on_done, aws=None, sample=False)` | `GET /v1/setup/page`, and `file`, `part`, `parse`, `test`, `save` under it. `.answer(method, path, body)` |
| `Connect(facts, settings, on_change, delete_read=None, account=None)` | `where`, `pause`, `resume`, `disconnect` under `/v1/setup/connect`. `.answer(method, path)` |
| `SetupCalls` | puts both behind the service, for admins the console signed only |
| `in_use(facts, settings) -> Link or None` | what the tool works with. `Link` has `level`, `region`, `account`, `answers`, `connection` (`.role_arn`, `.stack`) |
| `access(facts, settings, link, allow, level="") -> AwsAccess` | AWS as the tool's role, shut at once by "off for now" and Disconnect |
| `Record(facts, state_dir)` | the kept connection. `.paused()`, `.left()`; `.door()` for a person's own sign-in, which "off for now" stops too, also when it was pressed for the installed service: that one keeps a mark everyone may read, `/var/lib/tidewater/<id>/public/off-for-now` |
| `count(ask, rows, out_of_time, sent, got, counts, **given)`, `how_many(...)`, `check(ok, title, sentence)` | for `look` and `also` |
| `Damaged`, `TurnedOff`, `SetupError`, `WrongAnswers` | what they raise |

## Only when a tool needs it

| Fact | For |
|---|---|
| `never`, `aws` | "What Tidewater never does", "What does AWS itself allow?". With `aws` the console leaves out a level's `allows`, so it is put under the level's list |
| `denies` | statements with Effect Deny: what AWS must refuse at every level. They are in the role and in the exact rules; `template.statements(FACTS, level, answers)` gives them to a test |
| `Level.end`, `cost`, `loses` | a sentence under the level's list; its cost line; what goes when somebody comes back down to it |
| `made` | more lines under "what is made"; the role and the sign-in are there already |
| `Level.asks`, `check_answers(level, typed, region)`, `fill(statement, answers)` | a level that asks something first (Athena's folders, Lambda's tick): check it, put it in the permissions. When no `Ask` is `required`, a console that sends no answers gives `{}`. `fill` gives one statement, none or several |
| `resources(level, answers)` | more things in the stack (Athena's query group), as CloudFormation resources. One with `"Tags": []` gets the tags of the stack's role: `ManagedBy` and the level |
| `also(aws, connection, answers)` | more lines in the test |
| `refused` | the call the test must be refused. As shipped: the list of users |

## The sample

`Page(FACTS, settings, aws=lambda connection: made_up_aws, sample=True)`, with a made-up `account_id` and a temporary `state_dir`. Its file is one AWS refuses. To
start as on: `Record(FACTS, folder).save(Link(sample_connection(FACTS, "look", account)))`. `Connect` takes `account=lambda link: link.account`.

## What it holds to

- A stack made in another AWS account than the one entered, connected or named in the settings is refused before AWS is asked.
- Nothing is saved without a good test of that same value. A change of level is the same way with `change: true`; until `save` the tool works as before.
- Only the public certificate leaves this computer. A pasted value is never repeated, as it may be a key.
- A role's permissions over AWS's 10,240 characters are refused before the file is made.

A whole example, held against the file RDS made by itself: `tests/setup_examples/rds.py`.
