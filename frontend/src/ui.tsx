import React from 'react';
import { money } from './api';

/** Money-ish columns render as currency; booleans as Yes/No; everything else short(). */
export const fmtCell = (k: string, v: unknown): string => {
  if (typeof v === 'boolean') return v ? 'Yes' : 'No';
  const n = typeof v === 'number' ? v : typeof v === 'string' && /^-?\d+(\.\d+)?$/.test(v.trim()) ? Number(v) : NaN;
  if (!Number.isNaN(n) && k !== 'value' && /amount|price|total|balance|budget|cost|value/i.test(k)) return money(n);
  return short(v);
};

export const short = (v: unknown): string => {
  if (v === null || v === undefined) return '';
  if (typeof v === 'object') { const s = JSON.stringify(v); return s.length > 80 ? `${s.slice(0, 80)}…` : s; }
  return String(v);
};

export function EmptyState({ title, help }: { title: string; help?: string }) {
  return (
    <div className="emptyState">
      <h3>{title}</h3>
      <p className="muted">{help ?? 'No records yet. Use Refresh, or create the first record if this list is empty on a new company.'}</p>
    </div>
  );
}

export const humanKey = (k: string): string =>
  k.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase()).replace(/\bId\b/g, 'ID');

export function DataTable({ rows, loading, empty = 'No rows', onRowClick, selectedId }: { rows: Array<Record<string, unknown>> | null; loading: boolean; empty?: string; onRowClick?: (row: Record<string, unknown>) => void; selectedId?: string }) {
  // Hooks must be called unconditionally: React requires a stable hook order
  // across renders (rows starts as null and becomes an array when data loads).
  const [filter, setFilter] = React.useState('');
  const [sortKey, setSortKey] = React.useState<string | null>(null);
  const [sortDir, setSortDir] = React.useState<'asc' | 'desc'>('asc');
  const [page, setPage] = React.useState(0);
  const keys = React.useMemo(() => {
    if (!rows || !rows.length) return [];
    const seen: string[] = []; const set = new Set<string>();
    for (const r of rows) for (const k of Object.keys(r)) if (!set.has(k)) { set.add(k); seen.push(k); }
    return seen.slice(0, 24);
  }, [rows]);
  const visible = React.useMemo(() => {
    if (!rows) return [];
    let out = rows.filter(r => Object.values(r).some(v => String(v ?? '').toLowerCase().includes(filter.toLowerCase())));
    if (sortKey) out = [...out].sort((a, b) => {
      const av = a[sortKey], bv = b[sortKey];
      const cmp = String(av ?? '').localeCompare(String(bv ?? ''), undefined, { numeric: true });
      return sortDir === 'asc' ? cmp : -cmp;
    });
    return out;
  }, [rows, filter, sortKey, sortDir]);
  const pageSize = 100;
  const pages = Math.max(1, Math.ceil(visible.length / pageSize));
  const current = Math.min(page, pages - 1);
  const shown = visible.slice(current * pageSize, (current + 1) * pageSize);
  React.useEffect(() => { setPage(0); }, [rows, filter]);
  React.useEffect(() => { setPage(0); }, [sortKey, sortDir]);

  if (loading) return <div aria-busy="true" className="skeletonRows"><p className="muted">Loading…</p>{[0, 1, 2, 3].map(i => <div key={i} className="skeletonRow" />)}</div>;
  if (!rows) return null;
  if (rows.length === 0) return <EmptyState title={empty} />;
  return (
    <div className="tableWrap">
      <div className="tableTools">
        <input aria-label="Filter rows" placeholder="Filter rows…" value={filter} onChange={e => setFilter(e.target.value)} />
        {sortKey && <button className="ghost small" onClick={() => { setSortKey(null); setSortDir('asc'); }}>Clear sort ({sortKey})</button>}
        <span className="muted">{visible.length} row{visible.length === 1 ? '' : 's'}</span>
        {pages > 1 && <span className="pager"><button className="ghost small" disabled={current === 0} onClick={() => setPage(p => p - 1)}>‹</button> {current + 1}/{pages} <button className="ghost small" disabled={current >= pages - 1} onClick={() => setPage(p => p + 1)}>›</button></span>}
      </div>
      <table className="table">
        <thead><tr>{keys.map(k => <th key={k} scope="col" aria-sort={sortKey === k ? (sortDir === 'asc' ? 'ascending' : 'descending') : undefined}><button className="thSort" onClick={() => { if (sortKey === k) setSortDir(d => d === 'asc' ? 'desc' : 'asc'); else { setSortKey(k); setSortDir('asc'); } }}>{humanKey(k)}{sortKey === k ? sortDir === 'asc' ? ' ▲' : ' ▼' : ' ↕'}</button></th>)}</tr></thead>
        <tbody>{shown.map((r, i) => { const sel = selectedId !== undefined && r.id !== undefined && String(r.id) === selectedId; return <tr key={i} className={`${onRowClick ? 'clickable' : ''}${sel ? ' selectedRow' : ''}`} aria-selected={sel || undefined} tabIndex={onRowClick ? 0 : undefined} onClick={() => onRowClick?.(r)} onKeyDown={e => { if (onRowClick && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onRowClick(r); } }}>{keys.map(k => <td key={k}>{/status|outcome/i.test(k) ? <Pill v={r[k]} /> : fmtCell(k, r[k])}</td>)}</tr>; })}</tbody>
      </table>
    </div>
  );
}

export const tone = (v: unknown) => {
  const s = String(v ?? '').toLowerCase();
  if (/(posted|approved|completed|paid|ready|healthy|resolved|success|live|open|sent)/.test(s)) return 'ok';
  if (/(draft|pending|processing|new|planning)/.test(s)) return 'info';
  if (/(partial|warning|medium)/.test(s)) return 'warn';
  if (/(void|blocked|denied|error|failed|locked)/.test(s)) return 'danger';
  return '';
};

export const Pill = ({ v }: { v: unknown }) => <span className={`pill ${tone(v)}`}>{short(v)}</span>;

export const Field = ({ label, value, onChange, placeholder, required, type, min, max, step }: { label: string; value: string; onChange: (v: string) => void; placeholder?: string; required?: boolean; type?: string; min?: number; max?: number; step?: string }) => (
  <label className="field"><span>{label}{required && <span className="req" aria-hidden="true"> *</span>}</span><input type={type ?? 'text'} required={required} aria-required={required || undefined} value={value} placeholder={placeholder} min={min} max={max} step={step} onChange={e => onChange(e.target.value)} /></label>
);

export const Select = ({ label, value, onChange, options, required }: { label: string; value: string; onChange: (v: string) => void; options: Array<[string, string]>; required?: boolean }) => (
  <label className="field"><span>{label}{required && <span className="req" aria-hidden="true"> *</span>}</span><select value={value} required={required} aria-required={required || undefined} onChange={e => onChange(e.target.value)}>{options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
);

export const ErrorNote = ({ e }: { e: string }) => (e ? <div className="error" role="alert">{e}</div> : null);

export const Toast = ({ msg }: { msg: string }) => (msg ? <div className="success" role="status">{msg}</div> : null);
