import { useEffect, useState } from 'react';
import { api, loadSession, saveSession, type Session } from '../api';

type Company = { id: number; code: string; name: string };

export function CompanySwitcher({ onSwitch }: { onSwitch: (s: Session) => void }) {
  const session = loadSession();
  const [companies, setCompanies] = useState<Company[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!session) return;
    api<Company[]>('/me/companies')
      .then(list => { if (!Array.isArray(list)) setError('Could not load companies'); else setCompanies(list); })
      .catch(() => setError('Could not load companies'));
  }, [session?.token]);

  const choose = async (companyId: number) => {
    if (!session || busy || companyId === session.companyId) return;
    setBusy(true); setError('');
    try {
      const data = await api<{ access_token: string; refresh_token: string; expires_in: number; permissions: string[]; company_id: number; must_change_password: boolean }>('/auth/switch-company', {
        method: 'POST',
        body: JSON.stringify({ company_id: companyId }),
      });
      const next: Session = {
        token: data.access_token,
        refresh: data.refresh_token,
        companyId: data.company_id,
        username: session.username,
        permissions: data.permissions,
        expiresAt: Date.now() + data.expires_in * 1000,
        mustChangePassword: !!data.must_change_password,
      };
      saveSession(next);
      onSwitch(next);
    } catch (e) { setError(e instanceof Error ? e.message : 'Switch failed'); } finally { setBusy(false); }
  };

  if (!session || companies.length <= 1) return null;

  return (
    <div className="companySwitcher">
      <label className="eyebrow">Company</label>
      <select aria-label="Switch company" value={session.companyId} onChange={e => choose(Number(e.target.value))} disabled={busy}>
        {companies.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select>
      {error && <p className="error" style={{ marginTop: 6 }}>{error}</p>}
    </div>
  );
}
