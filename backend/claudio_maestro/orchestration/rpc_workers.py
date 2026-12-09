"""The worker commands of the runtime socket: `worker-start`, `-show`, `-read`, `-list`, `-stop`,
`-abandon`, `-release` and `-keep-open`. The work is in `workers.WorkerService`."""

from typing import Any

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
