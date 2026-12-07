import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../AuthContext';
import {
  formatErrors,
  getBrandSubscriptions,
  setBrandMinDiscount,
  setMinDiscount,
} from '../api';

const PRESETS = [
  { value: null, label: 'Fără prag' },
  { value: 10, label: '10%' },
  { value: 20, label: '20%' },
  { value: 30, label: '30%' },
  { value: 50, label: '50%' },
];
const BRAND_VALUES = [10, 20, 30, 40, 50, 60, 70];

function brandSelectValue(value) {
  return value == null ? 'default' : String(value);
}

export default function Settings() {
  const { token, user, setUser } = useAuth();
  const [subscriptions, setSubscriptions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [customValue, setCustomValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const threshold = user?.min_discount_percentage ?? null;

  useEffect(() => {
    let active = true;
    getBrandSubscriptions(token)
      .then((list) => {
        if (active) setSubscriptions(list);
      })
      .catch((requestError) => {
        if (active) setLoadError(formatErrors(requestError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token]);

  async function saveThreshold(value) {
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const updated = await setMinDiscount(value, token);
      setUser(updated);
      setCustomValue('');
      setMessage(
        value
          ? `Vei vedea doar ofertele cu reducere de minim ${value}% (și cele fără reducere specificată).`
          : 'Pragul general a fost scos. Vezi toate ofertele.',
      );
    } catch (requestError) {
      setError(formatErrors(requestError));
    } finally {
      setBusy(false);
    }
  }

  function handleCustomSubmit(event) {
    event.preventDefault();
    const value = Number(customValue);
    if (customValue.trim() === '' || !Number.isInteger(value) || value < 0 || value > 100) {
      setError('Introdu un număr întreg între 0 și 100.');
      setMessage('');
      return;
    }
    saveThreshold(value === 0 ? null : value);
  }

  async function saveBrandThreshold(subscription, rawValue) {
    const value = rawValue === 'default' ? null : Number(rawValue);
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const updated = await setBrandMinDiscount(subscription.brand.id, value, token);
      setSubscriptions((current) =>
        current.map((item) => (item.id === updated.id ? updated : item)),
      );
      setMessage(`Pragul pentru ${subscription.brand.name} a fost salvat.`);
    } catch (requestError) {
      setError(formatErrors(requestError));
    } finally {
      setBusy(false);
    }
  }

  const sortedSubscriptions = [...subscriptions].sort((first, second) =>
    first.brand.name.localeCompare(second.brand.name, 'ro'),
  );
  const isPreset = PRESETS.some((preset) => preset.value === threshold);

  return (
    <main className="profile-page">
      <header className="offers-heading">
        <div>
          <p className="offers-eyebrow">SETĂRI</p>
          <h1>Setări</h1>
          <p>Alege ce oferte vrei să vezi în aplicație.</p>
        </div>
      </header>

      <section className="profile-section" aria-labelledby="settings-offers-title">
        <h2 id="settings-offers-title">Oferte</h2>

        <h3 className="settings-subtitle">Reducere minimă</h3>
        <p className="settings-help">
          Ofertele cu reducere mai mică decât pragul sunt ascunse din paginile aplicației.
          Ofertele fără reducere specificată, ofertele salvate la favorite și alertele pe
          cuvinte-cheie rămân mereu vizibile.
        </p>
        <div className="choice-chips" role="group" aria-label="Prag general de reducere">
          {PRESETS.map((preset) => (
            <button
              key={preset.label}
              type="button"
              className={`choice-chip${threshold === preset.value ? ' selected' : ''}`}
              aria-pressed={threshold === preset.value}
              disabled={busy}
              onClick={() => saveThreshold(preset.value)}
            >
              {preset.label}
            </button>
          ))}
          {!isPreset && (
            <span className="choice-chip selected" aria-current="true">{threshold}%</span>
          )}
        </div>
        <form className="settings-custom" onSubmit={handleCustomSubmit}>
          <label htmlFor="custom-threshold">Altă valoare (%)</label>
          <input
            id="custom-threshold"
            type="number"
            min="0"
            max="100"
            step="1"
            inputMode="numeric"
            value={customValue}
            onChange={(event) => setCustomValue(event.target.value)}
            placeholder="ex. 35"
          />
          <button className="profile-cancel" type="submit" disabled={busy}>Salvează</button>
        </form>

        <h3 className="settings-subtitle">Pe brand</h3>
        <p className="settings-help">
          Poți seta un prag diferit pentru fiecare brand urmărit. „Prag general” folosește
          valoarea de mai sus; „Fără prag” arată toate ofertele brandului, chiar dacă ai un
          prag general.
        </p>
        {loadError && <p className="error" role="alert">{loadError}</p>}
        {loading ? (
          <p className="settings-help" role="status">Se încarcă brandurile...</p>
        ) : sortedSubscriptions.length === 0 ? (
          <p className="settings-help">
            Nu urmărești niciun brand. <Link to="/subscriptions">Alege abonamente</Link>
          </p>
        ) : (
          <ul className="settings-brands">
            {sortedSubscriptions.map((subscription) => {
              const value = subscription.min_discount_percentage;
              const customOption =
                value != null && value !== 0 && !BRAND_VALUES.includes(value);
              return (
                <li key={subscription.id}>
                  <label htmlFor={`brand-threshold-${subscription.id}`}>
                    {subscription.brand.name}
                  </label>
                  <select
                    id={`brand-threshold-${subscription.id}`}
                    value={brandSelectValue(value)}
                    disabled={busy}
                    onChange={(event) => saveBrandThreshold(subscription, event.target.value)}
                  >
                    <option value="default">
                      Prag general{threshold ? ` (${threshold}%)` : ''}
                    </option>
                    <option value="0">Fără prag</option>
                    {BRAND_VALUES.map((option) => (
                      <option key={option} value={option}>{`minim ${option}%`}</option>
                    ))}
                    {customOption && <option value={value}>{`minim ${value}%`}</option>}
                  </select>
                </li>
              );
            })}
          </ul>
        )}

        <div className="settings-status" aria-live="polite">
          {message && <p className="settings-message">{message}</p>}
          {error && <p className="error" role="alert">{error}</p>}
        </div>
      </section>
    </main>
  );
}
