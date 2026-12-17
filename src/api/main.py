"""
src/api/main.py

API REST do Real Estate Monitor, construída com FastAPI. Expõe os mesmos
dados e análises do dashboard Streamlit para consumo programático
(integrações, apps externos, automações).

Rodar com:
    python main.py api
    # ou diretamente:
    uvicorn src.api.main:app --reload --port 8000

Docs interativas automáticas em /docs (Swagger) e /redoc.
"""
from datetime import datetime
from typing import Literal, Optional

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field

from config.settings import settings, validate_security
from src.alerts.notifier import Notifier
from src.auth.security import create_access_token, decode_access_token
from src.data_ingestion.demo_data import VALID_CITIES
from src.data_processing.analytics import RealEstateAnalytics
from src.data_processing.cleaner import DataCleaner
from src.data_processing.investment import InvestmentAnalyzer
from src.data_processing.ml_models import PricePredictionModel
from src.data_processing.opportunities import OpportunityFinder
from src.data_processing.serialization import df_to_records, df_to_safe_csv
from src.data_processing.tracking import market_velocity, neighborhood_velocity, recent_changes
from src.data_storage.database import DatabaseManager
from src.logging_setup import logger
from src.orchestration.pipeline import run_pipeline
from src.utils.time import utcnow

app = FastAPI(
    title="Real Estate Monitor API",
    description="API para consulta de anúncios, estatísticas, previsão de preços "
    "e análise de investimento imobiliário.",
    version="2.0.0",
)

# Em APP_ENV=production, recusa iniciar com a SECRET_KEY padrão; nos demais
# ambientes apenas avisa no log.
for _problem in validate_security():
    logger.warning(f"Configuração insegura: {_problem}")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)


def require_pipeline_api_key(x_api_key: Optional[str] = Header(None)) -> None:
    """Protege endpoints que disparam trabalho pesado (scraping/ML síncronos).

    Só exige o header `X-API-Key` se `PIPELINE_API_KEY` estiver configurada
    no ambiente; caso contrário mantém o endpoint aberto (comportamento
    padrão, adequado para demo/estudo local).
    """
    if settings.PIPELINE_API_KEY and x_api_key != settings.PIPELINE_API_KEY:
        raise HTTPException(status_code=401, detail="X-API-Key inválida ou ausente.")

_cleaner = DataCleaner()
_analytics = RealEstateAnalytics()
_investment = InvestmentAnalyzer()

# -------------------- Autenticação --------------------
_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> dict:
    """Exige um JWT válido (`Authorization: Bearer <token>`) e retorna o usuário."""
    if credentials is None:
        raise HTTPException(status_code=401, detail="Não autenticado.")
    payload = decode_access_token(credentials.credentials)
    if not payload or "sub" not in payload:
        raise HTTPException(status_code=401, detail="Token inválido ou expirado.")

    db = DatabaseManager()
    user = db.get_user_by_id(int(payload["sub"]))
    if not user or not user.get("is_active", True):
        raise HTTPException(status_code=401, detail="Usuário inválido ou inativo.")
    return user


def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> Optional[dict]:
    """Como `get_current_user`, mas retorna `None` em vez de erro se não autenticado.

    Usado em endpoints que funcionam tanto para visitantes quanto para
    usuários logados (ex: `/alerts`, que mistura alertas globais e pessoais).
    """
    if credentials is None:
        return None
    payload = decode_access_token(credentials.credentials)
    if not payload or "sub" not in payload:
        return None
    db = DatabaseManager()
    return db.get_user_by_id(int(payload["sub"]))


def _get_clean_df(city: Optional[str] = None) -> pd.DataFrame:
    db = DatabaseManager()
    df = db.get_listings(city=city)
    if df.empty:
        return df
    return _cleaner.clean_listings(df)


_scored_cache: dict = {}


def _scored_market(df: pd.DataFrame) -> pd.DataFrame:
    """Pontua o mercado inteiro (treina um modelo); guarda só o resultado mais
    recente, indexado por uma impressão digital dos dados, para não retreinar
    a cada requisição."""
    key = (len(df), round(float(df["price"].sum())))
    if key not in _scored_cache:
        _scored_cache.clear()
        _scored_cache[key] = OpportunityFinder().score_all(df)
    return _scored_cache[key]


# -------------------- Schemas --------------------
class PredictionRequest(BaseModel):
    area: float = Field(..., gt=0, description="Área em m²")
    rooms: int = Field(..., ge=0, description="Número de quartos")
    bathrooms: int = Field(1, ge=0, description="Número de banheiros")
    city: str = Field(..., description="Cidade (nome de exibição, ex: 'São Paulo')")
    neighborhood: str = Field(..., description="Bairro")


class InvestmentRequest(BaseModel):
    price: float = Field(..., gt=0)
    city: str
    area: Optional[float] = Field(None, gt=0)


class PipelineRunRequest(BaseModel):
    city: str = "sao-paulo"
    # "file" não é exposto na API de propósito: aceitaria um caminho de arquivo
    # do servidor vindo do cliente. Importe arquivos pelo CLI (`main.py import`).
    source: Literal["demo", "live"] = "demo"
    n_listings: int = Field(300, gt=0, le=5000)


class UserRegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, description="Mínimo de 8 caracteres")
    full_name: Optional[str] = None


class UserLoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class FavoriteRequest(BaseModel):
    source: Optional[str] = None
    source_id: Optional[str] = None
    price: Optional[float] = None
    area: Optional[float] = None
    rooms: Optional[int] = None
    bathrooms: Optional[int] = None
    address: Optional[str] = None
    city: Optional[str] = None
    neighborhood: Optional[str] = None
    url: str
    note: Optional[str] = None


class SavedSearchRequest(BaseModel):
    name: str
    city: Optional[str] = None
    neighborhood: Optional[str] = None
    min_price: Optional[float] = Field(None, ge=0)
    max_price: Optional[float] = Field(None, ge=0)
    min_area: Optional[float] = Field(None, ge=0)
    max_area: Optional[float] = Field(None, ge=0)
    min_rooms: Optional[int] = Field(None, ge=0)


# -------------------- Endpoints --------------------
@app.get("/", tags=["meta"])
def root():
    return {
        "name": "Real Estate Monitor API",
        "docs": "/docs",
        "endpoints": [
            "/health", "/listings", "/stats", "/cities", "/predict", "/investment",
            "/investment/opportunities", "/opportunities", "/opportunities/export.csv",
            "/monitor/recent", "/market/velocity", "/listings/price-history",
            "/alerts", "/history/{city}", "/pipeline/run", "/notifications/test",
            "/auth/register", "/auth/login", "/auth/me",
            "/favorites", "/saved-searches",
        ],
    }


@app.get("/health", tags=["meta"])
def health():
    """Health check simples: confirma que a API sobe e consegue falar com o banco."""
    try:
        DatabaseManager()
        db_ok = True
    except Exception as exc:  # noqa: BLE001
        logger.error(f"Health check: falha ao conectar ao banco: {exc}")
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "unreachable",
        "timestamp": utcnow().isoformat(),
    }


@app.get("/cities", tags=["meta"])
def cities():
    return {"cities": VALID_CITIES}


# -------------------- Autenticação --------------------
@app.post("/auth/register", tags=["auth"], response_model=TokenResponse, status_code=201)
def register(req: UserRegisterRequest):
    db = DatabaseManager()
    try:
        user = db.create_user(email=req.email, password=req.password, full_name=req.full_name)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    token = create_access_token(subject=str(user["id"]))
    return TokenResponse(access_token=token)


@app.post("/auth/login", tags=["auth"], response_model=TokenResponse)
def login(req: UserLoginRequest):
    db = DatabaseManager()
    user = db.authenticate_user(email=req.email, password=req.password)
    if not user:
        raise HTTPException(status_code=401, detail="E-mail ou senha inválidos.")
    token = create_access_token(subject=str(user["id"]))
    return TokenResponse(access_token=token)


@app.get("/auth/me", tags=["auth"])
def me(current_user: dict = Depends(get_current_user)):
    return current_user


@app.get("/listings", tags=["dados"])
def get_listings(
    city: Optional[str] = None,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
    limit: int = Query(100, le=2000),
):
    df = _get_clean_df(city=city)
    if df.empty:
        return {"count": 0, "listings": []}

    if min_price is not None:
        df = df[df["price"] >= min_price]
    if max_price is not None:
        df = df[df["price"] <= max_price]

    df = df.head(limit)
    return {"count": len(df), "listings": df_to_records(df)}


@app.get("/stats", tags=["dados"])
def get_stats(city: Optional[str] = None):
    df = _get_clean_df(city=city)
    if df.empty:
        raise HTTPException(status_code=404, detail="Sem dados. Rode o pipeline primeiro.")
    return _cleaner.calculate_market_metrics(df)


@app.get("/neighborhoods", tags=["dados"])
def get_neighborhood_stats(city: Optional[str] = None):
    df = _get_clean_df(city=city)
    if df.empty:
        raise HTTPException(status_code=404, detail="Sem dados. Rode o pipeline primeiro.")
    stats = _cleaner.calculate_neighborhood_stats(df)
    return df_to_records(stats.reset_index())


@app.post("/predict", tags=["ml"])
def predict_price(req: PredictionRequest):
    model = PricePredictionModel()
    if not model.load():
        raise HTTPException(
            status_code=503,
            detail="Modelo de previsão ainda não foi treinado. Rode o pipeline primeiro "
            "(python main.py scrape) ou POST /pipeline/run.",
        )
    try:
        return model.predict(
            area=req.area,
            rooms=req.rooms,
            bathrooms=req.bathrooms,
            city=req.city,
            neighborhood=req.neighborhood,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/investment", tags=["investimento"])
def investment_analysis(req: InvestmentRequest):
    df = _get_clean_df(city=req.city)
    market_price_per_m2 = float(df["price_per_m2"].mean()) if not df.empty else None
    try:
        result = _investment.analyze(
            price=req.price, city=req.city, area=req.area,
            market_price_per_m2=market_price_per_m2,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return result.__dict__


@app.get("/investment/opportunities", tags=["investimento"])
def investment_opportunities(city: Optional[str] = None, top_n: int = Query(10, le=50)):
    """Ranking por yield líquido. O aluguel é estimado sobre o *valor justo*
    do imóvel (modelo de preço), então imóveis da mesma cidade deixam de
    empatar. Para o ranking completo por desconto/score, use `/opportunities`."""
    df = _get_clean_df(city=city)
    if df.empty:
        raise HTTPException(status_code=404, detail="Sem dados. Rode o pipeline primeiro.")
    try:
        market = _get_clean_df()
        scored = _scored_market(market)[["source", "source_id", "fair_value"]]
        df = df.assign(source_id=df["source_id"].astype(str)).merge(
            scored.assign(source_id=scored["source_id"].astype(str)),
            on=["source", "source_id"], how="left",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Valor justo indisponível, usando ranking legado: {exc}")
    ranked = _investment.rank_best_opportunities(df, top_n=top_n)
    return df_to_records(ranked)


@app.get("/opportunities", tags=["investimento"])
def opportunities(
    city: Optional[str] = None,
    top_n: int = Query(10, ge=1, le=50),
    include_review: bool = Query(
        True, description="Inclui anúncios com desconto atípico (marcados needs_review)."
    ),
):
    """Anúncios abaixo do valor justo estimado, com score 0-100 e o motivo.

    Descontos muito grandes (>= 40%) vêm com `needs_review=true`: costumam ser
    erro de preço, anúncio desatualizado ou golpe, não pechincha.
    """
    df = _get_clean_df()
    if df.empty:
        raise HTTPException(status_code=404, detail="Sem dados. Rode o pipeline primeiro.")
    scored = _scored_market(df)
    ranked = scored[scored["discount_pct"] >= 5.0]
    if city:
        ranked = ranked[ranked["city"].str.contains(city, case=False, na=False)]
    if not include_review:
        ranked = ranked[~ranked["needs_review"]]
    return df_to_records(ranked.sort_values("score", ascending=False).head(top_n))


@app.get("/alerts", tags=["alertas"])
def get_alerts(
    unread_only: bool = False,
    limit: int = Query(50, le=500),
    current_user: Optional[dict] = Depends(get_optional_user),
):
    """Alertas de mercado. Sem autenticação, retorna só os alertas globais;
    autenticado, inclui também os alertas pessoais gerados pelas suas
    buscas salvas (veja `/saved-searches`)."""
    db = DatabaseManager()
    user_id = current_user["id"] if current_user else None
    df = db.get_alerts(unread_only=unread_only, limit=limit, user_id=user_id)
    return df_to_records(df)


@app.get("/history/{city}", tags=["historico"])
def get_history(city: str):
    db = DatabaseManager()
    df = db.get_snapshots(city=city)
    if df.empty:
        raise HTTPException(status_code=404, detail=f"Sem histórico para '{city}' ainda.")
    return df_to_records(df)


@app.post("/pipeline/run", tags=["pipeline"], dependencies=[Depends(require_pipeline_api_key)])
def trigger_pipeline(req: PipelineRunRequest):
    """Dispara uma execução síncrona do pipeline (coleta + limpeza + ML + alertas).

    Protegido por `X-API-Key` quando `PIPELINE_API_KEY` está definida no
    ambiente, já que roda scraping e treino de ML de forma síncrona e pode
    ser custoso/abusável se exposto publicamente sem controle.
    """
    try:
        result = run_pipeline(city=req.city, source=req.source, n_listings=req.n_listings)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"Erro ao rodar pipeline via API: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
    return {
        "scraped_count": result.get("scraped_count", 0),
        "saved_count": result.get("saved_count", 0),
        "alerts_generated": len(result.get("alerts", [])),
        "model": result.get("model", {}),
        "listing_events": result.get("listing_events", {}),
        "top_opportunities": result.get("opportunities", [])[:5],
        "source_used": result.get("source_used"),
        "tracking": result.get("tracking", {}),
        "velocity": result.get("velocity", {}),
        "notifications": result.get("notifications", {}),
    }


# -------------------- Monitoramento (histórico por anúncio) --------------------
@app.get("/monitor/recent", tags=["monitor"])
def monitor_recent(
    days: float = Query(7, gt=0, le=365, description="Janela, em dias"),
    city: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
):
    """Novos anúncios, anúncios que saíram do ar e reduções de preço na janela.

    "Novos" só aparece quando o monitoramento já existia antes da janela (senão a
    primeira coleta inteira seria listada como novidade).
    """
    track = DatabaseManager().get_tracking(city=city)
    if track.empty:
        raise HTTPException(status_code=404, detail="Sem histórico ainda. Rode o pipeline.")
    changes = recent_changes(track, days=days)
    return {
        "days": days,
        "counts": {k: int(len(v)) for k, v in changes.items()},
        **{k: df_to_records(v.head(limit)) for k, v in changes.items()},
    }


@app.get("/market/velocity", tags=["monitor"])
def get_market_velocity(city: Optional[str] = None, stale_days: float = Query(90, gt=0)):
    """Velocidade do mercado: dias no mercado, tempo até sair do ar, taxa de reduções.

    Os dias contam a partir do início do monitoramento, não da publicação real.
    """
    track = DatabaseManager().get_tracking()
    if track.empty:
        raise HTTPException(status_code=404, detail="Sem histórico ainda. Rode o pipeline.")
    scoped = track[track["city"].fillna("").str.contains(city, case=False, regex=False)] if city else track
    return {
        "summary": market_velocity(track, city=city, stale_days=stale_days),
        "neighborhoods": df_to_records(neighborhood_velocity(scoped).head(30)),
    }


@app.get("/listings/price-history", tags=["monitor"])
def listing_price_history(key: str = Query(..., description="Chave do anúncio (`source|source_id`)")):
    """Série de preço de um anúncio (um ponto por mudança)."""
    hist = DatabaseManager().get_price_history(key)
    if hist.empty:
        raise HTTPException(status_code=404, detail="Anúncio sem histórico.")
    return df_to_records(hist)


@app.get("/opportunities/export.csv", tags=["investimento"])
def export_opportunities(
    city: Optional[str] = None,
    min_score: float = Query(0, ge=0, le=100),
    include_review: bool = False,
    top_n: int = Query(200, ge=1, le=2000),
):
    """Oportunidades em CSV (abre direto no Excel). Por padrão exclui `needs_review`."""
    df = _get_clean_df()
    if df.empty:
        raise HTTPException(status_code=404, detail="Sem dados. Rode o pipeline primeiro.")
    ranked = _scored_market(df)
    ranked = ranked[(ranked["discount_pct"] >= 5.0) & (ranked["score"] >= min_score)]
    if city:
        ranked = ranked[ranked["city"].str.contains(city, case=False, na=False)]
    if not include_review:
        ranked = ranked[~ranked["needs_review"]]
    ranked = ranked.sort_values("score", ascending=False).head(top_n)
    return Response(
        content=df_to_safe_csv(ranked),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="oportunidades.csv"'},
    )


@app.post("/notifications/test", tags=["pipeline"], dependencies=[Depends(require_pipeline_api_key)])
def notifications_test():
    """Envia uma mensagem de teste pelos canais configurados (webhook/Telegram/e-mail)."""
    notifier = Notifier.from_settings()
    if not notifier.enabled:
        raise HTTPException(
            status_code=400,
            detail="Nenhum canal configurado (NOTIFY_WEBHOOK_URL, TELEGRAM_*, SMTP_*).",
        )
    return {"channels": notifier.channels, "results": notifier.send_text("✅ Teste do Real Estate Monitor.")}


# -------------------- Favoritos --------------------
@app.get("/favorites", tags=["favoritos"])
def list_favorites(current_user: dict = Depends(get_current_user)):
    db = DatabaseManager()
    df = db.get_favorites(user_id=current_user["id"])
    return df_to_records(df)


@app.post("/favorites", tags=["favoritos"], status_code=201)
def add_favorite(req: FavoriteRequest, current_user: dict = Depends(get_current_user)):
    db = DatabaseManager()
    result = db.add_favorite(user_id=current_user["id"], listing=req.model_dump(), note=req.note)
    return result


@app.delete("/favorites/{favorite_id}", tags=["favoritos"])
def remove_favorite(favorite_id: int, current_user: dict = Depends(get_current_user)):
    db = DatabaseManager()
    removed = db.remove_favorite(user_id=current_user["id"], favorite_id=favorite_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Favorito não encontrado.")
    return {"removed": True}


# -------------------- Buscas salvas (alertas pessoais) --------------------
@app.get("/saved-searches", tags=["buscas salvas"])
def list_saved_searches(current_user: dict = Depends(get_current_user)):
    db = DatabaseManager()
    df = db.get_saved_searches(user_id=current_user["id"])
    return df_to_records(df)


@app.post("/saved-searches", tags=["buscas salvas"], status_code=201)
def add_saved_search(req: SavedSearchRequest, current_user: dict = Depends(get_current_user)):
    db = DatabaseManager()
    result = db.add_saved_search(user_id=current_user["id"], **req.model_dump(exclude={"name"}), name=req.name)
    return result


@app.delete("/saved-searches/{search_id}", tags=["buscas salvas"])
def remove_saved_search(search_id: int, current_user: dict = Depends(get_current_user)):
    db = DatabaseManager()
    removed = db.delete_saved_search(user_id=current_user["id"], search_id=search_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Busca salva não encontrada.")
    return {"removed": True}
