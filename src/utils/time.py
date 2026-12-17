"""
src/utils/time.py

`datetime.utcnow()` está obsoleto no Python 3.12+. Este helper devolve o mesmo
valor (UTC, *naive*, como o banco e o restante do projeto já esperam), mas sem
gerar DeprecationWarning.
"""
from datetime import datetime, timezone


def utcnow() -> datetime:
    """Agora em UTC, sem tzinfo (compatível com as colunas DateTime existentes)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
