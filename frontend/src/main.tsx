
import React, { useCallback, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './styles.css';
import { api, apiDownload, apiPreview, API_ROOT, loadSession, logout, saveSession, SESSION_EVENT, money, type Session } from './api';
import { DataTable, ErrorNote, Field, Select, Toast, humanKey, short, Pill } from './ui';
import TypedForm, { type TypedFormKind } from './typedForms';
import SpecForm, { type FormSpec } from './specForm';
import { HorizontalBarChart, Donut, CHART_COLORS } from './charts';
import { SearchResults, SearchBox } from './Search';
import AddCompanyForm from './components/AddCompanyForm';
import { CompanySwitcher } from './components/CompanySwitcher';

const CID = () => loadSession()?.companyId ?? 1;

/* ---------- generic endpoint page ---------- */
type Action = { label: string; path: (v: string, values?: Record<string, string>) => string; body?: string; method?: 'POST' | 'GET' | 'PATCH' | 'DELETE'; spec?: FormSpec; download?: string; query?: boolean; permission?: string };
type PageCfg = {
  id: string; title: string; getPath?: string; empty?: string;
  post?: { label: string; path: string | ((values: Record<string, string>) => string); body?: string };
  form?: TypedFormKind;
  spec?: FormSpec;
  actions?: Action[]; note?: string; writePermission?: string; writePermissions?: string[];
  /** Sidebar/sub-nav grouping within a module (Finance consolidation). */
  group?: string;
  /** Page-level read permission override (e.g. own-account MFA inside the admin-only Administration module). */
  readPermission?: string;
  /** When the GET returns an object, render this array property as the table rows (e.g. GST inward register). */
  listKey?: string;
  /** Prefill the create form from the loaded view record (settings pages). */
  prefill?: boolean;
};
type ModuleCfg = { id: string; label: string; icon: string; pages: PageCfg[] };

function EntityPage({ page, record, moduleLabel, initialTab }: { page: PageCfg; record?: string; moduleLabel?: string; initialTab?: string }) {
  const [rows, setRows] = useState<Array<Record<string, unknown>> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(''); const [msg, setMsg] = useState('');
  const [actionValue, setActionValue] = useState(record ?? ''); const [actionIdx, setActionIdx] = useState(0);
  const [resultRows, setResultRows] = useState<Array<Record<string, unknown>> | null>(null);
  const [resultTitle, setResultTitle] = useState('');
  const [tab, setTab] = useState<'view' | 'create' | 'actions'>(() => initialTab === 'create' ? 'create' : initialTab === 'actions' ? 'actions' : page.getPath ? 'view' : 'create');
  const session = loadSession();
  const writable = page.writePermissions
    ? page.writePermissions.every(permission => hasExactPermission(session, permission))
    : page.writePermission ? hasExactPermission(session, page.writePermission) : canWrite(session);
  // Actions are gated per-action (not by page writability): read-only users
  // still see GET/download actions (payslip detail, statutory exports, PDFs),
  // writers see everything their permissions allow.
  const actions = (page.actions ?? []).filter(a =>
    (a.permission ? hasExactPermission(session, a.permission) : writable || a.method === 'GET'));
  const actionIndex = Math.min(actionIdx, Math.max(0, actions.length - 1));
  const action = actions[actionIndex];

  const load = useCallback(async () => {
    if (!page.getPath) return;
    setLoading(true); setError('');
    try {
      const path = page.getPath.includes('?') ? `${page.getPath}&company_id=${CID()}` : `${page.getPath}?company_id=${CID()}`;
      const data = await api<unknown>(path);
      if (Array.isArray(data)) setRows(data as Array<Record<string, unknown>>);
      else if (page.listKey && data && typeof data === 'object' && Array.isArray((data as Record<string, unknown>)[page.listKey]))
        setRows((data as Record<string, unknown>)[page.listKey] as Array<Record<string, unknown>>);
      else setRows([data as Record<string, unknown>]);
    } catch (err) { setError(err instanceof Error ? err.message : 'Failed'); }
    finally { setLoading(false); }
  }, [page.getPath]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { setTab(initialTab === 'create' ? 'create' : initialTab === 'actions' ? 'actions' : page.getPath ? 'view' : 'create'); setActionIdx(0); setRows(null); setResultRows(null); setError(''); setMsg(''); }, [page.id]); // eslint-disable-line
  // A record deep-link selects the record and opens its detail drawer on the
  // View tab (legacy links without ?tab= still work: they land on the list
  // with the record selected and its details + Actions shortcut visible).
  useEffect(() => { if (record) setActionValue(record); }, [record]);
  useEffect(() => { if (initialTab === 'create') setTab('create'); else if (initialTab === 'actions') setTab('actions'); else if (initialTab === 'view') setTab('view'); }, [initialTab]);
  const selectedRow = actionValue ? rows?.find(r => r.id !== undefined && String(r.id) === actionValue) : undefined;

  const runAction = async () => {
    const a = action; if (!a) return; setError(''); setMsg('');
    if (a.method === 'DELETE' && !window.confirm(`Delete record ${actionValue}? This cannot be undone.`)) return;
    try {
      const actionPath = a.path(actionValue);
      if (a.method === 'GET' && (a.download || /(\/pdf\b|\.(pdf|xml|csv|xlsx)(\?|$))/i.test(actionPath))) {
        if (a.download) await apiDownload(actionPath, a.download);
        else await apiPreview(actionPath);
        setMsg('Document opened');
        return;
      }
      const method = a.method ?? 'POST';
      const r = await api(a.path(actionValue), { method, body: (method === 'GET' || method === 'DELETE') ? undefined : (a.body ?? '{}') });
      if (r && typeof r === 'object' && typeof (r as Record<string, unknown>).mailto === 'string') {
        const mailto = String((r as Record<string, unknown>).mailto);
        setMsg('SMTP not configured — opening your mail client…');
        window.open(mailto, '_self');
      } else if (method === 'GET' && r && typeof r === 'object') {
        setResultTitle(a.label);
        setResultRows(Array.isArray(r) ? r as Array<Record<string, unknown>> : [r as Record<string, unknown>]);
        setMsg(`${a.label} complete — result below.`);
      } else {
        const id = r && typeof r === 'object' ? (r as Record<string, unknown>).number ?? (r as Record<string, unknown>).reference ?? (r as Record<string, unknown>).id : undefined;
        setMsg(id ? `Done — ${String(id)}` : 'Done successfully');
      }
      void load();
    } catch (err) { setError(err instanceof Error ? err.message : 'Failed'); }
  };

  return (<>
    <header><div><p className="eyebrow">{(moduleLabel ?? 'MODULE').toUpperCase()} / {page.title.toUpperCase()}</p><h1>{page.title}</h1>{page.note && <p>{page.note}</p>}</div><div className="headerActions">{tab === 'view' && <button className="ghost" onClick={() => window.print()}>Print</button>}{page.getPath && <button className="ghost" disabled={loading} onClick={() => void load()}>{loading ? 'Refreshing…' : 'Refresh'}</button>}</div></header>
    {error && <ErrorNote e={error} />}{msg && <Toast msg={msg} />}
    <div className="tabs" role="tablist" aria-label="Page views">{page.getPath && <button type="button" role="tab" aria-selected={tab === 'view'} className={tab === 'view' ? 'active' : ''} onClick={() => setTab('view')}>View</button>}{writable && (page.post || page.form || page.spec) && <button type="button" role="tab" aria-selected={tab === 'create'} className={tab === 'create' ? 'active' : ''} onClick={() => setTab('create')}>{page.prefill ? 'Edit settings' : page.post?.label ?? 'Create'}</button>}{actions.length > 0 && <button type="button" role="tab" aria-selected={tab === 'actions'} className={tab === 'actions' ? 'active' : ''} onClick={() => setTab('actions')}>Actions</button>}{actionValue && tab === 'view' && <span className="selectedChip" role="status">Selected record <b>#{actionValue}</b>{actions.length > 0 && <button type="button" className="ghost small" onClick={() => setTab('actions')}>Actions →</button>}</span>}</div>

    {tab === 'view' && page.getPath && <section className="panel"><DataTable rows={rows} loading={loading} empty={page.empty} selectedId={actionValue || undefined} onRowClick={r => { if (r.id !== undefined) setActionValue(String(r.id)); }} /></section>}
    {tab === 'view' && selectedRow && <section className="panel detailDrawer" aria-label={`Details for record ${actionValue}`}><div className="detailHead"><h2>Record #{actionValue}</h2>{actions.length > 0 && writable && <button type="button" className="primary" onClick={() => setTab('actions')}>Go to actions</button>}<button type="button" className="ghost small" onClick={() => setActionValue('')}>Close</button></div><dl className="detailGrid">{Object.entries(selectedRow).slice(0, 24).map(([k, v]) => <div key={k}><dt>{humanKey(k)}</dt><dd>{/status|outcome/i.test(k) ? <Pill v={v} /> : short(v)}</dd></div>)}</dl></section>}
    {resultRows && <section className="panel resultPanel" aria-label={`Result: ${resultTitle}`}><div className="detailHead"><h2>Result — {resultTitle}</h2><button type="button" className="ghost small" onClick={() => setResultRows(null)}>Close</button></div><DataTable rows={resultRows} loading={false} empty="No result rows" /></section>}
    {tab === 'create' && page.form && <TypedForm kind={page.form} onDone={m => { setMsg(m); void load(); }} />}
    {tab === 'create' && page.spec && !page.form && <SpecForm key={page.prefill ? (rows ? 'prefilled' : 'waiting') : page.id} spec={page.spec} initialValues={page.prefill ? (rows?.[0] as Record<string, unknown> | undefined) : undefined} resolvePath={(_, values) => typeof page.post!.path === 'function' ? page.post!.path(values) : page.post!.path} onDone={m => { setMsg(m); void load(); }} />}
    {tab === 'actions' && action && <section className="panel"><p className="eyebrow">ACTION</p><h2>{action.label}</h2><div className="formInline">{!action.spec && <Field label="Record ID" value={actionValue} onChange={setActionValue} />}<Select label="Action" value={String(actionIndex)} onChange={v => { const i = Number(v); setActionIdx(i); }} options={actions.map((a, i) => [String(i), a.label])} /></div>{action.spec ? <SpecForm key={`${action.label}:${actionValue}`} spec={action.spec} resolvePath={(id, values) => action.path(id, values)} recordId={true} initialRecord={actionValue} initialValues={selectedRow} onDone={m => { setMsg(m); void load(); }} /> : <button className="primary" onClick={() => void runAction()}>Run</button>}</section>}
  </>);
}

/* ---------- catalog ---------- */
const today = () => new Date().toISOString().slice(0, 10);
const todayPlus = (days: number) => new Date(Date.now() + days * 864e5).toISOString().slice(0, 10);

const SALES_LINES = (label = 'Line items') => ({
  key: 'lines', label, addLabel: 'Add line', minRows: 1,
  columns: [
    { key: 'item_id', label: 'Item', type: 'select' as const, required: true, asNumber: true, optionsFrom: ITEM_SRC },
    { key: 'description', label: 'Description', required: true },
    { key: 'quantity', label: 'Qty', type: 'number' as const, def: '1', required: true },
    { key: 'unit_price', label: 'Unit price', type: 'number' as const, required: true },
    { key: 'discount_percent', label: 'Disc %', type: 'number' as const, def: '0' },
    { key: 'tax_rate', label: 'Tax %', type: 'number' as const, def: '18' },
  ],
});

const PURCHASE_LINES = (label = 'Line items') => SALES_LINES(label);
const ITEM_LINES = (label = 'Lines') => ({
  key: 'lines', label, addLabel: 'Add line', minRows: 1,
  columns: [
    { key: 'item_id', label: 'Item', type: 'select' as const, required: true, asNumber: true, optionsFrom: ITEM_SRC },
    { key: 'description', label: 'Description', required: true },
    { key: 'quantity', label: 'Qty', type: 'number' as const, def: '1', required: true },
    { key: 'estimated_unit_cost', label: 'Est. cost', type: 'number' as const, required: true },
  ],
});

// Resolve dropdown sources at request time so company switches are respected.
const CUSTOMER_SRC = { path: () => `/parties?company_id=${CID()}&party_type=customer`, value: 'id', label: 'name' };
const SUPPLIER_SRC = { path: () => `/parties?company_id=${CID()}&party_type=supplier`, value: 'id', label: 'name' };
const PO_SRC = { path: () => `/purchase-orders?company_id=${CID()}`, value: 'id', label: 'number' };
const BOM_SRC = { path: () => `/bill-of-materials?company_id=${CID()}`, value: 'id', label: 'id' };
const ASSET_SRC = { path: () => `/maintenance-assets?company_id=${CID()}`, value: 'id', label: 'name' };
const ITEM_SRC = { path: () => `/items?company_id=${CID()}`, value: 'id', label: 'sku' };
const WAREHOUSE_SRC = { path: () => `/warehouses?company_id=${CID()}`, value: 'id', label: 'name' };
const BANK_SRC = { path: () => `/bank-accounts?company_id=${CID()}`, value: 'id', label: 'name' };
const ACCOUNT_SRC = { path: () => `/accounts?company_id=${CID()}`, value: 'id', label: 'name' };
const INVOICE_SRC = { path: () => `/invoices?company_id=${CID()}&invoice_type=ar`, value: 'id', label: 'number' };
const DEPARTMENT_SRC = { path: () => `/hr/departments?company_id=${CID()}`, value: 'id', label: 'code' };
const DESIGNATION_SRC = { path: () => `/hr/designations?company_id=${CID()}`, value: 'id', label: 'code' };
const EMPLOYEE_SRC = { path: () => `/hr/employees?company_id=${CID()}`, value: 'id', label: 'employee_code' };
const PROJECT_SRC = { path: () => `/projects?company_id=${CID()}`, value: 'id', label: 'name' };
const ROLE_SRC = { path: () => `/admin/roles?company_id=${CID()}`, value: 'id', label: 'name' };

const M: ModuleCfg[] = [
  { id: 'finance', label: 'Finance', icon: '◉', pages: [
    { id: 'accounts', title: 'Chart of accounts', getPath: '/accounts', post: { label: 'Create account', path: '/accounts', body: '{}' }, spec: { title: 'New account', fields: [
      { key: 'code', label: 'Code', required: true, placeholder: '4001' },
      { key: 'name', label: 'Account name', required: true, placeholder: 'Sales Revenue' },
      { key: 'account_type', label: 'Type', type: 'select', def: 'asset', options: [['asset', 'Asset'], ['liability', 'Liability'], ['equity', 'Equity'], ['revenue', 'Revenue'], ['expense', 'Expense']] },
    ] }, empty: 'No accounts yet.' },
    { id: 'number-sequences', title: 'Number sequences', post: { label: 'Create sequence', path: '/number-sequences', body: '{}' }, spec: { title: 'New number sequence', fields: [
      { key: 'document_type', label: 'Document type', type: 'select', def: 'ar_invoice', options: [['ar_invoice', 'AR invoice'], ['ap_invoice', 'AP invoice'], ['receipt', 'Receipt'], ['payment', 'Payment'], ['sales_quote', 'Sales quote'], ['sales_order', 'Sales order'], ['purchase_request', 'Purchase request'], ['rfq', 'RFQ'], ['purchase_order', 'Purchase order'], ['goods_receipt', 'Goods receipt'], ['stock_transfer', 'Stock transfer'], ['sales_delivery', 'Sales delivery']] },
      { key: 'prefix', label: 'Prefix', def: 'INV' },
      { key: 'next_number', label: 'Next number', type: 'number', def: '1', min: 1 },
      { key: 'padding', label: 'Padding', type: 'number', def: '5', min: 1, max: 12 },
    ] }, note: 'Required before documents can be numbered.' },
    { id: 'invoices', title: 'Invoices', getPath: '/invoices?invoice_type=ar', form: 'ar-invoice', post: { label: 'Create invoice', path: '/invoices', body: '{}' }, actions: [
      { label: 'Post invoice', path: id => `/invoices/${id}/post`, body: '{}' },
      { label: 'Download PDF', path: id => `/invoices/${id}/pdf`, body: '{}', method: 'GET', download: 'invoice.pdf', spec: undefined },
      { label: 'Generate GST e-invoice JSON', path: id => `/invoices/${id}/gst-einvoice`, body: '{}', spec: undefined },
      { label: 'Register e-invoice (IRN)', path: id => `/gst/invoices/${id}/register`, body: '{}', permission: 'finance:invoice' },
      { label: 'View e-invoice status (IRN)', method: 'GET', permission: 'finance:invoice', path: id => `/gst/invoices/${id}` },
      { label: 'Download e-invoice XML', method: 'GET', download: 'e-invoice.xml', permission: 'finance:invoice', path: id => `/invoices/${id}/e-invoice.xml` },
      { label: 'Cancel IRN', path: id => `/gst/invoices/${id}/cancel`, body: '{}', permission: 'finance:invoice', spec: { title: 'Cancel IRN', fields: [
        { key: 'reason_code', label: 'Cancel reason', type: 'select', required: true, def: '1', options: [['1', 'Duplicate'], ['2', 'Data entry mistake'], ['3', 'Other']] },
        { key: 'remark', label: 'Remark', def: '' },
      ] } },
      { label: 'Export invoices CSV', path: () => `/invoices/export.csv?company_id=${CID()}`, body: '{}', method: 'GET', download: 'invoices.csv', spec: undefined },
      { label: 'Export invoices XLSX', path: () => `/invoices/export.xlsx?company_id=${CID()}`, body: '{}', method: 'GET', download: 'invoices.xlsx', spec: undefined },
      { label: 'Send email', path: id => `/invoices/${id}/send-email`, body: '{}', spec: { title: 'Send invoice by email', fields: [
        { key: 'to_email', label: 'Recipient email', type: 'text', required: true, def: '', placeholder: 'customer@example.com' },
        { key: 'subject', label: 'Subject', def: '', placeholder: 'Leave blank for default' },
        { key: 'body', label: 'Message body', type: 'textarea', def: '', placeholder: 'Leave blank for default' },
      ] } },
    ], empty: 'No AR invoices yet.', note: 'Creating an invoice reserves nothing; post it after review.' },
    { id: 'ap-invoices', title: 'Vendor invoices', getPath: '/invoices?invoice_type=ap', form: 'ap-invoice', post: { label: 'Create AP invoice', path: '/invoices', body: '{}' }, actions: [
      { label: 'Post invoice', path: id => `/invoices/${id}/post`, body: '{}' },
      { label: 'Download PDF', path: id => `/invoices/${id}/pdf`, body: '{}', method: 'GET' },
      { label: 'Send email', path: id => `/invoices/${id}/send-email`, body: '{}', spec: { title: 'Send invoice by email', fields: [
        { key: 'to_email', label: 'Recipient email', type: 'text', required: true, def: '', placeholder: 'vendor@example.com' },
        { key: 'subject', label: 'Subject', def: '', placeholder: 'Leave blank for default' },
        { key: 'body', label: 'Message body', type: 'textarea', def: '', placeholder: 'Leave blank for default' },
      ] } },
    ], empty: 'No AP invoices yet.' },
    { id: 'payments', title: 'Payments & allocations', getPath: '/payments', form: 'payment', post: { label: 'Record receipt / payment', path: '/payments', body: '{}' }, actions: [{ label: 'Allocate payment to invoice', path: id => `/payments/${id}/allocate`, body: '{}', spec: { title: 'Allocate payment', fields: [
      { key: 'invoice_id', label: 'Invoice', type: 'select', required: true, asNumber: true, optionsFrom: INVOICE_SRC },
      { key: 'amount', label: 'Amount', type: 'number', required: true, def: '295000', min: 0, step: 'any' },
    ] } }, { label: 'Mark TDS challan', method: 'PATCH', path: id => `/payments/${id}/tds-challan`, permission: 'finance:payment', spec: { title: 'Record TDS challan', method: 'PATCH', fields: [
      { key: 'challan_ref', label: 'Challan reference (BSR + challan no.)', required: true, def: '' },
    ] } }], note: 'Allocation links an open payment to an open invoice. Withholding (TDS/TCS) is set via the payment form section field.' },
    { id: 'journal', title: 'Journal entries', getPath: '/journal-entries', form: 'journal', post: { label: 'Create journal', path: '/journal-entries', body: '{}' }, actions: [{ label: 'Post journal (requires approved action)', path: id => `/journal-entries/${id}/post`, body: '{}', query: true, spec: { title: 'Post journal', query: true, fields: [
      { key: 'approval_id', label: 'Approval ID', type: 'number', required: true, min: 1, placeholder: 'Create and approve a journal_entry action first' },
    ] } }], note: 'Journals must be balanced and approved before posting.' },
    { id: 'trial-balance', title: 'Trial balance', getPath: '/trial-balance', empty: 'Nothing posted yet.', actions: [{ label: 'Export trial balance CSV', method: 'GET', download: 'trial-balance.csv', permission: 'reports:view', path: () => `/reports/export/trial-balance.csv?company_id=${CID()}` }] },
    { id: 'ageing', title: 'AR/AP ageing', getPath: '/ageing?invoice_type=ar', note: 'Open AR items bucketed by due date. Change invoice_type=ap in the URL for payables.' },
    { id: 'fiscal-periods', title: 'Fiscal periods', getPath: '/fiscal-periods', post: { label: 'Create period', path: '/fiscal-periods', body: '{}' }, spec: { title: 'New fiscal period', fields: [
      { key: 'code', label: 'Code', required: true, def: 'FY26-Q3' },
      { key: 'name', label: 'Name', required: true, def: 'Oct–Dec 2026' },
      { key: 'start_date', label: 'Start date', type: 'date', required: true, def: today() },
      { key: 'end_date', label: 'End date', type: 'date', required: true, def: todayPlus(364) },
    ] } },
    { id: 'price-lists', title: 'Price lists', getPath: '/price-lists', post: { label: 'Create price list', path: '/price-lists', body: '{}' }, spec: { title: 'New price list', fields: [
      { key: 'code', label: 'Code', required: true, def: 'STD' },
      { key: 'name', label: 'Name', required: true, def: 'Standard' },
      { key: 'currency', label: 'Currency', def: 'INR' },
      { key: 'valid_from', label: 'Valid from', type: 'date', required: true, def: today() },
      { key: 'valid_until', label: 'Valid until', type: 'date', required: true, def: '2027-03-31' },
    ], lines: { key: 'lines', label: 'Items', addLabel: 'Add item', minRows: 1, columns: [
      { key: 'item_id', label: 'Item', type: 'select', asNumber: true, optionsFrom: ITEM_SRC },
      { key: 'unit_price', label: 'Unit price', type: 'number', def: '25000' },
    ] } } },
    { id: 'bank-accounts', title: 'Bank accounts', getPath: '/bank-accounts', post: { label: 'Create bank account', path: '/bank-accounts', body: '{}' }, spec: { title: 'New bank account', fields: [
      { key: 'code', label: 'Code', required: true, def: 'HDFC-001' },
      { key: 'name', label: 'Account name', required: true, def: 'HDFC Current' },
      { key: 'currency', label: 'Currency', def: 'INR' },
      { key: 'gl_account_id', label: 'GL account ID (optional)', type: 'number', min: 1 },
    ] } },
    { id: 'bank-recon', title: 'Bank reconciliation', getPath: '/bank-reconciliations', post: { label: 'New reconciliation', path: '/bank-reconciliations', body: '{}' }, spec: { title: 'New reconciliation', query: true, fields: [
      { key: 'bank_account_id', label: 'Bank account', type: 'select', required: true, optionsFrom: { ...BANK_SRC }, asNumber: true },
      { key: 'statement_date', label: 'Statement date', type: 'date', required: true, def: today() },
      { key: 'opening_balance', label: 'Opening balance', type: 'number', def: '500000', step: 'any' },
      { key: 'closing_balance', label: 'Closing balance', type: 'number', def: '795000', step: 'any' },
      { key: 'notes', label: 'Notes', def: 'November statement' },
    ] } },
    { id: 'fixed-assets', title: 'Fixed assets', getPath: '/fixed-assets', post: { label: 'Register asset', path: '/fixed-assets', body: '{}' }, spec: { title: 'Register fixed asset', query: true, fields: [
      { key: 'code', label: 'Code', required: true, def: 'FA-0001' },
      { key: 'name', label: 'Asset name', required: true, def: 'Laptop - Design team' },
      { key: 'category', label: 'Category', def: 'IT' },
      { key: 'purchase_date', label: 'Purchase date', type: 'date', required: true, def: today() },
      { key: 'cost', label: 'Cost', type: 'number', required: true, def: '85000', step: 'any' },
      { key: 'salvage_value', label: 'Salvage value', type: 'number', def: '5000', step: 'any' },
      { key: 'useful_life_months', label: 'Useful life (months)', type: 'number', def: '36', min: 1 },
    ] }, actions: [{ label: 'Link GL accounts', path: id => `/finance/fixed-assets/${id}`, method: 'PATCH', permission: 'finance:post', spec: { title: 'Set fixed-asset GL accounts', method: 'PATCH', fields: [
      { key: 'asset_account_id', label: 'Asset account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
      { key: 'accumulated_depreciation_account_id', label: 'Accumulated depreciation account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
      { key: 'depreciation_expense_account_id', label: 'Depreciation expense account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
      { key: 'impairment_loss', label: 'Impairment loss', type: 'number', def: '0', step: 'any' },
    ] } },
    { label: 'Capitalise asset', path: id => `/finance/fixed-assets/${id}/capitalize`, permission: 'finance:post', spec: { title: 'Capitalise fixed asset', fields: [
      { key: 'asset_account_id', label: 'Asset account (optional)', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
      { key: 'payable_account_id', label: 'Payable account (optional)', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
    ] } },
    { label: 'Post depreciation', path: id => `/finance/fixed-assets/${id}/depreciate`, permission: 'finance:post', spec: { title: 'Post depreciation', fields: [
      { key: 'months', label: 'Months', type: 'number', required: true, def: '1', min: 1 },
      { key: 'depreciation_date', label: 'Posting date', type: 'date', required: true, def: today() },
    ] } },
    { label: 'Dispose asset', path: id => `/finance/fixed-assets/${id}/dispose`, permission: 'finance:post', spec: { title: 'Dispose fixed asset', fields: [
      { key: 'disposal_date', label: 'Disposal date', type: 'date', required: true, def: today() },
      { key: 'proceeds', label: 'Proceeds', type: 'number', def: '0', step: 'any' },
      { key: 'bank_account_id', label: 'Deposit bank account (optional)', type: 'select', asNumber: true, optionsFrom: { ...BANK_SRC } },
    ] } }] },
  ]},
  { id: 'finance-core', label: 'Finance core', icon: '◇', pages: [
    { id: 'fc-currencies', title: 'Currencies', getPath: '/finance/currencies', post: { label: 'Add currency', path: '/finance/currencies' }, spec: { title: 'Add a company currency', fields: [
      { key: 'code', label: 'ISO code', required: true, def: 'USD', placeholder: 'USD', max: 3 },
      { key: 'name', label: 'Currency name', required: true, def: 'US Dollar' },
      { key: 'symbol', label: 'Symbol', def: '$' },
      { key: 'decimal_places', label: 'Decimal places', type: 'number', def: '2', min: 0, max: 6 },
    ] }, writePermission: 'finance:post', empty: 'No additional currencies yet.' },
    { id: 'fc-rates', title: 'Exchange rates', getPath: '/finance/exchange-rates', post: { label: 'Save exchange rate', path: '/finance/exchange-rates' }, spec: { title: 'Exchange rate', fields: [
      { key: 'from_currency', label: 'From currency', required: true, def: 'USD', max: 3 },
      { key: 'to_currency', label: 'To currency', required: true, def: 'INR', max: 3 },
      { key: 'rate', label: 'Rate', type: 'number', required: true, def: '83.5', step: 'any', min: 0 },
      { key: 'effective_date', label: 'Effective from', type: 'date', required: true, def: today() },
      { key: 'source', label: 'Source', def: 'manual', placeholder: 'manual / bank / RBI' },
    ] }, writePermission: 'finance:post', note: 'The latest effective rate at or before the posting date is used for revaluation.' },
    { id: 'fc-fx', title: 'FX revaluation', getPath: '/finance/exchange-rates', post: { label: 'Run revaluation', path: '/finance/fx-revalue' }, spec: { title: 'Revalue open foreign-currency balances', fields: [
      { key: 'as_of', label: 'Revaluation date', type: 'date', required: true, def: today() },
      { key: 'base_currency', label: 'Base currency (optional)', def: '', placeholder: 'Defaults to company base currency', max: 3 },
      { key: 'fx_gain_account_id', label: 'FX gain account (optional)', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC }, placeholder: '— Use posting profile —' },
      { key: 'fx_loss_account_id', label: 'FX loss account (optional)', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC }, placeholder: '— Use posting profile —' },
    ] }, writePermission: 'finance:post', note: 'Posts the difference between captured and current rates once per invoice and date.' },
    { id: 'fc-budgets', title: 'Budgets', getPath: '/finance/budgets', post: { label: 'Create budget', path: '/finance/budgets' }, spec: { title: 'New budget', fields: [
      { key: 'name', label: 'Budget name', required: true, def: 'Marketing FY26' },
      { key: 'account_id', label: 'Account', type: 'select', required: true, asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
      { key: 'cost_center', label: 'Cost centre', def: '' },
      { key: 'period_start', label: 'Start date', type: 'date', required: true, def: today() },
      { key: 'period_end', label: 'End date', type: 'date', required: true, def: todayPlus(30) },
      { key: 'amount', label: 'Budget amount', type: 'number', required: true, def: '100000', step: 'any' },
      { key: 'alert_threshold', label: 'Alert at %', type: 'number', def: '80', min: 1, max: 200 },
    ] }, writePermission: 'finance:post', note: 'Cost centre is a grouping label; variance is calculated per account and period.' },
    { id: 'fc-variance', title: 'Budget variance', getPath: '/finance/budgets/variance', empty: 'No budgets configured yet.', note: 'Actuals are net posted journals in the budget period; reversals cancel their originals.' },
    { id: 'fc-sync', title: 'Subledger → GL sync', getPath: '/trial-balance', post: { label: 'Post unposted documents', path: '/finance/subledger/sync' }, spec: { title: 'Post subledger documents to the general ledger', fields: [
      { key: 'as_of', label: 'Include documents up to', type: 'date', required: true, def: today() },
      { key: 'include_invoices', label: 'Include AR/AP invoices', type: 'checkbox', def: 'true' },
      { key: 'include_payments', label: 'Include receipts and payments', type: 'checkbox', def: 'true' },
      { key: 'include_grns', label: 'Include posted goods receipts', type: 'checkbox', def: 'true' },
    ] }, writePermission: 'finance:post', note: 'Idempotent: each document posts at most one GL entry. Review trial balance after running.' },
    { id: 'fc-statement-lines', title: 'Bank statement lines', getPath: '/finance/bank-statement-lines', post: { label: 'Import line', path: '/finance/bank-statement-lines' }, spec: { title: 'Import a bank statement line', fields: [
      { key: 'bank_account_id', label: 'Bank account', type: 'select', required: true, asNumber: true, optionsFrom: { ...BANK_SRC } },
      { key: 'reconciliation_id', label: 'Reconciliation ID (optional)', type: 'number', min: 1 },
      { key: 'statement_date', label: 'Statement date', type: 'date', required: true, def: today() },
      { key: 'description', label: 'Description', required: true, def: 'Customer receipt' },
      { key: 'reference', label: 'Reference', def: '' },
      { key: 'amount', label: 'Amount', type: 'number', required: true, def: '0', step: 'any' },
      { key: 'direction', label: 'Direction', type: 'select', required: true, def: 'credit', options: [['credit', 'Credit (money in)'], ['debit', 'Debit (money out)']] },
      { key: 'currency', label: 'Currency', def: 'INR', max: 3 },
    ] }, writePermission: 'finance:post' },
    { id: 'fc-recon-workbench', title: 'Bank reconciliation workbench', getPath: '/bank-reconciliations', writePermission: 'finance:post', actions: [
      { label: 'Auto-match and post unmatched', path: id => `/finance/bank-reconciliations/${id}/auto-match`, permission: 'finance:post', spec: { title: 'Match statement lines to posted bank entries', fields: [
        { key: 'tolerance_days', label: 'Date tolerance (days)', type: 'number', def: '3', min: 0, max: 90 },
        { key: 'auto_post_unmatched', label: 'Post unmatched lines to clearing account', type: 'checkbox', def: 'false' },
        { key: 'clearing_account_id', label: 'Clearing account (optional)', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC }, placeholder: '— Use posting profile —' },
      ] } },
      { label: 'Reconciliation summary', path: id => `/finance/bank-reconciliations/${id}/summary`, method: 'GET', permission: 'data:view' },
    ], note: 'Select a reconciliation row to match by amount, date and reference. Unmatched lines can be posted to a clearing account.' },
    { id: 'fc-notes', title: 'Credit & debit notes', getPath: '/finance/credit-debit-notes', post: { label: 'Create note', path: '/finance/credit-debit-notes' }, spec: { title: 'New credit / debit note', fields: [
      { key: 'note_type', label: 'Note type', type: 'select', required: true, def: 'credit', options: [['credit', 'Credit note'], ['debit', 'Debit note']] },
      { key: 'source_invoice_id', label: 'Source invoice (optional)', type: 'select', asNumber: true, optionsFrom: { ...INVOICE_SRC }, placeholder: '— No source invoice —' },
      { key: 'number', label: 'Note number (optional)', def: '', placeholder: 'Generated when blank' },
      { key: 'note_date', label: 'Note date', type: 'date', required: true, def: today() },
      { key: 'amount', label: 'Amount', type: 'number', required: true, def: '0', step: 'any', min: 0 },
      { key: 'reason', label: 'Reason', type: 'textarea', def: '' },
    ] }, writePermission: 'finance:post', actions: [
      { label: 'Post note to GL', path: id => `/finance/credit-debit-notes/${id}/post`, permission: 'finance:post', spec: { title: 'Post note', fields: [
        { key: 'ar_account_id', label: 'Receivable account (optional)', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC }, placeholder: '— Use posting profile —' },
        { key: 'revenue_account_id', label: 'Revenue / returns account (optional)', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC }, placeholder: '— Use posting profile —' },
      ] } },
      { label: 'Reverse posted note', path: id => `/finance/credit-debit-notes/${id}/reverse`, permission: 'finance:post', spec: { title: 'Reverse note', fields: [
        { key: 'reversal_date', label: 'Reversal date', type: 'date', required: true, def: today() },
      ] } },
    ] },
    { id: 'fc-journal-reversals', title: 'Journal reversals', getPath: '/journal-entries', writePermission: 'finance:post', actions: [
      { label: 'Reverse journal entry', path: id => `/finance/journals/${id}/reverse`, permission: 'finance:post', spec: { title: 'Reverse journal', fields: [
        { key: 'reversal_date', label: 'Reversal date', type: 'date', required: true, def: today() },
      ] } },
    ], note: 'Select a posted journal. Reversals are themselves posted and linked to the original entry.' },
    { id: 'fc-invoice-reversals', title: 'Invoice reversals', getPath: '/invoices?invoice_type=ar', writePermission: 'finance:post', actions: [
      { label: 'Reverse invoice GL posting', path: id => `/finance/invoices/${id}/reverse`, permission: 'finance:post', spec: { title: 'Reverse invoice', fields: [
        { key: 'reversal_date', label: 'Reversal date', type: 'date', required: true, def: today() },
      ] } },
    ], note: 'Requires the invoice to have been posted to the GL by subledger sync.' },
    { id: 'fc-cash-flow', title: 'Cash flow', getPath: '/finance/cash-flow', empty: 'No posted cash movements yet.', note: 'Direct cash movement plus an indirect operating-profit and working-capital view.' },
    { id: 'gstr1', title: 'GSTR-1 outward supplies', getPath: `/gst/gstr1?from_date=${today()}&to_date=${today()}`, note: 'Filing-shape JSON (B2B/B2CL/HSN sections + totals) for posted AR invoices in range; adjust dates via the API.' },
    { id: 'gstr3b', title: 'GSTR-3B summary', getPath: `/gst/gstr3b?from_date=${today()}&to_date=${today()}`, note: 'Outward taxable value and CGST/SGST/IGST totals for posted AR invoices in range.' },
    { id: 'tds-rates', title: 'TDS/TCS rates', getPath: '/gst/tds-rates', post: { label: 'Add rate', path: '/gst/tds-rates', body: '{}' }, spec: { title: 'New TDS/TCS rate', fields: [
      { key: 'section', label: 'Section (e.g. 194C, 206C)', required: true, def: '194C' },
      { key: 'rate_pct', label: 'Rate (%)', type: 'number', required: true, def: '2', min: 0, max: 100, step: 'any' },
      { key: 'threshold_amount', label: 'Threshold (₹)', type: 'number', def: '30000', min: 0, step: 'any' },
      { key: 'nature_of_payment', label: 'Nature of payment', def: '' },
      { key: 'active', label: 'Active', type: 'checkbox', def: 'true' },
    ] }, writePermission: 'finance:configure', note: 'Withholding applies on payments (TDS) and receipts (TCS) naming the section; configure the tax-withheld account on the procurement posting profile.', empty: 'No withholding rates configured.' },
    { id: 'tds-summary', title: 'TDS/TCS summary', getPath: `/gst/tds-summary?from_date=${today()}&to_date=${today()}`, note: '26AS-style rollup by section: gross amounts, tax withheld and challan coverage for the selected range.' },
  ]},
  { id: 'sales', label: 'Sales', icon: '◍', pages: [
    { id: 'parties', title: 'Customers & vendors', getPath: '/parties', form: 'party', post: { label: 'Create party', path: '/parties', body: '{}' }, empty: 'No parties yet.' },
    { id: 'quotes', title: 'Quotes', getPath: '/sales-quotes', post: { label: 'Create quote', path: '/sales-quotes', body: '{}' }, spec: { title: 'New quotation', fields: [
      { key: 'customer_id', label: 'Customer', type: 'select', required: true, asNumber: true, optionsFrom: { ...CUSTOMER_SRC } },
      { key: 'quote_date', label: 'Quote date', type: 'date', required: true, def: today() },
      { key: 'valid_until', label: 'Valid until', type: 'date', required: true, def: todayPlus(30) },
      { key: 'currency', label: 'Currency', def: 'INR' },
      { key: 'notes', label: 'Notes', def: 'Thanks for your business' },
    ], lines: SALES_LINES('Quoted items') }, actions: [{ label: 'Send quote', path: id => `/sales-quotes/${id}/send`, body: '{}' },
      { label: 'Cancel quote', path: id => `/sales-quotes/${id}/cancel`, body: '{}', permission: 'sales:write' },
      { label: 'Download PDF', path: id => `/sales-quotes/${id}/pdf`, body: '{}', method: 'GET' },
      { label: 'Convert quote → order', path: id => `/sales-quotes/${id}/convert`, body: '{}', permission: 'sales:write', spec: { title: 'Convert quote to order', fields: [
        { key: 'order_date', label: 'Order date', type: 'date', required: true, def: today() },
        { key: 'promised_date', label: 'Promised date (optional)', type: 'date' },
      ] } },
      { label: 'Send email', path: id => `/sales-quotes/${id}/send-email`, body: '{}', spec: { title: 'Send quote by email', fields: [
        { key: 'to_email', label: 'Recipient email', type: 'text', required: true, def: '', placeholder: 'customer@example.com' },
        { key: 'subject', label: 'Subject', def: '', placeholder: 'Leave blank for default' },
        { key: 'body', label: 'Message body', type: 'textarea', def: '', placeholder: 'Leave blank for default' },
      ] } },
    ] },
    { id: 'orders', title: 'Sales orders', getPath: '/sales-orders', post: { label: 'Create order', path: '/sales-orders', body: '{}' }, spec: { title: 'New sales order', fields: [
      { key: 'customer_id', label: 'Customer', type: 'select', required: true, asNumber: true, optionsFrom: { ...CUSTOMER_SRC } },
      { key: 'order_date', label: 'Order date', type: 'date', required: true, def: today() },
      { key: 'promised_date', label: 'Promised date (optional)', type: 'date' },
      { key: 'currency', label: 'Currency', def: 'INR' },
    ], lines: SALES_LINES('Order items') }, actions: [
      { label: 'Confirm order', path: id => `/sales-orders/${id}/confirm`, body: '{}' },
      { label: 'Cancel order', path: id => `/sales-orders/${id}/cancel`, body: '{}', permission: 'sales:write' },
      { label: 'Generate e-way bill', path: (id, values) => `/gst/sales-deliveries/${values?.delivery_id || id}/ewaybill`, body: '{}', permission: 'finance:invoice', spec: { title: 'Generate e-way bill', fields: [
        { key: 'delivery_id', label: 'Sales delivery ID', type: 'number', required: true, min: 1 },
        { key: 'distance_km', label: 'Distance (km)', type: 'number', required: true, def: '100', min: 1 },
        { key: 'vehicle_no', label: 'Vehicle no.', required: true, def: 'KA01AB1234' },
        { key: 'transporter_id', label: 'Transporter ID (GSTIN)', def: '' },
        { key: 'transporter_name', label: 'Transporter name', def: '' },
        { key: 'from_pin', label: 'From PIN', def: '' },
        { key: 'to_pin', label: 'To PIN', def: '' },
      ] } },
      { label: 'Cancel e-way bill', path: (id, values) => `/gst/sales-deliveries/${values?.delivery_id || id}/ewaybill/cancel`, body: '{}', permission: 'finance:invoice', spec: { title: 'Cancel e-way bill', fields: [
        { key: 'delivery_id', label: 'Sales delivery ID', type: 'number', required: true, min: 1 },
        { key: 'reason_code', label: 'Cancel reason', type: 'select', required: true, def: '2', options: [['1', 'Expired'], ['2', 'Data entry mistake'], ['3', 'Rejected by transporter'], ['4', 'Other']] },
        { key: 'remark', label: 'Remark', def: '' },
      ] } },
      { label: 'Void delivery', path: (id, values) => `/sales-deliveries/${values?.delivery_id || id}/void`, body: '{}', permission: 'sales:write', spec: { title: 'Void sales delivery', fields: [
        { key: 'delivery_id', label: 'Sales delivery ID', type: 'number', required: true, min: 1 },
      ] } },
      { label: 'Create invoice from order', path: id => `/sales-orders/${id}/invoice`, body: '{}', spec: { title: 'Create invoice', fields: [
        { key: 'invoice_date', label: 'Invoice date', type: 'date', required: true, def: today() },
        { key: 'due_date', label: 'Due date', type: 'date', required: true, def: todayPlus(30) },
      ] } },
      { label: 'Create integrated invoice (GL)', path: id => `/sales-orders/${id}/integrated-invoice`, body: '{}', permission: 'integration:operate', spec: { title: 'Integrated invoice (posts GL)', fields: [
        { key: 'invoice_date', label: 'Invoice date', type: 'date', required: true, def: today() },
        { key: 'due_date', label: 'Due date', type: 'date', required: true, def: todayPlus(30) },
        { key: 'idempotency_key', label: 'Idempotency key', required: true, def: `so-inv-${Date.now().toString(36)}`, placeholder: 'Unique per attempt — reuse only to retry the same attempt' },
      ] } },
      { label: 'Deliver order', path: id => `/sales-orders/${id}/deliver`, body: '{}', spec: { title: 'Deliver order', fields: [
        { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, asNumber: true, optionsFrom: WAREHOUSE_SRC },
        { key: 'delivery_date', label: 'Delivery date', type: 'date', required: true, def: today() },
        { key: 'idempotency_key', label: 'Idempotency key', def: '', placeholder: 'auto-generated' },
      ], lines: { key: 'lines', label: 'Items to deliver', addLabel: 'Add line', minRows: 1, columns: [
        { key: 'sales_order_line_id', label: 'Order line ID', type: 'number', def: '1' },
        { key: 'quantity', label: 'Qty', type: 'number', def: '1' },
      ] }, transform: payload => ({ idempotency_key: payload.idempotency_key && String(payload.idempotency_key).trim() ? payload.idempotency_key : crypto.randomUUID() }) } },
      { label: 'Download PDF', path: id => `/sales-orders/${id}/pdf`, body: '{}', method: 'GET' },
      { label: 'Send email', path: id => `/sales-orders/${id}/send-email`, body: '{}', spec: { title: 'Send order by email', fields: [
        { key: 'to_email', label: 'Recipient email', type: 'text', required: true, def: '', placeholder: 'customer@example.com' },
        { key: 'subject', label: 'Subject', def: '', placeholder: 'Leave blank for default' },
        { key: 'body', label: 'Message body', type: 'textarea', def: '', placeholder: 'Leave blank for default' },
      ] } },
    ], note: 'Integrity: quote → order → delivery → invoice.' },
  ]},
  { id: 'procurement', label: 'Procurement', icon: '◔', pages: [
    { id: 'purchase-requests', title: 'Purchase requests', getPath: '/purchase-requests', post: { label: 'Create request', path: '/purchase-requests', body: '{}' }, spec: { title: 'New purchase request', fields: [
      { key: 'request_date', label: 'Request date', type: 'date', required: true, def: today() },
      { key: 'required_date', label: 'Required date', type: 'date', required: true, def: todayPlus(14) },
      { key: 'requester', label: 'Requester', required: true, def: 'admin' },
      { key: 'department', label: 'Department', def: 'Engineering' },
      { key: 'justification', label: 'Justification', def: 'Stock replenishment' },
    ], lines: ITEM_LINES('Requested items') }, actions: [{ label: 'Submit request', path: id => `/purchase-requests/${id}/submit`, body: '{}' }, { label: 'Cancel request', path: id => `/purchase-requests/${id}/cancel`, body: '{}', permission: 'procurement:write' }] },
    { id: 'rfqs', title: 'RFQs', getPath: '/rfqs', post: { label: 'Create RFQ', path: '/rfqs', body: '{}' }, spec: { title: 'New RFQ', fields: [
      { key: 'purchase_request_id', label: 'Purchase request ID (optional)', type: 'number', min: 1 },
      { key: 'rfq_date', label: 'RFQ date', type: 'date', required: true, def: today() },
      { key: 'response_due', label: 'Response due', type: 'date', required: true, def: todayPlus(14) },
      { key: 'currency', label: 'Currency', def: 'INR' },
      { key: 'notes', label: 'Notes', def: '' },
    ], lines: { key: 'lines', label: 'RFQ items', addLabel: 'Add item', minRows: 1, columns: [
      { key: 'item_id', label: 'Item', type: 'select', asNumber: true, optionsFrom: ITEM_SRC },
      { key: 'description', label: 'Description', def: 'Bench power supply' },
      { key: 'quantity', label: 'Qty', type: 'number', def: '1' },
    ] } }, actions: [{ label: 'Issue RFQ', path: id => `/rfqs/${id}/issue`, body: '{}' }, { label: 'Cancel RFQ', path: id => `/rfqs/${id}/cancel`, body: '{}', permission: 'procurement:write' }, { label: 'Compare RFQ quotes', path: id => `/rfqs/${id}/comparison`, body: '{}', method: 'GET' }] },
    { id: 'supplier-quotes', title: 'Supplier quotes', getPath: '/supplier-quotes', post: { label: 'Record supplier quote', path: '/supplier-quotes', body: '{}' }, spec: { title: 'New supplier quote', fields: [
      { key: 'rfq_id', label: 'RFQ ID', type: 'number', required: true, def: '1', min: 1 },
      { key: 'supplier_id', label: 'Supplier', type: 'select', required: true, asNumber: true, optionsFrom: { ...SUPPLIER_SRC } },
      { key: 'number', label: 'Quote number', required: true, def: 'SQ-0001' },
      { key: 'quote_date', label: 'Quote date', type: 'date', required: true, def: today() },
      { key: 'valid_until', label: 'Valid until', type: 'date', required: true, def: todayPlus(30) },
    ], lines: PURCHASE_LINES('Quoted lines') }, actions: [{ label: 'Convert quote → purchase order', path: id => `/supplier-quotes/${id}/convert`, body: '{}', spec: { title: 'Convert to purchase order', fields: [
      { key: 'order_date', label: 'Order date', type: 'date', required: true, def: today() },
      { key: 'promised_date', label: 'Promised date (optional)', type: 'date' },
    ] } }], note: 'Totals must be consistent or conversion is rejected.' },
    { id: 'purchase-orders', title: 'Purchase orders', getPath: '/purchase-orders', post: { label: 'Create order', path: '/purchase-orders', body: '{}' }, spec: { title: 'New purchase order', fields: [
      { key: 'supplier_id', label: 'Supplier', type: 'select', required: true, asNumber: true, optionsFrom: { ...SUPPLIER_SRC } },
      { key: 'order_date', label: 'Order date', type: 'date', required: true, def: today() },
      { key: 'promised_date', label: 'Promised date (optional)', type: 'date' },
      { key: 'currency', label: 'Currency', def: 'INR' },
    ], lines: PURCHASE_LINES('Ordered items') }, actions: [
      { label: 'Confirm order', path: id => `/purchase-orders/${id}/confirm`, body: '{}' },
      { label: 'Cancel order', path: id => `/purchase-orders/${id}/cancel`, body: '{}', permission: 'procurement:write' },
      { label: 'Void goods receipt', path: (id, values) => `/goods-receipts/${values?.receipt_id || id}/void`, body: '{}', permission: 'procurement:write', spec: { title: 'Void goods receipt', fields: [
        { key: 'receipt_id', label: 'Goods receipt ID', type: 'number', required: true, min: 1 },
      ] } },
      { label: 'Receive goods', path: id => `/purchase-orders/${id}/receipts`, body: '{}', spec: { title: 'Receive goods', fields: [
        { key: 'number', label: 'Receipt number', required: true, def: 'GRN-0001' },
        { key: 'receipt_date', label: 'Receipt date', type: 'date', required: true, def: today() },
        { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, asNumber: true, optionsFrom: WAREHOUSE_SRC },
        { key: 'notes', label: 'Notes', def: '' },
      ], lines: { key: 'lines', label: 'Received items', addLabel: 'Add line', minRows: 1, columns: [
        { key: 'purchase_order_line_id', label: 'PO line ID', type: 'number', def: '1' },
        { key: 'quantity', label: 'Qty', type: 'number', def: '2' },
      ] } } },
      { label: 'Integrated supplier invoice', path: id => `/purchase-orders/${id}/integrated-supplier-invoice`, body: '{}', spec: { title: 'Integrated supplier invoice', fields: [
        { key: 'invoice_date', label: 'Invoice date', type: 'date', required: true, def: today() },
        { key: 'due_date', label: 'Due date', type: 'date', required: true, def: todayPlus(30) },
        { key: 'idempotency_key', label: 'Idempotency key', def: '', placeholder: 'auto-generated' },
        { key: 'quantity_tolerance', label: 'Qty tolerance', type: 'number', def: '0', min: 0, step: 'any' },
        { key: 'price_tolerance_percent', label: 'Price tolerance %', type: 'number', def: '0', min: 0, step: 'any' },
      ], lines: { key: 'lines', label: 'Invoiced lines', addLabel: 'Add line', minRows: 1, columns: [
        { key: 'purchase_order_line_id', label: 'PO line ID', type: 'number', def: '1' },
        { key: 'invoiced_quantity', label: 'Invoiced qty', type: 'number', def: '2' },
        { key: 'unit_price', label: 'Unit price', type: 'number', def: '14000' },
        { key: 'tax_rate', label: 'Tax %', type: 'number', def: '18' },
      ] }, transform: payload => ({ idempotency_key: payload.idempotency_key && String(payload.idempotency_key).trim() ? payload.idempotency_key : crypto.randomUUID() }) } },
      { label: 'Download PDF', path: id => `/purchase-orders/${id}/pdf`, body: '{}', method: 'GET' },
      { label: 'Send email', path: id => `/purchase-orders/${id}/send-email`, body: '{}', spec: { title: 'Send purchase order by email', fields: [
        { key: 'to_email', label: 'Recipient email', type: 'text', required: true, def: '', placeholder: 'supplier@example.com' },
        { key: 'subject', label: 'Subject', def: '', placeholder: 'Leave blank for default' },
        { key: 'body', label: 'Message body', type: 'textarea', def: '', placeholder: 'Leave blank for default' },
      ] } },
    ] },
    { id: 'landed-costs', title: 'Landed costs', getPath: '/landed-costs', post: { label: 'Allocate landed cost', path: '/landed-costs', body: '{}' }, spec: { title: 'Allocate landed cost', fields: [
      { key: 'purchase_order_id', label: 'Purchase order', type: 'select', required: true, asNumber: true, optionsFrom: { ...PO_SRC } },
      { key: 'description', label: 'Description', def: 'Freight, insurance, customs' },
      { key: 'freight', label: 'Freight', type: 'number', def: '8000', step: 'any' },
      { key: 'insurance', label: 'Insurance', type: 'number', def: '1500', step: 'any' },
      { key: 'duty', label: 'Customs duty', type: 'number', def: '9000', step: 'any' },
      { key: 'other_charges', label: 'Other charges', type: 'number', def: '500', step: 'any' },
    ] } },
  ]},
  { id: 'inventory', label: 'Inventory', icon: '◐', pages: [
    { id: 'items', title: 'Items', getPath: '/items', empty: 'No items yet.', post: { label: 'Create item', path: '/items', body: '{}' }, spec: { title: 'New item', fields: [
      { key: 'sku', label: 'SKU', required: true, def: '' },
      { key: 'name', label: 'Name', required: true, def: '' },
      { key: 'unit', label: 'Unit', def: 'EA' },
      { key: 'hsn_code', label: 'HSN / SAC code', def: '', placeholder: 'e.g. 85044030' },
      { key: 'active', label: 'Active', type: 'checkbox', def: 'true' },
    ] } },
    { id: 'warehouses', title: 'Warehouses', getPath: '/warehouses', empty: 'No warehouses yet.', post: { label: 'Create warehouse', path: '/warehouses', body: '{}' }, spec: { title: 'New warehouse', fields: [
      { key: 'code', label: 'Code', required: true, def: 'MAIN' },
      { key: 'name', label: 'Name', required: true, def: 'Main warehouse' },
    ] } },
    { id: 'balances', title: 'Stock balances', getPath: '/inventory/balances', empty: 'No stock on hand.' },
    { id: 'ledger', title: 'Stock ledger', getPath: '/inventory/ledger', note: 'Full immutable movement history.' },
    { id: 'movements', title: 'Stock movements', getPath: '/inventory/movements', post: { label: 'Create movement', path: '/inventory/movements', body: '{}' }, spec: { title: 'New stock movement', fields: [
      { key: 'item_id', label: 'Item', type: 'select', required: true, optionsFrom: { ...ITEM_SRC }, asNumber: true },
      { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, optionsFrom: { ...WAREHOUSE_SRC }, asNumber: true },
      { key: 'movement_type', label: 'Movement type', type: 'select', def: 'opening', options: [['opening', 'Opening'], ['receipt', 'Receipt'], ['issue', 'Issue'], ['adjustment_in', 'Adjustment in'], ['adjustment_out', 'Adjustment out']] },
      { key: 'movement_date', label: 'Date', type: 'date', required: true, def: today() },
      { key: 'quantity', label: 'Quantity', type: 'number', required: true, def: '100', step: 'any' },
      { key: 'unit_cost', label: 'Unit cost', type: 'number', def: '10000', step: 'any' },
      { key: 'reference_type', label: 'Reference type', def: 'manual' },
      { key: 'lot_number', label: 'Lot number (optional)', def: '', placeholder: 'Required for lot-tracked receipt under FIFO' },
      { key: 'expiry_date', label: 'Lot expiry (optional)', type: 'date' },
      { key: 'notes', label: 'Notes', def: '' },
    ] } },
    { id: 'reorder', title: 'Reorder alerts', getPath: '/inventory/reorder-alerts', empty: 'All stocked well.' },
    { id: 'transfers', title: 'Stock transfers', getPath: '/stock-transfers', post: { label: 'Create transfer', path: '/stock-transfers', body: '{}' }, spec: { title: 'New stock transfer', fields: [
      { key: 'transfer_date', label: 'Date', type: 'date', required: true, def: today() },
      { key: 'source_warehouse_id', label: 'From warehouse', type: 'select', required: true, optionsFrom: { ...WAREHOUSE_SRC }, asNumber: true },
      { key: 'destination_warehouse_id', label: 'To warehouse', type: 'select', required: true, optionsFrom: { ...WAREHOUSE_SRC }, asNumber: true },
      { key: 'notes', label: 'Notes', def: 'Replenishment' },
    ], lines: { key: 'lines', label: 'Items to transfer', addLabel: 'Add item', minRows: 1, columns: [
      { key: 'item_id', label: 'Item', type: 'select', optionsFrom: { ...ITEM_SRC }, asNumber: true },
      { key: 'quantity', label: 'Qty', type: 'number', def: '10' },
    ] } }, actions: [{ label: 'Post transfer', path: id => `/stock-transfers/${id}/post`, body: '{}' }, { label: 'Cancel transfer', path: id => `/stock-transfers/${id}/cancel`, body: '{}', permission: 'inventory:transfer' }] },
    { id: 'reservations', title: 'Reservations', getPath: '/inventory/reservations', post: { label: 'Reserve stock', path: '/inventory/reservations', body: '{}' }, spec: { title: 'Reserve stock', fields: [
      { key: 'item_id', label: 'Item', type: 'select', required: true, optionsFrom: { ...ITEM_SRC }, asNumber: true },
      { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, optionsFrom: { ...WAREHOUSE_SRC }, asNumber: true },
      { key: 'quantity', label: 'Quantity', type: 'number', required: true, def: '5', step: 'any' },
    ] } },
    { id: 'policies', title: 'Reorder policies', getPath: '/inventory/policies', post: { label: 'Create policy', path: '/inventory/policies', body: '{}' }, spec: { title: 'New reorder policy', fields: [
      { key: 'item_id', label: 'Item', type: 'select', required: true, optionsFrom: { ...ITEM_SRC }, asNumber: true },
      { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, optionsFrom: { ...WAREHOUSE_SRC }, asNumber: true },
      { key: 'tracking_mode', label: 'Tracking', type: 'select', def: 'lot', options: [['lot', 'Lot'], ['serial', 'Serial'], ['none', 'None']] },
      { key: 'costing_method', label: 'Costing', type: 'select', def: 'fifo', options: [['fifo', 'FIFO'], ['weighted_average', 'Weighted average']] },
      { key: 'reorder_point', label: 'Reorder point', type: 'number', def: '10', step: 'any' },
      { key: 'reorder_quantity', label: 'Reorder quantity', type: 'number', def: '50', step: 'any' },
      { key: 'allow_negative', label: 'Allow negative stock', type: 'checkbox', def: 'false' },
    ] } },
    { id: 'lots', title: 'Lots & expiry', getPath: '/inventory/lots', post: { label: 'Create lot', path: '/inventory/lots', body: '{}' }, note: 'Register a tracked lot; FIFO issues consume oldest lots first. Use expiring_within_days in the page URL path filter by appending ?expiring_within_days=30 via the list endpoint.', spec: { title: 'New inventory lot', fields: [
      { key: 'item_id', label: 'Item', type: 'select', required: true, asNumber: true, optionsFrom: { ...ITEM_SRC } },
      { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, asNumber: true, optionsFrom: { ...WAREHOUSE_SRC } },
      { key: 'lot_number', label: 'Lot number', required: true, def: 'LOT-001' },
      { key: 'initial_quantity', label: 'Quantity', type: 'number', required: true, def: '100', step: 'any' },
      { key: 'unit_cost', label: 'Unit cost', type: 'number', def: '0', step: 'any' },
      { key: 'expiry_date', label: 'Expiry date (optional)', type: 'date' },
    ] }, empty: 'No lots registered.' },
    { id: 'cycle-counts', title: 'Cycle counts', getPath: '/inventory/cycle-counts', post: { label: 'Record count', path: '/inventory/cycle-counts', body: '{}' }, spec: { title: 'Record cycle count', fields: [
      { key: 'item_id', label: 'Item', type: 'select', required: true, asNumber: true, optionsFrom: { ...ITEM_SRC } },
      { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, asNumber: true, optionsFrom: { ...WAREHOUSE_SRC } },
      { key: 'counted_quantity', label: 'Counted quantity', type: 'number', required: true, def: '0', min: 0, step: 'any' },
      { key: 'count_date', label: 'Count date', type: 'date', required: true, def: today() },
      { key: 'notes', label: 'Notes', def: '' },
    ] }, empty: 'No cycle counts recorded.' },
  ]},
  { id: 'crm', label: 'CRM', icon: '◓', pages: [
    { id: 'leads', title: 'Leads', getPath: '/leads', form: 'lead', post: { label: 'Create lead', path: '/leads', body: '{}' }, actions: [{ label: 'Convert to customer party', permission: 'sales:write', path: id => `/leads/${id}/convert?party_type=customer`, body: '{}' }], empty: 'No leads yet.' },
    { id: 'opportunities', title: 'Opportunities', getPath: '/opportunities', form: 'opportunity', post: { label: 'Create opportunity', path: '/opportunities', body: '{}' }, actions: [{ label: 'Advance stage', method: 'PATCH', permission: 'sales:write', path: id => `/opportunities/${id}`, spec: { title: 'Advance opportunity', query: true, method: 'PATCH', fields: [
      { key: 'stage', label: 'Stage code', def: 'qualified' },
      { key: 'probability', label: 'Win probability (%)', type: 'number', def: '25', min: 0, max: 100 },
    ] } }], empty: 'No opportunities yet.' },
    { id: 'crm-pipeline', title: 'Pipeline stages', getPath: '/pipeline-stages', post: { label: 'Add stage', path: '/pipeline-stages', body: '{}' }, spec: { title: 'New pipeline stage', query: true, fields: [
      { key: 'code', label: 'Stage code', required: true, def: 'prospecting' },
      { key: 'name', label: 'Stage name', required: true, def: 'Prospecting' },
      { key: 'sort_order', label: 'Sort order', type: 'number', def: '1', min: 0 },
      { key: 'default_probability', label: 'Default win probability (%)', type: 'number', def: '10', min: 0, max: 100 },
      { key: 'is_won', label: 'Won stage', type: 'checkbox', def: 'false' },
      { key: 'is_lost', label: 'Lost stage', type: 'checkbox', def: 'false' },
    ] }, empty: 'No pipeline stages yet.' },
    { id: 'crm-tasks', title: 'CRM tasks', getPath: '/tasks', post: { label: 'Create task', path: '/tasks', body: '{}' }, spec: { title: 'New CRM task', query: true, fields: [
      { key: 'lead_id', label: 'Lead ID (optional)', type: 'number', def: '', min: 0 },
      { key: 'opportunity_id', label: 'Opportunity ID (optional)', type: 'number', def: '', min: 0 },
      { key: 'title', label: 'Title', required: true, def: 'Follow up on proposal' },
      { key: 'description', label: 'Details', def: '' },
      { key: 'due_date', label: 'Due date (optional)', type: 'date' },
      { key: 'status', label: 'Status', type: 'select', def: 'open', options: [['open','Open'], ['in_progress','In progress'], ['done','Done'], ['cancelled','Cancelled']] },
      { key: 'assigned_to', label: 'Assigned to', def: 'system' },
      { key: 'estimated_hours', label: 'Estimated hours', type: 'number', def: '0', step: 'any' },
    ] }, empty: 'No CRM tasks yet.' },
  ]},
  { id: 'manufacturing', label: 'Manufacturing', icon: '◑', pages: [
    { id: 'boms', title: 'Bills of material', getPath: '/bill-of-materials', post: { label: 'Create BOM', path: '/bill-of-materials', body: '{}' }, spec: { title: 'New BOM', fields: [
      { key: 'item_id', label: 'Finished item', type: 'select', required: true, asNumber: true, optionsFrom: ITEM_SRC },
      { key: 'revision', label: 'Revision', type: 'number', def: '1', min: 1 },
      { key: 'description', label: 'Description', def: 'Bench PSU assembly v1.0' },
    ] }, actions: [{ label: 'Add component line', path: id => `/bill-of-materials/${id}/lines`, body: '{}', spec: { title: 'Add component', fields: [
      { key: 'bom_id', label: 'BOM ID', type: 'number', required: true, def: '1', min: 1 },
      { key: 'component_id', label: 'Component item ID', type: 'number', required: true, def: '1', min: 1 },
      { key: 'quantity', label: 'Quantity', type: 'number', required: true, def: '1', step: 'any' },
    ] } }], empty: 'No BOMs yet.' },
    { id: 'work-orders', title: 'Work orders', getPath: '/work-orders', post: { label: 'Create work order', path: '/work-orders', body: '{}' }, spec: { title: 'New work order', fields: [
      { key: 'number', label: 'Number', required: true, def: 'WO-0001' },
      { key: 'bom_id', label: 'BOM', type: 'select', required: true, asNumber: true, optionsFrom: { ...BOM_SRC } },
      { key: 'status', label: 'Status', type: 'select', def: 'draft', options: [['draft', 'Draft'], ['planned', 'Planned'], ['released', 'Released'], ['completed', 'Completed']] },
      { key: 'planned_date', label: 'Planned date', type: 'date', required: true, def: todayPlus(14) },
      { key: 'quantity', label: 'Quantity', type: 'number', def: '10', step: 'any' },
    ] }, actions: [
      { label: 'Issue components', path: id => `/work-orders/${id}/issue`, body: '{}', permission: 'data:write', spec: { title: 'Issue BOM components to WIP', fields: [
        { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, asNumber: true, optionsFrom: { ...WAREHOUSE_SRC } },
        { key: 'notes', label: 'Notes', def: '' },
      ], lines: { key: 'lines', label: 'Components', addLabel: 'Add component', minRows: 1, columns: [
        { key: 'item_id', label: 'Component item', type: 'select', required: true, optionsFrom: { ...ITEM_SRC }, asNumber: true },
        { key: 'quantity', label: 'Quantity', type: 'number', def: '1', placeholder: '1' },
      ] } } },
      { label: 'Receive finished goods', path: id => `/work-orders/${id}/receipt`, body: '{}', permission: 'data:write', spec: { title: 'Receive finished goods', fields: [
        { key: 'warehouse_id', label: 'Warehouse', type: 'select', required: true, asNumber: true, optionsFrom: { ...WAREHOUSE_SRC } },
        { key: 'notes', label: 'Notes', def: '' },
      ] } },
      { label: 'Cancel work order', path: id => `/work-orders/${id}/cancel`, body: '{}', permission: 'data:write' },
    ], empty: 'No work orders yet.' },
  ]},
  { id: 'projects', label: 'Projects', icon: '◒', pages: [
    { id: 'projects', title: 'Projects', getPath: '/projects', post: { label: 'Create project', path: '/projects', body: '{}' }, spec: { title: 'New project', fields: [
      { key: 'code', label: 'Code', required: true, def: 'PRJ-001' },
      { key: 'name', label: 'Name', required: true, def: 'Plant automation rollout' },
      { key: 'description', label: 'Description', def: '' },
      { key: 'start_date', label: 'Start date', type: 'date', required: true, def: today() },
      { key: 'end_date', label: 'End date (optional)', type: 'date' },
      { key: 'status', label: 'Status', type: 'select', def: 'planning', options: [['planning', 'Planning'], ['active', 'Active'], ['on_hold', 'On hold'], ['completed', 'Completed']] },
      { key: 'budget', label: 'Budget', type: 'number', def: '5000000', step: 'any' },
    ] }, actions: [
      { label: 'View project profitability', path: id => `/projects/${id}/profitability`, method: 'GET' },
      { label: 'Add milestone', permission: 'data:write', path: id => `/projects/${id}/milestones`, body: '{}', spec: { title: 'New project milestone', fields: [
        { key: 'name', label: 'Milestone', required: true, def: 'Phase 1 sign-off' },
        { key: 'amount', label: 'Value', type: 'number', def: '0', step: 'any' },
        { key: 'due_date', label: 'Due date (optional)', type: 'date' },
      ] } },
      { label: 'Bill time to invoice', permission: 'finance:invoice', path: id => `/projects/${id}/billable-invoice`, body: '{}', spec: { title: 'Bill recorded time', query: true, fields: [
        { key: 'customer_id', label: 'Customer ID', type: 'number', required: true, min: 1 },
        { key: 'invoice_date', label: 'Invoice date', type: 'date', required: true, def: today() },
        { key: 'due_date', label: 'Due date', type: 'date', required: true, def: today() },
      ] } },
    ], empty: 'No projects yet.' },
    { id: 'tasks', title: 'Project tasks', getPath: '/projects', post: { label: 'Add task', path: v => `/projects/${v.project_id || '1'}/tasks`, body: '{}' }, spec: { title: 'Add task to a project', fields: [
      { key: 'project_id', label: 'Project', type: 'select', required: true, asNumber: true, optionsFrom: PROJECT_SRC },
      { key: 'name', label: 'Task', required: true, def: 'Requirements workshop' },
      { key: 'description', label: 'Details', def: '' },
      { key: 'order', label: 'Order', type: 'number', def: '1', min: 0 },
      { key: 'assigned_to', label: 'Assigned to', def: 'admin' },
      { key: 'due_date', label: 'Due date (optional)', type: 'date' },
      { key: 'estimated_hours', label: 'Estimated hours', type: 'number', def: '16', step: 'any' },
    ] }, actions: [{ label: 'List tasks', method: 'GET', permission: 'data:view', path: id => `/projects/${id}/tasks` }], note: 'Select a project row, then List tasks shows its tasks below; or add a task from the form.' },
    { id: 'milestones', title: 'Milestones', getPath: '/projects', post: { label: 'Add milestone', path: (v: Record<string, string>) => `/projects/${v.project_id || '1'}/milestones`, body: '{}' }, spec: { title: 'New milestone', fields: [
      { key: 'project_id', label: 'Project', type: 'select', required: true, asNumber: true, optionsFrom: PROJECT_SRC },
      { key: 'name', label: 'Milestone', required: true, placeholder: 'Phase 1 sign-off' },
      { key: 'amount', label: 'Value', type: 'number', def: '0', step: 'any' },
      { key: 'due_date', label: 'Due date (optional)', type: 'date' },
    ] }, actions: [
      { label: 'List milestones', method: 'GET', permission: 'data:view', path: id => `/projects/${id}/milestones` },
    ], note: 'Select a project row, then List milestones renders the register below; Add milestone creates one.', empty: 'No projects yet — create a project first.' },
  ]},
  { id: 'hr', label: 'HR & Payroll', icon: '◌', pages: [
    { id: 'hr-departments', title: 'Departments', getPath: '/hr/departments', post: { label: 'Create department', path: '/hr/departments', body: '{}' }, writePermission: 'hr:write', spec: { title: 'New department', fields: [
      { key: 'code', label: 'Code', required: true, def: 'ENG' },
      { key: 'name', label: 'Department name', required: true, def: 'Engineering' },
      { key: 'parent_department_id', label: 'Parent department (optional)', type: 'select', optionsFrom: { ...DEPARTMENT_SRC } },
      { key: 'active', label: 'Active', type: 'checkbox', def: 'true' },
    ] }, actions: [
      { label: 'Edit department', method: 'PATCH', permission: 'hr:write', path: id => `/hr/departments/${id}`, spec: { title: 'Edit department', method: 'PATCH', fields: [
        { key: 'code', label: 'Code' },
        { key: 'name', label: 'Department name' },
        { key: 'parent_department_id', label: 'Parent department (optional)', type: 'select', optionsFrom: { ...DEPARTMENT_SRC } },
        { key: 'active', label: 'Active', type: 'checkbox', optional: true },
      ] } },
      { label: 'Delete department', method: 'DELETE', permission: 'hr:write', path: id => `/hr/departments/${id}` },
    ], empty: 'No departments yet.' },
    { id: 'hr-designations', title: 'Designations', getPath: '/hr/designations', post: { label: 'Create designation', path: '/hr/designations', body: '{}' }, writePermission: 'hr:write', spec: { title: 'New designation', fields: [
      { key: 'code', label: 'Code', required: true, def: 'SE' },
      { key: 'name', label: 'Title', required: true, def: 'Software Engineer' },
      { key: 'level', label: 'Level', def: 'individual_contributor' },
      { key: 'active', label: 'Active', type: 'checkbox', def: 'true' },
    ] }, actions: [
      { label: 'Edit designation', method: 'PATCH', permission: 'hr:write', path: id => `/hr/designations/${id}`, spec: { title: 'Edit designation', method: 'PATCH', fields: [
        { key: 'code', label: 'Code' },
        { key: 'name', label: 'Title' },
        { key: 'level', label: 'Level' },
        { key: 'active', label: 'Active', type: 'checkbox', optional: true },
      ] } },
      { label: 'Delete designation', method: 'DELETE', permission: 'hr:write', path: id => `/hr/designations/${id}` },
    ], empty: 'No designations yet.' },
    { id: 'hr-employees', title: 'Employees', getPath: '/hr/employees', post: { label: 'Add employee', path: '/hr/employees', body: '{}' }, writePermission: 'hr:write', spec: { title: 'New employee', fields: [
      { key: 'employee_code', label: 'Employee code', required: true, def: 'EMP-0001' },
      { key: 'first_name', label: 'First name', required: true, def: 'Asha' },
      { key: 'last_name', label: 'Last name', def: 'Kumar' },
      { key: 'email', label: 'Email', def: '', placeholder: 'asha@example.com' },
      { key: 'phone', label: 'Phone', def: '' },
      { key: 'department_id', label: 'Department', type: 'select', optionsFrom: { ...DEPARTMENT_SRC } },
      { key: 'designation_id', label: 'Designation', type: 'select', optionsFrom: { ...DESIGNATION_SRC } },
      { key: 'joining_date', label: 'Joining date', type: 'date', required: true, def: today() },
      { key: 'date_of_birth', label: 'Date of birth', type: 'date' },
      { key: 'pan', label: 'PAN', def: '', placeholder: 'ABCDE1234F' },
      { key: 'uan', label: 'UAN', def: '', placeholder: '100000000001' },
      { key: 'pf_applicable', label: 'PF applicable', type: 'checkbox', def: 'true' },
      { key: 'esi_applicable', label: 'ESI applicable', type: 'checkbox', def: 'false' },
      { key: 'status', label: 'Status', type: 'select', def: 'active', options: [['active', 'Active'], ['inactive', 'Inactive']] },
    ] }, actions: [
      { label: 'Edit employee', method: 'PATCH', permission: 'hr:write', path: id => `/hr/employees/${id}`, spec: { title: 'Edit employee', method: 'PATCH', fields: [
        { key: 'first_name', label: 'First name' },
        { key: 'last_name', label: 'Last name' },
        { key: 'email', label: 'Email' },
        { key: 'phone', label: 'Phone' },
        { key: 'department_id', label: 'Department', type: 'select', asNumber: true, optionsFrom: { ...DEPARTMENT_SRC } },
        { key: 'designation_id', label: 'Designation', type: 'select', asNumber: true, optionsFrom: { ...DESIGNATION_SRC } },
        { key: 'status', label: 'Status', type: 'select', options: [['active', 'Active'], ['inactive', 'Inactive']] },
        { key: 'pf_applicable', label: 'PF applicable', type: 'checkbox', optional: true },
        { key: 'esi_applicable', label: 'ESI applicable', type: 'checkbox', optional: true },
      ] } },
      { label: 'Delete employee', method: 'DELETE', permission: 'hr:write', path: id => `/hr/employees/${id}` },
    ], empty: 'No employees yet.' },
    { id: 'hr-attendance', title: 'Attendance', getPath: '/hr/attendance', post: { label: 'Mark attendance', path: '/hr/attendance', body: '{}' }, writePermission: 'hr:write', spec: { title: 'Mark attendance (upsert)', fields: [
      { key: 'employee_id', label: 'Employee', type: 'select', required: true, asNumber: true, optionsFrom: { ...EMPLOYEE_SRC } },
      { key: 'work_date', label: 'Work date', type: 'date', required: true, def: today() },
      { key: 'status', label: 'Status', type: 'select', def: 'present', options: [['present', 'Present'], ['absent', 'Absent'], ['half_day', 'Half day'], ['leave', 'Leave'], ['holiday', 'Holiday']] },
      { key: 'hours', label: 'Hours', type: 'number', def: '8', min: 0, max: 24, step: '0.25' },
      { key: 'check_in', label: 'Check in', def: '', placeholder: '09:00' },
      { key: 'check_out', label: 'Check out', def: '', placeholder: '18:00' },
      { key: 'notes', label: 'Notes', def: '' },
    ] }, actions: [
      { label: 'Edit attendance', method: 'PATCH', permission: 'hr:write', path: id => `/hr/attendance/${id}`, spec: { title: 'Edit attendance', method: 'PATCH', fields: [
        { key: 'status', label: 'Status', type: 'select', options: [['present', 'Present'], ['absent', 'Absent'], ['half_day', 'Half day'], ['leave', 'Leave'], ['holiday', 'Holiday']] },
        { key: 'hours', label: 'Hours', type: 'number', min: 0, max: 24, step: '0.25' },
        { key: 'check_in', label: 'Check in', placeholder: '09:00' },
        { key: 'check_out', label: 'Check out', placeholder: '18:00' },
        { key: 'notes', label: 'Notes' },
      ] } },
      { label: 'Delete attendance', method: 'DELETE', permission: 'hr:write', path: id => `/hr/attendance/${id}` },
    ], note: 'Marking the same employee and date again updates the row.', empty: 'No attendance recorded.' },
    { id: 'hr-leave-balances', title: 'Leave balances', getPath: '/hr/leave-balances', post: { label: 'Open leave balance', path: '/hr/leave-balances', body: '{}' }, writePermission: 'hr:write', spec: { title: 'Open leave balance', fields: [
      { key: 'employee_id', label: 'Employee', type: 'select', required: true, asNumber: true, optionsFrom: { ...EMPLOYEE_SRC } },
      { key: 'leave_type', label: 'Leave type', required: true, def: 'casual' },
      { key: 'year', label: 'Year', type: 'number', required: true, def: String(new Date().getFullYear()), min: 2000, max: 2100 },
      { key: 'opening_balance', label: 'Opening balance', type: 'number', required: true, def: '12', min: 0, step: '0.5' },
    ] }, actions: [
      { label: 'Edit leave balance', method: 'PATCH', permission: 'hr:write', path: id => `/hr/leave-balances/${id}`, spec: { title: 'Edit leave balance', method: 'PATCH', fields: [
        { key: 'opening_balance', label: 'Opening balance', type: 'number', min: 0, step: '0.5' },
        { key: 'used', label: 'Used', type: 'number', min: 0, step: '0.5' },
        { key: 'balance', label: 'Balance', type: 'number', min: 0, step: '0.5' },
      ] } },
      { label: 'Delete leave balance', method: 'DELETE', permission: 'hr:write', path: id => `/hr/leave-balances/${id}` },
    ], empty: 'No leave balances configured.' },
    { id: 'hr-leave-requests', title: 'Leave requests', getPath: '/hr/leave-requests', post: { label: 'Apply for leave', path: '/hr/leave-requests', body: '{}' }, writePermission: 'hr:write', spec: { title: 'Apply for leave', fields: [
      { key: 'employee_id', label: 'Employee', type: 'select', required: true, asNumber: true, optionsFrom: { ...EMPLOYEE_SRC } },
      { key: 'leave_type', label: 'Leave type', required: true, def: 'casual' },
      { key: 'from_date', label: 'From', type: 'date', required: true, def: today() },
      { key: 'to_date', label: 'To', type: 'date', required: true, def: today() },
      { key: 'reason', label: 'Reason', def: '' },
    ] }, actions: [{ label: 'Approve / reject leave', path: id => `/hr/leave-requests/${id}/approve`, permission: 'hr:approve', spec: { title: 'Leave decision', fields: [
      { key: 'approved', label: 'Approve', type: 'checkbox', def: 'true' },
    ] } }, { label: 'Delete leave request', method: 'DELETE', permission: 'hr:write', path: id => `/hr/leave-requests/${id}` }], note: 'Approval deducts the configured leave balance.', empty: 'No leave requests.' },
    { id: 'hr-salary-structures', title: 'Salary structures', getPath: '/hr/salary-structures', post: { label: 'Save salary structure', path: '/hr/salary-structures', body: '{}' }, writePermission: 'hr:write', spec: { title: 'Salary structure (PF/ESI/PT ready)', fields: [
      { key: 'employee_id', label: 'Employee', type: 'select', required: true, asNumber: true, optionsFrom: { ...EMPLOYEE_SRC } },
      { key: 'effective_from', label: 'Effective from', type: 'date', required: true, def: today() },
      { key: 'basic', label: 'Basic', type: 'number', required: true, def: '20000', min: 0, step: 'any' },
      { key: 'hra', label: 'HRA', type: 'number', def: '5000', min: 0, step: 'any' },
      { key: 'conveyance', label: 'Conveyance', type: 'number', def: '1000', min: 0, step: 'any' },
      { key: 'special_allowance', label: 'Special allowance', type: 'number', def: '4000', min: 0, step: 'any' },
      { key: 'other_allowances', label: 'Other allowances', type: 'number', def: '0', min: 0, step: 'any' },
      { key: 'pf_applicable', label: 'PF applicable', type: 'checkbox', def: 'true' },
      { key: 'esi_applicable', label: 'ESI applicable', type: 'checkbox', def: 'false' },
      { key: 'professional_tax', label: 'Professional tax', type: 'number', def: '200', min: 0, step: 'any' },
      { key: 'income_tax', label: 'Income tax', type: 'number', def: '0', min: 0, step: 'any' },
      { key: 'active', label: 'Active', type: 'checkbox', def: 'true' },
    ] }, actions: [
      { label: 'Edit salary structure', method: 'PATCH', permission: 'hr:write', path: id => `/hr/salary-structures/${id}`, spec: { title: 'Edit salary structure', method: 'PATCH', fields: [
        { key: 'basic', label: 'Basic', type: 'number', min: 0, step: 'any' },
        { key: 'hra', label: 'HRA', type: 'number', min: 0, step: 'any' },
        { key: 'conveyance', label: 'Conveyance', type: 'number', min: 0, step: 'any' },
        { key: 'special_allowance', label: 'Special allowance', type: 'number', min: 0, step: 'any' },
        { key: 'other_allowances', label: 'Other allowances', type: 'number', min: 0, step: 'any' },
        { key: 'pf_applicable', label: 'PF applicable', type: 'checkbox', optional: true },
        { key: 'esi_applicable', label: 'ESI applicable', type: 'checkbox', optional: true },
        { key: 'professional_tax', label: 'Professional tax', type: 'number', min: 0, step: 'any' },
        { key: 'income_tax', label: 'Income tax', type: 'number', min: 0, step: 'any' },
        { key: 'active', label: 'Active', type: 'checkbox', optional: true },
      ] } },
      { label: 'Delete salary structure', method: 'DELETE', permission: 'hr:write', path: id => `/hr/salary-structures/${id}` },
    ], empty: 'No salary structures yet.' },
    { id: 'hr-payroll-runs', title: 'Payroll runs', getPath: '/payroll/runs', post: { label: 'Generate payroll', path: '/payroll/runs', body: '{}' }, writePermission: 'payroll:run', spec: { title: 'Generate payroll', fields: [
      { key: 'period_start', label: 'Period start', type: 'date', required: true, def: today() },
      { key: 'period_end', label: 'Period end', type: 'date', required: true, def: today() },
      { key: 'period_label', label: 'Label (optional)', def: '', placeholder: '2026-11' },
    ] }, actions: [
      { label: 'Download statutory summary', method: 'GET', download: 'statutory-summary.json', permission: 'payroll:view', path: id => `/payroll/runs/${id}/statutory-summary` },
      { label: 'Download statutory register', method: 'GET', download: 'statutory-register.json', permission: 'payroll:view', path: id => `/payroll/runs/${id}/statutory-register` },
      { label: 'Delete payroll run', method: 'DELETE', permission: 'payroll:run', path: id => `/payroll/runs/${id}` },
    ], note: 'Creates one payslip per active employee with a salary structure.', empty: 'No payroll runs yet.' },
    { id: 'hr-payslips', title: 'Payslips', getPath: '/payroll/payslips', writePermission: 'data:view', actions: [{ label: 'View payslip detail', path: id => `/payroll/payslips/${id}`, method: 'GET' }, { label: 'Delete payslip', method: 'DELETE', permission: 'payroll:run', path: id => `/payroll/payslips/${id}` }], note: 'Select a row, then run the action to see PF/ESI/PT components.', empty: 'No payslips yet.' },
    { id: 'hr-expense-claims', title: 'Expense claims', getPath: '/hr/expense-claims', post: { label: 'Submit claim', path: '/hr/expense-claims', body: '{}' }, writePermission: 'hr:write', spec: { title: 'Expense claim', fields: [
      { key: 'employee_id', label: 'Employee', type: 'select', required: true, asNumber: true, optionsFrom: { ...EMPLOYEE_SRC } },
      { key: 'claim_date', label: 'Claim date', type: 'date', required: true, def: today() },
      { key: 'category', label: 'Category', def: 'general' },
      { key: 'amount', label: 'Amount', type: 'number', required: true, def: '0', min: 0, step: 'any' },
      { key: 'description', label: 'Description', def: '' },
    ] }, actions: [{ label: 'Approve / reject claim', path: id => `/hr/expense-claims/${id}/approve`, permission: 'hr:approve', spec: { title: 'Claim decision', fields: [
      { key: 'approved', label: 'Approve', type: 'checkbox', def: 'true' },
    ] } }, { label: 'Edit claim', method: 'PATCH', permission: 'hr:write', path: id => `/hr/expense-claims/${id}`, spec: { title: 'Edit expense claim', method: 'PATCH', fields: [
      { key: 'claim_date', label: 'Claim date', type: 'date' },
      { key: 'category', label: 'Category' },
      { key: 'amount', label: 'Amount', type: 'number', min: 0, step: 'any' },
      { key: 'description', label: 'Description' },
    ] } }, { label: 'Delete claim', method: 'DELETE', permission: 'hr:write', path: id => `/hr/expense-claims/${id}` }], empty: 'No expense claims.' },
    { id: 'hr-time-entries', title: 'Project timesheets', getPath: '/hr/time-entries', post: { label: 'Log time', path: values => `/projects/${values.project_id || '1'}/time-entries`, body: '{}' }, writePermission: 'data:write', spec: { title: 'Log project time', fields: [
      { key: 'project_id', label: 'Project', type: 'select', required: true, asNumber: true, optionsFrom: { ...PROJECT_SRC } },
      { key: 'employee_id', label: 'Employee (optional)', type: 'select', asNumber: true, optionsFrom: { ...EMPLOYEE_SRC } },
      { key: 'task_id', label: 'Task ID (optional)', type: 'number', min: 1 },
      { key: 'work_date', label: 'Work date', type: 'date', required: true, def: today() },
      { key: 'hours', label: 'Hours', type: 'number', required: true, def: '8', min: 0, step: '0.25' },
      { key: 'description', label: 'Work done', def: '' },
      { key: 'billable', label: 'Billable', type: 'checkbox', def: 'true' },
      { key: 'hourly_rate', label: 'Hourly rate', type: 'number', def: '0', min: 0, step: 'any' },
      { key: 'hourly_cost', label: 'Hourly cost', type: 'number', def: '0', min: 0, step: 'any' },
    ] }, actions: [{ label: 'Edit time entry', method: 'PATCH', permission: 'data:write', path: (id, values) => `/projects/${values?.project_id || '1'}/time-entries/${id}`, spec: { title: 'Edit time entry', method: 'PATCH', fields: [
      { key: 'project_id', label: 'Project ID', type: 'number', required: true, min: 1 },
      { key: 'work_date', label: 'Work date', type: 'date' },
      { key: 'hours', label: 'Hours', type: 'number', min: 0, step: '0.25' },
      { key: 'description', label: 'Work done' },
      { key: 'billable', label: 'Billable', type: 'checkbox', optional: true },
      { key: 'hourly_rate', label: 'Hourly rate', type: 'number', min: 0, step: 'any' },
      { key: 'hourly_cost', label: 'Hourly cost', type: 'number', min: 0, step: 'any' },
      { key: 'status', label: 'Status', type: 'select', options: [['recorded', 'Recorded'], ['invoiced', 'Invoiced']] },
    ] } }], note: 'Billable entries feed project revenue and profitability.', empty: 'No time entries yet.' },
  ]},
  { id: 'maintenance', label: 'Maintenance & Assets', icon: '◕', pages: [
    { id: 'm-assets', title: 'Maintenance assets', getPath: '/maintenance-assets', post: { label: 'Register asset', path: '/maintenance-assets', body: '{}' }, spec: { title: 'Register asset', fields: [
      { key: 'code', label: 'Code', required: true, def: 'CNC-01' },
      { key: 'name', label: 'Name', required: true, def: 'CNC Lathe #1' },
      { key: 'category', label: 'Category', def: 'Shop floor' },
      { key: 'purchase_date', label: 'Purchase date', type: 'date', required: true, def: today() },
      { key: 'warranty_expiry', label: 'Warranty expiry (optional)', type: 'date' },
      { key: 'location', label: 'Location', def: 'Plant A' },
    ] }, empty: 'No assets yet.' },
    { id: 'm-work-orders', title: 'Maintenance work orders', getPath: '/maintenance-work-orders', post: { label: 'Create work order', path: '/maintenance-work-orders', body: '{}' }, spec: { title: 'New maintenance work order', fields: [
      { key: 'number', label: 'Number', required: true, def: 'MWO-0001' },
      { key: 'asset_id', label: 'Asset', type: 'select', required: true, asNumber: true, optionsFrom: { ...ASSET_SRC } },
      { key: 'requested_by', label: 'Requested by', def: 'admin' },
      { key: 'work_description', label: 'Work description', def: 'Monthly preventive service' },
      { key: 'priority', label: 'Priority', type: 'select', def: 'medium', options: [['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['critical', 'Critical']] },
      { key: 'requested_date', label: 'Requested date', type: 'date', required: true, def: today() },
    ] }, empty: 'No work orders yet.' },
  ]},
  { id: 'finance-ops', label: 'Consolidation & Treasury', icon: '◗', pages: [
    { id: 'consolidation', title: 'Ledger consolidation', getPath: '/ledger-consolidations', post: { label: 'New consolidation run', path: '/ledger-consolidations', body: '{}' }, spec: { title: 'New consolidation run', fields: [
      { key: 'period_start', label: 'Period start', type: 'date', required: true, def: today() },
      { key: 'period_end', label: 'Period end', type: 'date', required: true, def: todayPlus(30) },
      { key: 'notes', label: 'Notes', def: 'Q3 consolidation' },
    ] }, empty: 'No consolidations yet.' },
    { id: 'treasury', title: 'Treasury accounts', getPath: '/treasury-accounts', post: { label: 'Create treasury account', path: '/treasury-accounts', body: '{}' }, spec: { title: 'New treasury account', fields: [
      { key: 'code', label: 'Code', required: true, def: 'HDFC-OPS' },
      { key: 'name', label: 'Name', required: true, def: 'HDFC Operations' },
      { key: 'currency', label: 'Currency', def: 'INR' },
      { key: 'balance', label: 'Opening balance', type: 'number', def: '1250000', step: 'any' },
      { key: 'account_type', label: 'Type', type: 'select', def: 'bank', options: [['bank', 'Bank'], ['cash', 'Cash'], ['investment', 'Investment'], ['fixed_deposit', 'Fixed deposit']] },
      { key: 'bank_account_id', label: 'Linked bank account ID (optional)', type: 'number', min: 1 },
    ] }, empty: 'No treasury accounts yet.' },
  ]},
  { id: 'reports', label: 'Reports', icon: '▤', pages: [
    { id: 'income-statement', title: 'Income statement', getPath: '/reports/income-statement' },
    { id: 'balance-sheet', title: 'Balance sheet', getPath: '/reports/balance-sheet' },
    { id: 'kpis', title: 'KPIs', getPath: '/reports/kpis' },
    { id: 'sales-performance', title: 'Sales performance', getPath: '/reports/sales-performance' },
    { id: 'procurement-performance', title: 'Procurement performance', getPath: '/reports/procurement-performance' },
    { id: 'inventory-summary', title: 'Inventory summary', getPath: '/reports/inventory-summary' },
    { id: 'integration-health', title: 'Integration health', getPath: '/reports/integration-health' },
    { id: 'data-quality', title: 'Data quality findings', getPath: '/reports/data-quality', empty: 'No findings — clean data.' },
    { id: 'saved-reports', title: 'Saved reports', getPath: '/reports/saved', post: { label: 'Save a report', path: '/reports/saved', body: '{}' }, spec: { title: 'Save a report', fields: [
      { key: 'name', label: 'Name', required: true, def: 'Monthly board pack' },
      { key: 'report_type', label: 'Report type', type: 'select', required: true, def: 'income_statement', options: [['income_statement', 'Income statement'], ['balance_sheet', 'Balance sheet'], ['trial_balance', 'Trial balance'], ['ar_ageing', 'AR ageing'], ['ap_ageing', 'AP ageing'], ['sales_performance', 'Sales performance'], ['procurement_performance', 'Procurement performance'], ['inventory_summary', 'Inventory summary'], ['integration_health', 'Integration health']] },
      { key: 'parameters_json', label: 'Parameters (JSON)', type: 'textarea', def: '{}' },
      { key: 'owner', label: 'Owner', def: 'admin' },
      { key: 'shared', label: 'Share with everyone', type: 'checkbox', def: 'true' },
    ], transform: payload => ({ parameters: (() => { try { return JSON.parse(String(payload.parameters_json || '{}')); } catch { return {}; } })() }) }, actions: [{ label: 'Schedule report (cron)', path: id => `/saved-reports/${id}/schedule`, body: '{}', query: true, permission: 'reports:manage', spec: { title: 'Schedule report', query: true, fields: [
      { key: 'schedule_cron', label: 'Cron expression', required: true, def: '0 9 1 * *', placeholder: '0 9 1 * * (9am on the 1st)' },
      { key: 'delivery_email', label: 'Deliver result to email (optional)', def: '', placeholder: 'ops@example.com' },
    ] } }] },
    { id: 'run-report', title: 'Run a report', post: { label: 'Run report', path: '/reports/run', body: '{}' }, spec: { title: 'Run a report', fields: [
      { key: 'report_type', label: 'Report type', type: 'select', required: true, def: 'trial_balance', options: [['trial_balance', 'Trial balance'], ['income_statement', 'Income statement'], ['balance_sheet', 'Balance sheet'], ['ar_ageing', 'AR ageing'], ['ap_ageing', 'AP ageing'], ['sales_performance', 'Sales performance'], ['procurement_performance', 'Procurement performance'], ['inventory_summary', 'Inventory summary'], ['integration_health', 'Integration health']] },
      { key: 'parameters', label: 'Parameters (JSON)', type: 'textarea', def: '{}' },
      { key: 'generated_by', label: 'Generated by', def: 'admin' },
    ], transform: payload => ({ parameters: (() => { try { return JSON.parse(String(payload.parameters || '{}')); } catch { return {}; } })() }) }, note: 'Returns the report payload directly.' },
  ]},
  { id: 'service', label: 'Service desk', icon: '◈', pages: [
    { id: 'tickets', title: 'Service tickets', getPath: '/service/tickets', post: { label: 'Create ticket', path: '/service/tickets', body: '{}' }, writePermission: 'data:write', spec: { title: 'New service ticket', fields: [
      { key: 'subject', label: 'Subject', required: true, def: 'Printer jam on floor 2' },
      { key: 'description', label: 'Description', type: 'textarea', def: '' },
      { key: 'category', label: 'Category', def: 'general' },
      { key: 'priority', label: 'Priority', type: 'select', def: 'medium', options: [['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['critical', 'Critical']] },
      { key: 'customer_id', label: 'Customer (optional)', type: 'select', asNumber: true, optionsFrom: { ...CUSTOMER_SRC } },
      { key: 'assigned_to', label: 'Assigned to', def: '' },
    ] }, actions: [
      { label: 'View comments', method: 'GET', permission: 'data:view', path: id => `/service/tickets/${id}/comments` },
      { label: 'Record CSAT feedback', permission: 'data:view', path: id => `/service/tickets/${id}/feedback`, spec: { title: 'CSAT feedback (resolved tickets)', fields: [
        { key: 'rating', label: 'Rating', type: 'select', required: true, def: '5', options: [['5', '5 — Excellent'], ['4', '4 — Good'], ['3', '3 — Okay'], ['2', '2 — Poor'], ['1', '1 — Terrible']] },
        { key: 'comment', label: 'Comment (optional)', type: 'textarea', def: '' },
      ] } },
      { label: 'View CSAT feedback', method: 'GET', permission: 'data:view', path: id => `/service/tickets/${id}/feedback` },
      { label: 'Add comment', path: id => `/service/tickets/${id}/comments`, spec: { title: 'Add comment', fields: [
        { key: 'body', label: 'Comment', type: 'textarea', required: true, def: '' },
        { key: 'internal', label: 'Internal note (does not count as first response)', type: 'checkbox', def: 'false' },
      ] } },
      { label: 'Update ticket', method: 'PATCH', path: id => `/service/tickets/${id}`, spec: { title: 'Update ticket', method: 'PATCH', fields: [
        { key: 'status', label: 'Status', type: 'select', def: '', options: [['', '— Keep current —'], ['open', 'Open'], ['in_progress', 'In progress'], ['resolved', 'Resolved'], ['closed', 'Closed']] },
        { key: 'priority', label: 'Priority', type: 'select', def: '', options: [['', '— Keep current —'], ['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['critical', 'Critical']] },
        { key: 'assigned_to', label: 'Assigned to', def: '' },
      ] } },
    ], note: 'SLA deadlines derive from priority at creation; the first public comment records the response time.', empty: 'No tickets yet.' },
    { id: 'kb', title: 'Knowledge base', getPath: '/service/kb/articles', post: { label: 'New article', path: '/service/kb/articles', body: '{}' }, writePermission: 'data:write', spec: { title: 'New knowledge article', fields: [
      { key: 'title', label: 'Title', required: true, placeholder: 'How to reset your password' },
      { key: 'category', label: 'Category', def: 'general' },
      { key: 'status', label: 'Status', type: 'select', def: 'draft', options: [['draft', 'Draft (writers only)'], ['published', 'Published']] },
      { key: 'body', label: 'Body', type: 'textarea', required: true, placeholder: 'Step-by-step… markdown is shown as plain text.' },
    ] }, actions: [
      { label: 'View article', method: 'GET', permission: 'data:view', path: id => `/service/kb/articles/${id}` },
      { label: 'Edit article', method: 'PATCH', permission: 'data:write', path: id => `/service/kb/articles/${id}`, spec: { title: 'Edit knowledge article', method: 'PATCH', fields: [
        { key: 'title', label: 'Title' },
        { key: 'category', label: 'Category' },
        { key: 'status', label: 'Status', type: 'select', options: [['draft', 'Draft (writers only)'], ['published', 'Published']] },
        { key: 'body', label: 'Body', type: 'textarea' },
      ] } },
      { label: 'Delete article', method: 'DELETE', permission: 'data:write', path: id => `/service/kb/articles/${id}` },
    ], note: 'Readers see published articles only; selecting a row shows it below and bumps its view count.', empty: 'No published articles yet.' },
    { id: 'csat', title: 'CSAT summary', getPath: '/service/csat-summary', listKey: 'rows', empty: 'No feedback yet.', note: 'Customer-satisfaction ratings on resolved tickets: average, volume and response rate.' },
  ]},
  { id: 'admin', label: 'Administration', icon: '◘', pages: [
    { id: 'smtp', title: 'Email / SMTP', getPath: '/admin/smtp-settings', prefill: true, post: { label: 'Save SMTP settings', path: '/admin/smtp-settings', body: '{}' }, spec: { title: 'SMTP / email settings', method: 'PUT', fields: [
      { key: 'host', label: 'SMTP host', def: 'smtp.gmail.com', placeholder: 'smtp.gmail.com' },
      { key: 'port', label: 'Port', type: 'number', def: '587', min: 1, max: 65535 },
      { key: 'username', label: 'Username', def: '', placeholder: 'you@example.com' },
      { key: 'password', label: 'Password', type: 'password', def: '', placeholder: 'Leave blank to keep existing' },
      { key: 'from_address', label: 'From address', def: '', placeholder: 'you@example.com' },
      { key: 'use_tls', label: 'Use TLS', type: 'checkbox', def: 'true' },
      { key: 'active', label: 'Enable email sending', type: 'checkbox', def: 'true' },
    ] }, note: 'Configures outbound email for invoices, alerts and saved reports.' },
    { id: 'sso', title: 'SSO / OIDC', getPath: '/admin/sso-settings', prefill: true, post: { label: 'Save SSO settings', path: '/admin/sso-settings', body: '{}' }, spec: { title: 'OIDC single sign-on', method: 'PUT', fields: [
      { key: 'issuer', label: 'Issuer URL', def: '', placeholder: 'https://login.microsoftonline.com/<tenant>/v2.0' },
      { key: 'client_id', label: 'Client ID', def: '' },
      { key: 'client_secret', label: 'Client secret', type: 'password', def: '', placeholder: 'Leave blank to keep existing' },
      { key: 'redirect_uri', label: 'Redirect URI', def: '', placeholder: 'http://127.0.0.1:8080/api/v1/auth/sso/callback' },
      { key: 'scopes', label: 'Scopes', def: 'openid profile email' },
      { key: 'company_id', label: 'Default company ID', type: 'number', def: '1', min: 1 },
      { key: 'active', label: 'Enable SSO', type: 'checkbox', def: 'false' },
    ] }, note: 'Generic OIDC. Register the redirect URI with your identity provider.' },
    { id: 'users', title: 'Users', getPath: '/admin/users', post: { label: 'Create user', path: '/admin/users', body: '{}' }, spec: { title: 'New user', fields: [
      { key: 'username', label: 'Username', required: true, placeholder: 'finance.manager' },
      { key: 'display_name', label: 'Display name', required: true, placeholder: 'Finance Manager' },
      { key: 'password', label: 'Password', required: true, type: 'password', placeholder: '12+ characters — set a real password' },
    ] }, actions: [
      { label: 'Assign role', permission: 'admin:roles', path: id => `/admin/users/${id}/roles`, body: '{}', spec: { title: 'Assign role to user', fields: [
        { key: 'role_id', label: 'Role', type: 'select', required: true, asNumber: true, optionsFrom: ROLE_SRC },
        { key: 'approval_id', label: 'Approved role-assignment approval ID', type: 'number', required: true, min: 1 },
      ] } },
    ], note: 'Passwords must be ≥ 12 characters. Role assignment needs a maker-checker approval of type role_assignment approved first (Approvals page).' },
    { id: 'roles', title: 'Create role', getPath: '/admin/roles', post: { label: 'Create role', path: '/admin/roles', body: '{}' }, spec: { title: 'New role', fields: [
      { key: 'code', label: 'Code', required: true, def: 'finance_manager' },
      { key: 'name', label: 'Role name', required: true, def: 'Finance Manager' },
      { key: 'permissions', label: 'Permissions (comma separated)', type: 'textarea', required: true, def: 'reports:read,data:write' },
    ], transform: payload => ({ permissions: String(payload.permissions || '').split(',').map(s => s.trim()).filter(Boolean) }) } },
    { id: 'approvals', title: 'Approvals', getPath: '/approvals', post: { label: 'Request approval', path: '/approvals', body: '{}' }, spec: { title: 'New approval request', fields: [
      { key: 'entity_type', label: 'Entity type', required: true, def: 'journal_entry', placeholder: 'journal_entry, invoice, payment, inventory_move' },
      { key: 'entity_id', label: 'Entity ID', required: true, def: '1' },
      { key: 'action', label: 'Action', type: 'select', required: true, def: 'journal_post', options: [['journal_post', 'Journal post'], ['credit_override', 'Credit override'], ['inventory_adjustment', 'Inventory adjustment'], ['supplier_match_override', 'Supplier match override'], ['role_assignment', 'Role assignment']] },
      { key: 'reason', label: 'Reason', required: true, def: 'Posting month-end accrual' },
    ] }, actions: [{ label: 'Approve request', path: id => `/approvals/${id}/approve`, body: '{}', spec: { title: 'Approve request', fields: [
      { key: 'expected_version', label: 'Expected version', type: 'number', required: true, def: '1', min: 1 },
      { key: 'reason', label: 'Reason', required: true, def: 'Approved after review' },
    ] } }], note: 'Maker-checker enforced: approver ≠ requester.' },
    { id: 'mfa', title: 'MFA (TOTP)', getPath: '/auth/mfa/setup', readPermission: 'data:view', actions: [
      { label: 'Verify & enable MFA', path: () => '/auth/mfa/verify', body: '{}', query: true, permission: 'data:write', spec: { title: 'Verify MFA', query: true, fields: [
        { key: 'code', label: '6-digit code', required: true, def: '', placeholder: '123456' },
      ] } },
      { label: 'Reset MFA (re-auth)', path: () => '/auth/mfa/reset', body: '{}', query: true, permission: 'data:write', spec: { title: 'Reset MFA — confirm your password', query: true, fields: [
        { key: 'current_password', label: 'Current password', type: 'password', required: true, placeholder: 'Re-enter your password to disable MFA' },
      ] } },
    ], note: 'Your own authenticator setup (visible to every signed-in user). Viewing generates a pending secret; copy it, then Verify. Reset requires your password and revokes your other sessions.' },
    { id: 'bulk-import', title: 'Bulk import', writePermission: 'super_admin:*', post: { label: 'Import CSV', path: (v: Record<string, string>) => `/admin/bulk-import?company_id=${CID()}&entity=${v.entity || 'items'}`, body: '{}' }, spec: { title: 'Bulk import (super-admin)', fields: [
      { key: 'entity', label: 'Entity', type: 'select', required: true, def: 'items', options: [['items', 'Items (sku,name,unit)'], ['parties', 'Parties (party_type,code,name,credit_limit)']] },
      { key: 'csv_text', label: 'CSV text', type: 'textarea', required: true, placeholder: 'sku,name,unit\nWIDGET-1,Widget,EA' },
    ] }, note: 'Super-admin only (backend enforces super_admin:*). Duplicates are skipped and reported.' },
    { id: 'dsr', title: 'Privacy / DSR', writePermission: 'super_admin:*', actions: [
      { label: 'Export user data (JSON)', method: 'GET', download: 'dsr-export.json', permission: 'super_admin:*', path: id => `/dsr/export?company_id=${CID()}&username=${encodeURIComponent(id)}` },
      { label: 'Disable + lock user (DSR delete)', permission: 'super_admin:*', path: id => `/dsr/delete?company_id=${CID()}&username=${encodeURIComponent(id)}`, body: '{}' },
    ], note: 'Super-admin only. Type the username in the Record ID field, then Run. Delete disables and locks the account and revokes its sessions (the system admin is protected by the backend).' },
  ]},
  { id: 'integrate', label: 'Integrations', icon: '⇄', pages: [
    { id: 'pw-connection', title: 'PeaWork connection', getPath: '/integrations/peawork/connections', prefill: true, empty: 'No PeaWork connection configured.',
      post: { label: 'Save connection', path: '/integrations/peawork/connections' },
      spec: { title: 'PeaWork connection', fields: [
        { key: 'base_url', label: 'PeaWork base URL', required: true, def: 'https://hr.example.com' },
        { key: 'organization_id', label: 'PeaWork organisation ID', required: true, def: '11111111-2222-3333-4444-555555555555' },
        { key: 'credential_env', label: 'Token environment variable', required: true, def: 'PEAWORK_SESSION_TOKEN', placeholder: 'PEAWORK_SESSION_TOKEN' },
        { key: 'salary_expense_account_id', label: 'Salary expense account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
        { key: 'statutory_payable_account_id', label: 'Statutory payable account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
        { key: 'employer_statutory_expense_account_id', label: 'Employer statutory expense account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
        { key: 'employer_statutory_payable_account_id', label: 'Employer statutory payable account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
        { key: 'salary_clearing_account_id', label: 'Salary / reimbursement clearing account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
        { key: 'expense_expense_account_id', label: 'Default expense claim expense account', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
        { key: 'expense_payable_account_id', label: 'Reimbursement payable account (fallback)', type: 'select', asNumber: true, optionsFrom: { ...ACCOUNT_SRC } },
        { key: 'account_mappings', label: 'Extra payroll label → account mapping (JSON)', type: 'textarea', def: '{}' },
        { key: 'expense_category_mappings', label: 'Expense category → account mapping (JSON)', type: 'textarea', def: '{}' },
      ], transform: payload => {
        try {
          return {
            account_mappings: JSON.parse(String(payload.account_mappings || '{}')),
            expense_category_mappings: JSON.parse(String(payload.expense_category_mappings || '{}')),
          };
        } catch { throw new Error('Account mappings must be valid JSON'); }
      } },
      actions: [{ label: 'Test connection', path: () => '/integrations/peawork/connections/test', spec: { title: 'Test PeaWork connection', fields: [] }, permission: 'integration:operate' }],
      writePermission: 'integration:operate',
      note: 'The HRMS token is read from the named environment variable on the API server; it is never stored in the database.' },
    { id: 'pw-pull', title: 'Pull payroll run', post: { label: 'Pull and post', path: '/integrations/peawork/payroll-runs/pull' },
      spec: { title: 'Pull finalized payroll run', fields: [
        { key: 'run_id', label: 'PeaWork run ID', required: true, def: 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee' },
        { key: 'posting_date', label: 'Posting date (optional)', type: 'date', def: '' },
      ] }, writePermissions: ['integration:operate', 'finance:post'],
      note: 'Requires both integration:operate and finance:post. Only finalized or paid runs with a balanced accounting export are posted.' },
    { id: 'pw-import', title: 'Import payroll dump', post: { label: 'Import and post', path: '/integrations/peawork/payroll-runs/import' },
      spec: { title: 'Import PeaWork accounting dump', fields: [
        { key: 'run_json', label: 'Run metadata JSON', type: 'textarea', required: true, def: '{"id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee","name":"November payroll","status":"finalized","currency":"INR","finalized_at":"2026-11-30T10:00:00","pay_date":"2026-11-30"}' },
        { key: 'export_json', label: 'Accounting export JSON', type: 'textarea', required: true, def: '{"run_id":"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee","currency":"INR","balanced":true,"entries":[]}' },
        { key: 'posting_date', label: 'Posting date (optional)', type: 'date', def: '' },
      ], transform: payload => {
        try {
          return { run: JSON.parse(String(payload.run_json)), export: JSON.parse(String(payload.export_json)) };
        } catch { throw new Error('Run metadata and accounting export must be valid JSON'); }
      } }, writePermissions: ['integration:operate', 'finance:post'],
      note: 'Offline path for air-gapped or API-restricted installs. It applies the same validation, mapping and replay controls as the API pull.' },
    { id: 'pw-runs', title: 'Payroll bridges', getPath: '/integrations/peawork/payroll-runs', empty: 'No payroll runs have been bridged yet.',
      actions: [{ label: 'Download JSON dump', path: id => `/integrations/peawork/payroll-runs/${id}/export?company_id=${CID()}`, method: 'GET', download: 'peawork-payroll-run.json', permission: 'data:view' }],
      note: 'Select a run, then download its validated payload and journal reference for audit or offline transfer.' },
    { id: 'pw-claim-pull', title: 'Pull expense claim', post: { label: 'Pull and post', path: '/integrations/peawork/expense-claims/pull' },
      spec: { title: 'Pull reimbursed expense claim', fields: [
        { key: 'claim_id', label: 'PeaWork claim ID', type: 'number', required: true, min: 1 },
        { key: 'posting_date', label: 'Posting date (optional)', type: 'date', def: '' },
      ] }, writePermissions: ['integration:operate', 'finance:post'],
      note: 'Only claims with status reimbursed are accepted. The journal debits the mapped expense account and credits the bank / reimbursement clearing account.' },
    { id: 'pw-claim-import', title: 'Import expense claim dump', post: { label: 'Import and post', path: '/integrations/peawork/expense-claims/import' },
      spec: { title: 'Import PeaWork expense claim dump', fields: [
        { key: 'claim_json', label: 'Claim JSON', type: 'textarea', required: true, def: '{"id":42,"org_id":"11111111-2222-3333-4444-555555555555","title":"Client dinner","category":"travel","amount":1250,"currency":"INR","status":"reimbursed","reimbursed_on":"2026-11-30"}' },
        { key: 'posting_date', label: 'Posting date (optional)', type: 'date', def: '' },
      ], transform: payload => {
        try { return { claim: JSON.parse(String(payload.claim_json)) }; }
        catch { throw new Error('Claim JSON must be valid'); }
      } }, writePermissions: ['integration:operate', 'finance:post'],
      note: 'Offline path for scheduled exports. It applies the same terminal-status, currency, account-mapping, period and replay controls as the API pull.' },
    { id: 'pw-claims', title: 'Expense bridges', getPath: '/integrations/peawork/expense-claims', empty: 'No expense claims have been bridged yet.',
      actions: [{ label: 'Download JSON dump', path: id => `/integrations/peawork/expense-claims/${id}/export?company_id=${CID()}`, method: 'GET', download: 'peawork-expense-claim.json', permission: 'data:view' }],
      note: 'Select a claim, then download its validated payload and journal reference for audit or offline transfer.' },
  ]},
  { id: 'platform', label: 'Platform', icon: '▦', pages: [
    { id: 'notifications', title: 'Notifications', getPath: '/notifications', post: { label: 'Create notification', path: '/notifications', body: '{}' }, spec: { title: 'New notification', query: true, fields: [
      { key: 'user_id', label: 'User ID (optional)', type: 'number', min: 1 },
      { key: 'title', label: 'Title', required: true, def: 'Welcome to PeaOps' },
      { key: 'body', label: 'Message', def: 'Your pilot tenant is ready.' },
    ] }, empty: 'No notifications.' },
    { id: 'attachments', title: 'Attachments', getPath: '/attachments', post: { label: 'Register attachment', path: '/attachments', body: '{}' }, spec: { title: 'Register attachment', query: true, fields: [
      { key: 'entity_type', label: 'Entity type', required: true, def: 'invoice' },
      { key: 'entity_id', label: 'Entity ID', required: true, def: '1' },
      { key: 'filename', label: 'Filename', required: true, def: 'PO-0001.pdf' },
      { key: 'file_path', label: 'File path', required: true, def: '/var/lib/peaops/uploads/PO-0001.pdf' },
      { key: 'content_type', label: 'Content type', def: 'application/pdf' },
    ] }, empty: 'No attachments.' },
    { id: 'events', title: 'Integration events', getPath: '/integration/events', empty: 'No integration activity yet.' },
    { id: 'trace', title: 'Integration trace', getPath: '/integration/trace', empty: 'No trace entries.' },
  ]},
];

/* ---------- IA consolidation (2026-12-12): one Finance module ----------
   Finance core + Consolidation & Treasury fold into Finance with sidebar
   groups. Page IDs are unchanged; retired hashes (finance-core/*,
   finance-ops/*) alias to finance/<pageId> in parseHash, forever. Two exact
   duplicate list pages (journal/invoice reversals) fold into their canonical
   pages — the Journal and Invoices pages carry the Reverse actions. */
const FINANCE_GROUP_OF: Record<string, string> = {
  accounts: 'Accounting & GL', journal: 'Accounting & GL', 'trial-balance': 'Accounting & GL',
  'fiscal-periods': 'Accounting & GL', 'fc-cash-flow': 'Accounting & GL', 'fc-sync': 'Accounting & GL',
  consolidation: 'Accounting & GL', 'number-sequences': 'Accounting & GL', 'posting-profiles': 'Accounting & GL',
  invoices: 'Receivables & payables', 'ap-invoices': 'Receivables & payables', payments: 'Receivables & payables',
  'fc-notes': 'Receivables & payables', ageing: 'Receivables & payables',
  'bank-accounts': 'Banking & treasury', 'bank-recon': 'Banking & treasury',
  'fc-statement-lines': 'Banking & treasury', 'fc-recon-workbench': 'Banking & treasury', treasury: 'Banking & treasury',
  'fc-budgets': 'Budgets, FX & assets', 'fc-variance': 'Budgets, FX & assets', 'fc-currencies': 'Budgets, FX & assets',
  'fc-rates': 'Budgets, FX & assets', 'fc-fx': 'Budgets, FX & assets', 'fixed-assets': 'Budgets, FX & assets', 'price-lists': 'Budgets, FX & assets',
  gstr1: 'India tax (GST / TDS)', gstr3b: 'India tax (GST / TDS)', 'tds-rates': 'India tax (GST / TDS)', 'tds-summary': 'India tax (GST / TDS)',
};
const FINANCE_GROUP_ORDER = ['Accounting & GL', 'Receivables & payables', 'Banking & treasury', 'Budgets, FX & assets', 'India tax (GST / TDS)'];
const FOLDED_INTO = new Set(['fc-journal-reversals', 'fc-invoice-reversals']);
const TITLE_OVERRIDES: Record<string, string> = {
  users: 'Users', roles: 'Roles', parties: 'Customers & suppliers',
  'ap-invoices': 'Supplier invoices', 'fc-sync': 'Subledger → GL sync',
};

function buildModules(): ModuleCfg[] {
  const SRC: ModuleCfg[] = M.map(m => ({ ...m, pages: m.pages.map(p => ({ ...p, title: TITLE_OVERRIDES[p.id] ?? p.title })) }));
  const byId = new Map(SRC.map(m => [m.id, m]));
  const fin = byId.get('finance');
  if (!fin) return M;
  const extra = [...(byId.get('finance-core')?.pages ?? []), ...(byId.get('finance-ops')?.pages ?? [])]
    .filter(p => !FOLDED_INTO.has(p.id));
  let pages: PageCfg[] = [...fin.pages, ...extra]
    .map(p => ({ ...p, title: TITLE_OVERRIDES[p.id] ?? p.title, group: FINANCE_GROUP_OF[p.id] ?? p.group }))
    .sort((a, b) => {
      const ga = FINANCE_GROUP_ORDER.indexOf(a.group ?? ''); const gb = FINANCE_GROUP_ORDER.indexOf(b.group ?? '');
      return (ga < 0 ? 99 : ga) - (gb < 0 ? 99 : gb);
    });
  // Number sequences gained a list endpoint in the revamp: show the register.
  pages = pages.map(p => p.id === 'number-sequences' && !p.getPath ? { ...p, getPath: '/number-sequences' } : p);
  // Posting profiles were API-only (silent prerequisite for integrated GL posting).
  pages.push({ id: 'posting-profiles', title: 'Posting profiles', group: 'Accounting & GL', getPath: '/integration/posting-profiles', empty: 'No posting profiles yet — integrated invoicing and subledger sync need a sales/procurement profile.',
    post: { label: 'Create posting profile', path: '/integration/posting-profiles' },
    spec: { title: 'New posting profile', fields: [
      { key: 'profile_type', label: 'Profile type', required: true, type: 'select', options: [['sales', 'Sales (receivables → GL)'], ['procurement', 'Procurement (payables → GL)']] },
      { key: 'receivable_account_id', label: 'Receivable account (sales)', type: 'select', asNumber: true, optionsFrom: ACCOUNT_SRC },
      { key: 'revenue_account_id', label: 'Revenue account (sales)', type: 'select', asNumber: true, optionsFrom: ACCOUNT_SRC },
      { key: 'cogs_account_id', label: 'COGS account (sales)', type: 'select', asNumber: true, optionsFrom: ACCOUNT_SRC },
      { key: 'payable_account_id', label: 'Payable account (procurement)', type: 'select', asNumber: true, optionsFrom: ACCOUNT_SRC },
      { key: 'expense_account_id', label: 'Expense account (procurement)', type: 'select', asNumber: true, optionsFrom: ACCOUNT_SRC },
      { key: 'inventory_account_id', label: 'Inventory account (both)', type: 'select', asNumber: true, optionsFrom: ACCOUNT_SRC },
    ] } });
  pages.push(
    { id: 'gst-inward', title: 'GSTR inward (ITC register)', group: 'India tax (GST / TDS)', listKey: 'invoices', getPath: `/gst/inward?from_date=${today()}&to_date=${today()}`, empty: 'No posted supplier invoices in this period.', note: 'Books-side inward register derived from posted AP invoices; ITC heads split by supplier-vs-company state. Cess is not modelled (0.00). Portal GSTR-2B matching is not performed.' },
    { id: 'itc-summary', title: 'ITC summary', group: 'India tax (GST / TDS)', listKey: 'rows', getPath: `/gst/itc-summary?from_date=${today()}&to_date=${today()}`, empty: 'No GST activity in this period.', note: 'ITC available vs outward liability. Net payable is at whole-tax level; head-wise set-off ordering is indicative only.' },
  );
  const financeModule: ModuleCfg = { ...fin, pages };
  const out: ModuleCfg[] = [];
  for (const m of SRC) {
    if (m.id === 'finance') out.push(financeModule);
    else if (m.id === 'finance-core' || m.id === 'finance-ops') continue;
    else if (m.id === 'sales') out.push({ ...m, pages: [...m.pages, { id: 'deliveries', title: 'Sales deliveries', getPath: '/sales-deliveries', empty: 'No sales deliveries yet.', actions: [{ label: 'View e-way bill status', method: 'GET', permission: 'finance:invoice', path: id => `/gst/sales-deliveries/${id}/ewaybill` }] }] });
    else if (m.id === 'procurement') out.push({ ...m, pages: [...m.pages, { id: 'goods-receipts', title: 'Goods receipts', getPath: '/goods-receipts', empty: 'No goods receipts yet.' }] });
    else if (m.id === 'reports') out.push({ ...m, pages: [...m.pages, { id: 'report-runs', title: 'Report runs', getPath: '/reports/runs', empty: 'No report runs yet — run a report or schedule one.' }] });
    else out.push(m);
  }
  return out;
}
const MODULES = buildModules();

/** Retired module/page hashes → canonical finance/<pageId> (record + query preserved by parseHash). */
const HASH_ALIASES: Record<string, string> = Object.fromEntries([
  ...['fc-currencies', 'fc-rates', 'fc-fx', 'fc-budgets', 'fc-variance', 'fc-sync', 'fc-statement-lines',
    'fc-recon-workbench', 'fc-notes', 'fc-cash-flow', 'gstr1', 'gstr3b', 'tds-rates', 'tds-summary']
    .map(id => [`finance-core/${id}`, `finance/${id}`] as const),
  ['finance-core/fc-journal-reversals', 'finance/journal'],
  ['finance-core/fc-invoice-reversals', 'finance/invoices'],
  ['finance-ops/consolidation', 'finance/consolidation'],
  ['finance-ops/treasury', 'finance/treasury'],
]);

const hasPermission = (session: Session | null, permission: string): boolean => {
  // Mirror backend authorize(): super_admin:* passes everything, admin:*
  // passes everything except super_admin:*, otherwise exact or domain wildcard.
  if (!session) return false;
  const p = session.permissions ?? [];
  if (p.includes('super_admin:*')) return true;
  if (permission === 'super_admin:*') return false;
  return p.includes('admin:*') || p.includes(permission) || p.includes(permission.split(':')[0] + ':*');
};
// Action-level checks must be exact: hr:write must not imply hr:approve, for example.
const hasExactPermission = hasPermission;
const moduleReadPermission = (id: string) => id === 'reports' ? 'reports:view' : id === 'admin' ? 'admin:*' : 'data:view';
const canWrite = (session: Session | null) => hasExactPermission(session, 'data:write');

/* ---------- dashboard ---------- */
const greeting = () => { const h = new Date().getHours(); return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'; };
function Dashboard({ session }: { session: Session }) {
  const [kpi, setKpi] = useState<Record<string, string> | null>(null);
  const [sales, setSales] = useState<Array<{ customer: string; invoice_count: number; sales: string; outstanding: string }> | null>(null);
  const [ready, setReady] = useState<Record<string, string> | null>(null);
  const [errs, setErrs] = useState('');
  const [alerts, setAlerts] = useState<{ approvals: number | null; reorder: number | null }>({ approvals: null, reorder: null });
  useEffect(() => {
    setKpi(null); setSales(null); setErrs(''); setAlerts({ approvals: null, reorder: null });
    let cancelled = false;
    (async () => {
      try {
        const [k, sp, r] = await Promise.all([api<Record<string, string>>(`/reports/kpis?company_id=${CID()}`), api<Array<{ customer: string; invoice_count: number; sales: string; outstanding: string }>>(`/reports/sales-performance?company_id=${CID()}`), api<Record<string, string>>('/health/ready', {}, false)]);
        if (cancelled) return;
        setKpi(k); setSales(sp); setReady(r);
      } catch (e) { if (!cancelled) setErrs(e instanceof Error ? e.message : 'Failed to load dashboard'); }
    })();
    // Alerts degrade independently: a failing feed just hides its chip.
    api<Array<Record<string, unknown>>>(`/approvals?company_id=${CID()}`)
      .then(rows => { if (!cancelled && Array.isArray(rows)) setAlerts(a => ({ ...a, approvals: rows.filter(r => /pending/i.test(String(r.status ?? ''))).length })); }).catch(() => {});
    api<Array<Record<string, unknown>>>(`/inventory/reorder-alerts?company_id=${CID()}`)
      .then(rows => { if (!cancelled && Array.isArray(rows)) setAlerts(a => ({ ...a, reorder: rows.length })); }).catch(() => {});
    return () => { cancelled = true; };
  }, [session.companyId]);
  const n = (v?: string) => Number(v ?? 0);
  const tiles = [
    { label: 'API status', value: String(ready?.status ?? '…'), detail: ready ? String(ready.database ?? '') : '', tone: ready?.status === 'ready' ? 'ok' : 'warn', href: '' },
    { label: 'Sales (all AR)', value: kpi ? money(n(kpi.sales)) : '…', detail: `Quote→order ${n(kpi?.quote_conversion_percent).toFixed(0)}% win rate`, tone: '', href: '#/finance/invoices' },
    { label: 'Receivables', value: kpi ? money(n(kpi.receivables)) : '…', detail: `${n(kpi?.receivable_days).toFixed(0)} days outstanding`, tone: 'warn', href: '#/finance/ageing' },
    { label: 'Inventory value', value: kpi ? money(n(kpi.inventory_value)) : '…', detail: 'Stock on hand at cost', tone: 'violet', href: '#/inventory/balances' },
  ];
  const wc = [
    { label: 'Sales', value: n(kpi?.sales) }, { label: 'Purchases', value: n(kpi?.purchases) }, { label: 'Receivables', value: n(kpi?.receivables) }, { label: 'Payables', value: n(kpi?.payables) }, { label: 'Inventory', value: n(kpi?.inventory_value) },
  ];
  const topCustomers = (sales ?? []).slice(0, 6).map(s => ({ label: s.customer, value: n(s.sales) }));
  const donutParts = (sales ?? []).slice(0, 5).map((s, i) => ({ label: s.customer, value: n(s.outstanding), color: CHART_COLORS[i % CHART_COLORS.length] }));
  if ((sales ?? []).length > 5) {
    const other = (sales ?? []).slice(5).reduce((acc, s) => acc + n(s.outstanding), 0);
    if (other !== 0) donutParts.push({ label: 'Other customers', value: other, color: CHART_COLORS[donutParts.length % CHART_COLORS.length] });
  }
  return (<>
    <header><div><p className="eyebrow">PEAOPS / COMMAND CENTER</p><h1>{greeting()}, {session.username}</h1><p>Live numbers from the local API.</p></div></header>
    {errs && <ErrorNote e={errs} />}
    {(alerts.approvals !== null || alerts.reorder !== null) && (
      <div className="alertStrip" role="status">
        {alerts.approvals !== null && alerts.approvals > 0 && <a href="#/admin/approvals">⏳ {alerts.approvals} approval{alerts.approvals === 1 ? '' : 's'} pending</a>}
        {alerts.approvals === 0 && <span className="alertOk">✓ No pending approvals</span>}
        {alerts.reorder !== null && alerts.reorder > 0 && <a href="#/inventory/reorder">⚠ {alerts.reorder} reorder alert{alerts.reorder === 1 ? '' : 's'}</a>}
        {alerts.reorder === 0 && <span className="alertOk">✓ Stock levels healthy</span>}
      </div>
    )}
    <section className="heroGrid">{tiles.map(t => t.href
      ? <a key={t.label} href={t.href} className={`metric metricLink ${t.tone}`}><span>{t.label}</span><strong>{t.value}</strong><small>{t.detail}</small></a>
      : <div key={t.label} className={`metric ${t.tone}`}><span>{t.label}</span><strong>{t.value}</strong><small>{t.detail}</small></div>)}</section>
    <div className="chartGrid">
      <section className="panel chartCard"><p className="eyebrow">CAPITAL PROFILE</p><h2>Sales vs payables vs stock</h2><HorizontalBarChart data={wc} format={v => `₹ ${(v / 100000).toFixed(1)}L`} /></section>
      <section className="panel chartCard"><p className="eyebrow">TOP CUSTOMERS</p><h2>Billed sales</h2><HorizontalBarChart data={topCustomers} format={v => `₹ ${(v / 100000).toFixed(1)}L`} /></section>
      <section className="panel chartCard donutCard"><p className="eyebrow">OUTSTANDING AR</p><h2>Who owes the most</h2><div className="donutWrap"><Donut parts={donutParts} /><ul className="legend">{donutParts.map(p => <li key={p.label}><i style={{ background: p.color }} />{p.label} <b>{money(p.value)}</b></li>)}</ul></div></section>
    </div>
    <section className="panel"><p className="eyebrow">QUICK ACTIONS</p><h2>What teams do first</h2><div className="quickLinks"><a href="#/finance/invoices?tab=create">Create an invoice →</a><a href="#/sales/quotes">Send a quote →</a><a href="#/procurement/purchase-orders">Raise a PO →</a><a href="#/reports/sales-performance">Sales performance →</a>{hasPermission(session, 'admin:*') && <a href="#/admin/approvals">Pending approvals →</a>}</div></section>
  </>);
}

/* ---------- shell ---------- */
type Route = { module: string; page: string; record?: string; query: Record<string, string> };
function parseHash(): Route {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const [pathPart, queryPart] = raw.split('?');
  const query: Record<string, string> = {};
  if (queryPart) new URLSearchParams(queryPart).forEach((v, k) => { query[k] = v; });
  if (!pathPart) return { module: 'dashboard', page: '', query };
  const [moduleRaw, pageRaw, record] = pathPart.split('/');
  const alias = HASH_ALIASES[`${moduleRaw}/${pageRaw ?? ''}`];
  const [module, page] = alias ? alias.split('/') : [moduleRaw, pageRaw ?? ''];
  return { module, page: page ?? '', record, query };
}

/** Topbar combobox: find any of the ~99 pages by title (entity search stays in the sidebar). */
function PageSearch({ modules }: { modules: ModuleCfg[] }) {
  const [q, setQ] = useState(''); const [open, setOpen] = useState(false);
  const term = q.trim().toLowerCase();
  const hits = term ? modules.flatMap(m => m.pages.filter(p => p.title.toLowerCase().includes(term) || m.label.toLowerCase().includes(term)).map(p => ({ m, p }))).slice(0, 8) : [];
  const go = (hash: string) => { setQ(''); setOpen(false); window.location.hash = hash; };
  return (
    <div className="pageSearch">
      <input aria-label="Find a page" placeholder="Find a page… (e.g. tria…" value={q}
        onChange={e => { setQ(e.target.value); setOpen(true); }}
        onFocus={() => setOpen(true)}
        onKeyDown={e => { if (e.key === 'Enter' && hits[0]) { e.preventDefault(); go(`#/${hits[0].m.id}/${hits[0].p.id}`); } if (e.key === 'Escape') setOpen(false); }} />
      {open && hits.length > 0 && (
        <ul className="pageSearchResults" role="listbox" aria-label="Matching pages">
          {hits.map(({ m, p }) => <li key={`${m.id}/${p.id}`}><button type="button" onClick={() => go(`#/${m.id}/${p.id}`)}><span>{p.title}</span><small>{m.label}</small></button></li>)}
        </ul>
      )}
    </div>
  );
}
function safeDecode(value: string): string {
  try { return decodeURIComponent(value); } catch { return value; }
}

function App() {
  const [session, setSession] = useState<Session | null>(() => loadSession());
  const [route, setRoute] = useState<Route>(() => parseHash());
  const [navOpen, setNavOpen] = useState(false);
  const [companyName, setCompanyName] = useState('');
  useEffect(() => {
    if (!session) { setCompanyName(''); return; }
    let cancelled = false;
    api<Array<{ id: number; name?: string; code?: string }>>('/me/companies')
      .then(rows => { if (!cancelled) { const c = rows.find(r => r.id === session.companyId); setCompanyName(c?.name ?? c?.code ?? ''); } })
      .catch(() => { if (!cancelled) setCompanyName(''); });
    return () => { cancelled = true; };
  }, [session?.companyId]); // eslint-disable-line
  useEffect(() => {
    const h = () => { setRoute(parseHash()); setNavOpen(false); };
    const s = () => setSession(loadSession());
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') setNavOpen(false); };
    window.addEventListener('hashchange', h);
    window.addEventListener(SESSION_EVENT, s);
    window.addEventListener('keydown', k);
    return () => { window.removeEventListener('hashchange', h); window.removeEventListener(SESSION_EVENT, s); window.removeEventListener('keydown', k); };
  }, []);
  useEffect(() => {
    document.title = route.module === 'dashboard' ? 'Overview · PeaOps ERP'
      : route.module === 'search' ? `Search: ${safeDecode(route.page)} · PeaOps ERP`
      : `${MODULES.find(m => m.id === route.module)?.pages.find(p => p.id === route.page)?.title ?? route.module} · PeaOps ERP`;
  }, [route]);
  // Module root (#/finance) redirects to its first page instead of a dead heading.
  // (Must stay above the early returns below — hooks order.)
  useEffect(() => {
    if (!session || !route.module || route.module === 'dashboard' || route.module === 'search' || route.page) return;
    const m = MODULES.filter(x => hasPermission(session, moduleReadPermission(x.id))).find(x => x.id === route.module);
    if (m?.pages[0]) window.location.hash = `#/${m.id}/${m.pages[0].id}`;
  }, [route, session]);

  if (!session) return <Login onLogin={() => setSession(loadSession())} />;
  if (session.mustChangePassword) return <ForcePasswordChange onChanged={() => setSession(loadSession())} />;

  const pageVisible = (m: ModuleCfg, p: PageCfg) =>
    hasPermission(session, moduleReadPermission(m.id)) || (!!p.readPermission && hasPermission(session, p.readPermission));
  const visibleModules = MODULES
    .map(m => ({ ...m, pages: m.pages.filter(p => pageVisible(m, p)) }))
    .filter(m => m.pages.length > 0);
  const activeModule = route.module !== 'dashboard' ? visibleModules.find(m => m.id === route.module) : undefined;
  const activePage = activeModule?.pages.find(p => p.id === route.page);
  const rawModule = MODULES.find(m => m.id === route.module);
  const rawPage = rawModule?.pages.find(p => p.id === route.page);
  const forbidden = !!rawPage && !!rawModule && !pageVisible(rawModule, rawPage);

  return (<div className="appShell">
    {navOpen && <button className="navScrim" aria-label="Close navigation" onClick={() => setNavOpen(false)} />}
    <aside id="primary-sidebar" className={`sidebar${navOpen ? ' open' : ''}`} aria-hidden={undefined}>
      <div className="brandBlock"><div className="brand"><i>pea</i>Ops <b>ERP</b></div><small>v0.8.2 • on-prem LIVE</small></div>
      <CompanySwitcher onSwitch={s => { setSession(s); }} />
      <nav className="sideNav">
        <a href="#/dashboard" aria-current={route.module === 'dashboard' ? 'page' : undefined} className={route.module === 'dashboard' ? 'active' : ''}><span aria-hidden="true">⌂</span>Overview</a>
        {session?.permissions?.includes('super_admin:*') && (
          <a href="#/admin/add-company" aria-current={route.module === 'admin' && route.page === 'add-company' ? 'page' : undefined} className={route.module === 'admin' && route.page === 'add-company' ? 'active' : ''}><span aria-hidden="true">+</span>Add company</a>
        )}
        <SearchBox onSubmit={q => { window.location.hash = `#/search/${encodeURIComponent(q)}`; }} />
        {visibleModules.map(m => <details key={m.id} className="navGroup" open={route.module === m.id}><summary>{m.label}</summary>{[...new Set(m.pages.map(p => p.group ?? ''))].map(g => <div key={g || '_'}>{g && <p className="navGroupLabel">{g}</p>}{m.pages.filter(p => (p.group ?? '') === g).map(p => <a key={p.id} href={`#/${m.id}/${p.id}`} aria-current={route.module === m.id && route.page === p.id ? 'page' : undefined} className={route.module === m.id && route.page === p.id ? 'active' : ''}>{p.title}</a>)}</div>)}</details>)}
      </nav>
      <div className="sideFooter"><div className="who"><b>{session.username}</b><small>Company #{session.companyId}</small></div><button className="textBtn" onClick={() => { void logout().then(() => setSession(null)); }}>Sign out →</button></div>
    </aside>
    <main className="content">
      <div className="topbar">
        <button type="button" className="mobileNavToggle" onClick={() => setNavOpen(true)} aria-expanded={navOpen} aria-controls="primary-sidebar">☰ Menu</button>
        <nav className="crumbs" aria-label="Breadcrumb">
          {route.module === 'dashboard' ? <span aria-current="page">Overview</span> : activeModule ? <>
            <a href={`#/${activeModule.id}/${activeModule.pages[0]?.id}`}>{activeModule.label}</a>
            <span aria-hidden="true">/</span>
            <span aria-current="page">{activePage?.title ?? '—'}</span>
            {route.record && <><span aria-hidden="true">/</span><span>#{route.record}</span></>}
          </> : <span>Page</span>}
        </nav>
        <PageSearch modules={visibleModules} />
        <span className="topCompany" title="Current company">{companyName || `Company #${session.companyId}`}</span>
      </div>
      {activeModule && <nav className="tabs subNav" aria-label={`${activeModule.label} pages`}>{activeModule.pages.map(p => <a key={p.id} aria-current={route.page === p.id ? 'page' : undefined} className={route.page === p.id ? 'active' : ''} href={`#/${activeModule.id}/${p.id}`}>{p.title}</a>)}</nav>}
      {route.module === 'dashboard' && <Dashboard session={session} />}
      {route.module === 'admin' && route.page === 'add-company' && <AddCompanyForm />}
      {route.module === 'search' && <SearchResults query={safeDecode(route.page)} />}
      {activeModule && activePage && <EntityPage key={`${activeModule.id}/${activePage.id}/${session.companyId}`} page={activePage} record={route.record} moduleLabel={activeModule.label} initialTab={route.query.tab} />}
      {forbidden && <section className="panel"><h2>Not permitted</h2><p className="muted">Your role cannot open “{rawPage?.title}”. <a href="#/dashboard">Go to overview →</a></p></section>}
      {activeModule && !activePage && route.page && !forbidden && <section className="panel"><h2>Page not found</h2><p className="muted">“{route.page}” does not exist in {activeModule.label}. <a href={`#/${activeModule.id}/${activeModule.pages[0]?.id}`}>Open {activeModule.pages[0]?.title} →</a></p></section>}
      {activeModule && !route.page && <section className="panel"><h2>{activeModule.label}</h2><p className="muted">Choose a page above.</p></section>}
      {!activeModule && route.module !== 'dashboard' && route.module !== 'search' && <section className="panel"><h2>Page not found</h2><p className="muted">Unknown module “{route.module}”. <a href="#/dashboard">Go to overview →</a></p></section>}
    </main>
  </div>);
}

function ForcePasswordChange({ onChanged }: { onChanged: () => void }) {
  const [current, setCurrent] = useState(''); const [next, setNext] = useState(''); const [confirm, setConfirm] = useState('');
  const [busy, setBusy] = useState(false); const [error, setError] = useState('');
  const session = loadSession()!;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setError('');
    if (next !== confirm) { setError('New password and confirmation do not match'); return; }
    setBusy(true);
    try {
      await api('/auth/change-password', { method: 'POST', body: JSON.stringify({ company_id: session.companyId, username: session.username, current_password: current, new_password: next }) });
      const s = loadSession(); if (s) saveSession({ ...s, mustChangePassword: false });
      onChanged();
    } catch (err) { setError(err instanceof Error ? err.message : 'Password change failed'); } finally { setBusy(false); }
  };
  return (<div className="loginWrap"><form className="loginCard" onSubmit={submit}><p className="eyebrow">SECURITY</p><h2>Set your password</h2><p>You are required to set a new password before continuing.</p>{error && <ErrorNote e={error} />}
    <Field label="Current password" type="password" value={current} onChange={setCurrent} required />
    <Field label="New password" type="password" value={next} onChange={setNext} required placeholder="12+ characters, mixed case, symbol" />
    <Field label="Confirm new password" type="password" value={confirm} onChange={setConfirm} required />
    <button className="primary full" disabled={busy}>{busy ? 'Saving…' : 'Save password'}</button></form></div>);
}

function Login({ onLogin }: { onLogin: () => void }) {
  const [companyId, setCompanyId] = useState('1'); const [username, setUsername] = useState(''); const [password, setPassword] = useState(''); const [mfa, setMfa] = useState('');
  const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setError('');
    try {
      const res = await api<{ access_token: string; refresh_token: string; permissions: string[]; expires_in: number; must_change_password?: boolean }>('/auth/login', { method: 'POST', body: JSON.stringify({ company_id: Number(companyId), username, password, ...(mfa ? { mfa_code: mfa } : {}) }) }, false);
      saveSession({ token: res.access_token, refresh: res.refresh_token, companyId: Number(companyId), username, permissions: res.permissions, expiresAt: Date.now() + res.expires_in * 1000, mustChangePassword: !!res.must_change_password });
      onLogin();
    } catch (err) { setError(err instanceof Error ? err.message : 'Sign-in failed'); } finally { setBusy(false); }
  };
  return (<div className="loginWrap"><div className="loginArt"><p className="eyebrow">PEAOPS ERP</p><h1>Run your whole<br/>business from one<br/><em>clean cockpit.</em></h1><p>Finance • Sales • Procurement • Inventory • Projects • Manufacturing — on your own Linux server, Apache-2.0.</p><ul><li>✓ Multi-company, RBAC, maker-checker approvals</li><li>✓ Postgres, Docker, SSO-ready, audit trail</li><li>✓ 260+ automated tests, CI-gated</li></ul></div>
    <form className="loginCard" onSubmit={submit}><p className="eyebrow">SIGN IN</p><h2>Welcome back</h2>{error && <ErrorNote e={error} />}
      <Field label="Company ID" value={companyId} onChange={setCompanyId} required type="number" />
      <Field label="Username" value={username} onChange={setUsername} required placeholder="admin" />
      <Field label="Password" value={password} onChange={setPassword} required type="password" placeholder="••••••••••••" />
      <Field label="MFA code (optional)" value={mfa} onChange={setMfa} placeholder="000000" />
      <button className="primary full" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      <button type="button" className="ghost full" onClick={() => { window.location.href = `${API_ROOT}/auth/sso/login`; }}>Sign in with SSO</button>
      {import.meta.env.DEV && <small className="foot">Local demo: company <b>1</b>, user <b>admin</b>, password <b>Admin@123456</b></small>}
    </form></div>);
}

if ('serviceWorker' in navigator && import.meta.env.PROD) {
  navigator.serviceWorker.register('/sw.js').catch(() => { /* offline support is optional */ });
}

createRoot(document.getElementById('root')!).render(<App />);
