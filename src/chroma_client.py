"""
chroma_client.py

Singleton ChromaDB client. Two modes:

  - **Embedded** (default): an in-process ``PersistentClient`` writing to a local
    folder (``data/chroma``). No server, no Docker — the right fit for a local
    single-user install.
  - **Server**: an ``HttpClient`` to a standalone ChromaDB, used only when
    ``CHROMADB_HOST`` is set (e.g. the docker-compose deployment, where the
    odysseus container points at the ``chromadb`` service).

Switching on the presence of ``CHROMADB_HOST`` keeps the docker path working
unchanged while making the no-Docker embedded store the default for native runs.
"""

import os
import socket
import logging

logger = logging.getLogger(__name__)

# Where the embedded store persists when no external server is configured.
_DEFAULT_EMBEDDED_PATH = os.path.join("data", "chroma")

_client = None

# A short connect probe so an unreachable ChromaDB fails fast instead of
# blocking on the OS connection timeout (~30-60s, WinError 10060 on Windows),
# which otherwise stalls app startup. Tunable via CHROMADB_CONNECT_TIMEOUT.
_CONNECT_TIMEOUT = float(os.getenv("CHROMADB_CONNECT_TIMEOUT", "2.0"))


def _port_open(host: str, port: int, timeout: float = None) -> bool:
    """Return True if a TCP connection to host:port succeeds within timeout."""
    try:
        with socket.create_connection((host, port), timeout=timeout or _CONNECT_TIMEOUT):
            return True
    except OSError:
        return False


def get_chroma_client():
    """Get or create the singleton ChromaDB client (embedded unless a server is set).

    Raises RuntimeError with a clear install hint if the `chromadb` package
    is not installed — it's an optional dependency (RAG + memory vectors).
    """
    global _client
    if _client is not None:
        return _client

    try:
        import chromadb
    except ImportError as e:
        raise RuntimeError(
            "ChromaDB integration is not installed. Install the optional "
            "dependency with: pip install chromadb"
        ) from e

    host = os.getenv("CHROMADB_HOST")

    # Server mode — only when an external host is explicitly configured.
    if host:
        port = int(os.getenv("CHROMADB_PORT", "8100"))
        if not _port_open(host, port):
            raise RuntimeError(
                f"ChromaDB is not reachable at {host}:{port}. Start the ChromaDB "
                f"service (e.g. `docker compose up chromadb`) or unset CHROMADB_HOST "
                f"to use the embedded store."
            )
        client = chromadb.HttpClient(host=host, port=port)
        client.heartbeat()  # don't cache a not-yet-healthy client
        _client = client
        logger.info(f"ChromaDB connected (server): {host}:{port}")
        return _client

    # Embedded mode (default) — in-process persistent store, no server/Docker.
    path = os.getenv("CHROMADB_PATH", _DEFAULT_EMBEDDED_PATH)
    os.makedirs(path, exist_ok=True)
    try:
        client = chromadb.PersistentClient(path=path)
    except Exception as e:
        # The http-only `chromadb-client` package can't run embedded; guide the fix.
        raise RuntimeError(
            f"Embedded ChromaDB failed to start ({e}). Ensure the full `chromadb` "
            f"package is installed (not `chromadb-client`): pip install chromadb"
        ) from e
    client.heartbeat()
    _client = client
    logger.info(f"ChromaDB embedded (persistent) at {os.path.abspath(path)}")
    return _client


def reset_client():
    """Reset the singleton (e.g. after config change)."""
    global _client
    _client = None
