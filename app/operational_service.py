import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Company, CompanyAdmin, CompanyOperationalState, OrderRecord, utc_now

logger = logging.getLogger(__name__)


def normalize_phone(phone: str) -> str:
    """Normaliza o número de telefone removendo sufixos do WhatsApp (@s.whatsapp.net, caracteres não numéricos)."""
    clean = "".join(c for c in phone.split("@")[0] if c.isdigit())
    return clean


class OperationalService:
    """Serviço de gerenciamento do estado operacional e autorização de administradores."""

    @staticmethod
    async def get_admin_by_phone(session: AsyncSession, raw_phone: str) -> Optional[Tuple[CompanyAdmin, Company]]:
        """
        Localiza o administrador pelo telefone e retorna o admin e a empresa vinculada.
        Garante isolamento: se o número não estiver cadastrado, retorna None.
        """
        phone = normalize_phone(raw_phone)
        if not phone:
            return None

        # Busca exata ou por sufixo caso DDD/DDI variem
        stmt = (
            select(CompanyAdmin, Company)
            .join(Company, CompanyAdmin.company_id == Company.id)
            .where(
                CompanyAdmin.active.is_(True),
                Company.active.is_(True),
                (CompanyAdmin.phone_number == phone) | (CompanyAdmin.phone_number.endswith(phone[-10:]))
            )
        )
        result = await session.execute(stmt)
        row = result.first()
        if row:
            return row[0], row[1]
        return None

    @staticmethod
    async def get_or_create_operational_state(session: AsyncSession, company_id: str) -> CompanyOperationalState:
        """Recupera ou cria o estado operacional da empresa."""
        stmt = select(CompanyOperationalState).where(CompanyOperationalState.company_id == company_id)
        result = await session.execute(stmt)
        state = result.scalar_one_or_none()

        if not state:
            state = CompanyOperationalState(
                company_id=company_id,
                is_store_open=True,
                unavailable_items=[],
                estimated_delivery_time=None,
                announcements=None,
            )
            session.add(state)
            await session.flush()

        return state

    @staticmethod
    async def pause_menu_items(session: AsyncSession, company_id: str, items: List[str]) -> List[str]:
        """Pausa itens do cardápio adicionando à lista de esgotados da empresa."""
        state = await OperationalService.get_or_create_operational_state(session, company_id)
        current = list(state.unavailable_items or [])

        added = []
        for it in items:
            clean = it.strip().title()
            if clean and clean not in current:
                current.append(clean)
                added.append(clean)

        state.unavailable_items = current
        state.updated_at = utc_now()
        await session.flush()
        logger.info(f"[Copilot] Itens pausados para empresa {company_id}: {added}. Total pausados: {current}")
        return current

    @staticmethod
    async def resume_menu_items(session: AsyncSession, company_id: str, items: List[str]) -> List[str]:
        """Reativa itens esgotados removendo da lista de indisponíveis."""
        state = await OperationalService.get_or_create_operational_state(session, company_id)
        current = list(state.unavailable_items or [])

        to_remove = {it.strip().lower() for it in items}
        updated = [it for it in current if it.lower() not in to_remove]

        state.unavailable_items = updated
        state.updated_at = utc_now()
        await session.flush()
        logger.info(f"[Copilot] Itens reativados para empresa {company_id}: {items}. Restantes: {updated}")
        return updated

    @staticmethod
    async def set_delivery_time(session: AsyncSession, company_id: str, estimate: str) -> str:
        """Atualiza a estimativa de entrega da cozinha."""
        state = await OperationalService.get_or_create_operational_state(session, company_id)
        state.estimated_delivery_time = estimate.strip()
        state.updated_at = utc_now()
        await session.flush()
        logger.info(f"[Copilot] Tempo de entrega atualizado para empresa {company_id}: {estimate}")
        return state.estimated_delivery_time

    @staticmethod
    async def pause_store_orders(session: AsyncSession, company_id: str, minutes: Optional[int] = None) -> bool:
        """Pausa o recebimento de novos pedidos na loja."""
        state = await OperationalService.get_or_create_operational_state(session, company_id)
        state.is_store_open = False
        if minutes and minutes > 0:
            state.pause_orders_until = utc_now() + timedelta(minutes=minutes)
        else:
            state.pause_orders_until = None
        state.updated_at = utc_now()
        await session.flush()
        logger.info(f"[Copilot] Pedidos pausados para empresa {company_id} por {minutes} min")
        return True

    @staticmethod
    async def resume_store_orders(session: AsyncSession, company_id: str) -> bool:
        """Reabre o recebimento de pedidos da loja."""
        state = await OperationalService.get_or_create_operational_state(session, company_id)
        state.is_store_open = True
        state.pause_orders_until = None
        state.updated_at = utc_now()
        await session.flush()
        logger.info(f"[Copilot] Loja reaberta para pedidos na empresa {company_id}")
        return True

    @staticmethod
    async def set_announcement(session: AsyncSession, company_id: str, announcement: Optional[str]) -> Optional[str]:
        """Define ou limpa um aviso especial do dia para os clientes."""
        state = await OperationalService.get_or_create_operational_state(session, company_id)
        state.announcements = announcement.strip() if announcement else None
        state.updated_at = utc_now()
        await session.flush()
        return state.announcements

    @staticmethod
    async def get_daily_sales_summary(session: AsyncSession, company_id: str) -> Dict[str, Any]:
        """Gera o resumo de vendas do dia atual para o gestor."""
        today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        stmt = (
            select(OrderRecord)
            .where(
                OrderRecord.company_id == company_id,
                OrderRecord.created_at >= today_start
            )
        )
        result = await session.execute(stmt)
        orders = list(result.scalars().all())

        total_orders = len(orders)
        total_revenue = 0.0

        for o in orders:
            # Calcula valor estimado dos itens se disponível
            items = o.items or []
            for item in items:
                price = item.get("price") or item.get("preco") or 0.0
                qty = item.get("quantity") or item.get("quantidade") or 1
                try:
                    total_revenue += float(price) * int(qty)
                except (ValueError, TypeError):
                    pass

        return {
            "total_orders": total_orders,
            "estimated_revenue": round(total_revenue, 2),
            "date": today_start.strftime("%d/%m/%Y"),
        }
