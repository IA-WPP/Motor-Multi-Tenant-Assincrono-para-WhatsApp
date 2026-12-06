import uuid
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage
from sqlalchemy import select

from app.config import settings
from app.main import app
from app.models import Company, CompanyAdmin, KnowledgeChunk, OrderRecord
from tests.test_harness import TestingSessionLocal


@pytest.mark.asyncio
async def test_pizzaria_ai_reasoning_creates_order_and_dispatches_kitchen(monkeypatch):
    """
    Valida que quando o LLM emite a tag oculta <!--ORDER_JSON:...--> ao fechar um pedido:
    1. A tag é removida antes de responder ao cliente.
    2. Um OrderRecord real é persistido no banco.
    3. A comanda é disparada para whatsapp_cozinha.
    """
    monkeypatch.setattr(settings, "WEBHOOK_SECRET", "")
    comp_id = f"comp-order-{uuid.uuid4()}"
    inst_name = f"inst_order_{uuid.uuid4().hex[:8]}"
    kitchen_phone = "5511999990000"
    customer_phone = "5511977771122"

    async with TestingSessionLocal() as db:
        db.add(
            Company(
                id=comp_id,
                owner_id="augusto",
                name="Pizzaria Pedido Real",
                instance_name=inst_name,
                segment="pizzaria_lanches",
                active=True,
                settings={"whatsapp_cozinha": kitchen_phone},
            )
        )
        await db.commit()

    llm_reply = (
        "Perfeito! Seu pedido de 1 Pizza Calabresa Grande foi confirmado para Rua das Flores, 123 (Pix). "
        "Já enviamos para a cozinha!\n"
        '<!--ORDER_JSON:{"items":[{"descricao":"Pizza Calabresa Grande","quantidade":1}],"delivery_address":"Rua das Flores, 123","payment_method":"Pix"}-->'
    )
    mock_llm = AsyncMock()
    mock_llm.ainvoke.return_value = AIMessage(content=llm_reply)

    dispatched_calls = []

    async def fake_send(**kwargs):
        dispatched_calls.append(kwargs)
        return True

    payload = {
        "event": "messages.upsert",
        "instance": inst_name,
        "data": {
            "key": {"remoteJid": f"{customer_phone}@s.whatsapp.net", "fromMe": False, "id": f"ORD-{uuid.uuid4()}"},
            "pushName": "Marcos Lima",
            "message": {"conversation": "Pode fechar 1 calabresa grande na Rua das Flores 123 no Pix"},
        },
    }

    transport = ASGITransport(app=app)
    with patch("app.graph.ChatGoogleGenerativeAI", return_value=mock_llm), \
         patch("app.webhook_processor.simulate_human_typing_and_send", side_effect=fake_send):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post("/webhook/evolution", json=payload)

    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "processed"
    assert data.get("order_id") is not None
    assert "ORDER_JSON" not in data["response"]
    assert "Rua das Flores, 123" in data["response"]

    # Verifica OrderRecord no banco
    async with TestingSessionLocal() as db:
        order = (
            await db.execute(select(OrderRecord).where(OrderRecord.id == data["order_id"]))
        ).scalar_one_or_none()
        assert order is not None
        assert order.company_id == comp_id
        assert order.delivery_address == "Rua das Flores, 123"
        assert order.payment_method == "Pix"
        assert order.items[0]["descricao"] == "Pizza Calabresa Grande"

    # Verifica disparo para a cozinha e para o cliente
    phones_sent = [c["phone_number"] for c in dispatched_calls]
    assert kitchen_phone in phones_sent
    assert customer_phone in phones_sent


@pytest.mark.asyncio
async def test_human_handoff_pauses_bot_until_resumed(monkeypatch):
    """
    Valida que após human_handoff=True:
    1. Novas mensagens do cliente não recebem resposta automática do robô.
    2. Ao chamar /admin/companies/{id}/sessions/{phone}/resume-bot, o bot volta a responder.
    """
    monkeypatch.setattr(settings, "WEBHOOK_SECRET", "")
    monkeypatch.setattr(settings, "ADMIN_API_KEY", "adm-handoff-key")
    comp_id = f"comp-hf-{uuid.uuid4()}"
    inst_name = f"inst_hf_{uuid.uuid4().hex[:8]}"
    customer_phone = "5511966665544"

    async with TestingSessionLocal() as db:
        db.add(
            Company(
                id=comp_id,
                owner_id="augusto",
                name="Pizzaria Handoff",
                instance_name=inst_name,
                segment="pizzaria_lanches",
                active=True,
            )
        )
        await db.commit()

    transport = ASGITransport(app=app)
    with patch("app.webhook_processor.simulate_human_typing_and_send", new_callable=AsyncMock):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Cliente pede atendente humano
            r1 = await client.post(
                "/webhook/evolution",
                json={
                    "event": "messages.upsert",
                    "instance": inst_name,
                    "data": {
                        "key": {"remoteJid": f"{customer_phone}@s.whatsapp.net", "fromMe": False, "id": f"HF1-{uuid.uuid4()}"},
                        "message": {"conversation": "Quero falar com atendente humano"},
                    },
                },
            )
            assert r1.status_code == 200
            assert r1.json()["human_handoff"] is True
            assert "atendente humano" in r1.json()["response"].lower()

            # 2. Segunda mensagem enquanto está em atendimento humano -> bot fica em silêncio
            r2 = await client.post(
                "/webhook/evolution",
                json={
                    "event": "messages.upsert",
                    "instance": inst_name,
                    "data": {
                        "key": {"remoteJid": f"{customer_phone}@s.whatsapp.net", "fromMe": False, "id": f"HF2-{uuid.uuid4()}"},
                        "message": {"conversation": "Oi, tem alguém aí?"},
                    },
                },
            )
            assert r2.status_code == 200
            assert r2.json()["response"] == ""
            assert r2.json()["human_handoff"] is True

            # 3. Operador retoma o bot
            res_resume = await client.post(
                f"/admin/companies/{comp_id}/sessions/{customer_phone}/resume-bot",
                headers={"X-Admin-Key": "adm-handoff-key"},
            )
            assert res_resume.status_code == 200
            assert res_resume.json()["human_handoff"] is False

            # 4. Cliente manda mensagem novamente -> bot volta a responder
            r3 = await client.post(
                "/webhook/evolution",
                json={
                    "event": "messages.upsert",
                    "instance": inst_name,
                    "data": {
                        "key": {"remoteJid": f"{customer_phone}@s.whatsapp.net", "fromMe": False, "id": f"HF3-{uuid.uuid4()}"},
                        "message": {"conversation": "1"},
                    },
                },
            )
            assert r3.status_code == 200
            assert len(r3.json()["response"]) > 10


@pytest.mark.asyncio
async def test_audio_message_transcription_in_customer_and_copilot_webhooks(monkeypatch):
    """Valida transcrição de áudio (audioMessage) tanto no canal de clientes quanto no Copiloto."""
    monkeypatch.setattr(settings, "WEBHOOK_SECRET", "")
    comp_id = f"comp-aud-{uuid.uuid4()}"
    inst_name = f"inst_aud_{uuid.uuid4().hex[:8]}"
    chef_phone = "5511955554433"
    customer_phone = "5511944443322"

    async with TestingSessionLocal() as db:
        db.add(
            Company(
                id=comp_id,
                owner_id="augusto",
                name="Pizzaria Voz",
                instance_name=inst_name,
                segment="pizzaria_lanches",
                active=True,
            )
        )
        await db.flush()
        db.add(
            CompanyAdmin(
                company_id=comp_id,
                phone_number=chef_phone,
                name="Chef Voz",
                role="kitchen_manager",
                active=True,
            )
        )
        await db.commit()

    transport = ASGITransport(app=app)
    with patch("app.webhook_processor.transcribe_audio_base64", new=AsyncMock(return_value="1")), \
         patch("app.main.transcribe_audio_base64", new=AsyncMock(return_value="status da loja")), \
         patch("app.webhook_processor.simulate_human_typing_and_send", new_callable=AsyncMock), \
         patch("app.main.send_whatsapp_message", new_callable=AsyncMock):
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Áudio do cliente
            res_cli = await client.post(
                "/webhook/evolution",
                json={
                    "event": "messages.upsert",
                    "instance": inst_name,
                    "data": {
                        "key": {"remoteJid": f"{customer_phone}@s.whatsapp.net", "fromMe": False, "id": f"AUD1-{uuid.uuid4()}"},
                        "message": {"audioMessage": {"mimetype": "audio/ogg", "base64": "ZmFrZV9hdWRpbw=="}},
                    },
                },
            )
            assert res_cli.status_code == 200
            assert "Pizzas Tradicionais" in res_cli.json()["response"]

            # Áudio do chef no Copiloto
            res_cop = await client.post(
                "/webhook/copilot",
                json={
                    "event": "messages.upsert",
                    "instance": "ops-copilot",
                    "data": {
                        "key": {"remoteJid": f"{chef_phone}@s.whatsapp.net", "fromMe": False, "id": f"AUD2-{uuid.uuid4()}"},
                        "message": {"audioMessage": {"mimetype": "audio/ogg", "base64": "ZmFrZV9hdWRpbw=="}},
                    },
                },
            )
            assert res_cop.status_code == 200
            assert "Status Operacional Atual" in res_cop.json()["response"]


@pytest.mark.asyncio
async def test_admin_onboarding_and_catalog_crud_isolation(monkeypatch):
    """Valida o fluxo completo de onboarding de empresa e gestão de catálogo RAG com isolamento multi-tenant."""
    monkeypatch.setattr(settings, "ADMIN_API_KEY", "onboarding-admin-key")
    headers = {"X-Admin-Key": "onboarding-admin-key"}
    unique_inst = f"inst_onboard_{uuid.uuid4().hex[:8]}"

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Criar empresa
        r_create = await client.post(
            "/admin/companies",
            headers=headers,
            json={
                "name": "Hamburgueria Nova",
                "instance_name": unique_inst,
                "segment": "pizzaria_lanches",
                "phone_number": "5511933332211",
                "settings": {"whatsapp_cozinha": "5511933339999"},
            },
        )
        assert r_create.status_code == 201
        comp_id = r_create.json()["company_id"]

        # 2. Listar e atualizar empresa
        r_list = await client.get("/admin/companies", headers=headers)
        assert r_list.status_code == 200
        assert any(c["id"] == comp_id for c in r_list.json()["companies"])

        r_patch = await client.patch(
            f"/admin/companies/{comp_id}",
            headers=headers,
            json={"settings": {"chave_pix": "pix@novaburguer.com"}},
        )
        assert r_patch.status_code == 200
        assert r_patch.json()["settings"]["whatsapp_cozinha"] == "5511933339999"
        assert r_patch.json()["settings"]["chave_pix"] == "pix@novaburguer.com"

        # 3. Adicionar itens no catálogo RAG
        r_cat_add = await client.post(
            f"/admin/companies/{comp_id}/catalog",
            headers=headers,
            json={
                "items": [
                    {"content": "Smash Duplo Cheddar R$ 34,00", "metadata_info": {"preco": 34.0}},
                    {"content": "Batata Rústica R$ 18,00", "metadata_info": {"preco": 18.0}},
                ]
            },
        )
        assert r_cat_add.status_code == 201
        assert r_cat_add.json()["created_count"] == 2
        chunk_id = r_cat_add.json()["chunk_ids"][0]

        # 4. Listar e deletar item (com isolamento de company_id)
        r_cat_list = await client.get(f"/admin/companies/{comp_id}/catalog", headers=headers)
        assert r_cat_list.status_code == 200
        assert r_cat_list.json()["total"] == 2

        r_del_wrong_tenant = await client.delete(
            f"/admin/companies/empresa-inexistente/catalog/{chunk_id}",
            headers=headers,
        )
        assert r_del_wrong_tenant.status_code == 404

        r_del_ok = await client.delete(
            f"/admin/companies/{comp_id}/catalog/{chunk_id}",
            headers=headers,
        )
        assert r_del_ok.status_code == 200
        assert r_del_ok.json()["status"] == "deleted"
