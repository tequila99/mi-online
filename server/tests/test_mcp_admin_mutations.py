"""Mutations through the production gate, SDK and PostgreSQL adapters."""

import json
import logging
from typing import Any
from uuid import uuid4

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mockint.domain.admin_commands import SetUserTier
from mockint.mcp.context import RequestState, principal_context, request_context
from mockint.mcp.server import build_mcp
from mockint.mcp.tools.read import Reader
from mockint.ports.personal_tokens import TokenPrincipal
from tests.test_mcp_admin_tools import (
    EVIL,
    MARK,
    WRITE_TOOLS,
    connect,
    decode,
    outside_wrappers,
)
from tests.test_mcp_admin_tools import world as world


async def test_mcp_block_lift_and_assign_tier(
    world: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    services = world["app"].state.services
    services.blocks.notifier = None
    target, actor = str(world["target"]), world["admin_token"]
    async with connect(world) as client:
        lifted = await client.call(actor, "admin_unblock_user", user_id=target, note=f" {EVIL} ")
        assert not lifted["isError"]
        assert decode(lifted["structuredContent"]["lift_note"]) == EVIL
        args = {
            "user_id": target,
            "internal_note": f" {EVIL} ",
            "public_reason": EVIL,
            "duration_days": 2,
        }
        with caplog.at_level(logging.INFO):
            missing = await client.call(actor, "admin_block_user", **args)
            assert missing["isError"]
            assert MARK not in json.dumps(missing)
            reply = await client.call(actor, "admin_preview_block_user", **args)
            assert not reply["isError"]
            preview = reply["structuredContent"]
            assert json.loads(reply["content"][0]["text"]) == preview
            assert not outside_wrappers(preview, set())
            confirmation = preview["confirmation"]
            assert "<" not in confirmation
            applied = await client.call(
                actor, "admin_block_user", **args, confirmation=confirmation
            )
            assert not applied["isError"]
            assert applied["structuredContent"]["expires_at"] == preview["block_expires_at"]
            assert decode(applied["structuredContent"]["internal_note"]) == EVIL
            assert json.loads(applied["content"][0]["text"]) == applied["structuredContent"]
            assert not outside_wrappers(applied["structuredContent"], set())
            repeated = await client.call(
                actor, "admin_block_user", **args, confirmation=confirmation
            )
            assert repeated["isError"]
        assert MARK not in caplog.text
        assert confirmation not in caplog.text
        assert "admin_action action=block_user" in caplog.text
        assert "name=admin_block_user" in caplog.text
        assert "confirmation" in caplog.text  # Only the argument name is audited.
        audit = await client.call(actor, "admin_list_audit", target_type="user", target_id=target)
        entries = audit["structuredContent"]["items"]
        assert entries[0]["action"] == "block_user"
        assert "internal_note" not in decode(entries[0]["after"])
        assert "lift_note" not in decode(entries[0]["after"])
        await client.call(actor, "admin_unblock_user", user_id=target)
        tier_args = {"user_id": target, "tier_code": "free"}
        preview = await client.call(actor, "admin_preview_set_user_tier", **tier_args)
        assert not preview["isError"]
        token = preview["structuredContent"]["confirmation"]
        result = await client.call(actor, "admin_set_user_tier", **tier_args, confirmation=token)
        assert not result["isError"]
        assert result["structuredContent"]["after"]["tier"]["code"] == "free"
        assert (await services.users.profile(world["target"])).tier.code == "free"
        listed = (await client.rpc(actor, "tools/list"))["tools"]
        for tool in listed:
            if tool["name"] in WRITE_TOOLS:
                assert tool["annotations"]["readOnlyHint"] is False
                assert tool["annotations"]["idempotentHint"] is False
                assert tool["annotations"]["destructiveHint"] is (
                    tool["name"] != "admin_unblock_user"
                )
        denied = await client.call(world["user_token"], "admin_unblock_user", user_id=target)
        assert denied["isError"]


async def test_invalid_commands_do_not_echo_private_arguments(
    world: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    services = world["app"].state.services
    services.blocks.notifier = None
    target, actor = str(world["target"]), world["admin_token"]
    async with connect(world) as client:
        await client.call(actor, "admin_unblock_user", user_id=target)
        with caplog.at_level(logging.INFO):
            for params in (
                {"internal_note": EVIL * 1001},
                {"internal_note": EVIL, "public_reason": EVIL * 501},
                {"internal_note": EVIL, "duration_days": 1, "until": "2026-12-10T00:00:00Z"},
            ):
                result = await client.call(
                    actor, "admin_preview_block_user", user_id=target, **params
                )
                assert result["isError"]
                assert MARK not in json.dumps(result)
        assert MARK not in caplog.text


async def test_mutation_guards_run_before_consuming_confirmation(world: dict[str, Any]) -> None:
    services = world["app"].state.services
    service = services.admin_mutations
    command = SetUserTier(user_id=world["target"], tier_code="free")
    ticket = await service.preview_set_tier(world["admin"], command)
    reader = Reader(
        services.session_service,
        services.sessions,
        services.reports,
        services.cvs,
        services.levels,
        services.users,
    )
    server = build_mcp(reader, services.admin, service)
    tool = server._tool_manager.get_tool("admin_set_user_tier")
    assert tool is not None
    principal = principal_context.set(TokenPrincipal(world["admin"], uuid4(), ("read",), "prefix"))
    state = request_context.set(RequestState())
    try:
        with pytest.raises(ToolError, match="Unknown tool"):
            await tool.fn(
                user_id=world["target"], tier_code="free", confirmation=ticket.confirmation
            )
    finally:
        request_context.reset(state)
        principal_context.reset(principal)
    result = await service.set_tier(world["admin"], "prefix", command, ticket.confirmation)
    assert result.after.tier.code == "free"


async def test_mcp_update_tier_marks_text_and_audits(
    world: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    services = world["app"].state.services
    code = (await services.users.profile(world["target"])).tier.code
    actor = world["admin_token"]
    args = {"code": code, "daily_minutes": 90}
    async with connect(world) as client:
        for name in ("admin_preview_update_tier", "admin_update_tier"):
            denied = await client.call(world["user_token"], name, **args, confirmation="invalid")
            assert denied["isError"]
        missing = await client.call(actor, "admin_update_tier", **args)
        assert missing["isError"]
        for patch in ({}, {"daily_minutes": True}, {"max_session_minutes": 91}):
            invalid = await client.call(actor, "admin_preview_update_tier", code=code, **patch)
            assert invalid["isError"]
        with caplog.at_level(logging.INFO):
            reply = await client.call(actor, "admin_preview_update_tier", **args)
            assert not reply["isError"]
            preview = reply["structuredContent"]
            assert json.loads(reply["content"][0]["text"]) == preview
            assert not outside_wrappers(preview, set())
            assert decode(preview["before"]["tier"]["name"]) == EVIL
            assert preview["command"]["code"] == code
            assert preview["affected_users_at_preview"] == 1
            token = preview["confirmation"]
            result = await client.call(actor, "admin_update_tier", **args, confirmation=token)
            assert not result["isError"]
            content = result["structuredContent"]
            assert json.loads(result["content"][0]["text"]) == content
            assert not outside_wrappers(content, set())
            assert content["after"]["tier"]["daily_minutes"] == 90
            assert content["affected_users_at_apply"] == 1
            repeated = await client.call(actor, "admin_update_tier", **args, confirmation=token)
            assert repeated["isError"]
        assert MARK not in caplog.text
        assert token not in caplog.text
        assert "admin_action action=update_tier" in caplog.text
        audit = await client.call(actor, "admin_list_audit", target_type="tier", target_id=code)
        entry = audit["structuredContent"]["items"][0]
        assert entry["action"] == "update_tier"
        assert json.loads(decode(entry["after"]))["tier"]["daily_minutes"] == 90
