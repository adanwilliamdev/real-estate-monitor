"""
main.py — CLI do Real Estate Monitor.

Comandos:
  python main.py run        -> roda o pipeline e abre o dashboard
  python main.py scrape     -> só roda a coleta/limpeza/armazenamento
  python main.py dashboard  -> só abre o dashboard (usa dados já salvos)
  python main.py serve      -> abre o dashboard em modo "produção"
  python main.py api        -> sobe a API REST (FastAPI) em modo dev
  python main.py api --serve -> sobe a API REST em modo produção (0.0.0.0)
  python main.py import ARQ  -> importa anúncios reais de um CSV/JSON
  python main.py monitor     -> roda o pipeline periodicamente (várias cidades)
  python main.py opportunities -> mostra o ranking de oportunidades no terminal
  python main.py notify-test -> testa os canais de notificação configurados

Todos os comandos que sobem um servidor aceitam --port <numero> para
trocar a porta padrão (útil se 8501/8000 já estiverem ocupadas).
"""
import subprocess
import sys
from pathlib import Path

import click

from src.logging_setup import logger
from src.orchestration.pipeline import run_pipeline

APP_PATH = "src/visualization/app.py"


@click.group()
def cli():
    """Real Estate Monitor CLI"""


@cli.command()
@click.option("--city", default="sao-paulo", help="Cidade a coletar")
@click.option(
    "--source",
    default="demo",
    type=click.Choice(["demo", "live", "file"]),
    help="Fonte: 'demo' (sintética), 'live' (scraping) ou 'file' (CSV/JSON seu, use --file)",
)
@click.option("--n-listings", default=300, help="Quantidade de imóveis (fonte demo)")
@click.option("--no-scrape", is_flag=True, help="Pula a coleta e usa dados já existentes")
@click.option("--port", default=8501, help="Porta do dashboard")
@click.option("--file", "file_path", type=click.Path(exists=True, dir_okay=False), help="CSV/JSON (com --source file)")
def run(city, source, n_listings, no_scrape, port, file_path):
    """Roda o pipeline completo e em seguida abre o dashboard."""
    if not no_scrape:
        logger.info(f"Rodando pipeline para {city} (fonte={source})")
        result = run_pipeline(city=city, source=source, n_listings=n_listings, file_path=file_path)
        logger.info(f"Pipeline concluído: {result.get('saved_count', 0)} imóveis salvos")
        if result.get("source_used") == "demo-fallback":
            click.secho("⚠ Coleta ao vivo falhou: dados SINTÉTICOS em uso.", fg="yellow")
    else:
        logger.info("Usando dados existentes (--no-scrape)")

    logger.info(f"Iniciando dashboard na porta {port}...")
    subprocess.run([sys.executable, "-m", "streamlit", "run", APP_PATH, "--server.port", str(port)])


@cli.command()
@click.option("--port", default=8501, help="Porta do dashboard")
def dashboard(port):
    """Abre apenas o dashboard (sem rodar coleta)."""
    logger.info(f"Abrindo dashboard na porta {port}")
    subprocess.run([sys.executable, "-m", "streamlit", "run", APP_PATH, "--server.port", str(port)])


@cli.command()
@click.option("--city", default="sao-paulo", help="Cidade a coletar")
@click.option(
    "--source",
    default="demo",
    type=click.Choice(["demo", "live", "file"]),
)
@click.option("--n-listings", default=300, help="Quantidade de imóveis (fonte demo)")
@click.option("--file", "file_path", type=click.Path(exists=True, dir_okay=False), help="CSV/JSON (com --source file)")
def scrape(city, source, n_listings, file_path):
    """Roda apenas a coleta/limpeza/armazenamento (sem abrir dashboard)."""
    result = run_pipeline(city=city, source=source, n_listings=n_listings, file_path=file_path)
    logger.info(f"Coletados {result.get('scraped_count', 0)} imóveis")
    click.echo(result.get("report", ""))


@cli.command()
@click.option("--port", default=8501, help="Porta do dashboard")
def serve(port):
    """Serve o dashboard em modo produção (bind em 0.0.0.0)."""
    subprocess.run(
        [
            sys.executable, "-m", "streamlit", "run", APP_PATH,
            "--server.port", str(port),
            "--server.address", "0.0.0.0",
            "--server.headless", "true",
        ]
    )


@cli.command()
@click.option("--port", default=8000, help="Porta da API")
@click.option("--serve", "production", is_flag=True, help="Modo produção (bind 0.0.0.0, sem reload)")
def api(port, production):
    """Sobe a API REST (FastAPI/uvicorn) com endpoints de dados, ML e investimento."""
    cmd = [sys.executable, "-m", "uvicorn", "src.api.main:app", "--port", str(port)]
    if production:
        cmd += ["--host", "0.0.0.0"]
    else:
        cmd += ["--host", "127.0.0.1", "--reload"]
    logger.info(f"Subindo API REST em {'0.0.0.0' if production else '127.0.0.1'}:{port} (docs em /docs)")
    subprocess.run(cmd)


@cli.command("import")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@click.option("--city", default="sao-paulo", help="Cidade padrão para linhas sem a coluna cidade")
@click.option("--dry-run", is_flag=True, help="Só valida o arquivo e mostra o mapeamento de colunas")
def import_file(path, city, dry_run):
    """Importa anúncios REAIS de um CSV/JSON (colunas em PT ou EN) e roda o pipeline."""
    from src.data_ingestion.file_import import load_listings_file

    try:
        df, report = load_listings_file(path)
    except (ValueError, FileNotFoundError) as exc:
        raise click.ClickException(str(exc))
    click.echo(report.summary())
    click.echo(f"Colunas reconhecidas: {report.mapped_columns}")
    if report.unmapped_columns:
        click.echo(f"Colunas ignoradas:    {report.unmapped_columns}")
    if dry_run:
        click.echo("Dry-run: nada foi gravado.")
        return
    result = run_pipeline(city=city, source="file", file_path=path)
    click.echo(result.get("report", ""))


@cli.command()
@click.option("--cities", default="sao-paulo", help="Cidades separadas por vírgula")
@click.option("--interval", default=60.0, help="Minutos entre rodadas")
@click.option("--source", default="demo", type=click.Choice(["demo", "live"]))
@click.option("--n-listings", default=300)
@click.option("--once", is_flag=True, help="Roda uma única rodada e sai")
def monitor(cities, interval, source, n_listings, once):
    """Monitora continuamente: roda o pipeline por cidade a cada --interval minutos."""
    from src.orchestration.monitor import run_forever

    city_list = [c.strip() for c in cities.split(",") if c.strip()]
    if not city_list:
        raise click.UsageError("Informe ao menos uma cidade em --cities.")
    logger.info(f"Monitor: {city_list} a cada {interval} min (fonte={source})")
    run_forever(city_list, interval_minutes=interval, source=source, n_listings=n_listings,
                max_cycles=1 if once else None)


@cli.command()
@click.option("--city", default=None, help="Filtra por cidade")
@click.option("--top", default=15, help="Quantas mostrar")
@click.option("--min-score", default=0.0, help="Score mínimo (0-100)")
@click.option("--include-review", is_flag=True, help="Inclui descontos atípicos (needs_review)")
def opportunities(city, top, min_score, include_review):
    """Mostra no terminal o ranking de oportunidades do que já está no banco."""
    from src.data_processing.cleaner import DataCleaner
    from src.data_processing.opportunities import OpportunityFinder
    from src.data_storage.database import DatabaseManager

    raw = DatabaseManager().get_listings(city=city)
    if raw.empty:
        raise click.ClickException("Sem dados. Rode `python main.py scrape` primeiro.")
    ranked = OpportunityFinder().rank(DataCleaner().clean_listings(raw), top_n=1000)
    if not include_review and not ranked.empty:
        ranked = ranked[~ranked["needs_review"]]
    ranked = ranked[ranked["score"] >= min_score].head(top)
    if ranked.empty:
        click.echo("Nenhuma oportunidade com esses filtros.")
        return
    click.echo(f"{'SCORE':>5}  {'DESC%':>5}  {'PREÇO':>13}  {'M²':>5}  BAIRRO / CIDADE")
    for _, r in ranked.iterrows():
        flag = "  ⚠ verificar" if r["needs_review"] else ""
        click.echo(
            f"{r['score']:5.1f}  {r['discount_pct']:5.1f}  R$ {r['price']:>10,.0f}  "
            f"{r['area']:5.0f}  {r['neighborhood'] or 'N/D'} / {r['city']}{flag}"
        )


@cli.command("notify-test")
def notify_test():
    """Envia uma mensagem de teste pelos canais configurados no .env."""
    from src.alerts.notifier import Notifier

    notifier = Notifier.from_settings()
    if not notifier.enabled:
        raise click.ClickException(
            "Nenhum canal configurado. Defina NOTIFY_WEBHOOK_URL, TELEGRAM_BOT_TOKEN+TELEGRAM_CHAT_ID "
            "ou SMTP_HOST+SMTP_FROM+NOTIFY_EMAIL_TO no .env."
        )
    results = notifier.send_text("✅ Teste do Real Estate Monitor.")
    for channel, ok in results.items():
        click.secho(f"{channel}: {'OK' if ok else 'FALHOU (veja o log)'}", fg="green" if ok else "red")


if __name__ == "__main__":
    cli()
