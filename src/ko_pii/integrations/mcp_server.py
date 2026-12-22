"""MCP (Model Context Protocol) 서버 — LLM 이 ko-pii 를 *도구* 로 호출.

MCP 는 Anthropic 이 표준화한 LLM 도구 인터페이스 프로토콜.
Claude·OpenAI·기타 호환 클라이언트가 로컬 stdio 로 본 서버에 연결하여
ko-pii 의 기능을 *함수* 처럼 호출할 수 있다.

설치::

    pip install ko-pii[mcp]

새 연결용 실행 (stdio, 원문 복원 도구 없음)::

    ko-pii-mcp-server --profile redact

또는 Claude Desktop / Cline 등의 ``mcp_settings.json`` 에 등록::

    {
      "mcpServers": {
        "ko-pii": {
          "command": "ko-pii-mcp-server",
          "args": ["--profile", "redact"]
        }
      }
    }

`--profile redact` 도구는 `redact_text`와 `status`만 제공한다.
인수 없이 실행하면 기존 클라이언트용 `legacy` 도구를 유지한다:
- ``detect_pii(text)`` — PII 검출만 (가명화 X)
- ``anonymize(text, mode, strategy)`` — 가명화 + 결과 본문 반환
- ``reveal(token, vault_id)`` — 토큰에서 원본 복원 (호스트의 별도 승인/권한 검사 필요)
- ``combined_risk(text)`` — 결합 위험도 평가

서버 자체는 로컬 stdio를 사용한다. 호스트가 모델에 보내는 입력/도구 응답은
통제하지 않는다. detect_pii와 reveal은 원문을 반환하며 전송 전 필터가 아니다.
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import logging
import sys
import uuid
from typing import TYPE_CHECKING, Any, Callable, cast

if TYPE_CHECKING:
    from ko_pii.integrations.veil_context import VeilContextAdapter
    from ko_pii.vault.reversible import ReversibleVault

try:
    from jsonschema import Draft202012Validator
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    import mcp.types as types
    _HAS_MCP = True
except ImportError:
    _HAS_MCP = False


def _ensure_mcp() -> None:
    decorator = getattr(Server, "call_tool", None) if _HAS_MCP else None
    if not _HAS_MCP or not (
        (callable(decorator) and "validate_input" in inspect.signature(decorator).parameters)
        or "on_call_tool" in inspect.signature(Server).parameters
    ):
        raise ImportError(
            "MCP 서버는 'mcp>=1.28.1,<3' 패키지가 필요합니다.\n"
            "  pip install ko-pii[mcp]\n"
            "또는 pip install 'mcp>=1.28.1,<3'"
        )


# 세션별 vault 관리 (in-memory)
_VAULTS: dict[str, "ReversibleVault"] = {}
_REDACT_MAX_CHARS = 32_768


def _configuration(profile: str, veil: VeilContextAdapter | None, protect_rules: bool = False) -> dict[str, Any]:
    from ko_pii import __version__

    return {
        "version": __version__,
        "profile": profile,
        "detector": "veil+rules" if veil is not None else "rules",
        "model_revision": veil.model_revision if veil is not None else None,
        "model_threads": veil.threads if veil is not None else None,
        **({"merge_mode": "protected_split" if protect_rules else "role_split"} if veil is not None else {}),
        "transport": "stdio",
        "max_text_chars": _REDACT_MAX_CHARS if profile == "redact" else None,
        "vault_enabled": profile == "legacy",
        "pre_model_filter": False,
    }


class _ToolNameLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # SDK 1.x logs an unknown name before invoking our validated handler.
        if record.msg == "Tool '%s' not listed, no validation will be performed":
            record.msg = "Unknown MCP tool requested"
            record.args = ()
        return True


def _register_tools(
    server: Any = None, *, profile: str = "legacy", veil: VeilContextAdapter | None = None,
    protect_rules: bool = False,
) -> Any:
    def make_tools() -> list[Any]:
        if profile == "redact":
            return [
                types.Tool.model_validate({
                    "name": "redact_text",
                    "description": (
                        "Redact Korean PII without a vault. If a detected span needs review, "
                        "withhold the result text and report counts only. Use with synthetic or "
                        "already shareable input: a local tool cannot undo what the host has sent."
                    ),
                    "inputSchema": {
                        "type": "object",
                        "properties": {"text": {"type": "string", "maxLength": _REDACT_MAX_CHARS}},
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                }),
                types.Tool.model_validate({
                    "name": "status",
                    "description": "Report the local masking profile and detector without reading any text.",
                    "inputSchema": {"type": "object", "additionalProperties": False},
                }),
            ]
        return [
            types.Tool.model_validate({
                "name": "detect_pii",
                "description": (
                    "한국 공공 PII 검출. text 를 분석해 검출된 PII 의 라벨·위치·"
                    "신뢰도·법적 근거를 JSON 으로 반환. 가명화는 하지 않음."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "분석할 텍스트"},
                    },
                    "required": ["text"],
                },
            }),
            types.Tool.model_validate({
                "name": "anonymize",
                "description": (
                    "한국 공공 PII 검출 + 가명화. vault_id 가 있으면 같은 세션의 "
                    "기존 vault 재사용 (같은 사람 → 같은 토큰)."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "mode": {
                            "type": "string",
                            "enum": ["PARANOID", "STRICT", "BALANCED",
                                     "PERMISSIVE", "AUDIT"],
                            "default": "STRICT",
                        },
                        "strategy": {
                            "type": "string",
                            "enum": ["tokenize", "redact", "asterisk",
                                     "hashed", "partial", "fpe"],
                            "default": "tokenize",
                        },
                        "vault_id": {
                            "type": "string",
                            "description": "세션 vault ID (옵션)",
                        },
                    },
                    "required": ["text"],
                },
            }),
            types.Tool.model_validate({
                "name": "reveal",
                "description": (
                    "토큰에서 원본 PII 복원. vault_id 와 token 필요. "
                    "경고: 감사 로그가 활성화되지 않은 환경에서 호출 시 추적 불가."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "token": {"type": "string", "description": "예: <RRN_1>"},
                        "vault_id": {"type": "string"},
                    },
                    "required": ["token", "vault_id"],
                },
            }),
            types.Tool.model_validate({
                "name": "combined_risk",
                "description": (
                    "텍스트의 결합 위험도 평가 — 「개인정보 비식별 조치 가이드라인」 "
                    "기준 식별자/준식별자/민감속성 분류 후 종합 위험도 산출."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                    },
                    "required": ["text"],
                },
            }),
        ]

    tools = make_tools()
    validators = {
        tool.name: Draft202012Validator(tool.model_dump(by_alias=True)["inputSchema"])
        for tool in tools
    }

    async def list_tools() -> list[Any]:
        return tools

    async def dispatch(name: str, arguments: dict[str, Any]) -> "list[Any]":
        from ko_pii import Anonymizer, ProcessingMode
        from ko_pii.detect import detect_all
        from ko_pii.analytics import score_combined_risk

        if name == "status":
            return [types.TextContent(
                type="text", text=json.dumps(_configuration(profile, veil, protect_rules)),
            )]

        if name == "redact_text":
            anon = Anonymizer(
                mode=ProcessingMode.PARANOID, strategy="redact",
                secondary_detector=veil,
                merge_mode=("protected_split" if protect_rules else "role_split") if veil is not None else "union",
                role_split_labels=veil.labels if veil is not None else None,
            )
            result = anon.process(arguments["text"])
            blocked = len(result.blocked_items())
            remaining = len(result.detections) - blocked
            return [types.TextContent(
                type="text", text=json.dumps({
                    "status": "review_required" if remaining else "processed",
                    "text": None if remaining else result.text,
                    "masked": blocked,
                    "review": remaining,
                }, ensure_ascii=False),
            )]

        if name == "detect_pii":
            text = arguments["text"]
            detections = detect_all(text)
            payload = {
                "count": len(detections),
                "detections": [
                    {
                        "label": d.label,
                        "text": d.text,
                        "start": d.start,
                        "end": d.end,
                        "risk_level": d.risk_level.name,
                        "confidence": d.confidence,
                        "legal_basis": d.legal_basis,
                        "evidence": list(d.evidence),
                    }
                    for d in detections
                ],
            }
            return [types.TextContent(
                type="text",
                text=json.dumps(payload, ensure_ascii=False, indent=2),
            )]

        if name == "anonymize":
            from ko_pii.vault.reversible import ReversibleVault

            text = arguments["text"]
            mode = ProcessingMode(arguments.get("mode", "STRICT"))
            strategy = arguments.get("strategy", "tokenize")
            vault_id = arguments.get("vault_id")

            if vault_id and vault_id in _VAULTS:
                vault = _VAULTS[vault_id]
            else:
                vault = ReversibleVault()
                if not vault_id:
                    vault_id = str(uuid.uuid4())

            anon = Anonymizer(mode=mode, strategy=strategy, vault=vault)
            result = anon.process(text)
            _VAULTS[vault_id] = vault

            # process() 는 항상 combined_risk 를 채움 (Optional 은 dataclass 기본값용).
            assert result.combined_risk is not None
            payload = {
                "text": result.text,
                "vault_id": vault_id,
                "combined_risk": result.combined_risk.combined_risk.name,
                "summary": result.summary,
            }
            return [types.TextContent(
                type="text",
                text=json.dumps(payload, ensure_ascii=False, indent=2),
            )]

        if name == "reveal":
            token = arguments["token"]
            vault_id = arguments["vault_id"]
            reveal_vault = _VAULTS.get(vault_id)
            if reveal_vault is None:
                raise ValueError("Unknown vault")
            original = reveal_vault.reveal(token, context="MCP reveal")
            payload = {
                "token": token,
                "original": original,
                "found": original is not None,
            }
            return [types.TextContent(
                type="text",
                text=json.dumps(payload, ensure_ascii=False, indent=2),
            )]

        if name == "combined_risk":
            text = arguments["text"]
            detections = detect_all(text)
            cr = score_combined_risk(detections)
            payload = {
                "risk_level": cr.combined_risk.name,
                "rationale": list(cr.rationale),
                "identifiers": list(cr.distinct_identifiers),
                "quasi_identifiers": list(cr.distinct_quasi),
                "sensitive_attributes": list(cr.sensitive_present),
            }
            return [types.TextContent(
                type="text",
                text=json.dumps(payload, ensure_ascii=False, indent=2),
            )]

        raise ValueError("Unknown tool")

    def error_result(message: str) -> Any:
        return types.CallToolResult.model_validate({
            "isError": True,
            "content": [{"type": "text", "text": json.dumps({"error": message})}],
        })

    async def call_tool(name: str, arguments: dict[str, Any]) -> Any:
        validator = validators.get(name)
        if validator is None:
            return error_result("Unknown tool")
        # SDK v2 does not validate low-level tool arguments or wrap exceptions.
        # Keep both versions consistent without echoing rejected PII in errors.
        if not validator.is_valid(arguments):
            return error_result("Invalid tool arguments")
        try:
            content = await dispatch(name, arguments)
        except Exception:
            return error_result("Tool execution failed")
        return types.CallToolResult(content=content)

    if server is not None:
        server.list_tools()(list_tools)
        server.call_tool(validate_input=False)(call_tool)
        return server

    async def on_list_tools(context: Any, params: Any) -> Any:
        return types.ListToolsResult(tools=await list_tools())

    async def on_call_tool(context: Any, params: Any) -> Any:
        return await call_tool(params.name, params.arguments or {})

    # SDK 2's callback constructor is selected by the runtime capability check.
    constructor = cast(Callable[..., Any], Server)
    return constructor("ko-pii", on_list_tools=on_list_tools, on_call_tool=on_call_tool)


def build_server(
    *, profile: str = "legacy", veil: VeilContextAdapter | None = None, protect_rules: bool = False,
) -> Any:
    _ensure_mcp()
    if profile not in {"legacy", "redact"} or (veil is not None and profile != "redact"):
        raise ValueError("Veil requires the redact profile")
    if protect_rules and veil is None:
        raise ValueError("protect_rules requires Veil")
    server = Server("ko-pii") if callable(getattr(Server, "call_tool", None)) else None
    return _register_tools(server, profile=profile, veil=veil, protect_rules=protect_rules)


async def _run(server: Any) -> None:
    logger = logging.getLogger("mcp.server.lowlevel.server")
    name_filter = _ToolNameLogFilter()
    logger.addFilter(name_filter)
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(),
            )
    finally:
        logger.removeFilter(name_filter)


def main(argv: list[str] | None = None) -> int:
    """ko-pii-mcp-server CLI entry point."""
    parser = argparse.ArgumentParser(prog="ko-pii-mcp-server")
    parser.add_argument("--profile", choices=("legacy", "redact"), default="legacy",
                        help="Use redact for new connections; legacy preserves the four existing tools.")
    parser.add_argument("--veil-model", metavar="DIRECTORY",
                        help="Pinned local Veil model directory (requires --profile redact).")
    parser.add_argument("--veil-threads", type=int, metavar="N",
                        help="Veil CPU threads, 1-32 (default with --veil-model: 4).")
    parser.add_argument("--veil-protect-rules", action="store_true",
                        help="Preserve rule-based blocks even when Veil returns shorter spans.")
    parser.add_argument("--check", action="store_true",
                        help="Validate setup, print JSON capabilities, and exit without starting stdio.")
    args = parser.parse_args(argv)
    if args.veil_protect_rules and not args.veil_model:
        parser.error("--veil-protect-rules requires --veil-model")
    if args.veil_threads is not None and (not args.veil_model or not 1 <= args.veil_threads <= 32):
        parser.error("--veil-threads requires --veil-model and an integer between 1 and 32")
    if args.veil_model is not None and (not args.veil_model or args.profile != "redact"):
        parser.error("--veil-model requires a local directory and --profile redact")
    try:
        _ensure_mcp()
    except ImportError as e:
        print(f"{e}", file=sys.stderr)
        return 1
    veil = None
    if args.veil_model is not None:
        from ko_pii.integrations.veil_context import VeilContextAdapter

        try:
            veil = VeilContextAdapter(args.veil_model, threads=args.veil_threads or 4)
            list(veil.detect("Synthetic model check."))
        except Exception:
            print("ko-pii-mcp-server: Veil setup failed; check ko-pii[veil] and the pinned model files.",
                  file=sys.stderr)
            return 1
    server = build_server(profile=args.profile, veil=veil, protect_rules=args.veil_protect_rules)
    if args.check:
        print(json.dumps(_configuration(args.profile, veil, args.veil_protect_rules)))
        return 0
    asyncio.run(_run(server))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
