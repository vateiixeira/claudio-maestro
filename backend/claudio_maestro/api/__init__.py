"""REST routes."""

from fastapi import APIRouter

from claudio_maestro.api import (
    activity,
    agentd,
    app_state,
    artifacts,
    automations,
    bot_home,
    bot_items,
    bot_routines,
    bots,
    claude_cli,
    claude_profile,
    codex_cli,
    deliveries,
    digest,
    editor,
    fs,
    git,
    gitcompare,
    gitops,
    groups,
    health,
    labels,
    markdown,
    orchestration,
    plans,
    projects,
    sessions,
    suggestions,
    terminal,
    updates,
    usage,
    ws,
)

router = APIRouter()
router.include_router(health.router)
router.include_router(projects.router)
router.include_router(fs.router)
router.include_router(sessions.router)
router.include_router(plans.router)
router.include_router(markdown.router)
router.include_router(artifacts.router)
router.include_router(digest.router)
router.include_router(deliveries.router)
router.include_router(groups.router)
router.include_router(labels.router)
router.include_router(activity.router)
router.include_router(orchestration.router)
router.include_router(automations.router)
router.include_router(bots.router)
router.include_router(bot_items.router)
router.include_router(bot_routines.router)
router.include_router(bot_home.router)
router.include_router(app_state.router)
router.include_router(git.router)
router.include_router(gitcompare.router)
router.include_router(gitops.router)
router.include_router(editor.router)
router.include_router(suggestions.router)
router.include_router(updates.router)
router.include_router(claude_cli.router)
router.include_router(claude_profile.router)
router.include_router(codex_cli.router)
router.include_router(agentd.router)
router.include_router(usage.router)
router.include_router(terminal.router)
router.include_router(ws.router)
