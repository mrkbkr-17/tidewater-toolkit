"""The sentences every tool shares, and the document the console draws a tool's setup from. {tool} is the tool's short name."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from .facts import Facts, Level

if TYPE_CHECKING:
    from .record import Link

JOINT = "tidewater"     # the one stack of all tools, made only by a console that joins their setup files

ROLE_MADE = "A role only Tidewater uses"
SIGN_IN_MADE = "A way for this computer to sign in by itself"
UNDO = "To undo it, delete the stack {stack} in AWS. {stays}"
UNDO_JOINT = ("To undo it, press Disconnect. Tidewater then gives you a new setup file without {tool}, for the stack {stack} in AWS. "
              "If no other tool uses that stack, delete it instead. {stays}")

# ---- refusals before anything is sent to AWS
SWITCHED_OFF = "Turning {tool} on is not possible in this version yet. Nothing was made or changed."
NOT_A_LEVEL = "Pick one of the levels."
NOT_A_REGION = "That is not an AWS region Tidewater can use here."
BAD_ADDRESS = "The console’s own address could not be used in the setup file."
BAD_KEY = "The console’s key for the way back could not be used in the setup file."
OLD_CONSOLE = "This console is too old to ask what {tool} needs to know, so no setup file was made. Update the console, then try again."
CANNOT_USE = "Something you wrote can’t be used."
TOO_LONG = "Together, your answers are too long for one role in AWS. Shorten them or name fewer."
BY_HAND = "The settings file on this computer names the role (role_arn). Take that line out first, then set {tool} up here."
NOT_ON = "{tool} is not turned on from this computer, so there is no level to change. Turn it on first."
ON_ALREADY = "{tool} is on already. Use Change what it may do."
OTHER_STACK = "{tool} is connected through the stack {stack} in AWS, and this setup file is for another one. Nothing was changed."
STAYS_THERE = "{tool} is on in another region. Its setup file is for that one only."
NO_ROOM = "This computer could not keep its part of the setup. Free some room on its disk, then try again."
NOT_MADE = "This computer’s certificate could not be made: the openssl command is missing or failed."

# ---- the value from AWS
NO_VALUE = "Paste the value from AWS first."
ACCESS_KEY = "That looks like an access key, so it was not kept. Tidewater never needs one."
NOT_THE_VALUE = "That is not the value from AWS. It starts with {stack}. Copy it again from the Outputs tab."
BAD_ACCOUNT = "This is not an AWS account number. Nothing was connected."
NOT_ENTERED = "This is a different AWS account than the one you entered. Nothing is connected."
ELSEWHERE = "That is another AWS account than the one {tool} is on in. Nothing was changed."
NOT_THE_SETTINGS = "That is another AWS account than the one in this computer’s settings (account_id). Nothing was changed."
KEY_GONE = "This computer’s key for that setup file isn’t there any more, or it has expired. Start again, and download a new file."
NOT_OURS = "This computer does not know what is in that setup file. Download a new one, and use it in AWS."
NOT_TESTED = "Test the connection first. Nothing was saved."
NOT_KEPT = "This computer could not keep the connection. Free some room on its disk, then test again."

# ---- the test, as (title, sentence)
SIGNS_IN = ("Signs in with its own role", "No password or access key is kept.")
NOT_IN = "AWS did not let Tidewater in yet"
NOT_IN_YET = "A new role can take a minute to work. Nothing is lost."
TRY_OTHER = ("Fix that, then test again", "Nothing is lost: your answers are kept.")
IS_REFUSED = ("Is refused what it may not do", "It asked for {thing}, and AWS said no.")
NOT_REFUSED = ("Can do more than it should",
               "It asked for {thing}, and AWS gave it. Somebody changed the role in AWS. Put the setup file in the stack again.")
NOT_TRIED = ("Could not try what it may not do", "AWS did not answer that question. Nothing depends on it.")

# ---- who may ask
FROM_CONSOLE = "{tool} is turned on from the console."
ADMINS_ONLY = "Only an admin of Tidewater can set up {tool}."

# ---- the setup file
FILE_ABOUT = "Turns on {name} in Tidewater, at the level you picked. To take it away again, delete this stack."
FINISH_ABOUT = "Click this link to go back to Tidewater."
VALUE_ABOUT = "Only if the link does not work: paste this in Tidewater. It is not a password."
EXAMPLE = "An example from the made-up data. It turns nothing on: AWS refuses it, as there is nothing in it to make."

# ---- the setup step "turn-on", for a console that asks where it stands
STEP_TITLE = "Let Tidewater manage {name}"
STEP_ABOUT = "Choose what Tidewater may do, then make its stack in AWS."
STEP_WAITS = "Open {name} in the menu and set it up on its own page."
STEP_DONE = "{name} is set up."

# ---- the record
DAMAGED = ("what this computer kept about the connection can't be read, so nothing is sent to AWS. "
           "Turn {tool} on again in the console")
OFF_FOR_NOW = ("{name} is off for now on this computer, so nothing is sent to AWS: to use it again, open {name}'s settings in the "
               "console and press Connect again")
OFF_GONE = "{name} is off on this computer, so nothing is sent to AWS. Turn on {name} first, then try again"


def say(facts: Facts, words: str, **more: str) -> str:
    """One of the sentences above, for this tool."""
    return words.format(**{"tool": facts.short, "name": facts.name, "stack": facts.stack, "stays": facts.stays, **more})


def undo(facts: Facts, stack: str) -> str:
    """How to take the setup away again in AWS. A stack shared by several tools has its own words."""
    return say(facts, UNDO_JOINT if stack == JOINT else UNDO, stack=stack)


def rules_text(facts: Facts) -> str:
    """The exact permissions as text, by the level that adds them."""
    heads = ["Every level", *(f"Added by: {level.title}" for level in facts.levels[1:])]
    parts = [(head, level.statements) for head, level in zip(heads, facts.levels)]
    if facts.denies:
        parts.append(("Always refused, at every level", facts.denies))
    return "\n\n".join(f"{head}\n{json.dumps(list(rules), indent=1)}" for head, rules in parts)


def _titled(lines: Any) -> list[dict[str, str]]:
    return [{"title": title, "text": text} for title, text in lines]


def _named(lines: Any) -> list[dict[str, str]]:
    return [{"name": name, "text": text} for name, text in lines]


def _made(facts: Facts) -> list[dict[str, str]]:
    own = [{"what": m.what, **({"name": m.name} if m.name else {}), "cost": m.cost} for m in facts.made]
    return [{"what": ROLE_MADE, "name": facts.role_name, "cost": "Free"}, {"what": SIGN_IN_MADE, "cost": "Free"}, *own]


def _level(facts: Facts, level: Level, now: str) -> dict[str, Any]:
    """now: the level it has, "" when it is off."""
    down = bool(now) and facts.rank(now) > facts.rank(level.value)
    allows = f"{level.allows} {level.loses}" if down and level.loses else level.allows
    text, end = level.text, level.end
    # Beside "What does AWS itself allow?" (aws) the console leaves out allows. It then goes where the console does draw it: under the
    # level's list, or after its sentence when it has no list.
    if facts.aws and level.can:
        end = f"{end} {allows}".strip()
    elif facts.aws:
        text = f"{text} {allows}"
    optional = {"list": _named(level.can), "end": end, "cost": level.cost, "asks": [ask.doc() for ask in level.asks]}
    return {"value": level.value, "title": level.title, "text": text, "lead": level.text, "allows": allows,
            **{key: value for key, value in optional.items() if value}, **({"suggested": True} if level.value == facts.suggested else {})}


def step(facts: Facts, endpoint: str) -> dict[str, Any]:
    """The setup step as the manifest lists it. The console takes a title of 40 characters at most."""
    title = say(facts, STEP_TITLE)
    return {"id": "turn-on", "title": title if len(title) <= 40 else say(facts, STEP_TITLE, name=facts.short), "description": STEP_ABOUT,
            "skippable": True, "endpoint": endpoint}


def step_stands(facts: Facts, on: bool, account: str) -> dict[str, Any]:
    """The answer to that step: done or not. account: the one the tool is on in, "" when it is not known here."""
    return {"status": "done" if on else "waiting", "made": [],
            "view": {"heading": say(facts, STEP_TITLE), "lead": say(facts, STEP_DONE if on else STEP_WAITS),
                     **({"values": {"account": account}} if on and account else {})}}


def page(facts: Facts, link: Link | None, other_way: bool = False) -> dict[str, Any]:
    """What GET /v1/setup/page sends. link: the connection, when the tool is on. other_way: it is on without this setup, by a role in the
    settings or a person's own sign-in, so nothing here knows what it may do."""
    stands: dict[str, Any] = {"on": bool(link or other_way)}
    if link:
        stands |= {"level": link.level, "account": link.account, "region_now": link.region}
        if facts.asks_anything:
            stands["answers_now"] = link.answers
    stack = link.connection.stack if link else facts.stack
    return {
        **stands, "name": facts.name, "things": facts.things, "shows": facts.shows,
        "does": {"can": _titled(facts.can), "cannot": _titled(facts.cannot), "made": _made(facts), "monthly": facts.monthly,
                 "undo": undo(facts, stack), "rules": rules_text(facts)},
        "levels": [_level(facts, level, link.level if link else "") for level in facts.levels],
        **({"never": _named(facts.never)} if facts.never else {}), **({"aws": list(facts.aws)} if facts.aws else {}),
        "region": {"question": facts.region_question, "lead": facts.region_lead}, "stack": stack, "file": facts.file}
