from contextlib import asynccontextmanager
import logging
from typing import Any, Dict, Optional

import redis.asyncio as aioredis
from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.connection_monitor import connection_monitor
from app.database import EventDeduplicator, get_db
from app.evolution_client import fetch_evolution_media_base64, send_whatsapp_message
from app.graph import build_bot_graph
from app.logging_config import log_audit_event
from app.models import AuditLog, Company
from app.queue_worker import enqueue_webhook_event
from app.schemas import EvolutionMessagePayload
from app.security import verify_admin_api_key, verify_webhook_secret
from app.vision import extract_receipt_info, transcribe_audio_base64
from app.webhook_processor import process_webhook_payload

logger = logging.getLogger("whatsapp_engine.main")

# Cliente Redis global para produção
redis_client: Optional[aioredis.Redis] = None
bot_graph = build_bot_graph()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Gerencia ciclo de vida dos recursos compartilhados (Redis, Graph, etc.)."""
    global redis_client
    try:
        redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    except Exception:
        # Permite subir mesmo se o Redis externo não estiver de pé imediatamente
        pass

    yield

    if redis_client:
        await redis_client.aclose()


app = FastAPI(
    title="Motor Multi-Tenant WhatsApp",
    description="Microsserviço assíncrono para automação de atendimento, catálogos (RAG) e fechamento de pedidos.",
    version="0.2.0",
    lifespan=lifespan,
)


def get_redis_client():
    """Dependency injection para o cliente Redis."""
    global redis_client
    return redis_client


# Inclusão do Console de Operações e Observabilidade (Rotas /ops-api/v1/*)
from app.ops_router import create_ops_router

app.include_router(create_ops_router(get_redis_client))


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "ok", "service": "whatsapp-multi-tenant-engine"}


@app.post("/webhook/evolution", dependencies=[Depends(verify_webhook_secret)])
async def evolution_webhook(
    payload: EvolutionMessagePayload,
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis_client),
):
    """
    Endpoint principal para recebimento de webhooks da Evolution API v2.
    Em modo assíncrono (ASYNC_QUEUE_ENABLED=True), valida, deduplica e enfileira no Redis em <20ms.
    Em modo inline, orquestra diretamente o pipeline completo de resposta.
    """
    # 0. Monitoramento de Queda e Conectividade do WhatsApp (CONNECTION_UPDATE)
    if payload.is_connection_update():
        return await connection_monitor.handle_connection_update(payload, db, redis)

    # 1. Filtro de mensagens emitidas pelo bot e de grupos do WhatsApp
    if payload.is_from_me() or payload.is_group():
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ignored", "reason": "outbound_or_group"}
        )

    instance_name = payload.get_instance_name()
    phone_number = payload.get_phone_number()
    message_id = payload.get_message_id()

    log_audit_event(
        event_type="INBOUND_WEBHOOK_RECEIVED",
        phone_number=phone_number,
        details={"instance": instance_name, "message_id": message_id, "is_media": payload.is_image_or_document()}
    )

    if not instance_name or not phone_number:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ignored", "reason": "missing_instance_or_phone"}
        )

    # 2. Modo de Escala Assíncrona: Deduplica na borda e publica na fila Redis (<20ms)
    if settings.ASYNC_QUEUE_ENABLED and redis:
        if message_id:
            deduplicator = EventDeduplicator(redis)
            is_new = await deduplicator.check_and_set(message_id, ttl_seconds=300)
            if not is_new:
                log_audit_event(
                    event_type="EVENT_DEDUPLICATED",
                    phone_number=phone_number,
                    details={"message_id": message_id, "action": "ignored"}
                )
                return JSONResponse(
                    status_code=status.HTTP_200_OK,
                    content={"status": "ignored", "reason": "duplicate_event"}
                )

        await enqueue_webhook_event(redis, payload.model_dump())
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "queued", "message_id": message_id, "instance": instance_name}
        )

    # 3. Modo Inline Direto (testes ou execução single-process)
    status_code, content = await process_webhook_payload(
        payload=payload,
        db=db,
        redis=redis,
        bot_graph=bot_graph,
        skip_dedup=False,
        await_send=False,
        extract_receipt_fn=extract_receipt_info,
    )
    return JSONResponse(status_code=status_code, content=content)


@app.get(
    "/audit/logs/{company_id_or_instance}",
    dependencies=[Depends(verify_admin_api_key)],
)
async def get_audit_trail(
    company_id_or_instance: str,
    limit: int = 50,
    db: AsyncSession = Depends(get_db)
):
    """
    Recupera os registros de auditoria filtrados estritamente pelo tenant.
    Permite busca por UUID da empresa ou instance_name da Evolution API.
    """
    stmt_comp = select(Company).where(
        (Company.id == company_id_or_instance) | (Company.instance_name == company_id_or_instance)
    )
    res_comp = await db.execute(stmt_comp)
    company = res_comp.scalar_one_or_none()

    if not company:
        raise HTTPException(status_code=404, detail="Empresa não localizada.")

    stmt = (
        select(AuditLog)
        .where(AuditLog.company_id == company.id)
        .order_by(AuditLog.created_at.desc())
        .limit(min(limit, 200))
    )
    result = await db.execute(stmt)
    logs = result.scalars().all()

    return {
        "company_id": company.id,
        "company_name": company.name,
        "total_returned": len(logs),
        "logs": [
            {
                "id": l.id,
                "event_type": l.event_type,
                "phone_number": l.phone_number,
                "payload": l.payload,
                "execution_time_ms": l.execution_time_ms,
                "created_at": l.created_at.isoformat() if l.created_at else None,
            }
            for l in logs
        ]
    }


@app.get(
    "/api/companies/{company_id_or_instance}/connection-status",
    dependencies=[Depends(verify_admin_api_key)],
)
async def get_company_connection_status(
    company_id_or_instance: str,
    db: AsyncSession = Depends(get_db),
):
    """
    Retorna o status de conexão em tempo real da instância WhatsApp da empresa.
    Informa se está conectado (open), desconectado (close/refused), tempo de queda e se requer alerta.
    """
    stmt = select(Company).where(
        (Company.id == company_id_or_instance) | (Company.instance_name == company_id_or_instance)
    )
    res = await db.execute(stmt)
    company = res.scalar_one_or_none()

    if not company:
        raise HTTPException(status_code=404, detail="Empresa não localizada.")

    return connection_monitor.get_status_summary(company)


@app.get(
    "/api/instances/health",
    dependencies=[Depends(verify_admin_api_key)],
)
async def get_all_instances_health(
    db: AsyncSession = Depends(get_db),
):
    """
    Retorna o relatório global de saúde de todas as instâncias WhatsApp ativas.
    Permite aos operadores detectar rapidamente lojistas desconectados ou sem bateria.
    """
    stmt = select(Company).where(Company.active.is_(True))
    res = await db.execute(stmt)
    companies = res.scalars().all()

    summaries = [connection_monitor.get_status_summary(c) for c in companies]
    offline_count = sum(
        1 for s in summaries if not s["is_connected"] and s["connection_status"] in connection_monitor.OFFLINE_STATES
    )

    return {
        "total_instances": len(summaries),
        "online_instances": len(summaries) - offline_count,
        "offline_instances": offline_count,
        "requires_attention": offline_count > 0,
        "instances": summaries,
    }


# =====================================================================
# ROTAS DO COPILOTO OPERACIONAL (SUPORTE PARA GESTORES VIA WHATSAPP)
# =====================================================================

@app.post("/webhook/copilot", dependencies=[Depends(verify_webhook_secret)])
async def copilot_webhook(
    payload: EvolutionMessagePayload,
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis_client),
):
    """
    Endpoint dedicado para o Copiloto Operacional (Canal Oficial dos Gestores e Cozinha).
    Recebe comandos em linguagem natural de administradores autorizados e atualiza a operação da loja.
    """
    if payload.is_from_me() or payload.is_group():
        return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "ignored", "reason": "outbound_or_group"})

    sender_phone = payload.get_phone_number()
    message_text = payload.get_text_content() or ""

    if not message_text.strip() and payload.is_audio():
        instance_name_audio = payload.get_instance_name() or "ops-copilot"
        audio_b64 = payload.get_inline_audio_base64()
        if not audio_b64:
            audio_b64 = await fetch_evolution_media_base64(
                instance_name_audio, (payload.data or {}).get("message", {})
            )
        if audio_b64:
            transcribed = await transcribe_audio_base64(
                audio_b64,
                mime_type=payload.get_audio_mime_type(),
            )
            if transcribed:
                message_text = transcribed

    if not message_text.strip():
        return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "empty_message"})

    from app.copilot_agent import CopilotAgent
    response_text = await CopilotAgent.process_message(db, sender_phone, message_text, redis=redis)
    await db.commit()

    # Dispara a resposta de volta ao gestor pelo WhatsApp da plataforma
    instance_name = payload.get_instance_name() or "ops-copilot"
    try:
        await send_whatsapp_message(instance_name, sender_phone, response_text)
    except Exception as e:
        logger.warning(f"[Copilot] Não foi possível despachar resposta via WhatsApp: {e}")

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "processed", "sender": sender_phone, "response": response_text}
    )


@app.post("/admin/companies/{company_id}/admins", dependencies=[Depends(verify_admin_api_key)])
async def register_company_admin(
    company_id: str,
    payload: Dict[str, Any],
    db: AsyncSession = Depends(get_db)
):
    """Cadastra um gestor autorizado a operar a loja via Copiloto."""
    from app.models import CompanyAdmin
    from app.operational_service import normalize_phone

    phone = normalize_phone(payload.get("phone_number", ""))
    name = payload.get("name", "Gestor")
    role = payload.get("role", "gerente")

    if not phone:
        raise HTTPException(status_code=400, detail="Número de telefone obrigatório.")

    # Verifica se a empresa existe
    comp_res = await db.execute(select(Company).where(Company.id == company_id))
    company = comp_res.scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Empresa não localizada.")

    admin = CompanyAdmin(
        company_id=company.id,
        phone_number=phone,
        name=name,
        role=role,
        active=True
    )
    db.add(admin)
    await db.commit()
    await db.refresh(admin)
    return {"status": "created", "admin_id": admin.id, "phone_number": admin.phone_number, "name": admin.name}


# =====================================================================
# ROTAS DE ONBOARDING, CATÁLOGO RAG E RETOMADA DE BOT (FASE 2 SAAS)
# =====================================================================

@app.get("/admin/companies", dependencies=[Depends(verify_admin_api_key)])
async def list_companies(db: AsyncSession = Depends(get_db)):
    """Lista todas as empresas/tenants cadastradas na plataforma."""
    res = await db.execute(select(Company).order_by(Company.created_at.desc()))
    companies = res.scalars().all()
    return {
        "total": len(companies),
        "companies": [
            {
                "id": c.id,
                "owner_id": c.owner_id,
                "name": c.name,
                "instance_name": c.instance_name,
                "segment": c.segment,
                "phone_number": c.phone_number,
                "active": c.active,
                "settings": c.settings,
            }
            for c in companies
        ],
    }


@app.post("/admin/companies", dependencies=[Depends(verify_admin_api_key)], status_code=status.HTTP_201_CREATED)
async def create_company(payload: Dict[str, Any], db: AsyncSession = Depends(get_db)):
    """Cadastra uma nova empresa/negócio local para operação multi-tenant."""
    name = str(payload.get("name") or "").strip()
    instance_name = str(payload.get("instance_name") or "").strip()
    segment = str(payload.get("segment") or "pizzaria_lanches").strip()
    owner_id = str(payload.get("owner_id") or "platform").strip()
    phone_number = payload.get("phone_number")
    comp_settings = payload.get("settings") if isinstance(payload.get("settings"), dict) else {}

    if not name or not instance_name:
        raise HTTPException(status_code=400, detail="Campos 'name' e 'instance_name' são obrigatórios.")

    existing = (
        await db.execute(select(Company).where(Company.instance_name == instance_name))
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="Já existe empresa com esse instance_name.")

    company = Company(
        owner_id=owner_id,
        name=name,
        instance_name=instance_name,
        segment=segment,
        phone_number=phone_number,
        settings=comp_settings,
        active=bool(payload.get("active", True)),
    )
    db.add(company)
    await db.commit()
    await db.refresh(company)
    return {
        "status": "created",
        "company_id": company.id,
        "name": company.name,
        "instance_name": company.instance_name,
        "segment": company.segment,
    }


@app.patch("/admin/companies/{company_id}", dependencies=[Depends(verify_admin_api_key)])
async def update_company(company_id: str, payload: Dict[str, Any], db: AsyncSession = Depends(get_db)):
    """Atualiza dados cadastrais, status ou settings de uma empresa existente."""
    company = (await db.execute(select(Company).where(Company.id == company_id))).scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Empresa não localizada.")

    if "name" in payload and payload["name"]:
        company.name = str(payload["name"]).strip()
    if "segment" in payload and payload["segment"]:
        company.segment = str(payload["segment"]).strip()
    if "phone_number" in payload:
        company.phone_number = payload["phone_number"]
    if "active" in payload:
        company.active = bool(payload["active"])
    if "settings" in payload and isinstance(payload["settings"], dict):
        merged = dict(company.settings or {})
        merged.update(payload["settings"])
        company.settings = merged

    await db.commit()
    await db.refresh(company)
    return {
        "status": "updated",
        "company_id": company.id,
        "name": company.name,
        "active": company.active,
        "settings": company.settings,
    }


@app.get("/admin/companies/{company_id}/catalog", dependencies=[Depends(verify_admin_api_key)])
async def list_company_catalog(company_id: str, db: AsyncSession = Depends(get_db)):
    """Lista todos os itens de catálogo RAG cadastrados para a empresa."""
    from app.models import KnowledgeChunk

    company = (await db.execute(select(Company).where(Company.id == company_id))).scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Empresa não localizada.")

    res = await db.execute(
        select(KnowledgeChunk)
        .where(KnowledgeChunk.company_id == company_id)
        .order_by(KnowledgeChunk.created_at.desc())
    )
    chunks = res.scalars().all()
    return {
        "company_id": company_id,
        "total": len(chunks),
        "items": [
            {
                "id": ch.id,
                "content": ch.content,
                "metadata_info": ch.metadata_info,
                "created_at": ch.created_at.isoformat() if ch.created_at else None,
            }
            for ch in chunks
        ],
    }


@app.post("/admin/companies/{company_id}/catalog", dependencies=[Depends(verify_admin_api_key)], status_code=status.HTTP_201_CREATED)
async def add_company_catalog_items(
    company_id: str,
    payload: Dict[str, Any],
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis_client),
):
    """Adiciona um ou mais itens ao catálogo vetorial RAG da empresa gerando embeddings automaticamente."""
    from app.embeddings import generate_semantic_embedding
    from app.models import KnowledgeChunk

    company = (await db.execute(select(Company).where(Company.id == company_id))).scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Empresa não localizada.")

    raw_items = payload.get("items")
    if raw_items is None:
        raw_items = [{"content": payload.get("content", ""), "metadata_info": payload.get("metadata_info", {})}]

    if not isinstance(raw_items, list) or not raw_items:
        raise HTTPException(status_code=400, detail="Informe 'content' ou lista 'items' não vazia.")

    created_ids = []
    api_key = (company.settings or {}).get("gemini_api_key")
    for item in raw_items:
        content = str((item or {}).get("content") or "").strip()
        if not content:
            continue
        meta = (item or {}).get("metadata_info")
        if not isinstance(meta, dict):
            meta = {}
        emb = await generate_semantic_embedding(content, api_key=api_key, redis_client=redis)
        chunk = KnowledgeChunk(
            company_id=company_id,
            content=content,
            metadata_info=meta,
            embedding=emb,
        )
        db.add(chunk)
        await db.flush()
        created_ids.append(chunk.id)

    if not created_ids:
        raise HTTPException(status_code=400, detail="Nenhum item válido com 'content' foi informado.")

    await db.commit()
    return {"status": "created", "company_id": company_id, "created_count": len(created_ids), "chunk_ids": created_ids}


@app.delete("/admin/companies/{company_id}/catalog/{chunk_id}", dependencies=[Depends(verify_admin_api_key)])
async def delete_company_catalog_item(
    company_id: str,
    chunk_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Remove um item do catálogo RAG garantindo isolamento por company_id."""
    from app.models import KnowledgeChunk

    chunk = (
        await db.execute(
            select(KnowledgeChunk).where(
                KnowledgeChunk.id == chunk_id,
                KnowledgeChunk.company_id == company_id,
            )
        )
    ).scalar_one_or_none()
    if not chunk:
        raise HTTPException(status_code=404, detail="Item de catálogo não localizado para esta empresa.")

    await db.delete(chunk)
    await db.commit()
    return {"status": "deleted", "chunk_id": chunk_id}


@app.post("/admin/companies/{company_id}/sessions/{phone_number}/resume-bot", dependencies=[Depends(verify_admin_api_key)])
async def resume_customer_bot_session(
    company_id: str,
    phone_number: str,
    db: AsyncSession = Depends(get_db),
):
    """Encerra o transbordo humano (human_handoff=False) devolvendo o atendimento do cliente para o bot."""
    from app.models import CustomerSession
    from app.operational_service import normalize_phone

    clean_phone = normalize_phone(phone_number)
    sess = (
        await db.execute(
            select(CustomerSession).where(
                CustomerSession.company_id == company_id,
                CustomerSession.phone_number == clean_phone,
            )
        )
    ).scalar_one_or_none()

    if not sess:
        raise HTTPException(status_code=404, detail="Sessão do cliente não localizada.")

    data = dict(sess.session_data or {})
    data["human_handoff"] = False
    sess.session_data = data
    await db.commit()
    return {"status": "resumed", "company_id": company_id, "phone_number": clean_phone, "human_handoff": False}

