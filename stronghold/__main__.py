"""Command line access to the reference, calculators, and bot."""

import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import sys
from collections.abc import Mapping
from contextlib import AsyncExitStack
from pathlib import Path

from openai import OpenAIError

from .assistant import CLI_TOOLS, COMBAT_TOOL_NAMES, ROUND_TOOLS, Assistant, Conversation, run_local_tool
from .battle_engine import BATTLE_NAME, CATALOG_NAME, ENGINE_PATCH, BattleEngine
from .calculator import SKILLS
from .covenants import ACTIVATION_COUNTS, COVENANT_FORMULAS
from .group_memory import GroupMemory
from .group_policy import GroupPolicy, group_policies, selected_group
from .live_reference import LiveReferenceStore
from .local_execution import python_available
from .providers import proxy_session
from . import release
from .routing import RoutingMode
from .runtime_config import CONFIG_OPTIONS, RuntimeConfig
from .settings import (
    CONFIG_PATH, DEFAULT_ROUTING_MODE, DEFAULT_SAFE_MODE, PRIVATE_CONFIG_KEYS, apply_bridge_secrets, bridge_launch_settings,
    load_config, make_provider, make_topic_router, option_bool, prompt_and_save_secret, qq_account,
    read_setting,
)
from .simulation_pool import simulation_pool
from .store import KnowledgeStore


def main() -> None:
    injected_settings = dict(os.environ)
    load_config()
    parser = argparse.ArgumentParser(description="卫戍协议资料库与 QQ 助手")
    parser.add_argument("--version", action="version", version="卫戍协议 Bot v" + release.history()[0].version)
    commands = parser.add_subparsers(dest="command", required=True)
    versions = commands.add_parser("release", help="查看 Bot 版本、通知状态，或记录下一版更新")
    actions = versions.add_subparsers(dest="bump")
    for level in ("patch", "minor", "major"):
        actions.add_parser(level).add_argument("summary", help="本次更新说明，最多 120 字")
    proposals = commands.add_parser("proposals", help="本机审阅研究提案，合并仅发布维护者撰写的文字提示")
    proposals.add_argument("--group-id")
    proposals.add_argument("--id", type=positive_id)
    proposals.add_argument("--record", metavar="ID", help="配合 --id 读取一条核验过的计算记录，输出仅供本机复核")
    proposals.add_argument("--from-task", type=positive_id, help="关联任务编号，用 --note 新增待审核记录")
    proposals.add_argument("--category", default="维护者记录")
    proposals.add_argument("--decision", choices=("return","reject","merge","rollback","reopen"))
    proposals.add_argument("--note", default="", help="决定理由。合并时填入维护者核实过的建议")
    proposals.add_argument("--keywords", default="", help="合并时填写适用关键词，空格分隔")
    methods = commands.add_parser("methods", help="列出已审核计算方法，或在本机审阅私有候选程序")
    methods.add_argument("--group-id", help="审阅指定群的私有候选")
    view = methods.add_mutually_exclusive_group()
    view.add_argument("--match", metavar="QUESTION", help="按题意预览匹配方法，不调用模型")
    view.add_argument("--describe", metavar="ID", help="查看方法及对应计算工具的输入规范")
    view.add_argument("--pending", action="store_true", help="只列待审摘要")
    view.add_argument("--history", action="store_true", help="含已处理的候选摘要")
    view.add_argument("--inspect", metavar="SHA256", help="本机查看未审核源码，可能含群内私有数据")
    view.add_argument("--mark", nargs=2, metavar=("SHA256", "DECISION"), help="标记为已覆盖的方法编号、skip 或 pending，不导入代码")
    lessons_cli = commands.add_parser("lessons", help="查看已审核的错题本，或离线预览本题提醒和叠层来源")
    lessons_cli.add_argument("--match", metavar="QUESTION", help="仅按当前问题和本地版本预览，不调用模型")
    quality = commands.add_parser("quality", help="本机核对任务完成度、回执、成本和人工评价")
    quality.add_argument("--since-task", type=positive_id, default=1)
    quality.add_argument("--group-id", help="指定审阅的群")
    evaluation = quality.add_mutually_exclusive_group()
    evaluation.add_argument("--correct", nargs=2, metavar=("OLD_TASK","NEW_TASK"),
                            help="将旧答复关联到本群同讨论中已审核的新答复")
    evaluation.add_argument("--review", nargs=3, metavar=("TASK","GENERATION","VERDICT"),
                         help="任务号、报告版次、pass/fail/unknown")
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
    calc.add_argument("tool", choices=[tool["name"] for tool in CLI_TOOLS])
    calc.add_argument("arguments", help="JSON 对象")
    ask = commands.add_parser("ask", help="调用模型和本地工具处理一个问题")
    ask.add_argument("question")
    commands.add_parser("probe", help="确认 API 项目可用的模型与实际服务档位")
    personal = commands.add_parser("personal", help="个人模型登录和问答")
    personal.add_argument("--profile", default=os.getenv("PERSONAL_PROFILE", "default"), help="本地登录配置名")
    actions = personal.add_subparsers(dest="action", required=True)
    login = actions.add_parser("login", help="在浏览器中授权个人模型")
    login.add_argument("--port", type=int, default=1455, help="本机回调端口，0 表示自动选择")
    actions.add_parser("logout", help="撤销当前登录并清除本地令牌")
    actions.add_parser("models", help="列出当前账号的可用模型")
    for action in ("probe", "ask"):
        query = actions.add_parser(action, help="测试模型" if action == "probe" else "调用本地问答和计算工具")
        query.add_argument("--model", help="personal models 返回的模型标识，省略时沿用当前配置")
        query.add_argument("--effort", choices=CONFIG_OPTIONS["reasoning"].choices_by_provider["personal"])
        query.add_argument("--tier", choices=CONFIG_OPTIONS["tier"].choices)
        if action == "ask":
            query.add_argument("question")
    route = commands.add_parser("route", help="只检查问题分流，不调用回答模型")
    route.add_argument("question")
    jev = commands.add_parser("probe-jev", help="确认当前 Jev 接口的密钥与分类可用")
    jev.add_argument("question", nargs="?", default="卫戍协议里克莱门莎带迅捷作战粮多少秒开三技能？")
    secret = commands.add_parser("set-secret", help="隐藏输入凭据并写入本地 .env")
    secret.add_argument("name", choices=sorted(PRIVATE_CONFIG_KEYS))
    bot_control = commands.add_parser("bot-control", help="查看、暂停或恢复 QQ Bot 服务")
    control_actions = bot_control.add_subparsers(dest="scope", required=True)
    control_actions.add_parser("status", help="查看全局、本群和实际接收状态")
    for scope, help_text in (("group", "切换配置中指定的 QQ 群"), ("all", "切换整个 QQ Bot")):
        control = control_actions.add_parser(scope, help=help_text)
        control.add_argument("state", choices=("on", "off"))
        if scope == "group":
            control.add_argument("--group-id", help="多群部署必须指定要开关的群")
    feedback = commands.add_parser("feedback", help="在服务器审阅待办的答复反馈")
    feedback_commands = feedback.add_subparsers(dest="feedback_command", required=True)
    feedback_list = feedback_commands.add_parser("list", help="列出答复反馈")
    feedback_list.add_argument("--group-id", help="只列出指定群的反馈")
    feedback_list.add_argument("--status", choices=("pending", "resolved", "dismissed", "all"), default="pending")
    feedback_list.add_argument("--limit", type=int, default=30, choices=range(1, 101), metavar="1–100")
    feedback_list.add_argument("--before", type=positive_id, metavar="ID", help="只显示编号小于该 ID 的记录")
    feedback_commands.add_parser("show", help="查看评价原文和原问答").add_argument("id", type=positive_id)
    for action, help_text in (("resolve", "标记已处理"), ("dismiss", "关闭这条待办")):
        review = feedback_commands.add_parser(action, help=help_text)
        review.add_argument("id", type=positive_id)
        review.add_argument("--note", default="", help="仅在服务器保存的审阅说明")
        if action == "resolve":
            review.add_argument("--lesson", metavar="ID", help="将反馈关联到已核验的错题条目，只保存在本机")
    serve = commands.add_parser("serve", help="启动本地 OneBot 事件服务")
    serve.add_argument("--port", type=int, default=8080)
    bridge = commands.add_parser("bridge-start", help="用统一配置启动本地 LuckyLillia 面板")
    bridge.add_argument("--webhook-port", type=int, default=8080)
    argv = sys.argv[1:]
    # Keep older scripts working without advertising a second command.
    from . import _LEGACY_PERSONAL
    if argv and argv[0] == _LEGACY_PERSONAL:
        argv[0] = "personal"
    options = parser.parse_args(argv)

    try:
        if options.command == "personal" and options.action in {"probe", "ask"}:
            values = dict(os.environ, MODEL_PROVIDER="personal", PERSONAL_PROFILE=options.profile)
            for name, value in (("MODEL", options.model), ("REASONING_EFFORT", options.effort),
                                ("SERVICE_TIER", options.tier)):
                if value is not None:
                    values["PERSONAL_" + name] = value
            options.command = options.action
            asyncio.run(run_query(options, KnowledgeStore(os.getenv("STRONGHOLD_DB") or None), values=values))
            return
        if options.command == "personal":
            from .personal import run as run_personal
            result = asyncio.run(run_personal(options))
            if isinstance(result, str):
                print(result)
            else:
                print_json(result)
            return
        if options.command == "lessons":
            from . import lessons
            if options.match is None:
                print_json(lessons.notebook())
            else:
                store = KnowledgeStore(os.getenv("STRONGHOLD_DB") or None)
                matches = lessons.match(options.match, store.status())
                result = {"lessons": matches}
                bonds = lessons.requested_bonds(options.match)
                if len(bonds) == 1 and any(m["id"] == "stack-sources" for m in matches):
                    result["sources"] = lessons.stack_sources(store, bonds[0])
                print_json(result)
            return
        if options.command == "release":
            if options.bump:
                print(release.bump(options.bump, options.summary).message)
                print("已写入 CHANGELOG.md，待新版服务启动后通知。")
            else:
                current = release.history()[0]
                print(current.message)
                print(release.snapshot(current))
                recipient = os.getenv("QQ_RELEASE_USER_ID", "").strip()
                if recipient and recipient in [u.strip() for u in os.getenv("QQ_BOT_ADMIN_IDS", "").split(",")]:
                    print(release.status(GroupMemory(), current, qq_account(), recipient))
                else:
                    print("本实例未启用更新通知")
            return
        if options.command == "set-secret":
            if not prompt_and_save_secret(options.name):
                print("\n已取消输入，配置保持原值。", file=sys.stderr)
                sys.exit(130)
            print(f"已保存 {options.name} 到本机 .env")
            return
        if options.command == "bridge-start":
            run_bridge(options.webhook_port)
            return
        if options.command == "bot-control":
            policies = group_policies(os.environ)
            target = selected_group(policies, options.group_id) if options.scope == "group" else None
            try:
                memory = GroupMemory()
                if options.scope != "status":
                    memory.set_bot_service(target, options.state == "on")
                if not policies:
                    state = memory.bot_service_state("")
                    print(f"整个 Bot · {'开启' if state.bot_enabled else '暂停'}\n本群 · 未配置")
                for policy in policies:
                    if target is None or target == policy.group:
                        if len(policies) > 1:
                            print(f"群 {policy.group}")
                        print(memory.bot_service_state(policy.group).describe())
            except sqlite3.Error as error:
                raise RuntimeError("无法访问服务开关数据库") from error
            return
        if options.command == "methods" and not (options.pending or options.history or options.inspect or options.mark):
            from .methods import METHODS, PROGRAMS, recommend, PATCH, REVISION, SEQUENCE, COMMIT
            selected = METHODS
            extra = {}
            if options.describe is not None:
                from .assistant import METHOD_PYTHON
                selected = [m for m in METHODS if m.key == options.describe]
                if not selected:
                    raise ValueError("未知方法编号，请先用 methods 查看可选方法。")
                tool = METHOD_PYTHON if options.describe in PROGRAMS else next(
                    t for t in CLI_TOOLS if t["name"] == selected[0].tool)
                extra["tool_definition"] = tool
            if options.match is not None:
                enabled = {t["name"] for t in CLI_TOOLS}
                if not option_bool("STRONGHOLD_PYTHON_TOOL", False) or not python_available():
                    enabled.discard("calculate_python")
                selected = recommend(options.match, KnowledgeStore(os.getenv("STRONGHOLD_DB") or None).status(),
                                     enabled, configured_battle_engine())
            print_json(dict(sequence=SEQUENCE, patch=PATCH, revision=REVISION, engine_commit=COMMIT, **extra,
                            methods=[dict(m.card(), example=m.example) for m in selected]))
            return
        if options.command in ("quality", "methods", "proposals"):
            from .tasks import TaskStore
            from .task_quality import audit, correct, review as review_task
            group = selected_group(group_policies(os.environ), options.group_id)
            if not qq_account():
                raise ValueError("请配置服务账号")
            tasks = TaskStore(GroupMemory(), qq_account(), group)
            if options.command == "proposals":
                from .proposals import review, submit
                if options.record is not None:
                    if options.from_task:
                        raise ValueError("查看记录与提交提案须分开。")
                    data = review(tasks, options.id, options.decision, options.note, options.keywords,
                                  record=options.record)
                    # A full battle result can be large. Stream the requested
                    # JSON without constructing another pretty-printed copy.
                    json.dump(data, sys.stdout, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                    print()
                    return
                if options.from_task:
                    if options.id or options.decision or not options.note.strip() or not options.category.strip():
                        raise ValueError("请提供类别和提案内容，提交与审核须分开。")
                    print(submit(tasks,options.from_task,options.category,options.note))
                    return
                if options.decision and not options.id:
                    raise ValueError("请指定提案编号。")
                print_json(review(tasks, options.id, options.decision, options.note, options.keywords))
                return
            if options.command == "methods":
                from .method_review import candidates, review
                if options.mark:
                    print_json(review(tasks, *options.mark))
                elif options.inspect:
                    print_json(review(tasks, options.inspect))
                else:
                    print_json(candidates(tasks, include_closed=options.history))
                return
            if options.review:
                tid, generation, verdict = options.review
                review_task(tasks, int(tid.removeprefix("T")), int(generation), verdict)
            elif options.correct:
                correct(tasks, *(int(t.removeprefix("T")) for t in options.correct))
            print_json(audit(tasks, options.since_task))
            return
        if options.command == "feedback":
            print_json(run_feedback(options, GroupMemory()))
            return
        if options.command == "calc":
            arguments = json.loads(options.arguments)
            if not isinstance(arguments, dict):
                raise ValueError("参数必须是 JSON 对象")
            if options.tool in {BATTLE_NAME, CATALOG_NAME} or options.tool in ROUND_TOOLS:
                store = KnowledgeStore(os.getenv("STRONGHOLD_DB") or None)
                print_json(run_local_tool(options.tool, arguments, store=store, battle_engine=BattleEngine.configured()))
            else:
                with simulation_pool():
                    print_json(run_local_tool(options.tool, arguments))
            return

        store = KnowledgeStore(os.getenv("STRONGHOLD_DB") or None)
        if options.command == "status":
            print_json(dict(store.status(), bot_version=release.history()[0].version))
        elif options.command == "coverage":
            report = store.coverage()
            engine = configured_battle_engine()
            event_available = engine is not None and store.status().get("patch") == ENGINE_PATCH
            report["calculation_rules"] = {
                "combat_primitive_tools": sorted(COMBAT_TOOL_NAMES),
                "covenant_layer_formula_count": len(COVENANT_FORMULAS),
                "covenant_fixed_or_threshold_count": len(ACTIVATION_COUNTS.keys() - COVENANT_FORMULAS),
                "skill_timeline_profiles": list(SKILLS),
                "combat_simulation_scope": "任意受支持阵容的逐帧战斗、视野与装备效果、规程第15回合实际波次或固定靶"
                if event_available else "克莱门莎首轮 S3 与前后普攻，支持终极模拟第15回合六种固定领袖状态",
                "supports_arbitrary_lineup_simulation": event_available,
                "event_engine_commit": engine.commit if event_available else None,
                "isolated_python": option_bool("STRONGHOLD_PYTHON_TOOL", False) and python_available(),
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
    return option_bool("STRONGHOLD_SAFE_MODE", DEFAULT_SAFE_MODE, values=values)


def positive_id(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("请输入正整数编号") from exc
    if not 0 < number < 2**63:
        raise argparse.ArgumentTypeError("编号超出范围")
    return number


def run_feedback(options: argparse.Namespace, memory: GroupMemory) -> dict | list[dict]:
    action = options.feedback_command
    if action == "list":
        status = None if options.status == "all" else options.status
        return [
            {
                "id": feedback.id,
                "exchange_id": feedback.exchange_id,
                "status": feedback.status,
                "created_at": feedback.created_at,
                "preview": " ".join(feedback.text.split())[:120],
            }
            for feedback in memory.list_feedback(status=status, limit=options.limit, before=options.before,
                                                 group_id=getattr(options, "group_id", None))
        ]

    if action == "show":
        feedback = memory.get_feedback(options.id)
    else:
        status = {"resolve": "resolved", "dismiss": "dismissed"}[action]
        note = options.note
        if lesson := getattr(options, "lesson", None):
            from .lessons import notebook
            if lesson not in {entry["id"] for entry in notebook()["lessons"]}:
                raise ValueError("错题条目不存在，请用 lessons 查看已审核的编号。")
            note = f"[lesson:{lesson}] {note}".strip()
        feedback = memory.review_feedback(options.id, status, note)
    if feedback is None:
        raise ValueError(f"没有找到反馈 #{options.id}")

    record = {
        "id": feedback.id,
        "exchange_id": feedback.exchange_id,
        "context_number": feedback.context_number,
        "status": feedback.status,
        "created_at": feedback.created_at,
        "reviewed_at": feedback.reviewed_at,
        "review_note": feedback.review_note,
    }
    if action == "show":
        record.update(text=feedback.text, question=feedback.question, answer=feedback.answer)
    return record


def configured_battle_engine(values: Mapping[str, str] | None = None) -> BattleEngine | None:
    try:
        return BattleEngine.configured(values)
    except ValueError as error:
        logging.getLogger(__name__).warning("未启用逐帧战斗计算，%s", error)
        return None


def make_assistant(
    store: KnowledgeStore, *, group_memory: GroupMemory | None = None, values: Mapping[str, str] | None = None,
) -> Assistant:
    safe_mode = safe_mode_enabled(values)
    provider = make_provider(values=values)
    return Assistant(
        provider=provider,
        store=store,
        live_reference=LiveReferenceStore() if not safe_mode and option_bool("PRTS_LIVE_SEARCH", True, values=values) else None,
        public_search=not safe_mode and option_bool("MODEL_PUBLIC_SEARCH", True, values=values),
        router=make_topic_router(values=values, model_provider=provider),
        group_memory=group_memory,
        require_numeric_workflow=group_memory is not None,
        battle_engine=configured_battle_engine(values),
        allow_python=option_bool("STRONGHOLD_PYTHON_TOOL", False, values=values) and python_available(),
    )


async def run_classifier(options, store: KnowledgeStore) -> dict:
    async with AsyncExitStack() as clients:
        provider = None
        mode = os.getenv("JEV_MODE", "").strip().lower() or DEFAULT_ROUTING_MODE.value
        if options.command == "route" and mode in (RoutingMode.JEV.value, RoutingMode.MODEL.value):
            try:
                provider = make_provider()
            except ValueError:
                if mode == RoutingMode.MODEL.value:
                    raise
            if provider is not None:
                clients.push_async_callback(provider.client.close)
        router = make_topic_router(model_provider=provider)
        clients.push_async_callback(router.aclose)
        if options.command == "probe-jev":
            if not router.enabled:
                raise ValueError("将 JEV_MODE 设为 shadow 或 jev 后可检测 Jev")
            return await router.probe(options.question)
        result = await router.route(options.question, game_hint=store.has_operator_mention(options.question))
        output = {"topic": result.topic.value, **({"profile": result.profile.value} if result.profile is not None else {})}
        if result.intent is not None:
            output["work"] = result.intent.work.value
            if result.intent.work.value == "battle":
                output["damage_model"] = result.intent.damage_model
        return output


async def run_query(options, store: KnowledgeStore, *, values: Mapping[str, str] | None = None) -> None:
    assistant = make_assistant(store, values=values)
    try:
        async with assistant.provider.client:
            if options.command == "probe":
                print_json(await assistant.probe())
            else:
                # Let the CLI show diagnostic errors instead of the group's brief failure notice.
                async with proxy_session():
                    with simulation_pool():
                        print(await assistant._answer(options.question, Conversation()))
    finally:
        await assistant.router.aclose()


def webhook_config(app, port: int):
    import uvicorn

    # LuckyLillia can lose an event if it reuses a socket as the idle timeout
    # fires. Explicitly retire each loopback connection in the HTTP response.
    return uvicorn.Config(
        app, host="127.0.0.1", port=port, access_log=False, headers=[("Connection", "close")],
    )


async def run_server(options, store: KnowledgeStore, *, base_env: Mapping[str, str] | None = None) -> None:
    import uvicorn

    from .qq import create_app

    if not store.status()["available"]:
        raise ValueError("找不到资料库，请先执行 python -m stronghold.ingest --all-operators")
    memory = GroupMemory()
    policies = group_policies(os.environ)
    logging.basicConfig(level=logging.INFO)
    async with AsyncExitStack() as clients:
        def worker(policy, peers=()):
            runtime = RuntimeConfig(
                lambda values: make_assistant(store, group_memory=memory, values=values),
                base_env=base_env, group_prefix=policy.prefix, group_defaults=policy.defaults(),
            )
            clients.push_async_callback(runtime.aclose)
            if runtime.assistant.battle_engine is not None and store.status().get("patch") == ENGINE_PATCH:
                logging.getLogger(__name__).info(
                    "Local battle engine loaded workers=%s commit=%s isolated_python=%s",
                    runtime.status()["effective_workers"], runtime.assistant.battle_engine.commit, runtime.assistant.allow_python,
                )
            return create_app(
                runtime.answer,
                bot_qq=qq_account(),
                onebot_api_url=os.environ.get("ONEBOT_API_URL", "http://127.0.0.1:3000"),
                onebot_api_token=read_setting("ONEBOT_API_TOKEN"),
                onebot_post_secret=read_setting("ONEBOT_POST_SECRET"),
                allowed_groups=[policy.group] if policy.group else [],
                config_user=policy.config_user,
                peer_apps=peers,
                processing_notice=runtime.opening_notice,
                memory=lambda: runtime.assistant,
                usage_store=memory,
                service_store=memory,
                task_memory=memory, research=True,
                configuration=runtime,
                command_scheme=lambda: runtime.command_scheme,
                show_citations=lambda: runtime.show_citations,
                config_users=[user.strip() for user in os.environ.get("QQ_CONFIG_USER_IDS", "").split(",") if user.strip()],
                bot_admin_users=[user.strip() for user in os.environ.get("QQ_BOT_ADMIN_IDS", "").split(",") if user.strip()],
                answer_timeout=None,
                render_images=True,
            )

        peers = [worker(policy) for policy in policies[1:]]
        app = worker(policies[0] if policies else GroupPolicy(""), peers)
        current = release.history()[0]
        for service in (app, *peers):
            service.version = current.version
        server = uvicorn.Server(webhook_config(app, options.port))
        destination = os.getenv("QQ_RELEASE_USER_ID", "").strip()
        if destination and destination in [u.strip() for u in os.getenv("QQ_BOT_ADMIN_IDS", "").split(",")]:
            try:
                logging.getLogger(__name__).info("Bot v%s · %s", current.version, release.snapshot(current, create=True))
            except Exception as exc:
                logging.getLogger(__name__).warning("版本源码归档失败 (%s)", type(exc).__name__)
        notifier = asyncio.create_task(release.after_start(server, app, current, destination))
        try:
            await server.serve()
        finally:
            notifier.cancel()
            await asyncio.gather(notifier, return_exceptions=True)


def bridge_database_mount(directory: str) -> list[str]:
    """Optionally put only the protocol SQLite directory on a low-latency volume."""
    if not directory:
        return []
    path = Path(directory).expanduser().resolve()
    if "," in str(path) or not any(p.is_file() and p.stat().st_size for p in path.glob("*.v3.db")):
        raise ValueError("请先停桥接并将现有协议数据库目录完整迁入 LUCKYLILLIA_DATABASE_DIR。")
    target = "/llbot/data/plugin-data/@luckylillia-dev+plugin-nt-protocol/database"
    return ["--mount", f"type=bind,source={path},target={target}"]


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
            *bridge_database_mount(os.getenv("LUCKYLILLIA_DATABASE_DIR", "").strip()),
            *passthrough, image, *args,
        ], env)
        return
    if os.getenv("LUCKYLILLIA_DATABASE_DIR", "").strip():
        raise ValueError("LUCKYLILLIA_DATABASE_DIR 仅适用于容器桥接，不能直接切回旧数据库。")
    os.chdir(bridge)
    os.execve(node_path, [node_path, *args], env)


def print_json(value) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
