# Changelog

## v3 — monitor de verdade: histórico por anúncio, alertas push e dados reais

### Novo
- **Histórico por anúncio** (`listing_tracking`, `price_history`): primeiro/último avistamento, série de
  preço, saída e reaparecimento. Cria as tabelas sozinho (`create_all`); não exige migração.
- **Velocidade de mercado** (`tracking.py`): dias no mercado, tempo até sair do ar, % de anúncios com
  redução, corte médio, anúncios encalhados e ranking de bairros mais lentos.
- **Notificações** (`alerts/notifier.py`): webhook (Slack/Discord/n8n), Telegram e e-mail; um resumo por
  execução, filtros de severidade/categoria. Só alertas globais (os pessoais continuam privados).
- **Importação de dados reais** (`python main.py import arquivo.csv`): CSV/TSV/JSON com colunas em
  português ou inglês e valores no formato brasileiro (`R$ 1.250.000,00`, `85 m²`).
- **Monitor contínuo** (`python main.py monitor --cities a,b --interval 60`): falha em uma cidade não
  derruba as demais.
- **Dashboard**: abas **Oportunidades** (ranking, filtros, CSV) e **Monitor** (reduções, novos, saídas,
  dias no mercado).
- **API**: `/monitor/recent`, `/market/velocity`, `/listings/price-history`, `/opportunities/export.csv`,
  `/notifications/test`.
- **CLI**: `import`, `monitor`, `opportunities`, `notify-test`; `--source file --file ...`.
- Scraper: extração por **JSON-LD** (schema.org) antes dos seletores CSS.

### Correções e segurança
- **Fallback silencioso**: `--source live` que falhava gravava dados sintéticos sem avisar e **podia
  sobrescrever dados reais**. Agora o resultado traz `source_used` (`demo-fallback`), o relatório avisa e,
  se já houver dados reais da cidade, nada é substituído.
- `APP_ENV=production` recusa iniciar com `SECRET_KEY` padrão/curta (antes, tokens forjáveis).
- Exportação CSV neutraliza injeção de fórmula (`=`, `+`, `-`, `@`).
- `POST /pipeline/run` só aceita `demo`/`live` (um `file` exporia leitura de caminho do servidor).
- Texto ausente (`NaN`) agora é gravado como `NULL`, não como `NaN` (quebrava em Postgres).
- Removidos ~8.400 `DeprecationWarning` de `datetime.utcnow()` (helper `src/utils/time.py`).

### Limitações conhecidas
- Dias no mercado contam desde o **início do monitoramento**, não da publicação real do anúncio.
- O scraper ao vivo continua best-effort: sem teste contra o site real (JSON-LD e seletores podem
  falhar). Para dado real confiável, use `import`.
- O histórico usa o preço bruto coletado; a limpeza (clipping por quantil) só afeta análises e ML.
- `use_container_width` (Streamlit) está obsoleto nas versões novas e continua usado no dashboard.

## v2 — de "retrato do mercado" a monitor

### Correções
- `run_pipeline` apagava **todas** as cidades a cada coleta; agora substitui só as coletadas (`clear_listings(cities=...)`).
- Ranking de yield dava o mesmo valor para todo imóvel da mesma cidade (aluguel = preço × razão). Agora o aluguel usa o valor justo.
- Buscas salvas eram avaliadas só contra o lote atual (alternar cidades zerava o contador e repetia alertas); agora usam o mercado inteiro e alertam por imóveis *novos*.

### Novo
- `ml_models`: alvo log(R$/m²), CV K-Fold, baseline concorrente, intervalo conformal, seleção automática.
- `opportunities.py`, `lifecycle.py`, `serialization.py`, `evolve_synthetic_listings`.
- API: `GET /opportunities`; `/predict` e `/pipeline/run` com campos extras.

### Compatibilidade
- Modelo salvo pela v1 é recusado (features diferentes): rode o pipeline para re-treinar.
- `PricePredictionModel.train()` perdeu o parâmetro `test_size` (usa CV).

### Não coberto / próximos passos
- Dashboard Streamlit não foi alterado (não exibe oportunidades/eventos ainda).
- Dias no mercado e histórico de preço por anúncio exigem tabela nova + migração (Alembic).
- Scraper ao vivo usa seletores fictícios; dado real é o maior ganho pendente.
- Aluguel segue heurístico (razão fixa por cidade).
