"""
src/data_ingestion/file_import.py

Importa anúncios **reais** de um arquivo CSV/TSV/JSON (exportado de um portal,
de uma planilha sua, de um serviço de dados ou de um scraper externo). É o
caminho mais confiável para sair do modo demo, já que o scraping ao vivo
depende do HTML de cada site.

Aceita nomes de coluna em português ou inglês (ver `COLUMN_ALIASES`) e valores
em formato brasileiro ("R$ 1.250.000,00", "85 m²", "3 quartos").

Mínimo para um registro ser aceito: **preço e área** válidos (> 0). Registros
sem isso são descartados e contados em `ImportReport.dropped`.

O `source_id` é estável entre importações: usa a coluna de id/código quando há;
senão a URL; senão um hash de (endereço, área, quartos, bairro). **Nunca** inclui
o preço, para que uma redução de preço seja vista como mudança do mesmo anúncio e
não como um anúncio novo.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Union

import numpy as np
import pandas as pd

from src.logging_setup import logger
from src.utils.time import utcnow

COLUMN_ALIASES: Dict[str, List[str]] = {
    "source_id": ["source_id", "id", "codigo", "cod", "ref", "referencia", "listing_id", "anuncio_id"],
    "price": ["price", "preco", "valor", "preco_venda", "valor_venda", "preco_r$"],
    "area": ["area", "area_m2", "area_util", "area_total", "m2", "metragem", "tamanho"],
    "rooms": ["rooms", "quartos", "dormitorios", "dorms", "qtd_quartos", "bedrooms"],
    "bathrooms": ["bathrooms", "banheiros", "banhos", "wc", "qtd_banheiros"],
    "address": ["address", "endereco", "logradouro", "rua", "titulo", "title"],
    "neighborhood": ["neighborhood", "bairro", "distrito", "regiao"],
    "city": ["city", "cidade", "municipio"],
    "state": ["state", "estado", "uf"],
    "url": ["url", "link", "href", "anuncio_url"],
    "latitude": ["latitude", "lat"],
    "longitude": ["longitude", "lng", "lon", "long"],
}

SUPPORTED_SUFFIXES = {".csv", ".tsv", ".txt", ".json", ".jsonl"}


@dataclass
class ImportReport:
    path: str = ""
    rows_read: int = 0
    rows_kept: int = 0
    dropped: Dict[str, int] = field(default_factory=dict)
    unmapped_columns: List[str] = field(default_factory=list)
    mapped_columns: Dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        dropped = sum(self.dropped.values())
        return (
            f"{self.rows_kept}/{self.rows_read} registros aceitos de {self.path}"
            + (f" ({dropped} descartados: {self.dropped})" if dropped else "")
        )


def _norm(name: str) -> str:
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9$]+", "_", text.lower()).strip("_")


def parse_brl_number(value) -> float:
    """'R$ 1.250.000,50' -> 1250000.5 ; '85 m²' -> 85 ; '85,5' -> 85.5 ; NaN se inválido."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return np.nan
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    text = re.sub(r"[^\d,.\-]", "", str(value))
    if not text or text in {"-", ".", ","}:
        return np.nan
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".")  # 1.250.000,50
    elif "," in text:
        text = text.replace(",", ".")  # 85,5
    elif text.count(".") > 1 or re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        text = text.replace(".", "")  # 1.250.000  (milhar, sem decimais)
    try:
        return float(text)
    except ValueError:
        return np.nan


def _first_int(value) -> float:
    n = parse_brl_number(value)
    return float(int(n)) if pd.notna(n) else np.nan


def _read_any(path: Path) -> pd.DataFrame:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise ValueError(f"Formato '{suffix}' não suportado. Use: {sorted(SUPPORTED_SUFFIXES)}")
    if suffix == ".jsonl":
        return pd.read_json(path, lines=True)
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):  # {"listings": [...]} ou {"results": [...]}
            data = next((v for v in data.values() if isinstance(v, list)), [data])
        return pd.json_normalize(data)
    # CSV/TSV: detecta o separador (vírgula, ponto e vírgula ou tab)
    return pd.read_csv(path, sep=None, engine="python", encoding="utf-8-sig", dtype=str)


def _map_columns(df: pd.DataFrame) -> (pd.DataFrame, Dict[str, str], List[str]):
    normalized = {_norm(c): c for c in df.columns}
    mapped: Dict[str, str] = {}
    out = pd.DataFrame(index=df.index)
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                out[canonical] = df[normalized[alias]]
                mapped[canonical] = normalized[alias]
                break
    unmapped = [c for c in df.columns if c not in mapped.values()]
    return out, mapped, unmapped


def _stable_id(row: pd.Series) -> str:
    base = "|".join(
        _norm(row.get(k, "")) for k in ("address", "neighborhood", "city", "area", "rooms")
    )
    return hashlib.sha1(base.encode()).hexdigest()[:16]


def load_listings_file(
    path: Union[str, Path], default_city: Optional[str] = None, source_name: str = "file"
) -> (pd.DataFrame, ImportReport):
    """Lê e normaliza um arquivo de anúncios. Retorna (DataFrame, relatório)."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {path}")

    raw = _read_any(path)
    report = ImportReport(path=str(path), rows_read=len(raw))
    df, report.mapped_columns, report.unmapped_columns = _map_columns(raw)

    for required in ("price", "area"):
        if required not in df.columns:
            raise ValueError(
                f"Coluna obrigatória '{required}' não encontrada. "
                f"Colunas lidas: {list(raw.columns)}. Aliases aceitos: {COLUMN_ALIASES[required]}"
            )

    df["price"] = df["price"].map(parse_brl_number)
    df["area"] = df["area"].map(parse_brl_number)
    for col in ("rooms", "bathrooms"):
        df[col] = df[col].map(_first_int) if col in df.columns else np.nan
    for col in ("latitude", "longitude"):
        if col in df.columns:
            df[col] = df[col].map(parse_brl_number)

    for col in ("address", "neighborhood", "city", "state", "url", "source_id"):
        if col not in df.columns:
            df[col] = None
        df[col] = df[col].astype("object").where(df[col].notna(), None)
        df[col] = df[col].map(lambda v: str(v).strip() if v is not None and str(v).strip() else None)

    # `state` é a sigla (2 letras); valores longos ("São Paulo") viram vazio
    df["state"] = df["state"].map(lambda v: v.upper() if v and len(v) == 2 else None)

    if default_city:
        df["city"] = df["city"].fillna(default_city)

    invalid = ~((df["price"] > 0) & (df["area"] > 0))
    if invalid.any():
        report.dropped["preço ou área inválidos"] = int(invalid.sum())
        df = df[~invalid]

    # Duplicados exatos no arquivo (mesmo anúncio repetido)
    df["source_id"] = df["source_id"].fillna(df["url"])
    missing_id = df["source_id"].isna()
    if missing_id.any():
        df.loc[missing_id, "source_id"] = df[missing_id].apply(_stable_id, axis=1)
    dup = df.duplicated(subset=["source_id"], keep="last")
    if dup.any():
        report.dropped["duplicados no arquivo"] = int(dup.sum())
        df = df[~dup]

    df["source"] = source_name
    df["scraped_at"] = utcnow()
    df = df.reset_index(drop=True)
    report.rows_kept = len(df)
    logger.info(report.summary())
    return df, report
