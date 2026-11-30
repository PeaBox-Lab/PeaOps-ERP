import React, { useEffect, useState } from 'react';
import { api, loadSession } from './api';

export type Hit = { type: string; id: number; label: string; sub?: string };

const ROUTES: Record<string, string> = {
  invoice: 'finance/invoices',
  sales_order: 'sales/orders',
  purchase_order: 'procurement/purchase-orders',
  sales_quote: 'sales/quotes',
  party: 'sales/parties',
  item: 'inventory/items',
};

export function SearchResults({ query }: { query: string }) {
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const q = (query || '').trim();
    if (q.length < 2) { setHits([]); setError('Enter at least 2 characters.'); return; }
    setError(''); setHits(null);
    const cid = loadSession()?.companyId ?? 1;
    api<{ hits?: Hit[] }>(`/search?company_id=${cid}&q=${encodeURIComponent(q)}&limit=20`)
      .then(d => setHits(d.hits ?? []))
      .catch(e => setError(e instanceof Error ? e.message : 'Search failed'));
  }, [query]);

  if (hits === null && !error) return <p className="muted">Searching…</p>;
  if (error) return <p className="error">{error}</p>;
  if (!hits || hits.length === 0) return <p className="muted">No results for “{query}”.</p>;

  return (<section className="panel"><div className="tableWrap"><table className="table"><thead><tr><th>Type</th><th>Reference</th><th>Detail</th></tr></thead><tbody>{hits.map((h, i) => {
    const path = ROUTES[h.type];
    return <tr key={`${h.type}-${h.id}-${i}`}>{path ? <td><a href={`#/${path}/${h.id}`}><span className="pill ok">{h.type.split('_').join(' ')}</span></a></td> : <td><span className="pill">{h.type}</span></td>}<td>{path ? <a href={`#/${path}/${h.id}`}>{h.label}</a> : h.label}</td><td className="muted">{h.sub ?? ''}</td></tr>;
  })}</tbody></table></div></section>);
}

export function SearchBox({ onSubmit }: { onSubmit: (q: string) => void }) {
  const [q, setQ] = React.useState('');
  const [hint, setHint] = useState('');
  return (
    <form className="searchForm" onSubmit={e => {
      e.preventDefault();
      const v = q.trim();
      if (v.length < 2) { setHint('Type at least 2 characters'); return; }
      setHint(''); onSubmit(v);
    }}>
      <span className="searchIcon">⌕</span>
      <input aria-label="Search" placeholder="Search invoices, orders, parties, items…" value={q} onChange={e => { setQ(e.target.value); setHint(''); }} />
      {hint && <small className="error">{hint}</small>}
    </form>
  );
}
