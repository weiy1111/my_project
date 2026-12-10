# Embedded iFinD MCP

This directory is the in-repository copy of the iFinD MCP integration. The
runtime client is `client.py`; the markdown files under `references/` document
the supported stock, quote, sector, and news tools.

Authentication is intentionally not stored here. Configure `IFIND_AUTH_TOKEN`
in the project `.env`. `IFIND_AGENT_NAME` and `IFIND_BASE_URL` are optional.
The application uses the client through `data/ifind.py`, so recommendation and
notification modules do not import MCP details directly.
