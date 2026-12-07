"""What a session process knows about the app that runs it: its identity in the environment.

The socket and the `maestro` command live in the data folder; each process the app starts
for a session gets a token that names the session (see `identity`).
"""

SOCKET_FILENAME = "runtime.sock"
BIN_DIRNAME = "bin"
ENV_SESSION_ID = "MAESTRO_SESSION_ID"
ENV_SESSION_TOKEN = "MAESTRO_SESSION_TOKEN"
ENV_RUNTIME_SOCKET = "MAESTRO_RUNTIME_SOCKET"
