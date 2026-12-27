import asyncio

from linernodes.interfaces.mcp_server import create_app, create_server


def test_server_offers_its_tools():
    names = asyncio.run(create_server().get_tools()).keys()
    assert {"player_play", "player_pause", "search_music"} <= names


def test_http_app_can_be_built():
    assert callable(create_app())
