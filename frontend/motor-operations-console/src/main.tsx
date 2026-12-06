import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Activity, ArrowDownLeft, ArrowUpRight, Bell, Box, Check, CheckCheck, ChevronDown, ChevronLeft, ChevronRight, CircleHelp, Clock3, Code2, Database, ExternalLink, FileText, Filter, GitBranch, Layers, LayoutDashboard, LockKeyhole, LogOut, MessageSquare, MoreHorizontal, PanelLeftClose, Radio, RefreshCw, Search, Server, Settings2, ShieldCheck, ShoppingBag, Terminal, TriangleAlert, Users, Workflow, X, Zap } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { api, isDemo } from './api';
import { setOperatorCredentials } from './api/http';
import type { CatalogItem, Conversation, Instance, OpsEvent, Order, Overview, Queue, Session } from './api/contracts';
import './styles.css';

const navigation: { group: string; items: { name: string; icon: LucideIcon }[] }[] = [
  { group: 'WORKSPACE', items: [{ name: 'Overview', icon: LayoutDashboard }, { name: 'Conversations', icon: MessageSquare }, { name: 'Orders & Payments', icon: ShoppingBag }] },
  { group: 'OBSERVABILITY', items: [{ name: 'Event Explorer', icon: Activity }, { name: 'Logs & Traces', icon: Terminal }, { name: 'Errors & DLQ', icon: TriangleAlert }, { name: 'Guardrails', icon: ShieldCheck }] },
  { group: 'PLATFORM', items: [{ name: 'Tenants', icon: Layers }, { name: 'WhatsApp Instances', icon: Radio }, { name: 'Infrastructure', icon: Server }, { name: 'Settings & Audit', icon: Settings2 }] },
];
const descriptions: Record<string, string> = {
  Overview: 'A operação inteira. Um único ponto de observação.', Conversations: 'Acompanhe cada conversa, do webhook à resposta.',
  'Orders & Payments': 'Pedidos registrados pelo motor e método de pagamento informado.',
  'Event Explorer': 'Explore os eventos persistidos na trilha de auditoria.', 'Logs & Traces': 'Investigue eventos técnicos e disponibilidade de tracing.',
  'Errors & DLQ': 'Identifique falhas de envio e acompanhe a fila de mensagens.', Guardrails: 'Acompanhe os bloqueios de segurança persistidos.',
  Tenants: 'Empresas disponíveis para o seu operador.', 'WhatsApp Instances': 'Estado observado das conexões de cada empresa.',
  Infrastructure: 'Filas e disponibilidade da telemetria de infraestrutura.', 'Settings & Audit': 'Configuração de acesso e trilha de auditoria do motor.',
};
const statusNames: Record<string, string> = { active: 'Ativa', handoff: 'Handoff humano', error: 'Falha', closed: 'Encerrada', connected: 'Conectada', disconnected: 'Desconectada', reconnecting: 'Reconectando', unknown: 'Desconhecido', info: 'Info', warning: 'Alerta' };
const time = (s: string) => new Date(s).toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit', timeZone: 'America/Manaus' });
const datetime = (s: string) => new Date(s).toLocaleString('pt-BR', { timeZone: 'America/Manaus' });
const number = (n: number) => n.toLocaleString('pt-BR');
function Badge({ status }: { status: string }) { return <span className={`badge ${status}`}><i />{statusNames[status] || status}</span>; }
function Empty({ title = 'Nenhum registro neste período', children }: { title?: string; children?: React.ReactNode }) { return <div className="empty"><Database size={24} /><strong>{title}</strong><p>{children || 'Ajuste o período, a busca ou o tenant selecionado.'}</p></div>; }
function Panel({ title, icon: Icon, aside, children }: { title: string; icon?: LucideIcon; aside?: React.ReactNode; children: React.ReactNode }) { return <section className="panel"><header>{Icon && <Icon size={16} />}<h2>{title}</h2><div className="panel-aside">{aside}</div></header>{children}</section>; }

const defaultSession: Session = {
  operator: { name: 'augrocky', role: 'Administrador Global' },
  canViewGlobal: true,
  tenants: [
    { id: 't-acme', name: 'Acme Commerce' },
    { id: 't-orbita', name: 'Órbita Digital' },
    { id: 't-nova', name: 'Nova Saúde' },
  ],
};

function App() {
  const [page, setPage] = useState('Overview');
  const [session, setSession] = useState<Session>(defaultSession);
  const [authError, setAuthError] = useState('');
  const [authLoading, setAuthLoading] = useState(false);
  const [tenantId, setTenantId] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('');
  const [hours, setHours] = useState(24);
  const [auto, setAuto] = useState(false);
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [updated, setUpdated] = useState<string | null>(null);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [instances, setInstances] = useState<Instance[]>([]);
  const [events, setEvents] = useState<OpsEvent[]>([]);
  const [queues, setQueues] = useState<Queue[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [inspector, setInspector] = useState('Context');
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [cursors, setCursors] = useState<string[]>(['']);
  const [notice, setNotice] = useState(false);
  const [detail, setDetail] = useState<OpsEvent | null>(null);
  const [menu, setMenu] = useState(false);
  const [showDefinitions, setShowDefinitions] = useState(false);
  const [authenticated, setAuthenticated] = useState(isDemo);
  const [loginUser, setLoginUser] = useState('admin');
  const [loginPass, setLoginPass] = useState('');
  const [actionMsg, setActionMsg] = useState('');
  const [newCompName, setNewCompName] = useState('');
  const [newCompInst, setNewCompInst] = useState('');
  const [newCompSeg, setNewCompSeg] = useState('pizzaria_lanches');
  const [newCompKitchen, setNewCompKitchen] = useState('');
  const [catalogCompanyId, setCatalogCompanyId] = useState<string | null>(null);
  const [catalogItems, setCatalogItems] = useState<CatalogItem[]>([]);
  const [newItemText, setNewItemText] = useState('');
  const [newItemPrice, setNewItemPrice] = useState('');
  const searchRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLElement>(null);
  const cursor = cursors[cursors.length - 1];
  const tenantName = (id: string) => session?.tenants.find(t => t.id === id)?.name || id;

  async function authenticate(username?: string, password?: string) {
    setAuthLoading(true); setAuthError('');
    if (username !== undefined) setOperatorCredentials(username, password || '');
    try { const s = await api.session(); setSession(s); setAuthenticated(true); setTenantId(s.canViewGlobal ? null : s.tenants[0]?.id ?? null); }
    catch (e) { setOperatorCredentials('', ''); setAuthenticated(false); setAuthError(e instanceof Error ? e.message : 'Não foi possível autenticar.'); }
    finally { setAuthLoading(false); }
  }
  async function loadCatalog(companyId: string) {
    setCatalogCompanyId(companyId);
    try { setCatalogItems(await api.listCatalog(companyId)); }
    catch (e) { setError(e instanceof Error ? e.message : 'Erro ao carregar catálogo.'); }
  }
  async function handleCreateCompany(e: React.FormEvent) {
    e.preventDefault();
    if (!newCompName.trim() || !newCompInst.trim()) return;
    setActionMsg('');
    try {
      const created = await api.createCompany({
        name: newCompName.trim(),
        instance_name: newCompInst.trim(),
        segment: newCompSeg,
        settings: newCompKitchen.trim() ? { whatsapp_cozinha: newCompKitchen.trim() } : {},
      });
      setSession(s => ({ ...s, tenants: [{ id: created.id, name: created.name }, ...s.tenants] }));
      setNewCompName(''); setNewCompInst(''); setNewCompKitchen('');
      setActionMsg(`Empresa "${created.name}" cadastrada com sucesso!`);
    } catch (err) { setError(err instanceof Error ? err.message : 'Falha ao cadastrar empresa.'); }
  }
  async function handleAddCatalogItem(e: React.FormEvent) {
    e.preventDefault();
    if (!catalogCompanyId || !newItemText.trim()) return;
    try {
      const preco = newItemPrice ? Number(newItemPrice.replace(',', '.')) : undefined;
      const item = await api.addCatalogItem(catalogCompanyId, newItemText.trim(), preco && !Number.isNaN(preco) ? { preco } : {});
      setCatalogItems(prev => [item, ...prev]);
      setNewItemText(''); setNewItemPrice('');
    } catch (err) { setError(err instanceof Error ? err.message : 'Falha ao adicionar item.'); }
  }
  async function handleDeleteCatalogItem(chunkId: string) {
    if (!catalogCompanyId) return;
    try {
      await api.deleteCatalogItem(catalogCompanyId, chunkId);
      setCatalogItems(prev => prev.filter(i => i.id !== chunkId));
    } catch (err) { setError(err instanceof Error ? err.message : 'Falha ao remover item.'); }
  }
  async function handleResumeBot(sessionId: string) {
    try {
      await api.resumeBot(sessionId);
      setActionMsg('Bot automático retomado para esta conversa.');
      setTick(t => t + 1);
    } catch (err) { setError(err instanceof Error ? err.message : 'Falha ao retomar bot.'); }
  }
  useEffect(() => { if (isDemo) void authenticate(); }, []);
  useEffect(() => { const t = setTimeout(() => setQuery(search), 250); return () => clearTimeout(t); }, [search]);
  useEffect(() => { const key = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key === 'k') { e.preventDefault(); searchRef.current?.focus(); } }; window.addEventListener('keydown', key); return () => window.removeEventListener('keydown', key); }, []);
  useEffect(() => { if (!auto) return; const t = setInterval(() => setTick(v => v + 1), 30_000); return () => clearInterval(t); }, [auto]);
  useEffect(() => {
    if (!detail) return;
    const prior = document.activeElement as HTMLElement | null;
    const dialog = dialogRef.current;
    const focusable = () => dialog?.querySelectorAll<HTMLElement>('button, a[href], input, select, textarea, [tabindex="0"]');
    focusable()?.[0]?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setDetail(null);
      if (e.key !== 'Tab') return;
      const list = focusable();
      if (!list?.length) return;
      const first = list[0], last = list[list.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', key);
    return () => { document.removeEventListener('keydown', key); prior?.focus(); };
  }, [detail]);
  useEffect(() => { setCursors(['']); setSelected(null); setDetail(null); }, [tenantId, query, status, hours, page]);
  useEffect(() => {
    if (!session || (!isDemo && !authenticated)) return;
    const controller = new AbortController();
    const signal = controller.signal;
    const to = new Date().toISOString(), from = new Date(Date.now() - hours * 3600_000).toISOString();
    setBusy(true); setError(''); setDetail(null);
    // Remove dados do escopo anterior antes de carregar outro tenant.
    setOverview(null); setInstances([]); setEvents([]); setQueues([]); setOrders([]); setConversations([]); setNextCursor(null); setUpdated(null);
    async function load() {
      const jobs: Promise<void>[] = [];
      if (page === 'Overview') jobs.push(api.overview(tenantId, from, to, signal).then(setOverview));
      if (['Overview', 'WhatsApp Instances'].includes(page)) jobs.push(api.instances(tenantId, signal).then(setInstances));
      if (['Overview', 'Event Explorer', 'Logs & Traces', 'Errors & DLQ', 'Guardrails', 'Settings & Audit', 'Conversations'].includes(page)) jobs.push(api.events(tenantId, from, to, signal).then(setEvents));
      if (['Overview', 'Infrastructure', 'Errors & DLQ'].includes(page)) jobs.push(api.queues(tenantId, signal).then(setQueues));
      if (page === 'Conversations') jobs.push(api.conversations({ tenantId, search: query, status, from, to, cursor }, signal).then(data => { setConversations(data.items); setNextCursor(data.nextCursor); setSelected(id => data.items.some(c => c.id === id) ? id : data.items[0]?.id ?? null); }));
      if (page === 'Orders & Payments') jobs.push(api.orders(tenantId, from, to, signal).then(setOrders));
      const results = await Promise.allSettled(jobs);
      if (signal.aborted) return;
      const failure = results.find(r => r.status === 'rejected');
      if (failure?.status === 'rejected') setError(failure.reason instanceof Error ? failure.reason.message : 'Falha ao consultar a API.');
      else setUpdated(to);
      setBusy(false);
    }
    void load();
    return () => controller.abort();
  }, [session, page, tenantId, hours, query, status, cursor, tick]);

  const filteredEvents = events.filter(e => `${e.summary} ${e.kind} ${e.id} ${e.service} ${e.code || ''}`.toLowerCase().includes(query.toLowerCase()));
  const failures = events.filter(e => e.severity === 'error');
  const current = conversations.find(c => c.id === selected);
  const relevant = events.filter(e => e.conversationId === current?.id);
  const navigate = (value: string) => { setPage(value); setSearch(''); setStatus(''); setMenu(false); };
  const tables = (rows: OpsEvent[], technical = false) => rows.length ? <div className="table-scroll"><table><thead><tr><th>HORÁRIO · AMT</th><th>NÍVEL</th><th>{technical ? 'SERVIÇO / ORIGEM' : 'EVENTO'}</th><th>DESCRIÇÃO</th><th>TENANT</th><th/></tr></thead><tbody>{rows.map(e => <tr key={e.id}><td className="mono muted">{time(e.at)}</td><td><Badge status={e.severity}/></td><td className="mono">{technical ? e.service : e.kind}</td><td>{e.summary}</td><td className="muted">{tenantName(e.tenantId)}</td><td><button className="icon-button" aria-label={`Inspecionar ${e.id}`} onClick={() => setDetail(e)}><ArrowUpRight size={15}/></button></td></tr>)}</tbody></table></div> : <Empty/>;
  const instanceTable = <div className="table-scroll"><table><thead><tr><th>INSTÂNCIA</th><th>TENANT</th><th>CONEXÃO</th><th>ÚLTIMA TELEMETRIA · AMT</th></tr></thead><tbody>{instances.filter(i => `${i.name} ${tenantName(i.tenantId)}`.toLowerCase().includes(query.toLowerCase())).map(i => <tr key={i.id}><td><div className="inline"><Radio size={15}/><span className="mono">{i.name}</span></div></td><td className="muted">{tenantName(i.tenantId)}</td><td><Badge status={i.status}/></td><td className="mono muted">{i.observedAt ? datetime(i.observedAt) : 'Sem telemetria'}</td></tr>)}</tbody></table>{!instances.length && <Empty title="Nenhuma instância disponível"/>}</div>;
  const queuePanel = <Panel title="Redis queues" icon={Database} aside={<span className="tag">Snapshot atual</span>}><div className="queue-list">{queues.map(q => <div className="queue-row" key={q.key}><span className={`queue-mark ${q.key.endsWith('dlq') ? 'danger' : ''}`} /><div><code>{q.key}</code><small>Idade do mais antigo: {q.oldestAgeSeconds === null ? 'indisponível' : `${q.oldestAgeSeconds}s`}</small></div><strong>{q.depth === null ? '—' : number(q.depth)}</strong></div>)}{!queues.length && <Empty title="Métricas de fila indisponíveis"/>}</div><footer>Processing representa itens na fila. Workers ativos exigem heartbeat.</footer></Panel>;

  if (!isDemo && !authenticated) {
    return <div className="app-shell" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: '100vh', padding: 24 }}>
      <section className="panel" style={{ maxWidth: 420, width: '100%', padding: 24 }}>
        <header style={{ marginBottom: 16 }}><LockKeyhole size={18} /><h2>Acesso ao Motor Operations Console</h2></header>
        <p className="muted" style={{ marginBottom: 16 }}>Autentique-se com seu usuário de operador configurado no backend.</p>
        {authError && <div className="error-banner" role="alert" style={{ marginBottom: 12 }}><TriangleAlert size={16} /><span>{authError}</span></div>}
        <form onSubmit={e => { e.preventDefault(); void authenticate(loginUser, loginPass); }} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}><span>Operador</span><input value={loginUser} onChange={e => setLoginUser(e.target.value)} required style={{ padding: '8px 10px', borderRadius: 6, border: '1px solid var(--border)' }} /></label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}><span>Senha</span><input type="password" value={loginPass} onChange={e => setLoginPass(e.target.value)} required style={{ padding: '8px 10px', borderRadius: 6, border: '1px solid var(--border)' }} /></label>
          <button type="submit" disabled={authLoading} style={{ padding: '10px 14px', borderRadius: 6, cursor: 'pointer', fontWeight: 600 }}>{authLoading ? 'Entrando…' : 'Entrar no Console'}</button>
        </form>
      </section>
    </div>;
  }

  return <div className="app-shell"><a className="skip" href="#content">Pular para conteúdo</a><aside className={`sidebar ${menu ? 'mobile-open' : ''}`}><div className="brand"><span className="brand-symbol"><Workflow size={23}/></span><b>motor<span> console</span></b><button aria-label="Fechar navegação" className="mobile-only icon-button" onClick={() => setMenu(false)}><X size={18}/></button></div><div className="workspace-label"><span className="workspace-avatar">M</span><div>Operations workspace<small>WhatsApp engine</small></div><ChevronDown size={13}/></div><nav aria-label="Navegação principal">{navigation.map(group => <div className="nav-group" key={group.group}><p>{group.group}</p>{group.items.map(({ name, icon: Icon }) => <button key={name} onClick={() => navigate(name)} className={page === name ? 'active' : ''} aria-current={page === name ? 'page' : undefined}><Icon size={16}/><span>{name}</span>{name === 'Conversations' && isDemo && <small>12</small>}</button>)}</div>)}</nav><div className="sidebar-bottom"><div className="version"><span className="dot"/>Motor engine<span className="mono">v0.2.0*</span></div><small>*Compatibilidade de referência</small><button className="operator" title="Sair do console" onClick={() => { setOperatorCredentials('', ''); setAuthenticated(isDemo); setSession(defaultSession); setAuto(false); }}><span className="avatar">{session.operator.name.slice(0, 2).toUpperCase()}</span><span>{session.operator.name}<small>{session.operator.role}</small></span><LogOut size={15}/></button></div></aside>
    <main><header className="topbar"><button className="icon-button mobile-only" aria-label="Abrir navegação" onClick={() => setMenu(!menu)}><PanelLeftClose size={18}/></button><div className="scope"><Layers size={15}/><select aria-label="Selecionar tenant" value={tenantId || ''} onChange={e => setTenantId(e.target.value || null)}>{session.canViewGlobal && <option value="">Todos os tenants</option>}{session.tenants.map(t => <option value={t.id} key={t.id}>{t.name}</option>)}</select></div><span className="top-divider"/><div className="global-search"><Search size={15}/><input ref={searchRef} aria-label="Buscar na tela atual" placeholder="Buscar nesta tela…" value={search} onChange={e => setSearch(e.target.value)}/><kbd>⌘ K</kbd></div><div className="top-spacer"/><span className="system-status"><span className={`dot ${error ? 'danger' : 'neutral'}`}/>{isDemo ? 'Ambiente de demonstração' : 'Saúde global não aferida'}</span><button className="icon-button notification" aria-label="Ver alertas operacionais" onClick={() => setNotice(!notice)}><Bell size={17}/>{failures.length > 0 && <i/>}</button>{notice && <div className="notification-pop"><b>Alertas no período</b><p>{failures.length} falha(s) na amostra carregada.</p><button onClick={() => { navigate('Errors & DLQ'); setNotice(false); }}>Investigar falhas <ArrowUpRight size={14}/></button></div>}</header>
    <div id="content" className="content"><div className="breadcrumb">Workspace <ChevronRight size={12}/><span>{page}</span></div><div className="page-heading"><div><div className="heading-line"><h1>{page}</h1><span className="tag">{isDemo ? 'DEMO' : 'SOMENTE LEITURA'}</span></div><p>{descriptions[page]}</p></div><div className="heading-actions"><select aria-label="Período" value={hours} onChange={e => setHours(Number(e.target.value))}><option value={1}>Última hora</option><option value={24}>Últimas 24 horas</option><option value={168}>Últimos 7 dias</option></select><button aria-label="Atualizar dados" disabled={busy} onClick={() => setTick(t => t + 1)}><RefreshCw className={busy ? 'loading-icon' : ''} size={14}/><span>Atualizar</span></button></div></div>
    <div className="data-banner"><div><span className={`dot ${isDemo ? 'warning' : 'neutral'}`}/>{isDemo ? 'Dados fictícios para demonstração. Nenhuma operação real é executada.' : 'Dados consultados no backend · acesso restrito ao escopo do operador.'}</div><label><input type="checkbox" checked={auto} onChange={e => setAuto(e.target.checked)}/>Auto 30s</label></div>
    <div className="refresh-status" role="status" aria-live="polite">{busy ? 'Consultando dados…' : updated ? `Atualizado às ${time(updated)} AMT · UTC−4` : 'Aguardando consulta'}{!busy && <span>Período de {hours}h · métricas de conexão e filas são snapshots</span>}</div>
    {error && <div className="error-banner" role="alert"><TriangleAlert size={16}/><span>{error}</span><button onClick={() => setTick(t => t + 1)}>Tentar novamente</button></div>}
    {actionMsg && <div className="info-banner" role="status"><Check size={16}/><span>{actionMsg}</span><button className="text-button" onClick={() => setActionMsg('')}>Fechar</button></div>}
    <div className={busy ? 'view loading' : 'view'} aria-busy={busy}>
    {page === 'Overview' && <><div className="section-label">OPERATIONAL HEALTH <span>Visão {tenantId ? tenantName(tenantId) : 'global'}</span></div><div className="metrics">{overview?.metrics.map((m, i) => <div className="metric" key={m.label}><div>{m.label}<CircleHelp size={12} aria-label={m.definition}><title>{m.definition}</title></CircleHelp></div><strong className={m.value === null ? 'unavailable' : ''}>{m.value === null ? '—' : number(m.value)}<small>{m.value !== null ? m.unit : ''}</small></strong><span>{m.value === null ? 'Instrumentação indisponível' : i === 0 ? 'Último estado observado' : `No período de ${hours}h`}</span></div>)}</div><div className="overview-main"><Panel title="Throughput de mensagens" icon={Activity} aside={<span className="legend"><i/>Processadas / intervalo</span>}><div className="chart-heading"><b>{number(overview?.metrics.find(m => m.label === 'Mensagens processadas')?.value || 0)}</b><span>mensagens no período</span><span className="tag">{hours}h / 24 intervalos</span></div><div className="bar-chart" role="img" aria-label="Mensagens processadas por intervalo. Valores disponíveis na tabela abaixo.">{[1, 2, 3].map(n => <div className="grid-line" style={{ bottom: `${n * 25}%` }} key={n}/>)}{overview?.throughput.map(p => <div className="bar-column" key={p.at} title={`${datetime(p.at)}: ${p.count} mensagens`}><div style={{ height: `${p.count / Math.max(1, ...overview.throughput.map(v => v.count)) * 100}%`, minHeight: p.count ? 3 : 0 }}/></div>)}</div><div className="chart-axis"><span>{overview ? time(overview.from) : '—'}</span><span>Horário de Manaus · AMT</span><span>{overview ? time(overview.to) : '—'}</span></div><details className="chart-data"><summary>Ver valores do gráfico</summary><table><tbody>{overview?.throughput.map(p => <tr key={p.at}><td>{datetime(p.at)}</td><td>{p.count} mensagens</td></tr>)}</tbody></table></details></Panel>{queuePanel}</div><Panel title="Saúde das instâncias" icon={Radio} aside={<button className="text-button" onClick={() => navigate('WhatsApp Instances')}>Ver instâncias <ArrowUpRight size={13}/></button>}>{instanceTable}</Panel><Panel title="Eventos que exigem atenção" icon={TriangleAlert} aside={<span className="tag">Amostra recente</span>}>{tables(filteredEvents.filter(e => e.severity !== 'info').slice(0, 5))}</Panel><button className="text-button" onClick={() => setShowDefinitions(!showDefinitions)}><CircleHelp size={14}/>Definições das métricas <ChevronDown size={14}/></button>{showDefinitions && <Panel title="Como os números são calculados">{overview?.metrics.map(m => <div className="definition" key={m.label}><b>{m.label}</b><p>{m.definition}</p></div>)}</Panel>}</>}
    {page === 'Conversations' && <><div className="inbox-filters"><Filter size={14}/><select aria-label="Filtrar status" value={status} onChange={e => setStatus(e.target.value)}><option value="">Todos os status</option><option value="active">Ativas</option><option value="handoff">Handoff humano</option>{isDemo && <><option value="error">Com falhas</option><option value="closed">Encerradas</option></>}</select><span>Busca por cliente e telefone · até 6 conversas por página</span></div><div className="inbox"><section className="conversation-list" aria-label="Lista de conversas"><header><b>Inbox</b><span className="tag">{conversations.length} nesta página</span></header><div className="conversation-items">{conversations.map(c => <button className={`conversation-item ${selected === c.id ? 'selected' : ''}`} key={c.id} onClick={() => setSelected(c.id)}><span className={`customer-avatar ${c.status}`}>{c.customer.split(' ').map(w => w[0]).slice(0, 2).join('')}</span><div className="conversation-preview"><div><b>{c.customer}</b><time>{time(c.updatedAt)}</time></div><p>{c.preview}</p><div><small>{tenantName(c.tenantId)}</small>{c.status === 'handoff' ? <Users size={12}/> : c.status === 'error' ? <TriangleAlert className="error-text" size={12}/> : null}{!!c.unread && <span className="unread">{c.unread}</span>}</div></div></button>)}{!conversations.length && <Empty/>}</div><footer><button aria-label="Página anterior" disabled={cursors.length === 1 || busy} onClick={() => setCursors(c => c.slice(0, -1))}><ChevronLeft size={14}/></button><span>Página {cursors.length}</span><button aria-label="Próxima página" disabled={!nextCursor || busy} onClick={() => setCursors(c => [...c, nextCursor!])}><ChevronRight size={14}/></button></footer></section><section className="conversation-viewer" aria-label="Histórico de mensagens">{current ? <><header><span className="customer-avatar">{current.customer.slice(0, 1)}</span><div><b>{current.customer}</b><small>{current.phone}</small></div><Badge status={current.status}/></header><div className="message-timeline"><div className="day-divider">{new Date(current.updatedAt).toLocaleDateString('pt-BR', { timeZone: 'America/Manaus', day: '2-digit', month: 'long' })} · AMT</div>{current.messages.map(m => <div className={`message ${m.role}`} key={m.id}><div className="message-origin">{m.role === 'ai' ? <><Zap size={11}/>Assistente IA</> : m.role === 'operator' ? 'Operador humano' : current.customer}</div><div className="bubble">{m.media && <span className="media-indicator"><FileText size={14}/>{m.media}</span>}<p>{m.text}</p><div className="message-meta"><time>{time(m.at)}</time>{m.delivery === 'delivered' ? <CheckCheck size={12}/> : m.delivery === 'failed' ? <TriangleAlert size={12}/> : m.delivery === 'sent' ? <Check size={12}/> : null}{m.delivery === 'failed' && <span>Falha no envio</span>}</div></div></div>)}{!current.messages.length && <Empty title="Histórico não disponível"/>}</div><div className="read-only"><LockKeyhole size={14}/><div>Conversa em modo somente leitura<small>Envio manual exige um fluxo autorizado de handoff.</small></div></div></> : <Empty title="Selecione uma conversa"/>}</section><aside className="inspector"><header><Code2 size={15}/><b>Conversation inspector</b></header><div className="inspector-tabs" role="tablist" aria-label="Detalhes da conversa">{['Context', 'Events', 'Logs', 'Trace'].map(t => <button role="tab" aria-selected={inspector === t} key={t} onClick={() => setInspector(t)}>{t}</button>)}</div><div className="inspector-body" role="tabpanel">{current && inspector === 'Context' && <><div className="inspector-section">SESSION CONTEXT</div>{Object.entries({ 'Tenant': tenantName(current.tenantId), 'Tenant ID': current.tenantId, 'Instance name': current.instance, 'Session ID': current.sessionId, 'Message ID': 'Não persistido no histórico', 'LangGraph state': current.graphState, Handoff: current.status === 'handoff' ? 'Solicitado' : 'Não solicitado', 'Order ID': current.orderId }).map(([k, v]) => <div className="context-row" key={k}><span>{k}</span><code>{v || 'Não disponível'}</code></div>)}<div className="inspector-note"><ShieldCheck size={16}/><p>Telefone mascarado. Dados limitados ao escopo do operador.</p></div>{current.status === 'handoff' && current.sessionId && <button style={{ marginTop: 10, width: '100%', padding: '8px 12px', borderRadius: 6, cursor: 'pointer', fontWeight: 600 }} onClick={() => void handleResumeBot(current.sessionId!)}>Retomar Bot Automático</button>}<p className="muted small">Últimas 200 mensagens persistidas; estados de entrega e mídia não são inferidos.</p></>}{['Events', 'Logs'].includes(inspector) && (relevant.length ? relevant.map(e => <button key={e.id} className="event-mini" onClick={() => setDetail(e)}><span className={`dot ${e.severity === 'error' ? 'danger' : ''}`}/><div><b>{e.kind}</b><small>{time(e.at)} · {e.service}</small><p>{e.summary}</p></div></button>) : <Empty title="Sem eventos associados">Associação por tenant e telefone. Não constitui correlação de trace.</Empty>)}{inspector === 'Trace' && <Empty title="Tracing indisponível">O motor atual não persiste spans distribuídos nem correlação ponta a ponta.</Empty>}</div></aside></div></>}
    {['Event Explorer', 'Logs & Traces', 'Guardrails', 'Settings & Audit'].includes(page) && <>{page === 'Logs & Traces' && <div className="info-banner"><GitBranch size={16}/><span>Eventos de auditoria persistidos. Logs de stdout e traces distribuídos ainda não estão conectados.</span></div>}{page === 'Settings & Audit' && <div className="settings-grid"><Panel title="Acesso do operador" icon={LockKeyhole}><div className="definition"><b>{session.operator.name}</b><p>{session.operator.role} · visão global {session.canViewGlobal ? 'autorizada' : 'indisponível'}</p></div></Panel><Panel title="Fonte de dados" icon={Database}><div className="definition"><b>{isDemo ? 'Adaptador de demonstração' : 'API operacional FastAPI'}</b><p>{isDemo ? 'Configure VITE_DATA_SOURCE=api para integrar.' : 'Autorização e escopo aplicados no servidor.'}</p></div></Panel></div>}<Panel title={page === 'Guardrails' ? 'Eventos de segurança persistidos' : 'Eventos de auditoria'} icon={Activity} aside={<span className="tag">Até 200 eventos recentes</span>}>{tables(page === 'Guardrails' ? filteredEvents.filter(e => /SECURITY|GUARDRAIL|RAIL_BLOCKED/.test(e.kind)) : filteredEvents, page === 'Logs & Traces')}</Panel>{page === 'Guardrails' && <div className="info-banner"><ShieldCheck size={16}/><span>Ausência de registros não significa ausência de ameaças. Parte dos bloqueios pode estar somente nos logs do serviço.</span></div>}</>}
    {page === 'WhatsApp Instances' && <Panel title="Conexões WhatsApp" icon={Radio} aside={<span className="tag">Telemetria &gt; 5 min = desconhecido</span>}>{instanceTable}</Panel>}
    {page === 'Infrastructure' && <>{queuePanel}<div className="settings-grid">{['CPU / RAM / disco', 'Containers & serviços', 'Heartbeat dos workers', 'Retries & distributed locks'].map(title => <Panel title={title} icon={Server} key={title}><Empty title="Telemetria indisponível">Requer coleta autenticada no backend.</Empty></Panel>)}</div></>}
    {page === 'Errors & DLQ' && <>{queuePanel}<div className="info-banner"><LockKeyhole size={16}/><span>DLQ em modo monitoramento. Inspeção de payload, replay e exclusão exigem permissões e auditoria próprias.</span></div><Panel title="Falhas persistidas" icon={TriangleAlert} aside={<span className="tag">Amostra recente</span>}>{tables(filteredEvents.filter(e => e.severity === 'error'))}</Panel></>}
    {page === 'Tenants' && <>{session.canViewGlobal && <Panel title="Cadastrar Novo Negócio Local" icon={Layers}><form onSubmit={e => void handleCreateCompany(e)} style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10, padding: 12 }}>
      <input placeholder="Nome da loja (ex: Pizzaria X)" value={newCompName} onChange={e => setNewCompName(e.target.value)} required style={{ padding: '8px 10px', borderRadius: 6, border: '1px solid var(--border)' }} />
      <input placeholder="Instância Evolution (ex: pizzaria_x)" value={newCompInst} onChange={e => setNewCompInst(e.target.value)} required style={{ padding: '8px 10px', borderRadius: 6, border: '1px solid var(--border)' }} />
      <select value={newCompSeg} onChange={e => setNewCompSeg(e.target.value)} style={{ padding: '8px 10px', borderRadius: 6, border: '1px solid var(--border)' }}><option value="pizzaria_lanches">Pizzaria / Lanches</option><option value="delivery">Delivery / Distribuidora</option><option value="material_construcao">Material de Construção</option><option value="farmacia">Farmácia</option></select>
      <input placeholder="WhatsApp Cozinha (opcional)" value={newCompKitchen} onChange={e => setNewCompKitchen(e.target.value)} style={{ padding: '8px 10px', borderRadius: 6, border: '1px solid var(--border)' }} />
      <button type="submit" style={{ padding: '8px 12px', borderRadius: 6, cursor: 'pointer', fontWeight: 600 }}>Cadastrar Loja</button>
    </form></Panel>}<Panel title="Tenants autorizados" icon={Layers}><div className="table-scroll"><table><thead><tr><th>EMPRESA</th><th>TENANT ID</th><th>ESCOPO</th><th/></tr></thead><tbody>{session.tenants.filter(t => (!tenantId || tenantId === t.id) && `${t.name} ${t.id}`.toLowerCase().includes(query.toLowerCase())).map(t => <tr key={t.id}><td><div className="inline"><span className="workspace-avatar">{t.name[0]}</span>{t.name}</div></td><td className="mono muted">{t.id}</td><td><span className="badge info">Autorizado</span></td><td style={{ display: 'flex', gap: 8 }}><button onClick={() => void loadCatalog(t.id)}>Catálogo RAG</button><button onClick={() => { setTenantId(t.id); navigate('Overview'); }}>Abrir <ArrowUpRight size={13}/></button></td></tr>)}</tbody></table></div></Panel>{catalogCompanyId && <Panel title={`Catálogo RAG · ${tenantName(catalogCompanyId)}`} icon={Database} aside={<button className="text-button" onClick={() => setCatalogCompanyId(null)}>Fechar</button>}><form onSubmit={e => void handleAddCatalogItem(e)} style={{ display: 'flex', gap: 10, padding: 12, flexWrap: 'wrap' }}>
      <input placeholder="Descrição do produto (ex: Pizza Calabresa Grande R$ 52,00)" value={newItemText} onChange={e => setNewItemText(e.target.value)} required style={{ flex: 2, minWidth: 240, padding: '8px 10px', borderRadius: 6, border: '1px solid var(--border)' }} />
      <input placeholder="Preço (ex: 52.00)" value={newItemPrice} onChange={e => setNewItemPrice(e.target.value)} style={{ width: 130, padding: '8px 10px', borderRadius: 6, border: '1px solid var(--border)' }} />
      <button type="submit" style={{ padding: '8px 14px', borderRadius: 6, cursor: 'pointer', fontWeight: 600 }}>Adicionar ao Catálogo</button>
    </form><div className="table-scroll"><table><thead><tr><th>CONTEÚDO NO RAG</th><th>PREÇO</th><th/></tr></thead><tbody>{catalogItems.map(ci => <tr key={ci.id}><td>{ci.content}</td><td className="mono muted">{ci.metadata?.preco ? `R$ ${ci.metadata.preco}` : '—'}</td><td><button className="text-button" onClick={() => void handleDeleteCatalogItem(ci.id)}>Remover</button></td></tr>)}{!catalogItems.length && <tr><td colSpan={3} className="muted">Nenhum item cadastrado neste catálogo.</td></tr>}</tbody></table></div></Panel>}</>}
    {page === 'Orders & Payments' && <><div className="info-banner"><ShoppingBag size={16}/><span>O método de pagamento registrado não comprova liquidação. Conciliação bancária não está disponível nesta API.</span></div><Panel title="Pedidos recentes" icon={ShoppingBag} aside={<span className="tag">Até 200 registros</span>}>{orders.length ? <div className="table-scroll"><table><thead><tr><th>PEDIDO</th><th>CLIENTE</th><th>TENANT</th><th>ITENS</th><th>MÉTODO</th><th>STATUS</th><th>DATA · AMT</th></tr></thead><tbody>{orders.filter(o => `${o.id} ${o.customer} ${o.phone}`.toLowerCase().includes(query.toLowerCase())).map(o => <tr key={o.id}><td className="mono">{o.id}</td><td>{o.customer}<small>{o.phone}</small></td><td>{tenantName(o.tenantId)}</td><td>{o.items.map(i => `${i.quantity ?? '—'} × ${i.name}`).join(', ')}</td><td>{o.paymentMethod || '—'}</td><td><span className="tag">{o.status}</span></td><td className="mono muted">{datetime(o.at)}</td></tr>)}</tbody></table></div> : <Empty/>}</Panel></>}
    </div><div className="page-footer"><span><Workflow size={12}/>Motor Operations Console</span><span>{isDemo ? 'Demonstração · sem conexão ao motor' : 'API operacional · acesso autenticado'}</span></div></div></main>
    {detail && <div className="modal-backdrop" onClick={() => setDetail(null)}><section ref={dialogRef} role="dialog" aria-modal="true" aria-label="Detalhe do evento" className="event-dialog" onClick={e => e.stopPropagation()} onKeyDown={e => { if (e.key === 'Escape') setDetail(null); }}><header><h2>Detalhe do evento</h2><button autoFocus className="icon-button" aria-label="Fechar detalhe" onClick={() => setDetail(null)}><X size={18}/></button></header><Badge status={detail.severity}/><h3 className="mono">{detail.kind}</h3><p>{detail.summary}</p>{Object.entries({ ID: detail.id, Tenant: tenantName(detail.tenantId), 'Horário AMT': datetime(detail.at), Origem: detail.service, Código: detail.code, Sessão: detail.conversationId }).map(([k, v]) => <div className="context-row" key={k}><span>{k}</span><code>{v || 'Não disponível'}</code></div>)}<small>Payload bruto omitido para proteger dados e credenciais.</small></section></div>}
  </div>;
}
createRoot(document.getElementById('root')!).render(<React.StrictMode><App/></React.StrictMode>);
