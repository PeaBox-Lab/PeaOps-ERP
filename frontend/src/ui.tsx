import React from 'react';

export const short = (v: unknown): string => {
  if (v === null || v === undefined) return '';
  if (typeof v === 'object') { const s = JSON.stringify(v); return s.length > 80 ? `${s.slice(0, 80)}…` : s; }
  return String(v);
};

export function EmptyState({ title, help }: { title: string; help?: string }) {
  return (
    <div className="emptyState">
      <p className="eyebrow">NOTHING</p>
      <h3>{title}</h3>
      <p className="muted">{help ?? 'Switch to the Create tab to add the first record, or refresh if you expected data.'}</p>
    </div>
  );
}

export function DataTable({ rows, loading, empty = 'No rows', onRowClick }: { rows: Array<Record<string, unknown>> | null; loading: boolean; empty?: string; onRowClick?: (row: Record<string, unknown>) => void }) {
  // Hooks must be called unconditionally: React requires a stable hook order
  // across renders (rows starts as null and becomes an array when data loads).
  const [filter, setFilter] = React.useState('');
  const [sortKey, setSortKey] = React.useState<string | null>(null);
  const [sortDir, setSortDir] = React.useState<'asc' | 'desc'>('asc');
  const [page, setPage] = React.useState(0);
  const keys = React.useMemo(() => rows && rows.length ? Object.keys(rows[0]) : [], [rows]);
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

  if (loading) return <p className="muted">Loading…</p>;
  if (!rows) return null;
  if (rows.length === 0) return <EmptyState title={empty} />;
  return (
    <div className="tableWrap">
      <div className="tableTools">
        <input placeholder="Filter rows…" value={filter} onChange={e => setFilter(e.target.value)} />
        {sortKey && <button className="ghost small" onClick={() => { setSortKey(null); setSortDir('asc'); }}>Clear sort ({sortKey})</button>}
        <span className="muted">{visible.length} row{visible.length === 1 ? '' : 's'}</span>
        {pages > 1 && <span className="pager"><button className="ghost small" disabled={current === 0} onClick={() => setPage(p => p - 1)}>‹</button> {current + 1}/{pages} <button className="ghost small" disabled={current >= pages - 1} onClick={() => setPage(p => p + 1)}>›</button></span>}
      </div>
      <table className="table">
        <thead><tr>{keys.map(k => <th key={k}><button className="thSort" onClick={() => { if (sortKey === k) setSortDir(d => d === 'asc' ? 'desc' : 'asc'); else { setSortKey(k); setSortDir('asc'); } }}>{k}{sortKey === k ? sortDir === 'asc' ? ' ▲' : ' ▼' : ' ↕'}</button></th>)}</tr></thead>
        <tbody>{shown.map((r, i) => <tr key={i} className={onRowClick ? 'clickable' : ''} onClick={() => onRowClick?.(r)}>{keys.map(k => <td key={k}>{/status|outcome/i.test(k) ? <Pill v={r[k]} /> : short(r[k])}</td>)}</tr>)}</tbody>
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
  <label className="field"><span>{label}</span><input type={type ?? 'text'} required={required} value={value} placeholder={placeholder} min={min} max={max} step={step} onChange={e => onChange(e.target.value)} /></label>
);

export const Select = ({ label, value, onChange, options }: { label: string; value: string; onChange: (v: string) => void; options: Array<[string, string]> }) => (
  <label className="field"><span>{label}</span><select value={value} onChange={e => onChange(e.target.value)}>{options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
);

export const ErrorNote = ({ e }: { e: string }) => (e ? <div className="error">{e}</div> : null);

export const Toast = ({ msg }: { msg: string }) => (msg ? <div className="success">{msg}</div> : null);
