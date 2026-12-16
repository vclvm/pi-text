"""mlhs: the command line.

  mlhs                      the interactive mode, in the project of the current folder
  mlhs ask "question"       one question, the answer on stdout (progress on stderr)
  mlhs where                which project and notes folder mlhs would use, and the model
  mlhs init                      the settings by questions (again: the same questions, Enter keeps)
  mlhs config show|path          what mlhs uses (tokens masked); the file's path
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from . import context
from .access import Areas
from .agent import Agent
from .config import Config, ConfigError, load
from .model import Model, ModelError, quiet_logging
from .tools import Context, Registry, fs, git, notes
from .workspace.layout import task_dir, task_id
from .workspace.project import ProjectError, notes_for, project_root


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mlhs", description="A read-only agent for investigations, designs, "
                                "reviews and documentation. Writes only into the project's notes folder.")
    p.add_argument("--config", help="config file (default ~/.mlhs/config.yaml, or MLHS_CONFIG)")
    p.add_argument("--model", help="model id from model.list")
    p.add_argument("--project", help="the project folder (default: the current folder's repository)")
    p.add_argument("--notes", help="the project's notes folder (default: from workspace.notes)")
    p.add_argument("-c", "--continue", dest="resume", action="store_true",
                   help="continue the project's last conversation (/resume picks another)")
    sub = p.add_subparsers(dest="command")
    ask = sub.add_parser("ask", help="one question, the answer on stdout")
    ask.add_argument("prompt", nargs="+")
    sub.add_parser("where", help="show the project, its notes folder and the model")
    ini = sub.add_parser("init", help="the settings by questions: router, models, folders, Jira, Confluence")
    ini.add_argument("--no-check", action="store_true", help="don't try the router, Jira and Confluence")
    conf = sub.add_parser("config", help="the config file and the tokens")
    csub = conf.add_subparsers(dest="action")
    csub.add_parser("show", help="what mlhs uses (tokens masked)")
    csub.add_parser("path", help="the config file's path")
    box = sub.add_parser("sandbox", help="Seatbelt on macOS: test it here, or show the profile")
    box.add_argument("action", choices=["test", "show"])
    return p


def resolve_areas(cfg: Config, project: str | None, notes_dir: str | None) -> Areas:
    projects = os.path.expanduser(cfg.projects_root)
    root = os.path.realpath(project) if project else project_root(os.getcwd(), projects)
    notes_path = notes_dir or notes_for(root, cfg.notes_root, projects)
    # The tokens live in these: unreadable even if a project folder happens to contain them
    deny = (str(cfg.home), str(cfg.path) if cfg.path else "")
    return Areas.create(root, os.path.expanduser(notes_path), tuple(d for d in deny if d))


def services(cfg: Config) -> tuple[list, dict, list[str]]:
    """Jira and Confluence tools, when configured: (tools, context extras, names for the prompt)."""
    import httpx

    from .network import client_options
    from .services.jira import Jira
    from .services.rest import Rest
    from .tools.atlassian import confluence_tools, jira_tools
    found, extra, names = [], {}, []
    web_on = cfg.web.get("enabled", True) is not False
    if not (cfg.jira_url or cfg.confluence_url or web_on):
        return found, extra, names
    client = httpx.Client(**client_options(cfg, sync=True))
    extra["http"] = client
    if cfg.jira_url:
        jira = Jira(Rest("Jira", cfg.jira_url, cfg.jira_token, client))
        found += jira_tools(jira)
        extra["jira_projects"] = jira.projects
        names.append("Jira")
    if cfg.confluence_url:
        found += confluence_tools(Rest("Confluence", cfg.confluence_url, cfg.confluence_token, client))
        names.append("Confluence")
    if web_on:
        from urllib.parse import urlsplit

        from .services import web as w
        from .tools.web import Web
        searxng = str(cfg.web.get("searxng") or "")
        internal = [urlsplit(u).hostname for u in (cfg.jira_url, cfg.confluence_url) if u]
        fetcher = w.Fetcher(client, deny=[*map(str, cfg.web.get("deny") or []), *cfg.no_proxy, *internal, "localhost"],
                            allow_private=[urlsplit(searxng).hostname] if searxng else [],
                            proxied=w.proxied(cfg.proxy))
        web = Web(fetcher, [str(h) for h in cfg.web.get("trusted_hosts") or []], str(cfg.home / "web-hosts.txt"),
                  int(cfg.web.get("max_chars") or 20_000), searxng)
        found += web.tools()
        extra["web"] = web
        names.append("the web")
    return found, extra, names


def build_agent(cfg: Config, areas: Areas, model_id: str | None) -> Agent:
    info = cfg.model(model_id or "")
    model = Model(cfg)
    extra_tools, extra, names = services(cfg)
    from . import skills
    from .tools import case
    from .workspace.layout import sources_dir

    def find_skills():
        return skills.discover(os.path.join(sources_dir(areas.notes), "skills"), str(cfg.home / "skills"))
    registry = Registry(fs.tools() + git.tools() + notes.tools() + case.tools() + [skills.tool(find_skills)]
                        + extra_tools)
    ctx = Context(areas=areas, task_dir=os.path.relpath(task_dir(areas.notes, task_id(areas.notes)), areas.notes),
                  extra=extra)
    from .focus import Focus
    from .ui.approve import refuse
    ctx.extra.setdefault("approve", refuse)            # the REPL puts one that asks
    focus = Focus(areas.notes, cfg.budget, cfg.checkpoint, project=areas.project, verify=cfg.verify,
                  critic=cfg.critic, jira=bool(cfg.jira_url))
    ctx.extra["focus"] = focus
    agent = Agent(model=model, tools=registry, ctx=ctx,
                 system=lambda: context.system_prompt(areas, names, skills.prompt_section(find_skills())),
                 model_id=info.id, max_tokens=info.max_tokens, window=info.context_window, focus=focus)
    # What the user wrote (not tool results, not the harness's notes): URLs in it pass web_fetch unasked
    ctx.extra["user_texts"] = lambda: [m["content"] for m in agent.messages if m.get("role") == "user"
                                       and isinstance(m.get("content"), str) and not m["content"].startswith("[mlhs")]
    return agent


async def _close(agent: Agent) -> None:
    await agent.model.close()
    http = agent.ctx.extra.get("http")
    if http is not None:
        http.close()


def _stderr_events(kind: str, data) -> None:
    if kind == "tool_start":
        print(f"→ {data['summary']}", file=sys.stderr, flush=True)


async def _ask(agent: Agent, prompt: str, cfg: Config) -> int:
    from .commands import load_commands, split
    cmd = split(prompt)
    if cmd:
        commands = load_commands(cfg.home / "commands")
        if cmd[0] not in commands:
            print(f"mlhs: no command /{cmd[0]}; the commands: {', '.join('/' + c for c in commands)}", file=sys.stderr)
            return 2
        prompt = commands[cmd[0]].expand(cmd[1])
    try:
        answer = await agent.run(prompt, _stderr_events)
    except ModelError as e:
        print(f"mlhs: model error: {e}", file=sys.stderr)
        return 1
    finally:
        await _close(agent)
    print(answer)
    return 0


async def _repl(agent: Agent, cfg: Config, resume: bool = False) -> int:
    from rich.console import Console

    from . import sessions
    from .commands import load_commands
    from .ui.approve import Approver
    from .ui.repl import Repl
    banner = (f"[bold]mlhs[/bold] · {agent.model_id}\n[note]project {agent.ctx.areas.project}\n"
              f"notes   {agent.ctx.areas.notes}\n/help for commands[/note]")
    try:
        from .ui.theme import CODE, background, theme
        bg = background(cfg.ui_background)
        console = Console(highlight=False, theme=theme(bg))
        approver = Approver(asyncio.get_running_loop(), console)
        agent.ctx.extra["approve"] = approver
        if agent.focus is not None:
            agent.focus.ask = approver.ask
        repl = Repl(agent, load_commands(cfg.home / "commands"), console=console, models=cfg.models,
                    code_theme=CODE[bg])
        listed = sessions.listing(agent.ctx.areas.notes, 1) if resume else []
        await repl.run(str(cfg.home / "history"), banner, listed[0].path if listed else None)
        if resume and not listed:
            console.print("[note]no earlier conversation of this project[/note]")
    finally:
        await _close(agent)
    return 0


def _init(args) -> int:
    from .config import config_path
    from .setup import run, terminal_ask
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("mlhs init asks questions: run it in a terminal", file=sys.stderr)
        return 2
    try:
        run(config_path(args.config), terminal_ask, print, check=not args.no_check)
    except ConfigError as e:
        print(f"mlhs: {e}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("\nmlhs init: stopped; the config is as it was. `mlhs init` continues from this question.",
              file=sys.stderr)
        return 1
    return 0


def _config(args) -> int:
    from .config import config_path, describe
    try:
        if args.action == "path":
            print(config_path(args.config))
        else:
            print(describe(load(args.config)))
    except ConfigError as e:
        print(f"mlhs: {e}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "config":
        return _config(args)
    if args.command == "init":
        return _init(args)
    try:
        cfg = load(args.config)
        areas = resolve_areas(cfg, args.project, args.notes)
        from . import sandbox
        if args.command == "where":
            use, note = sandbox.wanted(cfg.sandbox, cfg.home)
            print(f"project  {areas.project}\nnotes    {areas.notes}\nmodel    {cfg.model(args.model or '').id}"
                  f"\nrouter   {cfg.url or '(not set: model.url)'}"
                  f"\nsandbox  {'Seatbelt' if use else 'none'} ({cfg.sandbox}){'; ' + note if note else ''}")
            return 0
        if args.command == "sandbox":
            config_file = cfg.path or cfg.home / "config.yaml"
            if args.action == "show":
                print(sandbox.profile(areas.notes, str(cfg.home), str(config_file), areas.project,
                                      extra_reads=sandbox.reads_for(cfg.sandbox_reads, cfg.ca_certs)), end="")
                return 0
            ok, rows = sandbox.test(areas.notes, cfg.home, config_file, areas.project, cfg.url, cfg.proxy,
                                    sandbox.reads_for(cfg.sandbox_reads, cfg.ca_certs), cfg.ca_certs)
            print("\n".join(rows))
            print("Seatbelt works here: `sandbox: auto` uses it from now on" if ok else
                  "Seatbelt doesn't behave as expected here: mlhs runs without it (sandbox: off to stop asking)")
            return 0 if ok else 1
        if not sandbox.inside():
            use, note = sandbox.wanted(cfg.sandbox, cfg.home)
            if use:
                sandbox.enter(areas.notes, cfg.home, cfg.path or cfg.home / "config.yaml", sys.argv[1:],
                              areas.project, sandbox.reads_for(cfg.sandbox_reads, cfg.ca_certs))
            if note:
                print(f"mlhs: {note}", file=sys.stderr)
        quiet_logging(cfg.home / "logs" / "mlhs.log")
        agent = build_agent(cfg, areas, args.model)
    except (ConfigError, ProjectError, ModelError, ValueError) as e:
        print(f"mlhs: {e}", file=sys.stderr)
        return 2
    if args.command == "ask":
        return asyncio.run(_ask(agent, " ".join(args.prompt), cfg))
    return asyncio.run(_repl(agent, cfg, args.resume))


if __name__ == "__main__":
    sys.exit(main())
