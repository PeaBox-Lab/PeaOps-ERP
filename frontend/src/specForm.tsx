import React, { useEffect, useState } from 'react';
import { api, type Row } from './api';
import { ErrorNote, Field, Select, Toast } from './ui';

const CID = () => {
  try { return (JSON.parse(localStorage.getItem('peaops.session.v1') ?? '{}') as { companyId?: number }).companyId ?? 1; } catch { return 1; }
};
const resolveSource = (src: string | (() => string)) => typeof src === 'function' ? src() : src;
const today = () => new Date().toISOString().slice(0, 10);

export type FieldSpec = {
  key: string; label: string;
  type?: 'text' | 'number' | 'date' | 'select' | 'textarea' | 'checkbox' | 'password';
  required?: boolean; def?: string; placeholder?: string;
  options?: Array<[string, string]>;
  optionsFrom?: { path: string | (() => string); value: string; label: string; filterKey?: string; filterValue?: string };
  asNumber?: boolean; min?: number; max?: number; step?: string;
  /** Sparse-edit forms: an unticked checkbox means "leave unchanged" (skipped on submit). */
  optional?: boolean;
};
export type LineSpec = { key: string; label: string; type?: 'text' | 'number' | 'select'; required?: boolean; def?: string; placeholder?: string; optionsFrom?: { path: string | (() => string); value: string; label: string; filterKey?: string; filterValue?: string }; asNumber?: boolean };
export type FormSpec = {
  title: string;
  fields: FieldSpec[];
  lines?: { key: string; label: string; addLabel?: string; minRows?: number; columns: LineSpec[] };
  transform?: (payload: Record<string, unknown>) => Record<string, unknown>;
  /** Some backend endpoints take query parameters instead of a JSON body. */
  query?: boolean;
  method?: 'POST' | 'PUT' | 'PATCH';
};

const num = (v: string) => Number(v || 0);

function useRemoteOptions(fields: FieldSpec[]) {
  const [cache, setCache] = useState<Record<string, Array<[string, string]>>>({});
  useEffect(() => {
    const wanted = fields.filter(f => f.optionsFrom);
    if (!wanted.length) return;
    let cancelled = false;
    (async () => {
      const out: Record<string, Array<[string, string]>> = {};
      for (const f of wanted) {
        const spec = f.optionsFrom!;
        try {
          const rows = await api<Array<Record<string, unknown>>>(resolveSource(spec.path));
          let filtered = rows as Array<Record<string, unknown>>;
          if (spec.filterKey) filtered = filtered.filter(r => String(r[spec.filterKey!]).toLowerCase() === String(spec.filterValue).toLowerCase());
          out[f.key] = filtered.map(r => [String(r[spec.value]), String(r[spec.label])] as [string, string]);
        } catch { out[f.key] = []; }
      }
      if (!cancelled) setCache(out);
    })();
    return () => { cancelled = true; };
  }, [fields, CID()]);
  return cache;
}

function useLineRemoteOptions(columns: LineSpec[] | undefined) {
  const [cache, setCache] = useState<Record<string, Array<[string, string]>>>({});
  useEffect(() => {
    const wanted = (columns ?? []).filter(c => c.optionsFrom);
    if (!wanted.length) return;
    let cancelled = false;
    (async () => {
      const out: Record<string, Array<[string, string]>> = {};
      for (const c of wanted) {
        const spec = c.optionsFrom!;
        try {
          const rows = await api<Array<Record<string, unknown>>>(resolveSource(spec.path));
          let filtered = rows as Array<Record<string, unknown>>;
          if (spec.filterKey) filtered = filtered.filter(r => String(r[spec.filterKey!]).toLowerCase() === String(spec.filterValue).toLowerCase());
          out[c.key] = filtered.map(r => [String(r[spec.value]), String(r[spec.label])] as [string, string]);
        } catch { out[c.key] = []; }
      }
      if (!cancelled) setCache(out);
    })();
    return () => { cancelled = true; };
  }, [columns, CID()]);
  return cache;
}

export default function SpecForm({ spec, resolvePath, recordId, initialRecord, initialValues, onDone }: { spec: FormSpec; resolvePath: (recordId: string, values: Record<string, string>) => string; recordId?: boolean; initialRecord?: string; initialValues?: Record<string, unknown>; onDone: (msg: string) => void }) {
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(spec.fields.map(f => {
    const seeded = initialValues?.[f.key];
    if (seeded !== undefined && seeded !== null && seeded !== '') {
      return [f.key, typeof seeded === 'object' ? JSON.stringify(seeded) : String(seeded)];
    }
    return [f.key, f.def ?? (f.type === 'date' ? today() : f.type === 'checkbox' ? 'false' : '')];
  })));
  const [lineRows, setLineRows] = useState<Array<Record<string, string>>>(() => (spec.lines ? Array.from({ length: spec.lines.minRows ?? 1 }, () => Object.fromEntries(spec.lines!.columns.map(c => [c.key, c.def ?? '']))) : []));
  const [record, setRecord] = useState(initialRecord ?? '1');
  const [error, setError] = useState(''); const [msg, setMsg] = useState(''); const [busy, setBusy] = useState(false);
  const remote = useRemoteOptions(spec.fields);
  const lineRemote = useLineRemoteOptions(spec.lines?.columns);
  // Deliberately no auto-selection: the user must choose a customer/item/account
  // explicitly (auto-picking the first row created wrong-customer documents).

  const set = (k: string, v: string) => setValues(s => ({ ...s, [k]: v }));
  const setLine = (i: number, k: string, v: string) => setLineRows(rows => rows.map((r, j) => j === i ? { ...r, [k]: v } : r));
  const addLine = () => setLineRows(rows => [...rows, Object.fromEntries(spec.lines!.columns.map(c => [c.key, c.def ?? '']))]);
  const removeLine = (i: number) => setLineRows(rows => rows.length > (spec.lines?.minRows ?? 1) ? rows.filter((_, j) => j !== i) : rows);

  const submit = async () => {
    setBusy(true); setError(''); setMsg('');
    try {
      const payload: Record<string, unknown> = { company_id: CID() };
      for (const f of spec.fields) {
        const v = values[f.key];
        if (f.type === 'checkbox' && f.optional && v === 'false') continue;
        if (f.required && !v.trim()) throw new Error(`${f.label} is required`);
        if (!v.trim() && !f.required) continue;
        if (f.type === 'number' || f.asNumber) payload[f.key] = num(v);
        else if (f.type === 'checkbox') payload[f.key] = v === 'true';
        else payload[f.key] = v;
      }
      if (spec.lines) {
        for (let i = 0; i < lineRows.length; i++) {
          for (const c of spec.lines.columns) {
            if (c.required && !(lineRows[i][c.key] ?? '').trim()) throw new Error(`Line ${i + 1}: ${c.label} is required`);
          }
        }
        payload[spec.lines.key] = lineRows.map(r => {
          const line: Record<string, unknown> = {};
          for (const c of spec.lines!.columns) {
            if (!Object.prototype.hasOwnProperty.call(r, c.key)) continue;
            const coerce = c.asNumber || c.type === 'number';
            line[c.key] = coerce ? num(r[c.key]) : r[c.key];
          }
          return line;
        });
      }
      if (spec.transform) Object.assign(payload, spec.transform(payload));
      const path = resolvePath(record, values);
      const qs = new URLSearchParams();
      for (const [k, v] of Object.entries(payload)) {
        if (v === null || v === undefined || v === '') continue;
        if (Array.isArray(v) || typeof v === 'object') continue;
        qs.set(k, String(v));
      }
      const init: RequestInit = spec.query
        ? { method: spec.method ?? 'POST' }
        : { method: spec.method ?? 'POST', body: JSON.stringify(payload) };
      const res = await api<Row>(spec.query ? `${path}?${qs.toString()}` : path, init);
      if (res && typeof res === 'object' && typeof (res as Record<string, unknown>).mailto === 'string') {
        const mailto = String((res as Record<string, unknown>).mailto);
        const m = 'SMTP not configured — opening your mail client…'; setMsg(m); onDone(m); window.open(mailto, '_self'); return;
      }
      const m = msgFor(res, path); setMsg(m); onDone(m);
    } catch (e) { setError(e instanceof Error ? e.message : 'Failed'); } finally { setBusy(false); }
  };

  return (
    <form className="panel typedForm" onSubmit={e => { e.preventDefault(); void submit(); }}>
      <h2>{spec.title}</h2>
      {error && <ErrorNote e={error} />}{msg && <Toast msg={msg} />}
      {recordId && <Field label="Record ID" value={record} onChange={setRecord} required />}
      <div className="formGrid">
        {spec.fields.map(f => {
          const opts = f.options ?? remote[f.key];
          if (f.type === 'select' || f.optionsFrom) {
            const choices: Array<[string, string]> = f.optionsFrom
              ? [['', f.placeholder ?? 'Select…'], ...(opts ?? [])]
              : (opts ?? []);
            return <Select key={f.key} label={f.label} value={values[f.key]} onChange={v => set(f.key, v)} options={choices} required={f.required} />;
          }
          if (f.type === 'textarea') return <label key={f.key} className="field wide"><span>{f.label}{f.required && <span className="req" aria-hidden="true"> *</span>}</span><textarea className="jsonArea small" rows={3} required={f.required} aria-required={f.required || undefined} value={values[f.key]} onChange={e => set(f.key, e.target.value)} /></label>;
          if (f.type === 'checkbox') return <label key={f.key} className="checkField"><input type="checkbox" checked={values[f.key] === 'true'} onChange={e => set(f.key, String(e.target.checked))} /><span>{f.label}</span></label>;
          return <Field key={f.key} label={f.label} type={f.type ?? 'text'} value={values[f.key]} onChange={v => set(f.key, v)} required={f.required} placeholder={f.placeholder} min={f.min} max={f.max} step={f.step} />;
        })}
      </div>
      {spec.lines && (
        <>
          <p className="eyebrow" style={{ marginTop: 16 }}>{spec.lines.label}</p>
          <div className="lineTableHead" style={{ gridTemplateColumns: `repeat(${spec.lines.columns.length}, 1fr) 34px` }}>{spec.lines.columns.map(c => <span key={c.key}>{c.label}</span>)}<span /></div>
          {lineRows.map((row, i) => (
            <div className="lineRow" key={i} style={{ gridTemplateColumns: `repeat(${spec.lines!.columns.length}, 1fr) 34px` }}>
              {spec.lines!.columns.map(c => {
                const opts = c.optionsFrom ? lineRemote[c.key] : undefined;
                if (c.optionsFrom) {
                  return (
                    <select key={c.key} aria-label={`${c.label} (line ${i + 1})`} value={row[c.key]} onChange={e => setLine(i, c.key, e.target.value)} required={c.required}>
                      <option value="">Select…</option>
                      {(opts ?? []).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                    </select>
                  );
                }
                return <input key={c.key} aria-label={`${c.label} (line ${i + 1})`} type={c.type === 'number' ? 'number' : 'text'} step="any" required={c.required} placeholder={c.placeholder ?? c.label} value={row[c.key]} onChange={e => setLine(i, c.key, e.target.value)} />;
              })}
              <button type="button" className="textBtn" aria-label={`Remove line ${i + 1}`} disabled={lineRows.length <= (spec.lines?.minRows ?? 1)} onClick={() => removeLine(i)}>✕</button>
            </div>
          ))}
          <button type="button" className="ghost small" onClick={addLine}>+ {spec.lines.addLabel ?? 'Add row'}</button>
        </>
      )}
      <div className="formActions"><button type="submit" className="primary" disabled={busy}>{busy ? 'Saving…' : 'Save'}</button></div>
    </form>
  );
}

function msgFor(res: unknown, path: string): string {
  void path;
  const r = res as Record<string, unknown> | null;
  if (!r) return 'Saved successfully';
  const label = r.number ?? r.reference ?? r.code ?? r.name;
  const id = r.id;
  if (label) return `Saved — ${String(label)}`;
  return id ? `Saved (record ${String(id)})` : 'Saved successfully';
}
