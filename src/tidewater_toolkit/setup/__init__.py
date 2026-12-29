"""The setup of a tool, once, for every tool: turning it on from its page in the console, changing its level, and leaving.

A tool hands in its Facts (facts.py): names, levels with their words and permissions, one small test. Everything else is here.
docs/shared-setup.md has a short example. Nothing here makes or changes anything in AWS: the person does, on AWS's own page,
with the setup file made here.

- facts:    what a tool hands in, checked when it starts
- words:    the sentences every tool shares, and what the console draws (GET /v1/setup/page)
- template: the setup file (a CloudFormation template), and the same as a part of one file for all tools
- signin:   this computer's key and certificate, the value AWS gives back, and signing in to AWS with them
- record:   what is kept once the tool is on, and the mark for "off"
- trial:    the small test before a connection is kept
- page:     the calls under /v1/setup/page, and the manifest's setup step
- connect:  the calls under /v1/setup/connect: where, off for now, on again, disconnect
- service:  those calls behind the tool's service, for admins only
"""

from .connect import Connect
from .facts import MANAGE, OPERATE, VIEW, Ask, Facts, Level, Made, Refused, WrongAnswers
from .page import Page, SetupError, turn_on_step
from .record import Damaged, Link, Record, TurnedOff, in_use
from .service import SetupCalls
from .signin import Connection, OwnSignIn, access, sample_connection
from .trial import check, count, how_many

__all__ = ["MANAGE", "OPERATE", "VIEW", "Ask", "Connect", "Connection", "Damaged", "Facts", "Level", "Link", "Made", "OwnSignIn",
           "Page", "Record", "Refused", "SetupCalls", "SetupError", "TurnedOff", "WrongAnswers", "access", "check", "count",
           "how_many", "in_use", "sample_connection", "turn_on_step"]
