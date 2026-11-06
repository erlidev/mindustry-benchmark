"""Reference bots of the public development pack that live outside ``mdb/refbots.py`` (looked up by ``reference_bot_for``)."""

from mdb.attack_bots import REFERENCE_BOTS as _ATTACK
from mdb.campaign_bots import REFERENCE_BOTS as _CAMPAIGN

REFERENCE_BOTS = {**_CAMPAIGN, **_ATTACK}
