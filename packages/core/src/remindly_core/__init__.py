"""Shared code for Remindly's Python services (API, worker, Discord bot)."""

import os

# LiteLLM's default "DEV" mode loads ./.env into os.environ when it's imported,
# leaking every secret into the process environment. Settings reads .env
# itself, and remindly_core.llm.configure_llm() passes on only the provider keys
# LiteLLM needs. Set here so it applies before anything imports LiteLLM.
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

__version__ = "0.1.0"
