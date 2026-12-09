"""The worker commands of the runtime socket: `worker-start`, `-show`, `-read`, `-list`, `-stop`,
`-abandon`, `-release` and `-keep-open`, and the answer to a permission request (`deny`,
`approve`). The work is in `workers.WorkerService` and `approvals.ApprovalService`."""

from typing import Any

from claudio_maestro.orchestration import params as arguments
from claudio_maestro.orchestration.rpc import method, service_of, session_id_of


@method("workerStart")
async def worker_start(context: Any, params: dict[str, Any]) -> dict:
    return await service_of(context).workers.start(session_id_of(context), params)


@method("workerShow")
async def worker_show(context: Any, params: dict[str, Any]) -> dict:
    return await service_of(context).workers.show(session_id_of(context), params)


@method("workerRead")
async def worker_read(context: Any, params: dict[str, Any]) -> dict:
    return await service_of(context).workers.read(session_id_of(context), params)


@method("workerList")
async def worker_list(context: Any, params: dict[str, Any]) -> dict:
    return await service_of(context).workers.list_workers(session_id_of(context), params)


@method("workerStop")
async def worker_stop(context: Any, params: dict[str, Any]) -> dict:
    return await service_of(context).workers.stop(session_id_of(context), params)


@method("workerAbandon")
async def worker_abandon(context: Any, params: dict[str, Any]) -> dict:
    return await service_of(context).workers.abandon(session_id_of(context), params)


@method("workerRelease")
async def worker_release(context: Any, params: dict[str, Any]) -> dict:
    return await service_of(context).workers.release(session_id_of(context), params)


@method("workerKeepOpen")
async def worker_keep_open(context: Any, params: dict[str, Any]) -> dict:
    return await service_of(context).workers.keep_open(session_id_of(context), params)


@method("approvalAnswer")
async def approval_answer(context: Any, params: dict[str, Any]) -> dict:
    """`deny` and `approve`: a coordinator answers a worker's permission request. A person never
    answers through the socket; they answer in the Maestro."""
    dispatch = arguments.required_text(params, "dispatch", "--dispatch")
    prompt = arguments.required_text(params, "prompt", "--prompt")
    decision = arguments.choice(
        params, "decision", ("allow", "deny"), "--decision precisa ser allow ou deny."
    )
    if decision is None:
        raise arguments.invalid("--decision precisa ser allow ou deny.")
    return await service_of(context).approvals.answer(
        approval_id=prompt, dispatch_id=dispatch, decision=decision,  # type: ignore[arg-type]
        reason=arguments.text(params, "reason"), by="coordinator",
        caller_session_id=session_id_of(context),
    )
