/* React dashboard without a build step: used when Vite is unavailable locally. */
const e = React.createElement;
const { useEffect, useState } = React;

function Metric({ label, value }) {
  return e('div', { className: 'metric' }, e('dt', null, label), e('dd', null, value));
}

function StockCard({ stock, index }) {
  return e('article', { className: 'card' },
    e('div', { className: 'rank' }, `#${index + 1}`),
    e('h2', null, stock.symbol),
    e('div', { className: 'probability' }, `${stock.probability_of_positive_1pct_move}%`),
    e('p', { className: 'muted' }, 'Estimated probability of a positive ≥1% next-session move'),
    e('dl', null,
      e(Metric, { label: '20D volatility', value: `${stock.features.twenty_day_volatility_pct}%` }),
      e(Metric, { label: 'Relative volume', value: `${stock.features.relative_volume}×` }),
      e(Metric, { label: 'Mock news count', value: stock.features.news_count }),
      e(Metric, { label: 'News sentiment', value: stock.features.news_sentiment })
    ),
    e('p', { className: 'why' }, e('strong', null, 'Why: '), `${stock.reasons.join('; ')}.`)
  );
}

function App() {
  const [rankings, setRankings] = useState([]);
  const [symbols, setSymbols] = useState('RELIANCE, INFY, HDFCBANK, TCS, SBIN');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  async function api(path, options) {
    const response = await fetch(`/api${path}`, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Request failed');
    return data;
  }
  async function loadDefault() {
    setLoading(true); setError(''); setMessage('');
    try { const data = await api('/rankings?limit=10'); setRankings(data.rankings); }
    catch (err) { setError(`Unable to load model rankings: ${err.message}`); }
    finally { setLoading(false); }
  }
  async function rankCustom(event) {
    event.preventDefault();
    const list = symbols.split(',').map(value => value.trim()).filter(Boolean);
    if (!list.length || list.length > 10) { setError('Enter between 1 and 10 comma-separated symbols.'); return; }
    setLoading(true); setError(''); setMessage('');
    try {
      const data = await api('/rankings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ symbols: list }) });
      setRankings(data.rankings);
    } catch (err) { setError(err.message); }
    finally { setLoading(false); }
  }
  async function retrain() {
    setLoading(true); setError('');
    try {
      const data = await api('/train', { method: 'POST' });
      setMessage(`${data.message} ${data.training_rows} mock records used.`);
      await loadDefault();
    } catch (err) { setError(err.message); setLoading(false); }
  }
  useEffect(() => { loadDefault(); }, []);

  return e('main', null,
    e('header', null, e('p', { className: 'eyebrow' }, 'Local research dashboard · mock data'), e('h1', null, 'Nifty Volatility Research Lab'), e('p', { className: 'subtitle' }, 'Ranks stocks by the model’s estimate of a next-session move of at least 1% in either direction.')),
    e('section', { className: 'warning' }, 'Only positive-news and positive-momentum mock candidates are shown. This is not a buy recommendation or a promise of 1% daily returns.'),
    e('section', { className: 'controls' },
      e('button', { onClick: loadDefault, disabled: loading }, 'Use mock Nifty universe'),
      e('button', { className: 'secondary', onClick: retrain, disabled: loading }, 'Retrain mock model'),
      e('form', { onSubmit: rankCustom }, e('label', { htmlFor: 'symbols' }, 'Your universe — up to 10 symbols'), e('div', { className: 'input-row' }, e('input', { id: 'symbols', value: symbols, onChange: event => setSymbols(event.target.value), placeholder: 'RELIANCE, INFY, SBIN' }), e('button', { disabled: loading }, 'Rank list')))
    ),
    error && e('p', { className: 'error' }, error), message && e('p', { className: 'success' }, message),
    loading ? e('p', { className: 'loading' }, 'Loading model results…') : rankings.length ? e('section', { className: 'cards' }, rankings.map((stock, index) => e(StockCard, { stock, index, key: stock.symbol }))) : e('p', { className: 'loading' }, 'No submitted stocks met the positive-news and positive-momentum screen today.')
  );
}

ReactDOM.createRoot(document.getElementById('root')).render(e(App));
