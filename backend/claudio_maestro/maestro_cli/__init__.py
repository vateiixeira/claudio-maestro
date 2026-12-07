"""The `maestro` command: a small client of the runtime socket.

It starts fast on purpose: nothing from the app (FastAPI, the database) is imported here.
`<data>/bin/maestro` runs `python -I -m claudio_maestro.maestro_cli`.
"""
