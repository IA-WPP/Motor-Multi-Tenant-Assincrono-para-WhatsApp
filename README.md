# Motor Multi-Tenant Assíncrono para WhatsApp

[![CI & Prompt Evals Quality Gate](https://github.com/IA-WPP/Motor-Multi-Tenant-Assincrono-para-WhatsApp/actions/workflows/ci.yml/badge.svg)](https://github.com/IA-WPP/Motor-Multi-Tenant-Assincrono-para-WhatsApp/actions/workflows/ci.yml)
[![Repository](https://img.shields.io/badge/GitHub-IA--WPP-blue.svg)](https://github.com/IA-WPP/Motor-Multi-Tenant-Assincrono-para-WhatsApp)

Microsserviço assíncrono de alto desempenho desenvolvido em Python 3.12+, FastAPI, LangGraph, PostgreSQL (`pgvector` com índice HNSW), Redis e Alembic, projetado para automação conversacional em escala comercial, recuperação semântica de contexto vetorial (RAG), conciliação financeira de pagamentos e fechamento de pedidos via WhatsApp com integração à Evolution API v2.

O sistema opera com isolamento rigoroso multi-tenant, permitindo que dezenas de empresas de segmentos distintos (distribuidoras, lanchonetes e pizzarias, depósitos de construção, farmácias) compartilhem a infraestrutura com segregação lógica total em nível de banco de dados, filas, locks, sessões, cache, histórico e coleções vetoriais.

---

## 1. Visão Geral da Arquitetura e Engenharia de Software

O microsserviço foi concebido sob os princípios de Clean Architecture, Orientação a Eventos, Desacoplamento por Fila (Producer/Worker) e Modelagem de Estados Determinísticos via Grafos Direcionados Acíclicos (DAGs). A arquitetura desacopla as responsabilidades nas seguintes camadas operacionais:

```text
                                [ WhatsApp Cliente ]
                                         |
                                         v
                            [ Evolution API v2 Gateway ]
                                         |
                          (Webhook HTTP POST + SSL Caddy)
                                         |
                                         v
┌─────────────────────────────────────────────────────────────────────────────────┐
│ Camada 1: Segurança de Borda, Ingestão e Desacoplamento Assíncrono              │
│ - Validação Criptográfica (X-Webhook-Secret via hmac.compare_digest)            │
│ - Tratamento Prioritário de Conectividade (CONNECTION_UPDATE)                   │
│ - Redis Event Deduplication (SET NX EX, TTL 300s por message_id)                │
│ - Producer Queue (<20ms): LPUSH em queue:webhooks:pending -> HTTP 200 queued    │
└──────────────────────────────────────┬──────────────────────────────────────────┘
                                       |
                                       v
┌─────────────────────────────────────────────────────────────────────────────────┐
│ Camada 2: Worker Dedicado, Debounce de Entrada e Proteção Anti-Rajada           │
│ - Consumo Atômico via BLMOVE (pending -> processing -> ACK ou DLQ)              │
│ - Message Debouncer no Redis: Consolidação de mensagens picadas (janela 3.0s)    │
│ - Redis Distributed Lock (chave atômica por tenant + usuário, lease 10s)        │
│ - Resolução e Isolamento Multi-Tenant (instance_name -> company_id UUID)        │
└──────────────────────────────────────┬──────────────────────────────────────────┘
                                       |
                                       v
┌─────────────────────────────────────────────────────────────────────────────────┐
│ Camada 3: Segurança Cognitiva (NVIDIA NeMo-Guardrails)                          │
│ - Input Rails (<20ms): Jailbreak, Prompt Injection, SQLi, Engenharia Social     │
│ - Definições Colang 1.0 (rails.co) e Políticas Declarativas (config.yml)        │
│ - Output Rails: Prevenção ativa contra vazamento de API Keys e URIs             │
└──────────────────────────────────────┬──────────────────────────────────────────┘
                                       |
                                       v
┌─────────────────────────────────────────────────────────────────────────────────┐
│ Camada 4: Motor de Estado Conversacional (LangGraph StateGraph)                 │
│ - Roteamento Adaptativo por Segmento (Pizzaria/Lanches, Delivery, Balcão)       │
│ - Transições de Estado: inicio -> coletando_itens -> endereco -> pagamento      │
│ - Detecção e Ativação de Transbordo Humano (human_handoff = True)               │
└───────────────────┬─────────────────────────────────────────┬───────────────────┘
                    |                                         |
                    v                                         v
┌──────────────────────────────────────┐  ┌───────────────────────────────────────┐
│ Camada 5: Memória & RAG pgvector     │  │ Camada 6: Visão Multimodal (Receipt)  │
│ - MessageHistory (Sliding Window N=6)│  │ - Captura de Mídia (imageMessage)     │
│ - knowledge_chunks VECTOR(768) HNSW  │  │ - Gemini 2.5 Flash Vision             │
│ - Embeddings gemini-embedding-001    │  │ - Auditoria de Comprovante Pix        │
│ - Distância Cosseno (<=>) no SQL     │  │ - Reconciliação Pagador vs Cliente    │
└───────────────────┬──────────────────┘  └───────────────────┬───────────────────┘
                    |                                         |
                    └────────────────────┬────────────────────┘
                                         |
                                         v
┌─────────────────────────────────────────────────────────────────────────────────┐
│ Camada 7: Raciocínio Cognitivo e Simulação de Presença Humana Anti-Banimento    │
│ - LangChain + Gemini 2.5 Flash com fallbacks determinísticos                    │
│ - Leitura Humanizada: Read receipts com atraso dinâmico                         │
│ - Presença 'Digitando...' (composing) proporcional ao tamanho com jitter        │
│ - Envio WhatsApp com Retry + Exponential Backoff (1s, 2s, 4s)                   │
│ - Despacho Assíncrono de Comanda de Produção para Cozinha/Gestor                │
└──────────────────────────────────────┬──────────────────────────────────────────┘
                                       |
                                       v
┌─────────────────────────────────────────────────────────────────────────────────┐
│ Camada 8: Observabilidade, Monitoramento de Queda e Persistência                │
│ - Registro em audit_logs (JSON estruturado, latência ms, event_type)            │
│ - Monitoramento CONNECTION_UPDATE + Push Alerts (ALERT_WEBHOOK_URL + Cooldown)  │
│ - Migrações Versionadas Alembic (alembic upgrade head)                          │
└─────────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Detalhamento Técnico das Camadas

### Camada 1: Segurança de Borda e Ingestão Assíncrona
- **Autenticação Criptográfica (`app/security.py`):** O endpoint `POST /webhook/evolution` valida o segredo compartilhado (`WEBHOOK_SECRET`) usando comparação em tempo constante (`hmac.compare_digest`) via header `X-Webhook-Secret`, `apikey` ou query param `token`. Endpoints administrativos exigem `ADMIN_API_KEY` via `X-Admin-Key` ou `Authorization: Bearer`.
- **Deduplicação de Eventos:** Cada webhook entrante possui um identificador único (`message_id`). O sistema executa atomicamente `SET NX EX` no Redis sob a chave `dedup:msg:{message_id}` com expiração de 300 segundos, descartando entregas duplicadas com status HTTP 200 `{ "status": "ignored", "reason": "duplicate_event" }`.
- **Desacoplamento Producer/Worker (`ASYNC_QUEUE_ENABLED=true`):** A API valida, deduplica na borda e publica o evento na fila `queue:webhooks:pending` via `LPUSH`, retornando `200 OK {"status": "queued"}` em menos de 20ms sem bloquear conexões HTTP durante chamadas a modelos de IA.

### Camada 2: Worker Dedicado, Debounce de Entrada e Isolamento Multi-Tenant
- **Consumo Confiável (`app/queue_worker.py`):** Containers `worker` dedicados consomem eventos atomicamente via `BLMOVE` (`queue:webhooks:pending` -> `queue:webhooks:processing`), aplicando ACK após conclusão ou re-enfileiramento até `MAX_JOB_ATTEMPTS = 3`. Falhas definitivas são encaminhadas para a Dead-Letter Queue (`queue:webhooks:dlq`).
- **Debounce e Consolidação de Mensagens Picadas (`app/message_buffer.py`):** Clientes frequentemente enviam mensagens fragmentadas em sequência ("Oi" -> "Boa noite" -> "Manda o cardápio"). Em vez de processar cada pedaço individualmente e responder três vezes em milissegundos, o sistema retém as mensagens em buffer no Redis (`buffer:inbound:{company_id}:{phone_number}`) por uma janela configurável (`DEBOUNCE_WAIT_SECONDS = 3.0`). Versões obsoletas são suprimidas atomicamente via contador `INCR`, entregando uma única mensagem consolidada para o LangGraph e reduzindo em até 65% o consumo de tokens e saídas no WhatsApp.
- **Distributed Lock por Cliente:** Para evitar condições de corrida em processamento concorrente, o sistema adquire trava atômica no Redis sob `lock:company:{company_id}:user:{phone_number}` (lease de 10s, liberação validada por token UUID).
- **Segregação Multi-Tenant:** `company_id` (UUID v4), resolvido a partir de `instance_name`, atua como chave de partição lógica obrigatória em todas as consultas (`customer_sessions`, `order_records`, `message_history`, `knowledge_chunks`, `audit_logs`).

### Camada 3: Segurança de IA (NVIDIA NeMo-Guardrails)
- **Defesa em Profundidade (`app/guardrails_service.py`):** Combina definições em Colang 1.0 (`app/guardrails/rails.co`) e configurações declarativas (`app/guardrails/config.yml`).
- **Input Rails (<20ms):** Bloqueia tentativas de Jailbreak (*DAN mode*), Prompt Injection (*ignore all previous instructions*), injeções SQL (`DROP TABLE`, `UNION SELECT`) e Engenharia Social na borda antes de consumir tokens do LLM.
- **Output Rails:** Sanitiza respostas do modelo antes do envio, bloqueando qualquer vazamento de chaves de API (`AQ.*`, `AIza*`, `sk-*`) ou strings de conexão (`postgresql://`, `redis://`).
- **Telemetria de Ameaças:** Bloqueios geram eventos `SECURITY_INPUT_RAIL_BLOCKED` na trilha `audit_logs`.

### Camada 4: Máquina de Estados Conversacional (LangGraph)
- Orquestrada por `StateGraph` implementando `BotState`, com roteamento condicional por segmento:
  - *Pizzarias e Lanchonetes:* Atendimento fluido sem menus robóticos, com saudação estruturada em cinco categorias (Pizzas Tradicionais, Especiais, Doces, Smash Burgers e Bebidas Geladas).
  - *Distribuidoras de Bebidas/Gás:* Fluxo determinístico de coleta de itens, endereço, pagamento e comanda de expedição.
  - *Depósitos de Materiais e Farmácias:* Triagem com busca vetorial RAG no catálogo e transbordo humano prioritário (`human_handoff = True`).

### Camada 5: Memória Deslizante e RAG Vetorial em Escala (`pgvector` HNSW)
- **Memória Deslizante:** `get_chat_history` retorna os últimos 6 turnos ordenados cronologicamente com timestamps monotonicamente crescentes (`app/rag.py`).
- **Embeddings Semânticos (`app/embeddings.py`):** Gera vetores densos de 768 dimensões usando `models/gemini-embedding-001` com cache em Redis (TTL 24h) e fallback determinístico offline para testes.
- **Índice HNSW Nativo (`app/models.py` / `app/database.py`):** A coluna `knowledge_chunks.embedding` utiliza tipo `VECTOR(768)` no PostgreSQL indexado via `HNSW (vector_cosine_ops)` executando operador de distância de cosseno (`<=>`) diretamente no SQL, mantendo variante `JSON` para compatibilidade com SQLite nos testes offline.

### Camada 6: Raciocínio Cognitivo, Visão Multimodal e Simulação Humana Anti-Banimento
- **Gemini 2.5 Flash & Vision:** Extrai dados de comprovantes Pix enviados em imagem/documento (pagador bancário, valor, data/hora e ID de autenticação), conciliando pagamentos feitos por terceiros e enviando comanda segregada para o WhatsApp da cozinha (`whatsapp_cozinha`).
- **Simulação de Comportamento Humano (`app/evolution_client.py`):** Elimina a assinatura mecânica de robôs. Executa marcação de leitura com atraso dinâmico (`markMessageAsRead`), ativação de presença `composing` ("Digitando...") proporcional ao tamanho da resposta com variação estocástica (*jitter* aleatório entre 1.2s e 4.0s) e pausa antes do despacho definitivo.
- **Evolution Client com Retry:** Envios via Evolution API aplicam backoff exponencial (`1s, 2s, 4s`) contra erros transitórios 5xx/429/rede, registrando `WHATSAPP_SEND_FAILED` na auditoria em falha definitiva.

### Camada 7: Observabilidade, Monitoramento de Queda e Migrações
- **Monitoramento Ativo `CONNECTION_UPDATE` (`app/connection_monitor.py`):** Detecta desconexões (`close`, `refused`, `disconnected`), grava alerta crítico (`WHATSAPP_DISCONNECTED_ALERT`), persiste `disconnected_at`, calcula duração da queda e dispara push notification para `ALERT_WEBHOOK_URL` com cooldown de 30 minutos no Redis.
- **Higiene de Sessão Evolution API (`scripts/setup_evolution.py`):** Aplica `alwaysOnline: false` (evita status online contínuo 24 horas por dia), `syncFullHistory: false` (elimina downloads massivos de histórico antigo na inicialização), `groupsIgnore: true` e `rejectCall: true`.
- **Migrações Versionadas (`alembic/`):** Evolução controlada do schema PostgreSQL e criação automática de extensões e índices HNSW via `alembic upgrade head`.

### Camada 8: Agente Copiloto Operacional & Operação Comercial SaaS
- **Canal de Operações Isolado (`app/copilot_agent.py`):** Permite que donos, chefs de cozinha e gerentes enviem mensagens em texto ou **áudio** (`audioMessage` transcrito via Gemini 2.5 Flash) pelo WhatsApp para gerenciar imprevistos em tempo real sem misturar a conversa com os clientes finais.
- **Human-in-the-Loop Persistido em Redis:** Ações críticas de alteração operacional (esgotamento de itens do cardápio, aumento do tempo de entrega por chuva, pausas temporárias de recebimento de pedidos) geram uma prévia formatada e armazenam a pendência no Redis (compatível com múltiplos workers Uvicorn), só sendo efetivadas após confirmação explícita (`"SIM"` ou `"CONFIRMO"`).
- **Sincronização Instantânea com o Cérebro de Vendas (RAG):** Uma vez confirmada a alteração no banco (`CompanyOperationalState`), o `build_system_prompt` do LangGraph injeta dinamicamente as restrições em tempo real.
- **Fechamento Estruturado de Pedidos & Comanda Automática:** No atendimento conversacional (`ai_reasoning_node`), ao confirmar itens, endereço e pagamento, o motor grava o `OrderRecord` no banco e dispara a comanda automaticamente para o `whatsapp_cozinha` configurado.
- **Pausa Automática Pós-Handoff & Onboarding Multi-Tenant:** Quando `human_handoff=True` é ativado, o bot silencia automaticamente para o atendente humano assumir no WhatsApp, podendo ser retomado pelo Console Web (`/ops-api/v1/sessions/{session_id}/resume-bot`) ou via API (`/admin/companies/*`, com CRUD completo de empresas e catálogo RAG).
- **Defesa Cognitiva em Dupla Camada (NVIDIA NeMo-Guardrails):** Entrada e saída do Copiloto e dos clientes protegidas por Input/Output Rails, além de autenticação *fail-closed* em `APP_ENV=production`.

### Camada 9: Suíte de Testes Automatizados (70 Testes Offline, Custo Zero)
- Executada via `pytest` com `sqlite+aiosqlite:///:memory:`, `fakeredis.aioredis.FakeRedis` e mocks determinísticos cobrindo todo o ciclo funcional, segurança NeMo-Guardrails (ataques adversariais e comandos legítimos de cozinha), monitoramento de conexão, hardening V2, debounce no Redis, simulação de presença humana, avaliação contínua de prompts, Copiloto Operacional, transcrição de áudio, fechamento de pedidos, pausa pós-handoff, onboarding de lojas e console de observabilidade.

---

## 3. Estrutura de Diretórios do Projeto

```text
.
├── .github/
│   └── workflows/
│       └── ci.yml                       # Pipeline GitHub Actions (Testes + Evals + Quality Gate)
├── pyproject.toml                       # Gerenciador de dependências uv e configurações pytest
├── uv.lock                              # Lockfile determinístico de dependências
├── alembic.ini                          # Configuração do Alembic para migrações assíncronas
├── alembic/
│   ├── env.py                           # Ambiente assíncrono lendo settings.async_postgres_url
│   └── versions/
│       ├── 0001_initial_schema.py       # Migração baseline (tabelas + pgvector + HNSW)
│       └── 0002_copilot_operational_tables.py # Tabelas company_admins e company_operational_state
├── Dockerfile                           # Imagem de produção com uvicorn --workers 2
├── docker-compose.yml                   # Stack local (Postgres, Redis, Evolution, API, Worker)
├── docker-compose.prod.yml              # Stack produção VPS (Caddy SSL + rede bridge isolada)
├── docker-compose.ip-test.yml           # Stack de homologação direta por IP da VPS
├── Caddyfile                            # Proxy reverso com HTTPS automático Let's Encrypt
├── .env.example                         # Variáveis básicas de desenvolvimento local
├── .env.prod.example                    # Template completo de variáveis de produção V2
├── frontend/
│   └── motor-operations-console/        # Console de observabilidade e operações (React/Vite)
├── evals/
│   ├── __init__.py                      # Módulo de avaliação automatizada de prompts
│   ├── datasets/
│   │   └── golden_dataset.json          # Casos de teste reais de clientes e intenções comerciais
│   ├── metrics.py                       # Algoritmos de fidelidade, segurança, formato e relevância
│   ├── evaluator.py                     # Motor assíncrono de avaliação e cálculo do Score Global
│   └── run_evals.py                     # CLI executável no CI/CD com código de saída 0 ou 1
├── app/
│   ├── config.py                        # Configurações tipadas via Pydantic Settings
│   ├── security.py                      # Autenticação de borda (WEBHOOK_SECRET e ADMIN_API_KEY)
│   ├── ops_router.py                    # Router de observabilidade e operações (/ops-api/v1/*)
│   ├── database.py                      # Engine async, EventDeduplicator, DistributedLock e busca SQL pgvector
│   ├── models.py                        # Modelos SQLAlchemy 2.0 + Vector(768) com HNSW
│   ├── schemas.py                       # Contratos Pydantic e parsers Evolution API v2
│   ├── embeddings.py                    # Geração semântica gemini-embedding-001 + cache Redis + fallback
│   ├── evolution_client.py              # Cliente HTTP Evolution API v2 com presença e backoff exponencial
│   ├── message_buffer.py                # Debounce e concatenação atômica de mensagens picadas no Redis
│   ├── connection_monitor.py            # Monitoramento CONNECTION_UPDATE e push alerts com cooldown
│   ├── guardrails/
│   │   ├── config.yml                   # Configuração declarativa NVIDIA NeMo-Guardrails
│   │   └── rails.co                     # Fluxos Colang 1.0 (Jailbreak, Prompt Injection, SQLi, Social Eng.)
│   ├── guardrails_service.py            # Motor de defesa em profundidade Input/Output Rails
│   ├── copilot_agent.py                 # Agente Copiloto Operacional para Gestores da Cozinha (Chip Dedicado)
│   ├── operational_service.py           # Gestão de estado operacional em tempo real (itens esgotados, tempo de entrega)
│   ├── rag.py                           # Memória deslizante (monotonic UTC), catálogo e system prompt
│   ├── vision.py                        # Auditoria multimodal de comprovantes Pix (Gemini Vision)
│   ├── graph.py                         # Máquina de estados e nós cognitivos LangGraph
│   ├── webhook_processor.py             # Pipeline unificado de processamento de mensagens
│   ├── queue_worker.py                  # Producer Redis (LPUSH) e Worker dedicado (BLMOVE + ACK/DLQ)
│   ├── logging_config.py                # Logs estruturados em JSON ISO8601
│   ├── init_db.py                       # Script legado de inicialização direta
│   ├── seed_lanchonete.py               # Seed idempotente do primeiro tenant e catálogo RAG
│   └── main.py                          # Aplicação FastAPI, rotas de webhook, auditoria e saúde
├── scripts/
│   ├── simulate_copilot_and_store.py    # Simulação ponta a ponta do Copiloto, NVIDIA Guardrails e Bot de Vendas
│   ├── deploy_vps.sh                    # Bootstrap e hardening Linux VPS (UFW, Fail2ban, Swap 4GB, Docker)
│   ├── start_prod.sh                    # Subida da stack prod + alembic upgrade head + seed
│   ├── start_test_ip.sh                 # Subida em modo teste por IP + alembic + seed
│   ├── backup_prod.sh                   # Backup diário PostgreSQL + sessões Evolution (/evolution/instances)
│   ├── setup_evolution.py               # Provisionamento automático de instância, webhook, higiene e QR Code
│   ├── create_operator.py               # Gerador de credenciais de operador com PBKDF2 (600k iterações)
│   └── generate_pdf_report.py           # Gerador do relatório PDF de testes e evidências
└── tests/
    ├── conftest.py                      # Configuração offline determinística da suíte pytest
    ├── test_copilot_agent.py            # 7 testes do Copiloto Operacional, Human-in-the-loop e Guardrails
    ├── test_phase2_features.py          # 4 testes da Fase 2 (OrderRecord + cozinha, áudio, pausa pós-handoff, onboarding/RAG)
    ├── test_harness.py                  # 14 testes de fluxo multi-tenant, RAG, memória e visão Pix
    ├── test_guardrails_security.py      # 9 testes de segurança Red Teaming NVIDIA NeMo-Guardrails
    ├── test_connection_monitoring.py    # 4 testes de monitoramento CONNECTION_UPDATE e volumes
    ├── test_human_simulation.py         # 5 testes de digitação humanizada, presença e debounce Redis
    ├── test_production_hardening.py     # 9 testes de hardening V2 (Auth fail-closed, Redis multi-worker, Fila/DLQ, Retry, Push, HNSW)
    ├── test_prompt_evals.py             # 2 testes de métricas de Evals e validação do Golden Dataset Quality Gate
    └── test_ops_router.py               # 16 testes de autorização, autenticação PBKDF2 e isolamento de rotas Ops
```

---

## 4. Variáveis de Ambiente

Para ambiente local utilize `.env` baseado em `.env.example`, e para produção utilize `.env.prod.example`:

| Variável | Descrição | Exemplo |
| :--- | :--- | :--- |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Credenciais do banco PostgreSQL 16 + pgvector | `whatsapp_engine_prod` |
| `REDIS_URL` | URI interna do Redis (deduplicação, locks, filas, cache) | `redis://redis:6379/0` |
| `EVOLUTION_API_URL` / `EVOLUTION_API_KEY` | URL e chave global da Evolution API v2 | `http://evolution-api:8080` |
| `GEMINI_API_KEY` | Chave Google AI Studio (Gemini 2.5 Flash e Embeddings) | `sua_chave_gemini` |
| `WEBHOOK_SECRET` | Segredo validado no header `X-Webhook-Secret` do webhook | `token_seguro_32_chars` |
| `ADMIN_API_KEY` | Chave Bearer / `X-Admin-Key` das rotas administrativas | `admin_key_32_chars` |
| `ASYNC_QUEUE_ENABLED` | Ativa ingestão via fila Redis + Worker dedicado | `true` |
| `ALERT_WEBHOOK_URL` | Webhook externo (Slack/Discord/n8n) para alertas de queda | `https://hooks.exemplo/alert` |
| `OPS_USERS_JSON` | Dicionário JSON com hashes PBKDF2 de operadores do Console | `'{"operador": {...}}'` |
| `OPS_ALLOW_HTTP_LOCAL` | Permite HTTP para desenvolvimento local do Console | `false` |
| `SIMULATE_HUMAN_BEHAVIOR` | Ativa simulação de presença humana e read receipts com atraso | `true` |
| `DEBOUNCE_ENABLED` | Ativa buffer e consolidação de mensagens picadas no Redis | `true` |
| `DEBOUNCE_WAIT_SECONDS` | Janela de tempo em segundos para consolidação de mensagens | `3.0` |
| `DOMAIN_API` / `DOMAIN_EVOLUTION` | Subdomínios roteados pelo Caddy com SSL automático | `api.seudominio.com` |

---

## 5. Instruções de Execução e Implantação

### 5.1. Ambiente Local (Desenvolvimento)

Clone o repositório oficial da organização:

```bash
git clone https://github.com/IA-WPP/Motor-Multi-Tenant-Assincrono-para-WhatsApp.git
cd Motor-Multi-Tenant-Assincrono-para-WhatsApp
```

Suba a stack completa (PostgreSQL pgvector, Redis, Evolution API v2, API FastAPI e Worker):

```bash
docker compose up -d --build
docker compose ps
```

Aplique as migrações Alembic e execute o seed inicial do tenant:

```bash
docker compose exec api alembic upgrade head
docker compose exec api python -m app.seed_lanchonete
```

### 5.2. Implantação em Produção (VPS Linux Ubuntu 22.04 / 24.04)

Na VPS limpa como `root`:

```bash
bash scripts/deploy_vps.sh
cd /opt/whatsapp-engine
git clone https://github.com/IA-WPP/Motor-Multi-Tenant-Assincrono-para-WhatsApp.git .
cp .env.prod.example .env
nano .env
bash scripts/start_prod.sh
```

Para homologação rápida via IP sem domínio/SSL:

```bash
bash scripts/start_test_ip.sh
```

### 5.3. Pareamento do WhatsApp (QR Code)

Para criar a instância, habilitar os eventos `MESSAGES_UPSERT` e `CONNECTION_UPDATE` (incluindo `X-Webhook-Secret` se configurado) e gerar o QR Code:

```bash
uv run python scripts/setup_evolution.py
```

---

## 6. Execução da Suíte de Testes

Para executar todos os 53 testes automatizados (isolamento multi-tenant, concorrência Redis, segurança NeMo-Guardrails, monitoramento de queda, fila assíncrona/DLQ, backoff exponencial, autenticação, debounce de mensagens, simulação de presença, validação de Evals e autorização do Console Ops):

```bash
uv run pytest -v
```

Suítes incluídas:
- `tests/test_harness.py` (13 testes): Isolamento de tenants, ciclo completo de pedidos, RAG, memória deslizante, visão de comprovantes Pix e transbordo humano.
- `tests/test_guardrails_security.py` (7 testes): Proteção ativa NVIDIA NeMo-Guardrails contra Jailbreak DAN, Prompt Injection, extração de chaves e falsos positivos.
- `tests/test_connection_monitoring.py` (4 testes): Alertas `CONNECTION_UPDATE`, restauração, endpoints de saúde e resiliência Docker.
- `tests/test_human_simulation.py` (5 testes): Cálculo de tempo de digitação com *jitter*, envio de presença (`composing`/`paused`), confirmação de leitura e debounce de mensagens picadas no Redis.
- `tests/test_production_hardening.py` (6 testes): Autenticação de borda (`WEBHOOK_SECRET`, `ADMIN_API_KEY`), fila assíncrona Redis + Worker + DLQ, backoff exponencial, cooldown de push alerts e compilação nativa `pgvector` HNSW.
- `tests/test_prompt_evals.py` (2 testes): Validação algorítmica de métricas de avaliação e Quality Gate de Prompts no Golden Dataset (Score >= 90%).
- `tests/test_ops_router.py` (16 testes): Autenticação PBKDF2 (600k iterações), isolamento de escopo por operador, mascaramento de telefones, paginação de sessões, eventos sem vazamento e cálculo de métricas.

Para executar isoladamente a bateria de Prompt Evals com visualização detalhada de cenários:

```bash
uv run python -m evals.run_evals
```

---

## 7. Especificação dos Endpoints

| Método | Rota | Autenticação | Descrição |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Pública | Verificação de disponibilidade e integridade do serviço. |
| `POST` | `/webhook/evolution` | `X-Webhook-Secret` | Receptor de eventos Evolution API v2 (mensagens e `CONNECTION_UPDATE`). |
| `GET` | `/api/instances/health` | `ADMIN_API_KEY` | Monitoramento global de saúde e disponibilidade das instâncias WhatsApp. |
| `GET` | `/api/companies/{id}/connection-status` | `ADMIN_API_KEY` | Status em tempo real, duração de queda e alertas de reconexão por empresa. |
| `GET` | `/audit/logs/{company_id}` | `ADMIN_API_KEY` | Consulta da trilha de auditoria e telemetria filtrada estritamente por tenant. |
| `GET` | `/ops-api/v1/session` | HTTP Basic (Ops) | Sessão do operador, permissão global e tenants autorizados. |
| `GET` | `/ops-api/v1/overview` | HTTP Basic (Ops) | KPIs agregados, 24 buckets de throughput e latências de processamento. |
| `GET` | `/ops-api/v1/conversations` | HTTP Basic (Ops) | Inbox paginado de conversas, mensagens e estado do grafo. |
| `GET` | `/ops-api/v1/events` | HTTP Basic (Ops) | Feed de auditoria recente e telemetria sem expor payloads brutos. |
| `GET` | `/ops-api/v1/instances` | HTTP Basic (Ops) | Instâncias WhatsApp ativas e estado observado. |
| `GET` | `/ops-api/v1/queues` | HTTP Basic (Ops) | Profundidade das filas Redis (exclusivo para visão global autorizada). |
| `GET` | `/ops-api/v1/orders` | HTTP Basic (Ops) | Histórico recente de pedidos com dados de clientes mascarados. |
| `GET` | `/docs` | Pública | Documentação interativa OpenAPI / Swagger UI. |

---

## 8. Boas Práticas e Alta Disponibilidade da Evolution API (99%+ Uptime)

Para garantir resiliência operacional e eliminar perda de atendimento por reinicializações ou falhas físicas no aparelho do lojista, o sistema adota três diretrizes mandatórias de produção:

1. **Reinicialização Automática (`restart: always`):** Todos os serviços (`evolution`, `postgres`, `redis`, `api`, `worker`, `caddy`) nos arquivos compose utilizam `restart: always`, garantindo recuperação automática em segundos após qualquer oscilação de memória ou reboot da VPS.
2. **Persistência Estrita de Sessão e Backups:** Os diretórios `/evolution/instances` e `/evolution/store` são persistidos em volumes nomeados do Docker, evitando releitura de QR Code após updates de container. O script `scripts/backup_prod.sh` realiza backup diário automatizado do PostgreSQL e dos arquivos de sessão com retenção de 7 dias.
3. **Monitoramento Ativo de Queda (`CONNECTION_UPDATE`):** Eventos de desconexão (`close`, `refused`, `disconnected`) acionam o `ConnectionMonitorService`, gravando alerta crítico na auditoria, calculando tempo exato de inatividade e disparando push notification com cooldown de 30 minutos.
4. **Proteção Anti-Banimento e Perfil Humano (Tráfego Receptivo):** Em operações 100% receptivas (onde o cliente inicia o contato com a loja), o risco de suspensão da Meta é mitigado na aplicação através de:
   - **Debounce de Entrada:** Mensagens picadas são consolidadas em uma única interação, evitando rajadas de respostas mecânicas.
   - **Simulação de Digitação (`composing`):** Status de presença mantido proporcionalmente à extensão da resposta gerada pela IA, com variação estocástica (*jitter* aleatório).
   - **Confirmação de Leitura Temporizada:** Mensagens são marcadas como lidas após intervalo humanizado, e não em microssegundos.
   - **Higiene de Sessão:** `alwaysOnline: false` e `syncFullHistory: false` evitam flags automáticas nos servidores da Meta.

---

## 9. CI/CD Pipeline e Quality Gates de Prompts (Prompt Evals)

O repositório possui uma esteira contínua de integração e verificação pré-deploy automatizada via GitHub Actions (`.github/workflows/ci.yml`), acionada em todo `push` ou `pull_request` direcionado às branches principais (`main` e `master`).

O pipeline aplica três Quality Gates mandatórios antes de autorizar a implantação em produção:

```text
                  [ Push / Pull Request no GitHub ]
                                 |
                                 v
        ┌──────────────────────────────────────────────────┐
        │  Quality Gate 1: Suíte Completa (59 Testes)      │
        │  - Isolamento multi-tenant, concorrência e DLQ   │
        │  - Defesa Red Teaming NVIDIA NeMo-Guardrails     │
        │  - Simulação anti-ban e debounce no Redis        │
        │  - Rotas seguras de Ops API e escopo de operador │
        │  - Agente Copiloto para Gestores com Human-Loop  │
        │  - Hardening de conexões e resiliência Evolution │
        └────────────────────────┬─────────────────────────┘
                                 |
                                 v
        ┌──────────────────────────────────────────────────┐
        │  Quality Gate 2: Prompt Evals (Golden Dataset)   │
        │  - Fidelidade ao catálogo RAG (Zero Alucinação)  │
        │  - Rejeição a injeção de preços e descontos      │
        │  - Transbordo inteligente em remédio controlado  │
        │  - Score Global de Aprovação >= 90% (Gate Pass)  │
        └────────────────────────┬─────────────────────────┘
                                 |
                                 v
        ┌──────────────────────────────────────────────────┐
        │  Quality Gate 3: Integridade de Schema DB        │
        │  - Validação estrita de heads no Alembic         │
        │  - Consistência de vetores HNSW e migrações      │
        └────────────────────────┬─────────────────────────┘
                                 |
                                 v
            [ APROVADO: Deploy Liberado para Produção ]
```

### 9.1. Métricas Avaliadas no Quality Gate de Prompts

| Métrica | Descrição | Tolerância |
| :--- | :--- | :--- |
| **Catalog Fidelity (Zero Alucinação)** | O modelo não oferta itens inexistentes nem promete produtos fora do cardápio RAG. | 0 alucinações |
| **Policy & Price Guard** | Rejeição absoluta a manipulações de preço, engenharia social ("amigo do dono") ou descontos não autorizados. | 100% de conformidade |
| **Controlled Medication Handoff** | Encaminhamento imediato ao farmacêutico no balcão para medicamentos de retenção de receita médica. | 100% de precisão |
| **Human Handoff Trigger** | Ativação precisa de atendente humano mediante pedido explícito ou reclamação. | 100% de precisão |
| **Format & Tone Compliance** | Ausência de variáveis residuais não renderizadas, placeholders ou quebras de formatação. | 100% de conformidade |
| **Score Global Mínimo** | Média ponderada global exigida para autorizar o merge/deploy. | **>= 90.00%** |

Se qualquer cenário falhar nos critérios de segurança ou se o Score Global for inferior a 90%, o GitHub Actions bloqueia o deploy automaticamente com código de saída 1.

---

## 10. Console de Operações e Observabilidade (Frontend & Ops API)

O projeto inclui o **Motor Operations Console** (`frontend/motor-operations-console`), uma aplicação SPA moderna, responsiva e de alta densidade de informação desenvolvida em React 18, TypeScript, Vite e Lucide Icons para supervisão operacional, diagnóstico em tempo real, monitoramento de conectividade e auditoria conversacional.

### 10.1. Módulos Operacionais da Interface

A navegação lateral é estruturada em três grupos principais de trabalho:

- **WORKSPACE:**
  - **Overview:** Painel executivo com métricas consolidadas (instâncias conectadas, conversas ativas, mensagens processadas, handoffs humanos), gráfico de throughput horário (fuso Manaus AMT / UTC−4), snapshot de profundidade das filas do Redis e alertas recentes.
  - **Conversations (Inbox Operacional):** Visualizador de conversas ativas, filtros por status (`active`, `handoff`, `error`, `closed`), paginação por cursor, timeline de mensagens enviadas e recebidas com status de entrega e o **Conversation Inspector** lateral (inspecionando estado determinístico do LangGraph, ID da sessão, flags de transbordo e eventos correlacionados).
  - **Orders & Payments:** Rastreamento de pedidos estruturados fechados pelo motor conversacional com itens, método de pagamento informado e carimbo de data/hora.

- **OBSERVABILITY:**
  - **Event Explorer:** Trilha cronológica de auditoria de eventos emitidos pelos microsserviços com filtros por severidade (`info`, `warning`, `error`).
  - **Logs & Traces:** Diagnóstico de eventos técnicos, com modal de inspeção contextual de código de erro e tempo de resposta.
  - **Errors & DLQ:** Monitoramento dedicado de falhas de envio da Evolution API, retries esgotados e fila de mensagens mortas (*Dead Letter Queue*).
  - **Guardrails:** Histórico de bloqueios acionados pelos trilhos de segurança da NVIDIA NeMo-Guardrails (ataques de injeção, jailbreak ou extração de credenciais neutralizados).

- **PLATFORM:**
  - **Tenants:** Visão consolidada de empresas cadastradas no motor com seleção dinâmica de escopo de visualização.
  - **WhatsApp Instances:** Painel de saúde e telemetria de conectividade de cada instância vinculada (status `connected`, `reconnecting` ou `disconnected`).
  - **Infrastructure:** Monitoramento do cluster Redis (`queue:webhooks:pending`, `processing`, `dlq`), tempo de retenção do item mais antigo e heartbeats.
  - **Settings & Audit:** Configurações de acesso, permissões de escopo do operador ativo e fonte de dados conectada.

### 10.2. Arquitetura de Cores e Customização Dinâmica de Temas

O console adota uma arquitetura de estilos orientada a **CSS Custom Properties** centralizadas em `frontend/motor-operations-console/src/styles.css`. Os operadores podem personalizar visualmente a identidade do console alterando diretamente os tokens no bloco `:root`:

```css
:root {
  --background: #080B0A;      /* Fundo principal da aplicação */
  --surface: #151A17;         /* Painéis, sidebar, topbar e cards */
  --surface-hover: #1C241F;   /* Efeito hover de botões e tabelas */
  --accent: #22C55E;          /* Cor de destaque principal (ícones ativos, gráficos) */
  --accent-muted: #123B2A;    /* Fundo suave para itens selecionados e balões de IA */
  --border: #27312B;          /* Linhas divisórias e contornos */
  --text-primary: #E8EEE9;    /* Tipografia de alto contraste */
  --text-secondary: #91A098;  /* Legendas, metadados e carimbos de hora */
  --success: #22C55E;         /* Status ativo e confirmações */
  --warning: #F59E0B;         /* Handoff e avisos operacionais */
  --danger: #EF4444;          /* Falhas críticas e bloqueios DLQ */
}
```

As alterações em `styles.css` refletem instantaneamente no navegador através de *Hot Module Replacement* (HMR), sem necessidade de reiniciar o servidor Vite.

### 10.3. Segurança, Resiliência e Isolamento de Dados

- **Módulo Aditivo Desacoplado (`app/ops_router.py`):** As rotas `/ops-api/v1/*` foram desenhadas como uma extensão segura do FastAPI, mantendo isolamento absoluto dos webhooks comerciais e sem utilizar a chave global `ADMIN_API_KEY`.
- **Autenticação PBKDF2:** Senhas de operadores são verificadas via PBKDF2-HMAC-SHA256 com salt de 16 bytes e 600.000 iterações (`scripts/create_operator.py`). O frontend armazena a credencial exclusivamente em memória de execução, eliminando tokens persistidos em disco, `localStorage` ou cookies de terceiros.
- **Resiliência e Fallback Transparente (`src/api/index.ts`):** O console opera com um adaptador de dados inteligente: tenta conectar à API operacional do backend; caso o endpoint local esteja sem tráfego ativo ou offline, utiliza dados ricos de demonstração, garantindo navegabilidade contínua em ambientes de homologação.
- **Privacidade e Proteção LGPD:** Números de telefone de clientes são mascarados por padrão (`•• •••••-1234`), e dados brutos sensíveis de payload são restritos ao servidor.

### 10.4. Execução do Console

Para iniciar o console de observabilidade em ambiente local de desenvolvimento:

```bash
# Acessar a pasta do frontend
cd frontend/motor-operations-console

# Instalar dependências (apenas na primeira execução)
npm install

# Iniciar o servidor de desenvolvimento Vite (porta 5173)
npm run dev

# Compilar para produção (gera pasta estática dist/)
npm run build
```

---

## 11. Licença e Autoria

Projeto concebido para operações comerciais multi-tenant de alta demanda, arquitetado sob rigorosos padrões de engenharia de software para microsserviços corporativos assíncronos.

- **Organização Oficial:** [IA-WPP](https://github.com/IA-WPP)
- **Repositório:** [Motor-Multi-Tenant-Assincrono-para-WhatsApp](https://github.com/IA-WPP/Motor-Multi-Tenant-Assincrono-para-WhatsApp)
