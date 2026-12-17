"""
src/data_processing/serialization.py

Conversão segura de DataFrames para estruturas JSON-serializáveis.
`DataFrame.to_dict()` mantém `NaN`/`NaT`, que o JSON padrão (e o FastAPI)
não aceitam; aqui eles viram `None`.
"""
from typing import Dict, List

import numpy as np
import pandas as pd


def df_to_records(df: pd.DataFrame) -> List[Dict]:
    """Lista de dicts com NaN/NaT/inf -> None e tipos numpy -> tipos nativos."""
    if df is None or df.empty:
        return []
    out: List[Dict] = []
    for rec in df.to_dict(orient="records"):
        clean: Dict = {}
        for key, value in rec.items():
            if isinstance(value, (np.floating, float)):
                value = None if (np.isnan(value) or np.isinf(value)) else float(value)
            elif isinstance(value, np.integer):
                value = int(value)
            elif isinstance(value, np.bool_):
                value = bool(value)
            elif isinstance(value, pd.Timestamp):
                value = None if pd.isna(value) else value.isoformat()
            elif value is pd.NaT:
                value = None
            clean[key] = value
        out.append(clean)
    return out


def csv_safe(value):
    """Evita injeção de fórmula ao abrir CSV no Excel/Sheets: células de texto que
    começam com = + - @ (ou tab/CR) recebem um apóstrofo na frente."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def df_to_safe_csv(df: pd.DataFrame) -> bytes:
    """CSV para o público brasileiro (`;` e vírgula decimal, UTF-8 com BOM p/ Excel)."""
    # Qualquer coluna não numérica (object, `string`, `str` do pandas 3, category...).
    # Checar `dtype == object` deixaria texto de dtype `str` sem proteção.
    safe = df.apply(
        lambda col: col if pd.api.types.is_numeric_dtype(col) or pd.api.types.is_bool_dtype(col)
        else col.map(csv_safe)
    )
    return safe.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
