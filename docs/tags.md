# Tags: one list for every tool

The list is one file on the computer, which the console's Settings > Tags edits. No tool keeps a list of its own. A change to the
list never changes anything in AWS. The code is `tidewater_toolkit.tags` and `tidewater_toolkit.tags_used`.

## The file

```toml
version = 1
other_tags = false         # true: people may also type tags that are not on the list

[[tag]]
key = "Environment"
rule = "required"          # required, or suggested; the screen says Optional for suggested
values = ["dev", "qa", "prod"]
help = "Where it is used"

[[tag]]
key = "team"
rule = "suggested"
values = ["data", "web"]   # empty: people can type anything
new_values = true          # people may also type a value that isn't there
help = "The team that uses it"
```

Left out, `other_tags` and `new_values` are false, so an older file stays valid. **A tool with a toolkit before 0.9.3 refuses a file that
has one of the two.** They are written only when they are on. So every tool on the computer must have 0.9.3 before an admin turns one on.

Owner, Project and Environment count as on the list in every file, also an older one without them.

## What is wrong with a set of tags

One call, for the form, the command line and the API:

```python
rules = tags.load_rules()
new = tags.check_tags(rules, {"team": "data", "env": "dev"}, skip=["Owner", "Project", "Environment"])
change = tags.check_tags(rules, {"env": "dev", "team": "sales"}, was={"env": "dev"})
```

- **Something new:** leave `was` out. `new.problems` is {tag: sentence}: "Use Environment, so it's spelled the same everywhere."
- **Something that exists:** `was` is every tag it has now. A tag or value it already has is never a problem. `change.notes` has what to say
  beside such a tag ("Not on your list. It stays until you remove it."). `change.offer` has the required tags it lacks and
  `change.offer_words` the sentence; a form shows them and refuses nothing.
- `skip` names what the tool fills itself. `personal` is the value Project gets for something personal; it is always allowed.
- `refuse()` raises TagProblem, `to_dict()` is for a page.
- Without a file there is no list: only a tool's own required tags and what AWS takes are checked.

`TagRules.problems` and `check` work as before, for tools that did not change over yet. They have no `was`.

For Settings > Tags: `name_problem` for a new name, `check_list(new, was)` before `save_rules`, `looks_like` for "Looks like cost-center".

## GET /v1/tags

A tool with a `tags_used` method answers it. It answers from what it has kept, or reads for its own list anyway; **it never needs a new AWS
permission**. A tool that would need one leaves the method out: the address is then 404, and the console names only tools that answered.
The console asks for the person who is signed in, and gets only things that person may see in the tool.

```json
{
  "read_at": "2026-12-26T06:00:00Z",
  "total": 3,
  "tags": [
    {"key": "Environment", "values": [{"value": "dev", "count": 2}, {"value": "prod", "count": 1}]},
    {"key": "env", "values": [{"value": "dev", "count": 1}]}
  ],
  "things": [
    {"id": "crm-dev-use1-k7f3", "name": "crm-dev-use1-k7f3", "tags": {"Environment": "dev", "env": "dev"}},
    {"id": "web-shop-dev-use1-m2x9", "name": "web-shop-dev-use1-m2x9", "tags": {"Environment": "dev"}},
    {"id": "finance-prod-use1-p4b8", "name": "finance-prod-use1-p4b8", "tags": {"Environment": "prod"}}
  ],
  "own_list": [
    {"key": "Environment", "rule": "required", "values": ["dev", "qa", "prod"]}
  ]
}
```

| Field | What it holds |
|---|---|
| `read_at` | when AWS was read, in UTC; null when nothing was read yet (then `tags` and `things` are empty) |
| `total` | how many things were read, also those with no tags |
| `tags` | each tag with its values and on how many things, counted over all of them. The most used value first |
| `things` | each thing: `id` as the tool's own page and change form take it (never an ARN), its name, its tags. At most 10,000; `total` says when there are more |
| `own_list` | may be left out: the tags the tool kept in its own settings until now, as rows of the file. Only what was in force and what somebody set, not a tool's old defaults. S3's environments are the row Environment |

AWS's own tags (`aws:`) and the ones Tidewater adds by itself are in none of it. `tags_used.answer(things, read_at)` leaves them out and counts, so a
tool only hands over its things; `tags_used.check` holds the fields, in the tool and in the console.

## The first time

`tags.bring_in_once({tool: own_list}, apply=True)` copies each tool's own list into the file, once for each tool. It only adds: a tag that is there
keeps its rule, and a fixed set of values only grows. What it added and left out comes back, for the page to say. A small file beside the list,
`tags.brought-in.json`, remembers which tools were copied. The console calls it, for an admin.

## Which tool made it

`tags.mark("s3")` is the one mark, `ManagedBy = tidewater-s3`. `tags.OLD_MARKS` has what each tool writes today, and `tags.made_by` knows both.
The shared setup (docs/shared-setup.md) puts the one mark on what it makes in a tool's stack. **On the things people make with a tool each one still
writes its older mark:** AWS permissions name the marks, so changing them waits for the owner's own yes.
