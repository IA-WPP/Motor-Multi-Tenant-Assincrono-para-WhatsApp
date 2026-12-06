import json
import logging
import re
from typing import Any, Dict, List, Optional
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.guardrails_service import security_guardrails
from app.models import Company, CompanyAdmin
from app.operational_service import OperationalService, normalize_phone

logger = logging.getLogger(__name__)

# Cache de sessões do Copiloto: usa Redis em produção (multi-worker safe) com fallback em memória
_COPILOT_PENDING_ACTIONS: Dict[str, Dict[str, Any]] = {}
_PENDING_TTL_SECONDS = 600


def _get_copilot_llm():
    api_key = settings.GEMINI_API_KEY
    if not api_key:
        return None
    try:
        return ChatGoogleGenerativeAI(
            model="gemini-2.5-flash",
            google_api_key=api_key,
            temperature=0.0,
        )
    except Exception as e:
        logger.warning(f"Erro ao inicializar Gemini para Copilot: {e}")
        return None


COPILOT_SYSTEM_PROMPT = """Você é o Copiloto de Inteligência Operacional oficial da plataforma.
Seu papel é auxiliar o dono ou gerente da loja a gerenciar imprevistos da cozinha, cardápio e entregas.

Identifique a intenção do gestor e retorne OBRIGATORIAMENTE um JSON com o seguinte formato:
{
    "intent": "PAUSE_ITEMS" | "RESUME_ITEMS" | "SET_DELIVERY_TIME" | "PAUSE_STORE" | "RESUME_STORE" | "STORE_STATUS" | "SALES_SUMMARY" | "SET_ANNOUNCEMENT" | "HELP" | "UNKNOWN",
    "items": ["nome do item 1", "nome do item 2"],
    "delivery_time": "50 a 60 min",
    "pause_minutes": 30,
    "announcement": "texto do aviso",
    "reply_message": "Mensagem educada explicando a ação identificada e perguntando se o gestor confirma."
}

Exemplos:
- "Acabou a calabresa e coca 2l hoje": intent PAUSE_ITEMS, items: ["Pizza de Calabresa", "Coca-Cola 2L"]
- "Pode voltar a calabresa, chegou estoque": intent RESUME_ITEMS, items: ["Pizza de Calabresa"]
- "Chuva forte, avisa que a entrega vai demorar 60 a 70 min": intent SET_DELIVERY_TIME, delivery_time: "60 a 70 minutos"
- "Pausa a loja por 30 minutos, cozinha cheia": intent PAUSE_STORE, pause_minutes: 30
- "Reabre a loja, já liberou": intent RESUME_STORE
- "Quais itens estão pausados?": intent STORE_STATUS
- "Quantos pedidos saíram hoje?": intent SALES_SUMMARY
"""


class CopilotAgent:
    """Agente de Atendimento e Execução de Comandos dos Administradores."""

    @staticmethod
    def _heuristic_parser(text: str) -> Dict[str, Any]:
        """Parser heurístico resiliente para comandos comuns em linguagem natural (garante funcionamento offline)."""
        lower = text.lower().strip()

        # Confirmação / Cancelamento
        if any(lower == w or lower.startswith(w + " ") or lower.startswith(w + ",") for w in ["sim", "s", "confirmo", "confirma", "pode", "ok", "pode ser", "salvar", "com certeza"]):
            return {"intent": "CONFIRM"}
        if any(lower == w or w in lower for w in ["não", "nao", "cancela", "cancelar", "deixa", "esquece", "parar"]):
            return {"intent": "CANCEL"}

        # Status da loja
        if any(w in lower for w in ["status", "como está", "o que está pausado", "itens pausados", "resumo atual"]):
            return {"intent": "STORE_STATUS"}

        # Vendas do dia
        if any(w in lower for w in ["quanto vendeu", "vendas hoje", "faturamento", "quantos pedidos", "resumo de vendas"]):
            return {"intent": "SALES_SUMMARY"}

        # Reabrir loja
        if any(w in lower for w in ["reabre", "reabrir", "voltar a receber", "libera pedidos", "abrir loja"]):
            return {"intent": "RESUME_STORE"}

        # Pausar loja
        if any(w in lower for w in ["pausa a loja", "pausar loja", "fecha a loja", "fechar loja", "pausa pedidos"]):
            mins = 30
            m = re.search(r"(\d+)\s*min", lower)
            if m:
                mins = int(m.group(1))
            return {"intent": "PAUSE_STORE", "pause_minutes": mins}

        # Tempo de entrega
        if any(w in lower for w in ["entrega", "espera", "tempo"]):
            m = re.search(r"(\d+[\s\wàao-]+min\w*)", lower)
            estimate = m.group(1) if m else "50 a 60 minutos"
            return {"intent": "SET_DELIVERY_TIME", "delivery_time": estimate}

        # Reativar item
        if any(w in lower for w in ["reativar", "voltar", "chegou", "disponível", "disponivel"]):
            item = lower.replace("reativar", "").replace("pode voltar", "").replace("chegou", "").strip()
            return {"intent": "RESUME_ITEMS", "items": [item.title() if item else "Item"]}

        # Pausar item esgotado
        if any(w in lower for w in ["acabou", "pausa", "pausar", "esgotou", "falta", "sem estoque", "tira"]):
            item = lower
            for token in ["acabou a", "acabou o", "acabou", "pausa a", "pausa o", "pausar a", "pausar o", "pausa", "pausar", "esgotou a", "esgotou o", "esgotou", "tira a", "tira o"]:
                item = item.replace(token, "")
            item = item.strip().title()
            return {"intent": "PAUSE_ITEMS", "items": [item if item else "Item"]}

        if lower in ["ajuda", "help", "menu", "comandos", "oi", "olá", "ola"]:
            return {"intent": "HELP"}

        return {"intent": "UNKNOWN"}

    @staticmethod
    async def _get_pending(admin_key: str, redis=None) -> Optional[Dict[str, Any]]:
        if redis is not None:
            try:
                raw = await redis.get(f"copilot:pending:{admin_key}")
                if raw:
                    return json.loads(raw)
                return None
            except Exception as exc:
                logger.warning(f"[Copilot] Erro ao ler estado pendente no Redis: {exc}")
        return _COPILOT_PENDING_ACTIONS.get(admin_key)

    @staticmethod
    async def _set_pending(admin_key: str, data: Dict[str, Any], redis=None) -> None:
        if redis is not None:
            try:
                await redis.set(f"copilot:pending:{admin_key}", json.dumps(data), ex=_PENDING_TTL_SECONDS)
                return
            except Exception as exc:
                logger.warning(f"[Copilot] Erro ao gravar estado pendente no Redis: {exc}")
        _COPILOT_PENDING_ACTIONS[admin_key] = data

    @staticmethod
    async def _clear_pending(admin_key: str, redis=None) -> None:
        if redis is not None:
            try:
                await redis.delete(f"copilot:pending:{admin_key}")
            except Exception as exc:
                logger.warning(f"[Copilot] Erro ao limpar estado pendente no Redis: {exc}")
        _COPILOT_PENDING_ACTIONS.pop(admin_key, None)

    @classmethod
    async def process_message(
        cls,
        session: AsyncSession,
        sender_phone: str,
        message_text: str,
        redis=None,
    ) -> str:
        """
        Processa a mensagem recebida de um gestor, aplica validações de segurança cognitiva (NVIDIA NeMo Guardrails),
        autenticação multi-tenant, interpreta o comando e executa o fluxo com Human-in-the-loop.
        """
        phone = normalize_phone(sender_phone)

        # 0. Inspeção de Entrada (NVIDIA NeMo Guardrails)
        guard_decision = security_guardrails.inspect_input(message_text, phone=phone)
        if not guard_decision.allowed:
            return (
                "🛡️ *[Segurança do Sistema]* Comando bloqueado pelas políticas de proteção cognitiva da plataforma (NVIDIA NeMo Guardrails).\n\n"
                "Tentativas de injeção de instruções, comandos maliciosos ou solicitações de credenciais são registradas para auditoria."
            )

        raw_response = await cls._execute_action(session, phone, message_text, redis=redis)

        # Inspeção de Saída (Prevenção de vazamento de credenciais e segredos)
        return security_guardrails.inspect_output(raw_response, phone=phone)

    @classmethod
    async def _execute_action(
        cls,
        session: AsyncSession,
        phone: str,
        message_text: str,
        redis=None,
    ) -> str:
        admin_data = await OperationalService.get_admin_by_phone(session, phone)

        # 1. Validação de Acesso Multi-Tenant (Segurança de Borda)
        if not admin_data:
            logger.warning(f"[Copilot] Tentativa de acesso não autorizada do telefone {phone}")
            return (
                "👋 Olá! Este é o canal oficial de Operações e Gestão de Lojas.\n\n"
                "🔒 Não localizamos nenhuma empresa vinculada ao seu número de WhatsApp.\n\n"
                "Se você é gestor ou responsável por um estabelecimento parceiro, entre em contato "
                "com a administração da plataforma para autorizar o seu número."
            )

        admin, company = admin_data
        admin_key = admin.phone_number

        # 2. Tratamento de Ação Pendente de Confirmação (Human-in-the-loop)
        pending = await cls._get_pending(admin_key, redis=redis)
        heuristic = cls._heuristic_parser(message_text)

        if pending:
            if heuristic.get("intent") == "CONFIRM":
                action = pending.get("action")
                await cls._clear_pending(admin_key, redis=redis)

                if action == "PAUSE_ITEMS":
                    items = pending.get("items", [])
                    await OperationalService.pause_menu_items(session, company.id, items)
                    return (
                        f"✅ *Atualizado com sucesso!*\n\n"
                        f"Os seguintes itens foram marcados como *esgotados* no cardápio da *{company.name}*:\n"
                        f"• {', '.join(items)}\n\n"
                        f"O bot de atendimento aos clientes já foi atualizado e avisará a todos que o item acabou hoje!"
                    )

                elif action == "RESUME_ITEMS":
                    items = pending.get("items", [])
                    await OperationalService.resume_menu_items(session, company.id, items)
                    return (
                        f"✅ *Itens reativados!*\n\n"
                        f"Os itens: *{', '.join(items)}* voltaram ao cardápio da *{company.name}* e já estão disponíveis para os clientes comprarem."
                    )

                elif action == "SET_DELIVERY_TIME":
                    time_est = pending.get("delivery_time", "35 a 50 min")
                    await OperationalService.set_delivery_time(session, company.id, time_est)
                    return (
                        f"✅ *Tempo de entrega atualizado!*\n\n"
                        f"Novo tempo informado aos clientes da *{company.name}*: *{time_est}*."
                    )

                elif action == "PAUSE_STORE":
                    mins = pending.get("pause_minutes", 30)
                    await OperationalService.pause_store_orders(session, company.id, mins)
                    return (
                        f"⏸️ *Recebimento de pedidos pausado!*\n\n"
                        f"A loja *{company.name}* está em pausa temporária de *{mins} minutos*.\n"
                        f"Clientes que chamarem serão informados com educação para aguardar a liberação da cozinha."
                    )

                elif action == "RESUME_STORE":
                    await OperationalService.resume_store_orders(session, company.id)
                    return (
                        f"▶️ *Loja reaberta com sucesso!*\n\n"
                        f"A *{company.name}* está recebendo pedidos normalmente pelo WhatsApp."
                    )

            elif heuristic.get("intent") == "CANCEL":
                await cls._clear_pending(admin_key, redis=redis)
                return "❌ *Operação cancelada!* Nenhuma alteração foi realizada no cardápio ou na operação da sua loja."

        # 3. Análise da Intenção (Gemini com fallback Heurístico)
        parsed = cls._heuristic_parser(message_text)
        intent = parsed.get("intent")

        # Se for comando comum rápido, já temos a intenção direta; caso contrário, chama LLM
        if intent == "UNKNOWN":
            llm = _get_copilot_llm()
            if llm:
                try:
                    response = await llm.ainvoke([
                        SystemMessage(content=COPILOT_SYSTEM_PROMPT),
                        HumanMessage(content=f"Mensagem do gestor: {message_text}")
                    ])
                    raw_content = str(response.content).strip()
                    # Extrai JSON
                    match = re.search(r"\{.*\}", raw_content, re.DOTALL)
                    if match:
                        parsed = json.loads(match.group(0))
                        intent = parsed.get("intent", "UNKNOWN")
                except Exception as e:
                    logger.warning(f"Erro no parsing LLM do Copiloto: {e}")

        # 4. Execução de Comandos Informativos (Sem necessidade de confirmação)
        if intent == "STORE_STATUS":
            state = await OperationalService.get_or_create_operational_state(session, company.id)
            paused = state.unavailable_items or []
            status_loja = "🟢 Aberta e recebendo pedidos" if state.is_store_open else "🔴 Pausada temporariamente"
            tempo = state.estimated_delivery_time or "Padrão da loja (35 a 50 min)"

            itens_txt = "\n• " + "\n• ".join(paused) if paused else " Nenhum item pausado (cardápio 100% disponível)"
            return (
                f"📋 *Status Operacional Atual - {company.name}*\n\n"
                f"*Status:* {status_loja}\n"
                f"*Tempo de Entrega:* {tempo}\n"
                f"*Itens Esgotados Hoje:*{itens_txt}\n\n"
                f"_Para alterar, basta me mandar uma mensagem como:_ \n"
                f"• _'Acabou a calabresa'_\n"
                f"• _'Tempo de entrega: 60 min'_\n"
                f"• _'Pausar pedidos por 30 min'_"
            )

        elif intent == "SALES_SUMMARY":
            summary = await OperationalService.get_daily_sales_summary(session, company.id)
            total = summary["total_orders"]
            rev = summary["estimated_revenue"]
            return (
                f"📊 *Resumo de Vendas de Hoje ({summary['date']})*\n"
                f"Estabelecimento: *{company.name}*\n\n"
                f"📦 *Total de Pedidos:* {total}\n"
                f"💰 *Faturamento Estimado:* R$ {rev:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + "\n\n"
                f"Deseja ajustar algo no atendimento ou cardápio?"
            )

        elif intent == "HELP":
            return (
                f"👋 *Olá, {admin.name}!* Sou o Copiloto Operacional da sua loja (*{company.name}*).\n\n"
                f"Você pode mandar mensagens em áudio ou texto para gerenciar sua operação em tempo real:\n\n"
                f"🍕 *Gerenciar Cardápio:*\n"
                f"• _'Acabou a calabresa hoje'_\n"
                f"• _'Pode voltar a coca 2 litros'_\n\n"
                f"🛵 *Tempo de Entrega:*\n"
                f"• _'Tempo de entrega subiu para 60 min'_\n\n"
                f"⏸️ *Pausas na Cozinha:*\n"
                f"• _'Pausar pedidos por 30 minutos'_\n"
                f"• _'Reabrir a loja'_\n\n"
                f"📊 *Consultas Rápidas:*\n"
                f"• _'Status da loja'_\n"
                f"• _'Quantos pedidos saíram hoje?'_"
            )

        # 5. Comandos que Alteram a Operação -> Exigem Confirmação (Human-in-the-loop)
        if intent == "PAUSE_ITEMS":
            items = parsed.get("items") or ["Item Informado"]
            await cls._set_pending(admin_key, {"action": "PAUSE_ITEMS", "items": items}, redis=redis)
            return (
                f"⚠️ *Atenção - Gestão de Cardápio ({company.name})*\n\n"
                f"Você solicitou pausar os seguintes itens como *esgotados*:\n"
                f"• *{', '.join(items)}*\n\n"
                f"👉 *Confirma a alteração?* Responda *SIM* para aplicar ou *NÃO* para cancelar."
            )

        elif intent == "RESUME_ITEMS":
            items = parsed.get("items") or ["Item Informado"]
            await cls._set_pending(admin_key, {"action": "RESUME_ITEMS", "items": items}, redis=redis)
            return (
                f"🔄 *Reativação de Itens ({company.name})*\n\n"
                f"Deseja reativar no cardápio de vendas os itens:\n"
                f"• *{', '.join(items)}*\n\n"
                f"👉 *Confirma?* Responda *SIM* para liberar no WhatsApp ou *NÃO* para cancelar."
            )

        elif intent == "SET_DELIVERY_TIME":
            time_est = parsed.get("delivery_time") or "50 a 60 minutos"
            await cls._set_pending(admin_key, {"action": "SET_DELIVERY_TIME", "delivery_time": time_est}, redis=redis)
            return (
                f"🛵 *Ajuste no Tempo de Entrega ({company.name})*\n\n"
                f"Alterar a estimativa informada aos clientes para: *{time_est}*.\n\n"
                f"👉 *Confirma?* Responda *SIM* para atualizar ou *NÃO* para cancelar."
            )

        elif intent == "PAUSE_STORE":
            mins = parsed.get("pause_minutes", 30)
            await cls._set_pending(admin_key, {"action": "PAUSE_STORE", "pause_minutes": mins}, redis=redis)
            return (
                f"⏸️ *Pausa de Emergência na Cozinha ({company.name})*\n\n"
                f"Você está prestes a *suspender novos pedidos por {mins} minutos*.\n"
                f"Clientes que enviarem mensagens serão informados para aguardar.\n\n"
                f"👉 *Confirma a pausa?* Responda *SIM* ou *NÃO*."
            )

        elif intent == "RESUME_STORE":
            await cls._set_pending(admin_key, {"action": "RESUME_STORE"}, redis=redis)
            return (
                f"▶️ *Reabertura de Loja ({company.name})*\n\n"
                f"Deseja reabrir o recebimento de pedidos agora?\n\n"
                f"👉 Responda *SIM* para abrir ou *NÃO* para continuar pausado."
            )

        return (
            f"Olá, {admin.name}! Não compreendi com clareza o seu comando operacional.\n\n"
            f"Você pode tentar algo como:\n"
            f"• _'Acabou a calabresa'_\n"
            f"• _'Tempo de entrega: 60 minutos'_\n"
            f"• _'Pausar pedidos por 30 minutos'_\n"
            f"• _'Status da loja'_\n\n"
            f"Como posso ajudar a *{company.name}* agora?"
        )
