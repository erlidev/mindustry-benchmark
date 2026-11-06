"""Reference harness: a deliberately minimal MCP client that every model plays through on the Models track.

Fixed system prompt (``prompt.py``), fixed context policy (``context.py``), thin provider adapters (``providers/``).
No provider-side web or code tools are ever enabled: the model's only tools are the MCP tools of the slot.
"""

HARNESS_NAME = "reference"
HARNESS_VERSION = "1"
