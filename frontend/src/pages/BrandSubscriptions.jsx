import { useEffect, useState } from 'react';
import { useAuth } from '../AuthContext';
import OfferCard from '../components/OfferCard';
import {
  createKeywordAlert,
  deleteBrandSubscription,
  deleteKeywordAlert,
  formatErrors,
  getBrandSubscriptions,
  getBrands,
  getKeywordAlertOffers,
  getKeywordAlerts,
  resumeNotifications,
  saveBrandSubscription,
  snoozeNotifications,
} from '../api';

const SNOOZE_OPTIONS = [
  { minutes: 60, label: '1 oră' },
  { minutes: 240, label: '4 ore' },
  { minutes: 480, label: '8 ore (program de lucru / somn)' },
  { minutes: 720, label: '12 ore' },
  { minutes: 1440, label: '24 de ore' },
];
const LONG_SNOOZE_OPTIONS = [
  { minutes: 2880, label: '2 zile' },
  { minutes: 10080, label: '7 zile' },
  { minutes: 20160, label: '14 zile' },
  { minutes: 30240, label: '21 de zile' },
  { minutes: 43200, label: '30 de zile' },
];

function formatSnoozeUntil(value) {
  return new Intl.DateTimeFormat('ro-RO', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(value));
}

export default function BrandSubscriptions() {
  const { token, user, setUser } = useAuth();
  const [brands, setBrands] = useState([]);
  const [subscriptions, setSubscriptions] = useState([]);
  const [keywordAlerts, setKeywordAlerts] = useState([]);
  const [keywordOffers, setKeywordOffers] = useState([]);
  const [keywordInput, setKeywordInput] = useState('');
  const [keywordBrandId, setKeywordBrandId] = useState('');
  const [selectedBrandId, setSelectedBrandId] = useState('');
  const [selectedCategoryIds, setSelectedCategoryIds] = useState([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [keywordSaving, setKeywordSaving] = useState(false);
  const [snoozeBusy, setSnoozeBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const pausedUntil = user?.notifications_paused_until;
  const isPaused = Boolean(pausedUntil) && new Date(pausedUntil) > new Date();

  useEffect(() => {
    Promise.all([
      getBrands(token),
      getBrandSubscriptions(token),
      getKeywordAlerts(token),
      getKeywordAlertOffers(token),
    ])
      .then(([brandList, subscriptionList, alertList, matchedOfferList]) => {
        setBrands(brandList);
        setSubscriptions(subscriptionList);
        setKeywordAlerts(alertList);
        setKeywordOffers(matchedOfferList);
        if (brandList.length > 0) {
          setSelectedBrandId(String(brandList[0].id));
          const currentSubscription = subscriptionList.find(
            (subscription) => subscription.brand.id === brandList[0].id,
          );
          setSelectedCategoryIds(
            currentSubscription?.categories.map((category) => category.id) ?? [],
          );
        }
      })
      .catch((requestError) => setError(formatErrors(requestError)))
      .finally(() => setLoading(false));
  }, [token]);

  const selectedBrand = brands.find((brand) => String(brand.id) === selectedBrandId);
  const currentSubscription = subscriptions.find(
    (subscription) => subscription.brand.id === Number(selectedBrandId),
  );

  function chooseBrand(event) {
    const brandId = event.target.value;
    setSelectedBrandId(brandId);
    const subscription = subscriptions.find(
      (item) => item.brand.id === Number(brandId),
    );
    setSelectedCategoryIds(subscription?.categories.map((category) => category.id) ?? []);
    setMessage('');
    setError('');
  }

  function toggleCategory(categoryId) {
    setSelectedCategoryIds((current) => (
      current.includes(categoryId)
        ? current.filter((id) => id !== categoryId)
        : [...current, categoryId]
    ));
  }

  async function submitSubscription(event) {
    event.preventDefault();
    setSaving(true);
    setError('');
    setMessage('');
    try {
      const savedSubscription = await saveBrandSubscription({
        brand_id: Number(selectedBrandId),
        category_ids: selectedCategoryIds,
      }, token);
      setSubscriptions((current) => [
        ...current.filter((item) => item.id !== savedSubscription.id),
        savedSubscription,
      ]);
      setMessage('Abonamentul a fost salvat.');
    } catch (requestError) {
      setError(formatErrors(requestError));
    } finally {
      setSaving(false);
    }
  }

  async function unsubscribe(brandId) {
    setError('');
    setMessage('');
    try {
      await deleteBrandSubscription(brandId, token);
      setSubscriptions((current) => current.filter((item) => item.brand.id !== brandId));
      if (Number(selectedBrandId) === brandId) {
        setSelectedCategoryIds([]);
      }
      setMessage('Te-ai dezabonat de la brand.');
    } catch (requestError) {
      setError(formatErrors(requestError));
    }
  }

  async function handleAddKeyword(event) {
    event.preventDefault();
    if (!keywordInput.trim()) return;
    setKeywordSaving(true);
    setError('');
    setMessage('');
    try {
      const created = await createKeywordAlert(
        {
          keyword: keywordInput.trim(),
          brand_id: keywordBrandId ? Number(keywordBrandId) : null,
        },
        token,
      );
      const updatedOffers = await getKeywordAlertOffers(token);
      setKeywordAlerts((current) => [...current, created]);
      setKeywordOffers(updatedOffers);
      setKeywordInput('');
      setMessage(`Alerta pentru cuvântul cheie „${created.keyword}” a fost adăugată.`);
    } catch (requestError) {
      setError(formatErrors(requestError));
    } finally {
      setKeywordSaving(false);
    }
  }

  async function handleRemoveKeyword(alertItem) {
    setError('');
    setMessage('');
    try {
      await deleteKeywordAlert(alertItem.id, token);
      const updatedOffers = await getKeywordAlertOffers(token);
      setKeywordAlerts((current) => current.filter((item) => item.id !== alertItem.id));
      setKeywordOffers(updatedOffers);
      setMessage(`Alerta pentru „${alertItem.keyword}” a fost ștearsă.`);
    } catch (requestError) {
      setError(formatErrors(requestError));
    }
  }

  async function handleSnooze(minutes) {
    setSnoozeBusy(true);
    setError('');
    setMessage('');
    try {
      const updatedUser = await snoozeNotifications(minutes, token);
      setUser(updatedUser);
      setMessage(
        `Notificările au fost puse pe pauză până la ${formatSnoozeUntil(updatedUser.notifications_paused_until)}.`,
      );
    } catch (requestError) {
      setError(formatErrors(requestError));
    } finally {
      setSnoozeBusy(false);
    }
  }

  async function handleResume() {
    setSnoozeBusy(true);
    setError('');
    setMessage('');
    try {
      const updatedUser = await resumeNotifications(token);
      setUser(updatedUser);
      setMessage('Notificările au fost reactivate.');
    } catch (requestError) {
      setError(formatErrors(requestError));
    } finally {
      setSnoozeBusy(false);
    }
  }

  return (
    <main className="offers-page">
      <header className="offers-heading">
        <div>
          <p className="offers-eyebrow">ABONAMENTE</p>
          <h1>Abonamente la branduri</h1>
          <p>Alege brandurile, categoriile și cuvintele cheie pentru care vrei să primești alerte.</p>
        </div>
      </header>

      {error && <p className="notice error" role="alert">{error}</p>}
      {message && <p className="notice success" role="status">{message}</p>}

      <section className="sub-panel snooze-panel" aria-labelledby="snooze-title">
        <div className="snooze-header">
          <div>
            <h2 id="snooze-title">
              Pauză notificări
              <span className={`snooze-badge${isPaused ? ' paused' : ' active'}`}>
                {isPaused ? 'În pauză' : 'Active'}
              </span>
            </h2>
            <p className="snooze-description">
              {isPaused
                ? `Nu vei primi alerte pe e-mail până la ${formatSnoozeUntil(pausedUntil)}.`
                : 'Pune notificările pe pauză în timpul orelor de lucru sau când dormi.'}
            </p>
          </div>
          {isPaused && (
            <button
              type="button"
              className="primary-button"
              disabled={snoozeBusy}
              onClick={handleResume}
            >
              Reactivează notificările
            </button>
          )}
        </div>
        <div className="choice-chips">
          {SNOOZE_OPTIONS.map((option) => (
            <button
              key={option.minutes}
              type="button"
              className="choice-chip snooze-chip"
              disabled={snoozeBusy}
              onClick={() => handleSnooze(option.minutes)}
            >
              Pauză {option.label}
            </button>
          ))}
          <select
            className="snooze-select"
            aria-label="Pauză mai lungă"
            value=""
            disabled={snoozeBusy}
            onChange={(event) => {
              if (event.target.value) handleSnooze(Number(event.target.value));
            }}
          >
            <option value="">Pauză mai lungă...</option>
            {LONG_SNOOZE_OPTIONS.map((option) => (
              <option key={option.minutes} value={option.minutes}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </section>

      {loading ? (
        <div className="sub-layout" role="status" aria-label="Se încarcă brandurile">
          <div className="panel-skeleton" aria-hidden="true" />
          <div className="panel-skeleton" aria-hidden="true" />
        </div>
      ) : (
        <>
          <div className="sub-layout">
            <section className="sub-panel" aria-labelledby="sub-form-title">
              <h2 id="sub-form-title">
                {currentSubscription ? 'Preferințele tale' : 'Abonează-te la un brand'}
              </h2>
              {brands.length === 0 ? (
                <p className="sub-empty">Nu există momentan branduri disponibile.</p>
              ) : (
                <form className="sub-form" onSubmit={submitSubscription}>
                  <div>
                    <label className="field-label" htmlFor="brand-select">Brand</label>
                    <select
                      id="brand-select"
                      className="select-field"
                      value={selectedBrandId}
                      onChange={chooseBrand}
                    >
                      {brands.map((brand) => (
                        <option key={brand.id} value={brand.id}>{brand.name}</option>
                      ))}
                    </select>
                  </div>

                  <fieldset className="sub-categories">
                    <legend className="field-label">Categorii</legend>
                    {!selectedBrand?.categories.length ? (
                      <p className="sub-hint">
                        Acest brand nu are categorii configurate. Abonamentul va include toate ofertele.
                      </p>
                    ) : (
                      <>
                        <div className="choice-chips">
                          {selectedBrand.categories.map((category) => {
                            const checked = selectedCategoryIds.includes(category.id);
                            return (
                              <label
                                className={`choice-chip${checked ? ' selected' : ''}`}
                                key={category.id}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={() => toggleCategory(category.id)}
                                />
                                {category.name}
                              </label>
                            );
                          })}
                        </div>
                        <p className="sub-hint">
                          {selectedCategoryIds.length === 0
                            ? 'Nicio categorie aleasă: vei primi toate ofertele brandului.'
                            : `${selectedCategoryIds.length} ${selectedCategoryIds.length === 1 ? 'categorie aleasă' : 'categorii alese'}.`}
                        </p>
                      </>
                    )}
                  </fieldset>

                  <button className="primary-button" type="submit" disabled={saving}>
                    {saving
                      ? 'Se salvează...'
                      : currentSubscription
                        ? 'Salvează preferințele'
                        : 'Abonează-te'}
                  </button>
                </form>
              )}
            </section>

            <section className="sub-panel" aria-labelledby="sub-list-title">
              <h2 id="sub-list-title">
                Abonamentele mele
                {subscriptions.length > 0 && (
                  <span className="sub-count">{subscriptions.length}</span>
                )}
              </h2>
              {subscriptions.length === 0 ? (
                <p className="sub-empty">Nu ești abonat la niciun brand.</p>
              ) : (
                <ul className="sub-list">
                  {subscriptions.map((subscription) => (
                    <li className="sub-row" key={subscription.id}>
                      <span className="brand-avatar" aria-hidden="true">
                        {subscription.brand.name[0]?.toUpperCase()}
                      </span>
                      <div className="sub-row-info">
                        <strong>{subscription.brand.name}</strong>
                        <span>
                          {subscription.categories.length
                            ? subscription.categories.map((category) => category.name).join(', ')
                            : 'Toate categoriile'}
                        </span>
                      </div>
                      <button
                        className="ghost-danger"
                        type="button"
                        onClick={() => unsubscribe(subscription.brand.id)}
                      >
                        Dezabonează-te
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          <section className="sub-panel keyword-panel" aria-labelledby="keyword-alerts-title">
            <h2 id="keyword-alerts-title">
              Alerte pe cuvinte cheie
              {keywordAlerts.length > 0 && (
                <span className="sub-count">{keywordAlerts.length}</span>
              )}
            </h2>
            <p className="snooze-description">
              Primești alertă imediat când un magazin postează o ofertă reală despre un produs pe care vrei să-l cumperi. Mențiunile non-promoționale sunt filtrate automat.
            </p>

            <form className="keyword-form" onSubmit={handleAddKeyword}>
              <input
                className="select-field"
                type="text"
                placeholder="Ex: Crispy, CeraVe, Terrex, IMAX..."
                aria-label="Cuvânt cheie"
                value={keywordInput}
                onChange={(event) => setKeywordInput(event.target.value)}
                required
              />
              <select
                className="select-field"
                aria-label="Filtrează după brand"
                value={keywordBrandId}
                onChange={(event) => setKeywordBrandId(event.target.value)}
              >
                <option value="">Toate brandurile</option>
                {brands.map((brand) => (
                  <option key={brand.id} value={brand.id}>{brand.name}</option>
                ))}
              </select>
              <button className="primary-button" type="submit" disabled={keywordSaving}>
                {keywordSaving ? 'Se adaugă...' : 'Adaugă alertă'}
              </button>
            </form>

            {keywordAlerts.length === 0 ? (
              <p className="sub-empty">Nu ai setat încă niciun cuvânt cheie.</p>
            ) : (
              <ul className="sub-list">
                {keywordAlerts.map((alertItem) => (
                  <li className="sub-row" key={alertItem.id}>
                    <div className="sub-row-info">
                      <strong>{alertItem.keyword}</strong>
                      <span>
                        {alertItem.brand_name || 'Toate brandurile'}
                        {' · '}
                        {alertItem.matching_offers_count}{' '}
                        {alertItem.matching_offers_count === 1 ? 'ofertă activă' : 'oferte active'}
                      </span>
                    </div>
                    <button
                      className="ghost-danger"
                      type="button"
                      onClick={() => handleRemoveKeyword(alertItem)}
                    >
                      Șterge
                    </button>
                  </li>
                ))}
              </ul>
            )}

            {keywordOffers.length > 0 && (
              <div className="keyword-matches">
                <h3 className="keyword-matches-title">
                  Oferte active găsite pentru cuvintele tale cheie ({keywordOffers.length})
                </h3>
                <div className="offers-grid">
                  {keywordOffers.map((offer) => (
                    <OfferCard offer={offer} key={offer.id} />
                  ))}
                </div>
              </div>
            )}
          </section>
        </>
      )}
    </main>
  );
}