"""The three Slack HTTP endpoints, mounted on the API.

    GET  /slack/install          start the install / connect flow
    GET  /slack/oauth_redirect   Slack sends the person back here with a code
    POST /slack/events           slash commands, interactions and events

Bolt's own handler does the routing inside each one; these exist so the paths
show up in the API's routing table (and so FastAPI, not Bolt, owns the server).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response
from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler
from slack_bolt.async_app import AsyncApp

from remindly_api.slack.app import EVENTS_PATH, INSTALL_PATH, REDIRECT_PATH


def create_router(slack_app: AsyncApp) -> APIRouter:
    handler = AsyncSlackRequestHandler(slack_app)
    router = APIRouter(tags=["slack"])

    @router.get(INSTALL_PATH, include_in_schema=False)
    async def install(request: Request) -> Response:
        """Redirects to Slack's consent screen, carrying a single-use state."""
        return await handler.handle(request)

    @router.get(REDIRECT_PATH, include_in_schema=False)
    async def oauth_redirect(request: Request) -> Response:
        """Exchanges the code for tokens and stores the install."""
        return await handler.handle(request)

    @router.post(EVENTS_PATH, include_in_schema=False)
    async def events(request: Request) -> Response:
        """Everything Slack posts to us. Bolt verifies the signature first."""
        return await handler.handle(request)

    return router
