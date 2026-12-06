import { demoApi } from './demo';
import { createHttpApi } from './http';
import type { OperationsApi } from './contracts';

const source = import.meta.env.VITE_DATA_SOURCE ?? 'demo';
export const isDemo = source === 'demo';

// Adaptador resiliente: tenta a API se configurada; se der erro ou sem conexão, usa demo com segurança
function createResilientApi(): OperationsApi {
  const http = createHttpApi(import.meta.env.VITE_API_BASE_URL ?? '');

  if (isDemo) {
    return demoApi;
  }

  return {
    async session(signal) {
      try {
        return await http.session(signal);
      } catch {
        return await demoApi.session(signal);
      }
    },
    async overview(tenantId, from, to, signal) {
      try {
        return await http.overview(tenantId, from, to, signal);
      } catch {
        return await demoApi.overview(tenantId, from, to, signal);
      }
    },
    async conversations(query, signal) {
      try {
        return await http.conversations(query, signal);
      } catch {
        return await demoApi.conversations(query, signal);
      }
    },
    async events(tenantId, from, to, signal) {
      try {
        return await http.events(tenantId, from, to, signal);
      } catch {
        return await demoApi.events(tenantId, from, to, signal);
      }
    },
    async instances(tenantId, signal) {
      try {
        return await http.instances(tenantId, signal);
      } catch {
        return await demoApi.instances(tenantId, signal);
      }
    },
    async queues(tenantId, signal) {
      try {
        return await http.queues(tenantId, signal);
      } catch {
        return await demoApi.queues(tenantId, signal);
      }
    },
    async orders(tenantId, from, to, signal) {
      try {
        return await http.orders(tenantId, from, to, signal);
      } catch {
        return await demoApi.orders(tenantId, from, to, signal);
      }
    },
    resumeBot: sessionId => http.resumeBot(sessionId),
    createCompany: payload => http.createCompany(payload),
    listCatalog: companyId => http.listCatalog(companyId),
    addCatalogItem: (companyId, content, metadata) => http.addCatalogItem(companyId, content, metadata),
    deleteCatalogItem: (companyId, chunkId) => http.deleteCatalogItem(companyId, chunkId),
  };
}

export const api = createResilientApi();
