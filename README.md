<div align="center">

# 🏠 Real Estate Monitor

### Inteligência imobiliária orientada por dados

**Análise de mercado · Machine Learning · Oportunidades · Investimentos · Monitoramento**

<br>

![Python](https://img.shields.io/badge/Python-3.x-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-REST-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Scikit-learn](https://img.shields.io/badge/Scikit--learn-ML-F7931E?style=for-the-badge&logo=scikit-learn&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-Dashboard-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Container-2496ED?style=for-the-badge&logo=docker&logoColor=white)

</div>

---

## 📌 Sobre

O **Real Estate Monitor** é uma plataforma de inteligência de mercado imobiliário para análise de **preços, tendências e oportunidades de investimento**.

O projeto combina **Data Science, Machine Learning e Engenharia de Software** em uma aplicação modular com:

- API REST
- Dashboard interativo
- Pipeline de dados
- Modelos de Machine Learning
- Motor de oportunidades
- Monitoramento do mercado (histórico por anúncio, dias no mercado)
- Notificações por webhook, Telegram e e-mail
- Importação de dados reais (CSV/JSON)
- Sistema de autenticação
- Alertas personalizados

> **Demo:** utiliza SQLite e dados sintéticos realistas. A coleta de dados reais possui fallback automático para dados de demonstração.

---

## 🚀 Funcionalidades

### 📊 Análise de mercado

- Análise de preços e tendências
- Análises por cidade e bairro
- Histórico de preços
- Detecção de anomalias
- Clusterização de imóveis com K-Means

### 🤖 Machine Learning

- Previsão de preços
- Validação cruzada K-Fold
- Comparação com baseline
- Random Forest
- Gradient Boosting
- Intervalo de previsão calibrado
- Métricas out-of-fold
- Detecção de cidades e bairros não vistos no treinamento

### 💰 Oportunidades

- Estimativa de valor justo
- Desconto sobre o valor justo
- Score de oportunidade `0–100`
- Identificação do motivo da oportunidade
- ROI
- Yield líquido
- Payback
- Ranking de oportunidades

### 📡 Monitoramento

O pipeline compara a coleta atual com a anterior e mantém um **histórico por anúncio**.

Por coleta:

- 🆕 Novos anúncios
- ❌ Anúncios retirados (vendidos ou removidos)
- 📉 Reduções de preço
- 🔔 Alertas por tipo e cidade
- 🔎 Novos imóveis compatíveis com buscas salvas

Ao longo do tempo (`listing_tracking` + `price_history`):

- ⏱️ **Dias no mercado** por anúncio e mediana por cidade/bairro
- 🐌 Anúncios **encalhados** e bairros mais lentos
- ✂️ **% de anúncios com redução** e corte médio acumulado
- 📈 Série de preço de cada anúncio

> **Atenção:** os dias contam a partir do **início do monitoramento**, não da publicação real
> (a maioria dos portais não expõe essa data). Quanto mais tempo o monitor roda, mais confiável.

No modo `demo`, o mercado **evolui entre execuções** (novos, vendidos, reduções), então cada
execução não recria os mesmos dados.

### Monitor contínuo

```bash
# várias cidades, uma rodada por hora (Ctrl+C para parar)
python main.py monitor --cities sao-paulo,curitiba --interval 60

# uma rodada só (bom para cron)
python main.py monitor --cities sao-paulo --once
```

Com Docker: `docker compose --profile monitor up -d monitor`.

### 🔔 Notificações

O monitor te avisa sem você abrir o painel: **um resumo por execução**, não uma mensagem por alerta.
Configure no `.env` (canal sem configuração fica desligado):

```env
NOTIFY_WEBHOOK_URL=https://hooks.slack.com/services/...   # Slack, Discord, n8n, Zapier...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
SMTP_HOST=smtp.exemplo.com
SMTP_FROM=monitor@exemplo.com
NOTIFY_EMAIL_TO=voce@exemplo.com
NOTIFY_MIN_SEVERITY=info                  # info | warning | critical
NOTIFY_CATEGORIES=opportunity,listing_price_drop   # vazio = todas
```

Teste com `python main.py notify-test`. Falhas de envio nunca derrubam o pipeline, e tokens são
mascarados nos logs. Apenas alertas **globais** são enviados; alertas pessoais (buscas salvas)
continuam restritos ao usuário.

---

## 📥 Dados reais

O scraping ao vivo é *best-effort* (sites mudam o HTML e bloqueiam robôs). O caminho confiável é
**importar um arquivo seu** (exportação de portal, planilha, serviço de dados):

```bash
python main.py import examples/listings_example.csv --dry-run   # só valida e mostra o mapeamento
python main.py import meus_imoveis.csv --city sao-paulo
```

- Formatos: CSV/TSV (separador detectado), JSON e JSONL.
- Colunas em **português ou inglês** (`preço/valor/price`, `área/m2/area`, `quartos/rooms`,
  `bairro`, `cidade`, `link/url`, `código/id`...), valores como `R$ 1.250.000,00` ou `85 m²`.
- Obrigatórios: **preço e área** válidos. O resto é opcional.
- Rodar o import de novo com o arquivo atualizado gera novos/retirados/reduções, usando o `código`
  (ou a URL) como identidade do anúncio.

> Se `--source live` falhar, o pipeline **avisa** (`source_used = demo-fallback`) e, se já houver
> dados reais da cidade, **não os substitui** por dados sintéticos.

---

## 🔌 API REST

A API é construída com **FastAPI** e possui documentação automática através do Swagger.

| Método | Endpoint | Descrição |
|:---:|---|---|
| `GET` | `/health` | Health check |
| `GET` | `/listings` | Lista imóveis |
| `GET` | `/stats` | Estatísticas |
| `GET` | `/neighborhoods` | Dados por bairro |
| `POST` | `/predict` | Previsão de preço |
| `POST` | `/investment` | Análise de investimento |
| `GET` | `/investment/opportunities` | Ranking por yield |
| `GET` | `/opportunities` | Imóveis abaixo do valor justo |
| `GET` | `/opportunities/export.csv` | Oportunidades em CSV (Excel) |
| `GET` | `/monitor/recent` | Novos, retirados e reduções na janela |
| `GET` | `/market/velocity` | Dias no mercado, taxa de reduções, bairros lentos |
| `GET` | `/listings/price-history` | Série de preço de um anúncio |
| `GET` | `/alerts` | Alertas |
| `GET` | `/history/{city}` | Histórico |
| `POST` | `/pipeline/run` | Executa o pipeline (`demo`/`live`) |
| `POST` | `/notifications/test` | Testa os canais de notificação |
| `POST` | `/auth/register` | Cria uma conta |
| `POST` | `/auth/login` | Login |
| `GET` | `/auth/me` | Usuário autenticado |
| `GET/POST/DELETE` | `/favorites` | Favoritos |
| `GET/POST/DELETE` | `/saved-searches` | Buscas salvas |

### Swagger

Após iniciar a API:

```text
http://localhost:8000/docs
```

---

## 🔐 Autenticação

Contas de usuário permitem:

- Salvar imóveis favoritos
- Criar buscas personalizadas
- Receber alertas de novos imóveis compatíveis

Os critérios das buscas podem incluir:

- Cidade
- Bairro
- Faixa de preço
- Quantidade mínima de quartos

As buscas são reavaliadas a cada execução do pipeline.

### Criar conta

```bash
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "voce@example.com", "password": "senhaSegura1"}'
```

### Login

```bash
curl -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "voce@example.com", "password": "senhaSegura1"}'
```

### Favoritos

```bash
curl http://localhost:8000/favorites \
  -H "Authorization: Bearer <access_token>"
```

### Busca salva

```bash
curl -X POST http://localhost:8000/saved-searches \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "Apto em Pinheiros", "city": "São Paulo", "neighborhood": "Pinheiros", "max_price": 700000}'
```

### Segurança

As senhas são armazenadas utilizando:

```text
PBKDF2-HMAC-SHA256
```

com salt aleatório por usuário.

Os tokens são JWT assinados com `SECRET_KEY`.

> ⚠️ **Importante:** defina uma `SECRET_KEY` própria e forte no `.env` antes de utilizar o projeto em produção.

---

## ▶️ Execução

### Windows

```powershell
.\scripts\quick_start.ps1
```

### Linux / macOS

```bash
./scripts/quick_start.sh
```

### Execução manual

```bash
python -m venv venv
pip install -r requirements.txt
python main.py run
```

---

## 🐳 Docker

```bash
docker compose up --build
```

### Serviços

| Serviço | URL |
|---|---|
| 🖥️ Dashboard | `http://localhost:8501` |
| ⚙️ API | `http://localhost:8000` |
| 📚 Swagger | `http://localhost:8000/docs` |

---

## 💻 CLI

### Pipeline completo

```bash
python main.py run
```

### Pipeline com dados reais

```bash
python main.py run --source live
```

### Scraping

```bash
python main.py scrape
```

### Importar dados reais

```bash
python main.py import meus_imoveis.csv
```

### Monitor contínuo

```bash
python main.py monitor --cities sao-paulo,curitiba --interval 60
```

### Oportunidades no terminal

```bash
python main.py opportunities --top 15 --min-score 50
```

### Dashboard

```bash
python main.py dashboard
```

### API

```bash
python main.py api
```

---

## 📁 Estrutura

```text
real-estate-monitor/
│
├── config/
│
├── src/
│   ├── data_ingestion/
│   ├── data_processing/
│   ├── data_storage/
│   ├── alerts/          # alertas + notificações
│   ├── auth/
│   ├── orchestration/
│   ├── api/
│   └── visualization/
│
├── tests/
├── scripts/
│
├── main.py
├── requirements.txt
├── docker-compose.yml
├── .env.example
└── README.md
```

---

## 🧪 Testes

Execute:

```bash
pytest
```

Para uma saída mais detalhada:

```bash
pytest -v
```

O projeto possui **GitHub Actions** para execução automática dos testes em:

- `push`
- `pull request`
- branch `main`

---

## ⚙️ Configuração

Para restringir origens e proteger o pipeline:

```env
CORS_ORIGINS=https://meuapp.com
PIPELINE_API_KEY=uma-chave-secreta
```

Quando configurada, a chave deve ser enviada no header:

```http
X-API-Key: uma-chave-secreta
```

Para autenticação JWT:

```env
SECRET_KEY=troque-por-uma-chave-aleatoria-forte
```

Para produção:

```env
APP_ENV=production
```

Com `APP_ENV=production`, a API **recusa iniciar** se a `SECRET_KEY` for a padrão ou tiver menos
de 32 caracteres. Gere uma com `python -c "import secrets; print(secrets.token_hex(32))"`.

> ⚠️ Nunca publique chaves, tokens ou credenciais reais no repositório.

---

## ⚠️ Disclaimer

Os dados sintéticos, previsões de Machine Learning e estimativas de aluguel/yield são destinados a **prototipagem, estudos e demonstração técnica**.

Os resultados dependem da qualidade, quantidade e atualidade dos dados utilizados e **não substituem avaliação imobiliária, financeira ou profissional especializada**.

---

<div align="center">

### 🏠 Real Estate Monitor

**Python · FastAPI · Scikit-learn · Streamlit · Docker**

</div>
