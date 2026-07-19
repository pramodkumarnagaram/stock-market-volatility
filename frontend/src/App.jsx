import { useEffect, useState } from 'react'

const API_URL = 'http://127.0.0.1:8000/api'

function App() {
  const [rankings, setRankings] = useState([])
  const [symbols, setSymbols] = useState('RELIANCE, INFY, HDFCBANK, TCS, SBIN')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  async function request(url, options) {
    const response = await fetch(`${API_URL}${url}`, options)
    const data = await response.json()
    if (!response.ok) throw new Error(data.detail || 'Request failed')
    return data
  }

  async function loadDefault() {
    setLoading(true); setError(''); setMessage('')
    try {
      const data = await request('/rankings?limit=10')
      setRankings(data.rankings)
    } catch (err) { setError(`Cannot reach the backend: ${err.message}`) }
    finally { setLoading(false) }
  }

  async function submitCustom(event) {
    event.preventDefault()
    const list = symbols.split(',').map(s => s.trim()).filter(Boolean)
    if (list.length === 0 || list.length > 10) {
      setError('Enter between 1 and 10 comma-separated symbols.')
      return
    }
    setLoading(true); setError(''); setMessage('')
    try {
      const data = await request('/rankings', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ symbols: list }),
      })
      setRankings(data.rankings)
    } catch (err) { setError(err.message) }
    finally { setLoading(false) }
  }

  async function retrain() {
    setLoading(true); setError('')
    try {
      const data = await request('/train', { method: 'POST' })
      setMessage(`${data.message} ${data.training_rows} mock records used.`)
      await loadDefault()
    } catch (err) { setError(err.message); setLoading(false) }
  }

  useEffect(() => { loadDefault() }, [])

  return <main>
    <header>
      <p className="eyebrow">Local research dashboard · mock data</p>
      <h1>Nifty Volatility Research Lab</h1>
      <p className="subtitle">Ranks stocks by the model’s estimate of a next-session move of at least 1% in either direction.</p>
    </header>

    <section className="warning">
      This is not a buy recommendation or a promise of 1% daily returns. It has no order-placement feature.
    </section>

    <section className="controls">
      <button onClick={loadDefault} disabled={loading}>Use mock Nifty universe</button>
      <button className="secondary" onClick={retrain} disabled={loading}>Retrain mock model</button>
      <form onSubmit={submitCustom}>
        <label htmlFor="symbols">Your universe — up to 10 symbols</label>
        <div className="input-row">
          <input id="symbols" value={symbols} onChange={e => setSymbols(e.target.value)} placeholder="RELIANCE, INFY, SBIN" />
          <button disabled={loading}>Rank list</button>
        </div>
      </form>
    </section>

    {error && <p className="error">{error}</p>}
    {message && <p className="success">{message}</p>}
    {loading ? <p className="loading">Loading model results…</p> : <section className="cards">
      {rankings.map((stock, index) => <article className="card" key={stock.symbol}>
        <div className="rank">#{index + 1}</div>
        <h2>{stock.symbol}</h2>
        <div className="probability">{stock.probability_of_positive_1pct_move}%</div>
        <p className="muted">Estimated probability of a positive ≥1% next-session move</p>
        <dl>
          <div><dt>20D volatility</dt><dd>{stock.features.twenty_day_volatility_pct}%</dd></div>
          <div><dt>Relative volume</dt><dd>{stock.features.relative_volume}×</dd></div>
          <div><dt>Mock news count</dt><dd>{stock.features.news_count}</dd></div>
          <div><dt>News sentiment</dt><dd>{stock.features.news_sentiment}</dd></div>
        </dl>
        <p className="why"><strong>Why:</strong> {stock.reasons.join('; ')}.</p>
      </article>)}
    </section>}
  </main>
}

export default App
