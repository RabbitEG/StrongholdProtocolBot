"""Command line access to the reference, calculators, and bot."""

import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import socket
import sys
from collections.abc import Mapping
from pathlib import Path

from openai import OpenAIError

from .assistant import COMBAT_TOOL_NAMES, LOCAL_TOOLS, Assistant, Conversation, run_local_tool
from .calculator import SKILLS
from .covenants import ACTIVATION_COUNTS, COVENANT_FORMULAS
from .group_memory import GroupMemory
from .live_reference import LiveReferenceStore
from .routing import RoutingMode
from .runtime_config import RuntimeConfig
from .settings import (
    CONFIG_PATH, PRIVATE_CONFIG_KEYS, apply_bridge_secrets, bridge_launch_settings,
    load_config, make_provider, make_topic_router, option_bool, prompt_and_save_secret, qq_account,
    read_setting,
)
from .simulation_pool import simulation_pool
from .store import KnowledgeStore


def main() -> None:
    injected_settings = dict(os.environ)
    load_config()
    parser = argparse.ArgumentParser(description="卫戍协议资料库与 QQ 助手")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="查看资料覆盖与修订记录")
    commands.add_parser("coverage", help="统计可检索与可直接查询的资料覆盖")
    operator = commands.add_parser("operator", help="按干员名查盟约、特质和技能资料")
    operator.add_argument("name")
    operator.add_argument("--skill", type=int, choices=(1, 2, 3))
    search = commands.add_parser("search", help="检索本地 PRTS 资料")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=5, choices=range(1, 21), metavar="1–20")
    research = commands.add_parser("research", help="联网核对 PRTS 并缓存来源原文")
    research.add_argument("query")
    commands.add_parser("live-status", help="查看联网资料缓存状态")
    calc = commands.add_parser("calc", help="直接运行本地计算工具")
    calc.add_argument("tool", choices=[tool["name"] for tool in LOCAL_TOOLS])
    calc.add_argument("arguments", help="JSON 对象")
    ask = commands.add_parser("ask", help="调用模型和本地工具处理一个问题")
    ask.add_argument("question")
    commands.add_parser("probe", help="确认 API 项目可用的模型与实际服务档位")
    route = commands.add_parser("route", help="只检查问题分流，不调用回答模型")
    route.add_argument("question")
    jev = commands.add_parser("probe-jev", help="确认 TypeSafe Jev 密钥与分类输入可用")
    jev.add_argument("question", nargs="?", default="卫戍协议里克莱门莎带迅捷作战粮多少秒开三技能？")
    secret = commands.add_parser("set-secret", help="隐藏输入凭据并写入本地 .env")
    secret.add_argument("name", choices=sorted(PRIVATE_CONFIG_KEYS))
    serve = commands.add_parser("serve", help="启动本地 OneBot 事件服务")
    serve.add_argument("--port", type=int, default=8080)
    bridge = commands.add_parser("bridge-start", help="用统一配置启动本地 LuckyLillia 面板")
    bridge.add_argument("--webhook-port", type=int, default=8080)
    options = parser.parse_args()

    try:
        if options.command == "set-secret":
            if not prompt_and_save_secret(options.name):
                print("\n已取消输入，配置保持原值。", file=sys.stderr)
                sys.exit(130)
            print(f"已保存 {options.name} 到本机 .env")
            return
        if options.command == "bridge-start":
            run_bridge(options.webhook_port)
            return
        if options.command == "calc":
            arguments = json.loads(options.arguments)
            if not isinstance(arguments, dict):
                raise ValueError("参数必须是 JSON 对象")
            with simulation_pool():
                print_json(run_local_tool(options.tool, arguments))
            return

        store = KnowledgeStore(os.getenv("STRONGHOLD_DB") or None)
        if options.command == "status":
            print_json(store.status())
        elif options.command == "coverage":
            report = store.coverage()
            report["calculation_rules"] = {
                "combat_primitive_tools": sorted(COMBAT_TOOL_NAMES),
                "covenant_layer_formula_count": len(COVENANT_FORMULAS),
                "covenant_fixed_or_threshold_count": len(ACTIVATION_COUNTS.keys() - COVENANT_FORMULAS),
                "skill_timeline_profiles": list(SKILLS),
                "combat_simulation_scope": "克莱门莎首轮 S3 与前后普攻，支持终极模拟第15回合六种固定领袖状态",
                "supports_arbitrary_lineup_simulation": False,
            }
            print_json(report)
        elif options.command == "operator":
            print_json(store.operator_profile(options.name, options.skill))
        elif options.command == "search":
            print_json(store.search(options.query, limit=options.limit))
        elif options.command == "research":
            if safe_mode_enabled():
                raise ValueError("安全模式已停用网页检索")
            print_json(asyncio.run(LiveReferenceStore().search_web(options.query)))
        elif options.command == "live-status":
            print_json(LiveReferenceStore().status())
        elif options.command in {"route", "probe-jev"}:
            print_json(asyncio.run(run_classifier(options, store)))
        elif options.command in {"ask", "probe"}:
            asyncio.run(run_query(options, store))
        else:
            asyncio.run(run_server(options, store, base_env=injected_settings))
    except OpenAIError as exc:
        code = getattr(exc, "code", None)
        detail = code if isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,64}", code) else type(exc).__name__
        http_status = getattr(exc, "status_code", None)
        print(f"模型 API 请求失败（{detail}，HTTP {http_status or '未返回'}）", file=sys.stderr)
        sys.exit(1)
    except (ValueError, TypeError, KeyError, RuntimeError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        sys.exit(1)


def safe_mode_enabled(values: Mapping[str, str] | None = None) -> bool:
    return option_bool("STRONGHOLD_SAFE_MODE", True, values=values)


def make_assistant(
    store: KnowledgeStore, *, group_memory: GroupMemory | None = None, values: Mapping[str, str] | None = None,
) -> Assistant:
    safe_mode = safe_mode_enabled(values)
    return Assistant(
        provider=make_provider(values=values),
        store=store,
        live_reference=LiveReferenceStore() if not safe_mode and option_bool("PRTS_LIVE_SEARCH", True, values=values) else None,
        public_search=not safe_mode and option_bool("MODEL_PUBLIC_SEARCH", True, values=values),
        router=make_topic_router(values=values),
        group_memory=group_memory,
    )


async def run_classifier(options, store: KnowledgeStore) -> dict:
    router = make_topic_router()
    try:
        if options.command == "probe-jev":
            if router.mode is RoutingMode.LOCAL:
                raise ValueError("将 JEV_MODE 设为 shadow 或 jev 后可检测 Jev")
            return await router.probe(options.question)
        topic = await router.classify(options.question, game_hint=store.has_operator_mention(options.question))
        return {"topic": topic.value}
    finally:
        await router.aclose()


async def run_query(options, store: KnowledgeStore) -> None:
    assistant = make_assistant(store)
    try:
        async with assistant.provider.client:
            if options.command == "probe":
                print_json(await assistant.probe())
            else:
                # Let the CLI show diagnostic errors instead of the group's brief failure notice.
                with simulation_pool():
                    print(await assistant._answer(options.question, Conversation()))
    finally:
        await assistant.router.aclose()


async def run_server(options, store: KnowledgeStore, *, base_env: Mapping[str, str] | None = None) -> None:
    import uvicorn

    from .qq import create_app

    if not store.status()["available"]:
        raise ValueError("找不到资料库，请先执行 python -m stronghold.ingest --all-operators")
    memory = GroupMemory()
    runtime = RuntimeConfig(lambda values: make_assistant(store, group_memory=memory, values=values), base_env=base_env)

    def notice() -> str:
        status = runtime.status()
        fields = [status["model"], f"推理 {status['reasoning']}"]
        tier = status.get("tier")
        if tier:
            fields.append("标准档" if tier == "default" else f"档位 {tier}")
        fields.append("本地资料模式" if status["mode"] == "local" else "联网资料模式")
        fields.append(runtime.assistant.router.status_label)
        return "正在处理｜" + " · ".join(fields)

    logging.basicConfig(level=logging.INFO)
    try:
        app = create_app(
            runtime.answer,
            bot_qq=qq_account(),
            onebot_api_url=os.environ.get("ONEBOT_API_URL", "http://127.0.0.1:3000"),
            onebot_api_token=read_setting("ONEBOT_API_TOKEN"),
            onebot_post_secret=read_setting("ONEBOT_POST_SECRET"),
            allowed_groups=[group.strip() for group in os.environ.get("QQ_GROUP_IDS", "").split(",") if group.strip()],
            processing_notice=notice,
            memory=lambda: runtime.assistant,
            configuration=runtime,
            show_citations=lambda: runtime.show_citations,
            config_users=[user.strip() for user in os.environ.get("QQ_CONFIG_USER_IDS", "").split(",") if user.strip()],
            answer_timeout=None,
            render_images=True,
        )
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=options.port, access_log=False))
        await server.serve()
    finally:
        await runtime.aclose()


def run_bridge(webhook_port: int) -> None:
    bridge = CONFIG_PATH.parent / ".luckylillia" / "bin" / "llbot"
    if not (bridge / "llbot.js").is_file():
        raise ValueError("找不到本机 LuckyLillia，请先解压官方发行包到 .luckylillia")
    node = os.getenv("LUCKYLILLIA_NODE", "").strip() or shutil.which("node")
    if not node or not Path(node).expanduser().is_file():
        raise ValueError("请使用 LUCKYLILLIA_NODE 指定本机 Node.js 可执行文件")

    launch = bridge_launch_settings(webhook_port)
    launch["NTQQ_ACCOUNT"] = qq_account()
    with socket.socket() as local:
        local.settimeout(0.3)
        if local.connect_ex(("127.0.0.1", int(launch["LLBOT_WEBUI_PORT"]))) == 0:
            raise ValueError("LuckyLillia 面板端口已被使用。请先停止现有桥接再重启")
    apply_bridge_secrets(bridge / "data")
    env = {
        name: value for name, value in os.environ.items()
        if name not in PRIVATE_CONFIG_KEYS
        and name.removesuffix("_FILE") not in PRIVATE_CONFIG_KEYS
        and not name.startswith(("OPENAI_", "DEEPSEEK_", "JEV_", "NTQQ_"))
        and name not in {"AUTH_TOKEN", "AUTO_LOGIN_QQ"}
    }
    env.update(launch)
    node_path = str(Path(node).expanduser().resolve())
    args = ["llbot.js", "--plugin", "@luckylillia-dev/plugin-onebot11"]
    image = os.getenv("LUCKYLILLIA_CONTAINER_IMAGE", "").strip()
    if image:
        docker = shutil.which("docker")
        runtime_socket = Path(f"/run/user/{os.getuid()}/docker.sock")
        if not docker or not runtime_socket.is_socket():
            raise ValueError("LuckyLillia 容器需要当前用户的 rootless Docker")
        passthrough = [option for name in launch for option in ("--env", name)]
        os.execve(docker, [
            docker, "--host", f"unix://{runtime_socket}", "run", "--rm", "--init", "--pull=never",
            "--network=host", "--workdir", "/llbot", "--entrypoint", "/node",
            "--mount", f"type=bind,source={node_path},target=/node,readonly",
            "--mount", f"type=bind,source={bridge},target=/llbot,readonly",
            "--mount", f"type=bind,source={bridge / 'data'},target=/llbot/data",
            *passthrough, image, *args,
        ], env)
        return
    os.chdir(bridge)
    os.execve(node_path, [node_path, *args], env)


def print_json(value) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
