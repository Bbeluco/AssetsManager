import React, { useEffect, useMemo, useState } from 'react'
import { formatMoneyComplete, formatMoneyDraft, moneyDraftToDecimal } from './money.js'

const API = '/api'
const money = (value) => value == null ? '—' : new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' }).format(Number(value))
const number = (value, digits = 6) => Number(value || 0).toLocaleString('pt-BR', { maximumFractionDigits: digits })
const date = (value) => value ? new Date(value).toLocaleString('pt-BR') : '—'
const calendarDate = (value) => value ? value.slice(0, 10).split('-').reverse().join('/') : '—'

async function call(path, method = 'GET', body) {
  const response = await fetch(API + path, {
    method,
    credentials: 'same-origin',
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const payload = await response.json().catch(() => ({}))
  if (response.status === 401 && path !== '/unlock') window.dispatchEvent(new Event('portfolio-locked'))
  if (!response.ok) throw new Error(payload.error || 'Não foi possível concluir a operação')
  return payload
}

export default function App() {
  const [status, setStatus] = useState(null)
  const [data, setData] = useState(null)
  const [tab, setTab] = useState('ativos')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)

  async function load() {
    const next = await call('/state')
    setData(next)
    return next
  }

  useEffect(() => {
    const onLocked = () => { setData(null); setStatus({ exists: true, unlocked: false, demo: false }) }
    window.addEventListener('portfolio-locked', onLocked)
    call('/status').then(async (next) => {
      setStatus(next)
      if (next.unlocked) await load()
    }).catch((err) => setError(err.message))
    return () => window.removeEventListener('portfolio-locked', onLocked)
  }, [])

  async function run(action, message) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result = await action()
      if (message) setNotice(message)
      return result
    } catch (err) {
      setError(err.message)
      throw err
    } finally {
      setBusy(false)
    }
  }

  async function authenticate(password, setup) {
    await run(async () => {
      await call(setup ? '/setup' : '/unlock', 'POST', { password })
      setStatus({ exists: true, unlocked: true, demo: false })
      await load()
    })
  }

  async function lock() {
    await run(async () => {
      await call('/lock', 'POST', {})
      setData(null)
      setStatus({ exists: status.exists, unlocked: false, demo: false })
    })
  }

  async function startDemo() {
    await run(async () => {
      await call('/demo/start', 'POST', {})
      setData(null)
      setStatus({ exists: status.exists, unlocked: true, demo: true })
      setTab('ativos')
      await load()
    })
  }

  async function endDemo() {
    await run(async () => {
      await call('/demo/end', 'POST', {})
      setData(null)
      setStatus({ exists: status.exists, unlocked: false, demo: false })
      setTab('ativos')
    })
  }

  if (!status) return <main className="center-card"><h1>Minha carteira</h1><p>Carregando…</p>{error && <p className="error">{error}</p>}</main>
  if (!status.unlocked) return <Unlock setup={!status.exists} onSubmit={authenticate} onDemo={startDemo} error={error} busy={busy} />
  if (!data) return <main className="center-card">Carregando carteira…</main>

  return <div className="shell">
    <header className="topbar">
      <div className="brand"><span className="brand-mark">◉</span><span>Minha carteira</span><small>local</small></div>
      <div className="top-actions">
        <span className="encrypted">{status.demo ? '● Demonstração · dados fictícios' : '● SQLite criptografado'}</span>
        {!status.demo && <button className="ghost" onClick={() => startDemo().catch(() => {})} disabled={busy}>Abrir demonstração</button>}
        <button className="ghost" onClick={status.demo ? endDemo : lock} disabled={busy}>{status.demo ? 'Encerrar demonstração' : 'Bloquear'}</button>
      </div>
    </header>
    <div className="layout">
      <aside className="sidebar">
        <div className="side-title">CONTROLE</div>
        {[
          ['ativos', 'Ativos'], ['percentuais', 'Percentuais'], ['aportar', 'Aportar'],
          ['perguntas', 'Perguntas'], ['dividendos', 'Proventos'], ['historico', 'Histórico'],
        ].map(([key, title]) => <button key={key} className={tab === key ? 'side-link active' : 'side-link'} onClick={() => { setTab(key); setError(''); setNotice('') }}>{title}</button>)}
        <div className="side-foot">{status.demo ? <>Dados fictícios<br />Alterações descartadas ao sair</> : <>Apenas neste computador<br />Nenhuma ordem de compra é enviada</>}</div>
      </aside>
      <main className="content">
        <div className="page-head">
          <div><span className="eyebrow">CARTEIRA PESSOAL</span><h1>{({ ativos: 'Ativos', percentuais: 'Percentuais por classe', aportar: 'Novo aporte', perguntas: 'Perguntas', dividendos: 'Proventos brasileiros', historico: 'Histórico' })[tab]}</h1></div>
          <div className="total"><span>Patrimônio calculado</span><strong>{money(data.total)}</strong></div>
        </div>
        {status.demo && <div className="alert demo-banner" role="status">Modo demonstração: carteira e preços fictícios. Você pode testar as telas; tudo será descartado ao encerrar.</div>}
        {error && <div className="alert error" role="alert">{error}</div>}
        {notice && <div className="alert success" role="status">{notice}</div>}
        {data.missing_values.length > 0 && <div className="alert warning">Sem valor informado para: {data.missing_values.join(', ')}. A simulação exige valor para todos os ativos.</div>}
        {tab === 'ativos' && <Assets data={data} setData={setData} run={run} busy={busy} setNotice={setNotice} demo={status.demo} />}
        {tab === 'percentuais' && <Targets data={data} setData={setData} run={run} busy={busy} />}
        <div hidden={tab !== 'aportar'}><Contribute data={data} run={run} busy={busy} /></div>
        {tab === 'perguntas' && <Questions data={data} setData={setData} run={run} busy={busy} />}
        {tab === 'dividendos' && <Dividends data={data} run={run} busy={busy} setNotice={setNotice} demo={status.demo} />}
        {tab === 'historico' && <History data={data} />}
      </main>
    </div>
  </div>
}

function Unlock({ setup, onSubmit, onDemo, error, busy }) {
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [localError, setLocalError] = useState('')
  async function submit(event) {
    event.preventDefault()
    if (setup && password !== confirm) return setLocalError('As senhas não coincidem')
    setLocalError('')
    try { await onSubmit(password, setup) } catch { /* O erro da API aparece acima. */ }
  }
  return <main className="unlock-screen">
    <form className="unlock-card" onSubmit={submit}>
      <div className="lock-icon">◉</div>
      <span className="eyebrow">CARTEIRA LOCAL</span>
      <h1>{setup ? 'Criar carteira' : 'Desbloquear carteira'}</h1>
      <p>{setup ? 'Escolha uma senha. O banco SQLite será criado já criptografado e a senha não será salva.' : 'Digite sua senha para abrir o banco SQLite criptografado.'}</p>
      <label>Senha <input autoFocus type="password" autoComplete={setup ? 'new-password' : 'current-password'} minLength={setup ? 12 : 1} value={password} onChange={e => setPassword(e.target.value)} required /></label>
      {setup && <label>Confirmar senha <input type="password" autoComplete="new-password" value={confirm} onChange={e => setConfirm(e.target.value)} required /></label>}
      {(error || localError) && <div className="alert error">{error || localError}</div>}
      <button className="primary wide" disabled={busy}>{busy ? 'Aguarde…' : setup ? 'Criar banco criptografado' : 'Desbloquear'}</button>
      <button type="button" className="ghost wide" onClick={() => onDemo().catch(() => {})} disabled={busy}>Abrir demonstração com dados fictícios</button>
      {setup && <small>Guarde esta senha. Sem ela, não há como recuperar os dados.</small>}
    </form>
  </main>
}

function Assets({ data, setData, run, busy, setNotice, demo }) {
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('todos')
  const [editing, setEditing] = useState(null)
  const [showImport, setShowImport] = useState(false)
  const [importText, setImportText] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const filtered = useMemo(() => data.assets.filter(asset =>
    (category === 'todos' || asset.category === category) && asset.ticker.toLowerCase().includes(query.toLowerCase().trim())
  ), [data.assets, query, category])
  const names = Object.fromEntries(data.categories.map(item => [item.id, item.name]))

  async function refresh() {
    setRefreshing(true)
    try {
      const result = await run(async () => call('/quotes/refresh', 'POST', {}))
      setData(result.state)
      setNotice(`${result.updated.length} cotação(ões) atualizada(s).${result.errors.length ? ' Falhas: ' + result.errors.join(' • ') : ''}`)
    } catch { /* Erro mostrado no topo. */ }
    finally { setRefreshing(false) }
  }

  async function importRows(event) {
    event.preventDefault()
    try {
      const result = await run(async () => call('/import', 'POST', { text: importText }), 'Posições importadas')
      setData(result)
      setImportText('')
      setShowImport(false)
    } catch { /* Erro mostrado no topo. */ }
  }

  return <>
    <div className="overview-grid">
      {data.categories.filter(item => Number(item.value) > 0 || Number(item.target) > 0).map(item =>
        <div className="mini-card" key={item.id}><span>{item.name}</span><strong>{money(item.value)}</strong><small>{number(item.actual, 2)}% atual · {number(item.target, 2)}% definido</small><div className="track"><i style={{ width: `${Math.min(100, Number(item.actual))}%` }} /></div></div>
      )}
    </div>
    <section className="panel">
      <div className="panel-head"><div><h2>Lista de ativos</h2><p>Notas individuais, quantidades e valores usados no cálculo.</p></div><div className="button-row"><button className="ghost" onClick={() => setShowImport(!showImport)}>Importar tabela</button><button className="ghost" onClick={refresh} disabled={busy || refreshing || demo} title={demo ? 'Cotações fictícias na demonstração' : undefined}>{refreshing ? 'Consultando…' : 'Atualizar cotações'}</button><button className="primary" onClick={() => setEditing('new')}>Adicionar ativo</button></div></div>
      {showImport && <form className="import-box" onSubmit={importRows}>
        <h3>Importar posições atuais</h3>
        <p>Cole a tabela Markdown da lista de ativos que você já copiou ou use linhas separadas por ponto e vírgula: classe;código;quantidade;valor em BRL;nota. Os dados vão para {demo ? 'a carteira temporária da demonstração' : 'o banco criptografado'}. A nota importada vale até você preencher as respostas.</p>
        <code>Ações Nacionais;EXEMPLO3;10;250,00;5</code>
        <textarea rows={6} value={importText} onChange={e => setImportText(e.target.value)} placeholder="Classe;Código;Quantidade;Valor em BRL;Nota" required />
        <button className="primary" disabled={busy}>Importar</button>
      </form>}
      <div className="filters"><input placeholder="Buscar código" value={query} onChange={e => setQuery(e.target.value)} /><select value={category} onChange={e => setCategory(e.target.value)}><option value="todos">Todas as classes</option>{data.categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></div>
      <div className="table-wrap"><table><thead><tr><th>Classe</th><th>Ativo</th><th>Valor atual</th><th>Participação na classe</th><th>Nota</th><th>Quantidade</th><th>Cotação / valor</th><th></th></tr></thead><tbody>
        {filtered.map(asset => {
          const categoryValue = Number(data.categories.find(item => item.id === asset.category)?.value || 0)
          const percentage = categoryValue && asset.value_brl ? 100 * Number(asset.value_brl) / categoryValue : 0
          return <tr key={asset.id}><td><span className="category-pill">{names[asset.category]}</span></td><td><strong>{asset.ticker}</strong></td><td>{money(asset.value_brl)}</td><td>{number(percentage, 2)}%</td><td><span className={asset.score > 0 ? 'score positive' : 'score'}>{asset.score}</span>{asset.score_source === 'informada' && <small className="score-note">importada</small>}</td><td>{number(asset.quantity, 8)}</td><td className="muted-cell">{asset.quote_price ? <><strong>{money(asset.price_brl)}</strong>{asset.quote_currency === 'USD' && <small>US$ {number(asset.quote_price, 4)}</small>}<small>{asset.quote_source} · {asset.quoted_at}</small></> : asset.value_source === 'preço informado' ? <><strong>{money(asset.price_brl)}</strong><small>preço informado</small></> : asset.value_source}</td><td><button className="text-button" onClick={() => setEditing(asset)}>Editar</button></td></tr>
        })}
        {!filtered.length && <tr><td colSpan={8} className="empty">Nenhum ativo nesta seleção.</td></tr>}
      </tbody></table></div>
    </section>
    {editing && <AssetEditor key={editing === 'new' ? 'new' : editing.id} asset={editing === 'new' ? null : editing} data={data} onClose={() => setEditing(null)} onSave={setData} run={run} busy={busy} />}
  </>
}

function AssetEditor({ asset, data, onClose, onSave, run, busy }) {
  const [form, setForm] = useState({
    category: asset?.category || 'acoes_nacionais', ticker: asset?.ticker || '',
    quantity: asset?.quantity || '0', manual_value: asset?.manual_value || '',
    manual_price: asset?.manual_price || '', manual_score: asset?.manual_score ?? '',
  })
  const [answers, setAnswers] = useState(asset?.answers || {})
  const [transaction, setTransaction] = useState({ kind: 'compra', quantity: '', price: '' })
  const group = form.category === 'acoes_nacionais' || form.category === 'acoes_internacionais' ? 'cerrado' : form.category === 'fundos_imobiliarios' ? 'imobiliario' : null
  const questions = data.questions.filter(item => item.group_name === group)
  const answered = questions.filter(q => answers[String(q.id)] !== undefined)
  const positives = answered.filter(q => answers[String(q.id)] === true).length
  const negatives = answered.length - positives
  const complete = questions.length > 0 && answered.length === questions.length
  const score = complete ? positives - negatives : form.manual_score === '' ? null : Number(form.manual_score)
  const currency = ['acoes_internacionais', 'reits', 'renda_fixa_internacional'].includes(form.category) ? 'USD' : 'BRL'

  function set(field, value) { setForm(current => ({ ...current, [field]: value })) }
  async function save(event) {
    event.preventDefault()
    try {
      const result = await run(async () => call(asset ? `/assets/${asset.id}` : '/assets', asset ? 'PUT' : 'POST', { ...form, answers }))
      onSave(result)
      onClose()
    } catch { /* Erro mostrado no topo. */ }
  }
  async function remove() {
    if (!window.confirm(`Remover ${asset.ticker} e seu histórico?`)) return
    try { onSave(await run(async () => call(`/assets/${asset.id}`, 'DELETE'))); onClose() } catch { /* Erro mostrado no topo. */ }
  }
  async function register(event) {
    event.preventDefault()
    try {
      onSave(await run(async () => call('/transactions', 'POST', { asset_id: asset.id, ...transaction })))
      onClose()
    } catch { /* Erro mostrado no topo. */ }
  }

  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}><div className="modal" role="dialog" aria-modal="true" aria-label={asset ? `Editar ${asset.ticker}` : 'Adicionar ativo'}>
    <div className="modal-head"><div><span className="eyebrow">ATIVO</span><h2>{asset ? `Editar ${asset.ticker}` : 'Adicionar ativo'}</h2></div><button className="icon-button" onClick={onClose} aria-label="Fechar">×</button></div>
    <form onSubmit={save}>
      <div className="form-grid"><label>Tipo de investimento<select value={form.category} onChange={e => { set('category', e.target.value); setAnswers({}) }}>{data.categories.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label><label>Código ou nome<input value={form.ticker} onChange={e => set('ticker', e.target.value.toUpperCase())} required /></label><label>Quantidade<input type="number" step="any" min="0" value={form.quantity} onChange={e => set('quantity', e.target.value)} required /></label><label>Valor atual total em BRL <small>saldo manual ou reserva até chegar cotação</small><input type="number" step="any" min="0" value={form.manual_value} onChange={e => set('manual_value', e.target.value)} placeholder="Opcional" /></label><label>Preço por unidade em {currency}<input type="number" step="any" min="0" value={form.manual_price} onChange={e => set('manual_price', e.target.value)} placeholder="Opcional" /></label>{(!group || !complete) && <label>Nota informada <small>{group ? 'provisória até responder tudo' : 'individual deste ativo'}</small><input type="number" min="-13" max="13" value={form.manual_score} onChange={e => set('manual_score', e.target.value)} placeholder="Opcional" /></label>}</div>
      {group && <div className="questionnaire"><div className="questionnaire-head"><h3>{group === 'cerrado' ? 'Diagrama do cerrado' : 'Investimentos imobiliários'}</h3><div className="score-boxes"><span>Sim <strong>{positives}</strong></span><span>Não <strong>{negatives}</strong></span><span>Nota <strong>{score ?? '—'}</strong></span></div></div><p>Cada “sim” soma 1 ponto e cada “não” subtrai 1 ponto. A nota é deste ativo.</p>{questions.map(q => <div className="question-line" key={q.id}><div><small>{q.criterion}</small><span>{q.prompt}</span></div><div className="answer-buttons"><button type="button" className={answers[String(q.id)] === true ? 'answer selected yes' : 'answer'} onClick={() => setAnswers(current => ({ ...current, [q.id]: true }))}>Sim</button><button type="button" className={answers[String(q.id)] === false ? 'answer selected no' : 'answer'} onClick={() => setAnswers(current => ({ ...current, [q.id]: false }))}>Não</button></div></div>)}</div>}
      <div className="modal-actions">{asset && <button type="button" className="danger-text" onClick={remove}>Remover ativo</button>}<button type="button" className="ghost" onClick={onClose}>Cancelar</button><button className="primary" disabled={busy}>Salvar ativo</button></div>
    </form>
    {asset && <form className="transaction-form" onSubmit={register}><h3>Registrar compra ou venda</h3><p>Atualiza a quantidade e guarda o lançamento no histórico.</p><div className="form-grid three"><label>Operação<select value={transaction.kind} onChange={e => setTransaction(t => ({ ...t, kind: e.target.value }))}><option value="compra">Compra</option><option value="venda">Venda</option></select></label><label>Quantidade<input type="number" step="any" min="0" value={transaction.quantity} onChange={e => setTransaction(t => ({ ...t, quantity: e.target.value }))} required /></label><label>Preço por unidade em {currency}<input type="number" step="any" min="0" value={transaction.price} onChange={e => setTransaction(t => ({ ...t, price: e.target.value }))} required /></label></div><button className="ghost" disabled={busy}>Registrar operação</button></form>}
  </div></div>
}

function Targets({ data, setData, run, busy }) {
  const [targets, setTargets] = useState(Object.fromEntries(data.categories.map(item => [item.id, item.target])))
  const [fx, setFx] = useState(data.usd_brl || '')
  const total = Object.values(targets).reduce((sum, value) => sum + Number(value || 0), 0)
  async function save() {
    try { setData(await run(async () => call('/settings', 'PUT', { targets }), 'Percentuais salvos')) } catch { /* Erro mostrado no topo. */ }
  }
  async function saveFx() {
    try { setData(await run(async () => call('/settings', 'PUT', { usd_brl: fx }), 'Câmbio salvo')) } catch { /* Erro mostrado no topo. */ }
  }
  return <><section className="panel"><div className="panel-head"><div><h2>Distribuição desejada</h2><p>Os controles abaixo definem quanto cada classe deve representar. A simulação usa estes percentuais.</p></div><div className={total === 100 ? 'sum-badge valid' : 'sum-badge'}>Total: {number(total, 2)}%</div></div><div className="target-table">{data.categories.map(item => <div className="target-row" key={item.id}><div><strong>{item.name}</strong><small>Hoje: {number(item.actual, 2)}% · {money(item.value)}</small></div><input aria-label={`Percentual de ${item.name}`} type="range" min="0" max="100" step="1" value={targets[item.id]} onChange={e => setTargets(t => ({ ...t, [item.id]: e.target.value }))} /><div className="percent-input"><input aria-label={`Valor de ${item.name}`} type="number" min="0" max="100" step="1" value={targets[item.id]} onChange={e => setTargets(t => ({ ...t, [item.id]: e.target.value }))} /><span>%</span></div></div>)}</div><div className="panel-footer"><span>{total === 100 ? 'Pronto para salvar.' : 'A soma precisa ser 100%.'}</span><button className="primary" disabled={busy || total !== 100} onClick={save}>Salvar percentuais</button></div></section><section className="panel narrow-panel"><h2>Câmbio USD/BRL</h2><p>Usado para converter ações internacionais e REITs. A atualização de cotações pode substituir este valor.</p><div className="inline-form"><input type="number" step="any" min="0" value={fx} onChange={e => setFx(e.target.value)} placeholder="Valor de 1 USD em BRL" /><button className="ghost" onClick={saveFx} disabled={busy || !fx}>Salvar câmbio</button></div><small>Última atualização: {data.usd_brl_at || 'não informada'}</small></section></>
}

function Contribute({ data, run, busy }) {
  const [value, setValue] = useState('')
  const [result, setResult] = useState(null)
  const [completed, setCompleted] = useState({})
  const [selected, setSelected] = useState(null)
  const [purchase, setPurchase] = useState({ quantity: '', price: '' })
  const names = Object.fromEntries(data.categories.map(item => [item.id, item.name]))
  async function calculate(event) {
    event.preventDefault()
    try {
      const simulation = await run(async () => call('/simulate', 'POST', { contribution: moneyDraftToDecimal(value) }))
      setResult(simulation)
      setCompleted({})
    } catch { setResult(null) }
  }
  function openPurchase(item) {
    setSelected(item)
    setPurchase({ quantity: item.quantity ?? '1', price: item.price_brl ?? item.value })
  }
  async function registerPurchase(event) {
    event.preventDefault()
    try {
      await run(async () => call('/transactions', 'POST', {
        asset_id: selected.asset_id, kind: 'compra', quantity: purchase.quantity, price_brl: purchase.price,
      }))
      setCompleted(current => ({ ...current, [selected.asset_id]: true }))
      setSelected(null)
    } catch { /* Erro mostrado no topo. */ }
  }
  const selectedAsset = selected && data.assets.find(asset => asset.id === selected.asset_id)
  const isFixed = selected && selected.quantity == null
  return <>
    <section className="panel narrow-panel">
      <h2>Simular novo aporte</h2>
      <p>Calcule as sugestões. Ao registrar uma compra, a posição e o histórico são atualizados; nenhuma ordem é enviada à corretora.</p>
      <form className="inline-form" onSubmit={calculate}>
        <label className="amount-field">Valor do aporte em BRL
          <input type="text" inputMode="decimal" autoComplete="off" value={value} onChange={e => { setValue(formatMoneyDraft(e.target.value)); setResult(null) }} onBlur={() => setValue(current => formatMoneyComplete(current))} onFocus={e => e.target.select()} placeholder="R$ 0,00" required />
        </label>
        <button className="primary" disabled={busy}>Calcular</button>
      </form>
    </section>
    {result && <>
      <div className="result-grid">
        <div className="mini-card"><span>Aporte simulado</span><strong>{money(result.contribution)}</strong></div>
        <div className="mini-card"><span>Compras sugeridas</span><strong>{money(result.spent)}</strong></div>
        <div className="mini-card"><span>Saldo não alocado</span><strong>{money(result.remainder)}</strong></div>
      </div>
      <section className="panel">
        <div className="panel-head"><div><h2>Compras sugeridas</h2><p>{result.method} A lista fica fixa durante este aporte.</p></div></div>
        {result.warnings.map((warning, i) => <div className="alert warning" key={i}>{warning}</div>)}
        <div className="table-wrap"><table>
          <thead><tr><th>Classe</th><th>Ativo</th><th>Nota</th><th>Quantidade sugerida</th><th>Valor estimado</th><th>Preço usado</th><th></th></tr></thead>
          <tbody>{result.suggestions.map(item => <tr key={item.asset_id} className={completed[item.asset_id] ? 'purchase-completed-row' : ''}>
            <td>{names[item.category]}</td><td><strong>{item.ticker}</strong></td><td>{item.score}</td>
            <td>{item.quantity == null ? 'Aporte em valor' : number(item.quantity, 6)}</td>
            <td>{money(item.value)}</td><td>{item.price_brl ? money(item.price_brl) : '—'}</td>
            <td>{completed[item.asset_id] ? <span className="purchase-completed" role="status">✓ Concluído</span> : <button type="button" className="primary" onClick={() => openPurchase(item)} disabled={busy}>Aportar</button>}</td>
          </tr>)}{!result.suggestions.length && <tr><td colSpan={7} className="empty">Nenhuma compra possível com os preços e notas atuais.</td></tr>}</tbody>
        </table></div>
        <h3>Compras por classe</h3>
        <div className="budget-list">{data.categories.map(item => <div key={item.id}><span>{item.name}</span><strong>{money(result.budgets[item.id])}</strong></div>)}</div>
      </section>
    </>}
    {selected && <div className="modal-backdrop" role="presentation"><div className="modal purchase-modal" role="dialog" aria-modal="true" aria-labelledby="purchase-title">
      <div className="modal-head"><div><h2 id="purchase-title">Registrar aporte em {selected.ticker}</h2><p>{names[selected.category]} · Em carteira: {number(selectedAsset?.quantity, 8)} unidades</p></div><button type="button" className="icon-button" aria-label="Fechar" onClick={() => setSelected(null)}>×</button></div>
      <form onSubmit={registerPurchase}>
        <div className="form-grid">
          {!isFixed && <label>Quantidade a aportar<input type="number" min="0" step={selected.category === 'acoes_nacionais' || selected.category === 'fundos_imobiliarios' ? '1' : 'any'} value={purchase.quantity} onChange={e => setPurchase(current => ({ ...current, quantity: e.target.value }))} required /></label>}
          <label>{isFixed ? 'Valor do aporte em BRL' : 'Preço por unidade em BRL'}<input type="number" min="0" step="any" value={purchase.price} onChange={e => setPurchase(current => ({ ...current, price: e.target.value }))} required /></label>
        </div>
        <p className="purchase-estimate">Valor a registrar: <strong>{money(Number(purchase.quantity) * Number(purchase.price))}</strong></p>
        <p>A compra será registrada na carteira local. Confirme a quantidade e o preço efetivos antes de salvar.</p>
        <div className="modal-actions"><button type="button" className="ghost" onClick={() => setSelected(null)}>Cancelar</button><button className="primary" disabled={busy}>Registrar aporte</button></div>
      </form>
    </div></div>}
  </>
}

function Questions({ data, setData, run, busy }) {
  const [group, setGroup] = useState('cerrado')
  const [newQuestion, setNewQuestion] = useState({ criterion: '', prompt: '' })
  const questions = data.questions.filter(item => item.group_name === group)
  async function add(event) {
    event.preventDefault()
    try {
      setData(await run(async () => call('/questions', 'POST', { ...newQuestion, group_name: group }), 'Pergunta adicionada'))
      setNewQuestion({ criterion: '', prompt: '' })
    } catch { /* Erro mostrado no topo. */ }
  }
  return <section className="panel"><div className="panel-head"><div><h2>Critérios de avaliação</h2><p>As respostas pertencem a cada ativo. A nota final soma +1 por “sim” e −1 por “não”.</p></div><div className="segmented"><button className={group === 'cerrado' ? 'selected' : ''} onClick={() => setGroup('cerrado')}>Diagrama do cerrado</button><button className={group === 'imobiliario' ? 'selected' : ''} onClick={() => setGroup('imobiliario')}>Investimentos imobiliários</button></div></div><div className="question-table"><div className="question-table-head"><span>CRITÉRIO</span><span>PERGUNTA</span><span></span></div>{questions.map(q => <QuestionRow key={q.id} question={q} run={run} setData={setData} busy={busy} />)}</div><form className="add-question" onSubmit={add}><h3>Adicionar pergunta</h3><div className="form-grid"><label>Critério<input value={newQuestion.criterion} onChange={e => setNewQuestion(q => ({ ...q, criterion: e.target.value }))} required /></label><label>Pergunta<input value={newQuestion.prompt} onChange={e => setNewQuestion(q => ({ ...q, prompt: e.target.value }))} required /></label></div><button className="ghost" disabled={busy}>Adicionar</button></form></section>
}

function QuestionRow({ question, run, setData, busy }) {
  const [editing, setEditing] = useState(false)
  const [criterion, setCriterion] = useState(question.criterion)
  const [prompt, setPrompt] = useState(question.prompt)
  async function save() {
    try {
      setData(await run(async () => call(`/questions/${question.id}`, 'PUT', { criterion, prompt }), 'Pergunta atualizada'))
      setEditing(false)
    } catch { /* Erro mostrado no topo. */ }
  }
  return <div className="question-table-row"><div>{editing ? <input value={criterion} onChange={e => setCriterion(e.target.value)} /> : <strong>{question.criterion}</strong>}</div><div>{editing ? <textarea rows={2} value={prompt} onChange={e => setPrompt(e.target.value)} /> : question.prompt}</div><div>{editing ? <button className="text-button" onClick={save} disabled={busy}>Salvar</button> : <button className="text-button" onClick={() => setEditing(true)}>Editar</button>}</div></div>
}

function Dividends({ data, run, busy, setNotice, demo }) {
  const [year, setYear] = useState(new Date().getFullYear())
  const [report, setReport] = useState(null)
  const [selectedTicker, setSelectedTicker] = useState('all')
  const [loading, setLoading] = useState(false)
  const [localError, setLocalError] = useState('')
  const stocks = data.assets.filter(asset => asset.category === 'acoes_nacionais')

  useEffect(() => {
    let active = true
    setLoading(true)
    setLocalError('')
    setReport(null)
    call(`/dividends?year=${year}`).then(result => { if (active) setReport(result) })
      .catch(error => { if (active) setLocalError(error.message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [year, data.assets])

  async function refresh() {
    try {
      const result = await run(() => call(`/dividends/refresh?year=${year}`, 'POST', {}))
      setReport(result.state)
      setNotice(`${result.updated.length} ação(ões) consultada(s).${result.errors?.length ? ` Falhas: ${result.errors.join('; ')}.` : ''}`)
    } catch { /* Erro mostrado no topo. */ }
  }

  const status = {
    programado: 'Pagamento futuro', data_passada: 'Data de pagamento até hoje',
    pagamento_a_definir: 'Pagamento a definir', sem_data_com: 'Sem data-com',
    sem_posicao_historica: 'Sem posição histórica',
  }
  const byAsset = [...(report?.by_asset || [])].sort((left, right) => Number(right.estimated_gross) - Number(left.estimated_gross))
  const visibleEvents = report?.events.filter(event => selectedTicker === 'all' || event.ticker === selectedTicker) || []

  return <>
    <section className="panel">
      <div className="panel-head"><div><h2>Proventos das ações brasileiras</h2><p>Dividendos, juros sobre capital próprio (JCP) e rendimentos em dinheiro.</p></div><div className="button-row"><select aria-label="Ano dos proventos" className="year-select" value={year} onChange={e => setYear(Number(e.target.value))}>{Array.from({ length: Math.max(3, new Date().getFullYear() - 2025 + 2, year - 2025) }, (_, index) => 2026 + index).map(item => <option key={item} value={item}>{item}</option>)}</select><button className="ghost" onClick={refresh} disabled={demo || busy || !stocks.length} title={demo ? 'Proventos fictícios na demonstração' : undefined}>Atualizar pelo Dados B3</button></div></div>
      {localError && <div className="alert error">{localError}</div>}
      {loading && <p>Carregando proventos…</p>}
      {report && <>
        <div className="proceeds-totals">
          <div><span>Pagamento anunciado até hoje</span><strong>{money(report.summary.past_payment_dates)}</strong></div>
          <div><span>Pagamento futuro</span><strong>{money(report.summary.future_payments)}</strong></div>
          <div><span>Pagamento sem data</span><strong>{money(report.summary.without_payment_date || 0)}</strong></div>
          <div><span>Total bruto estimado em {year}</span><strong>{money(report.summary.estimated_gross)}</strong></div>
        </div>
        <p className="dividend-note">Valores calculados com as posições cadastradas e os eventos encontrados nas fontes; a lista pode estar incompleta. Uma data de pagamento passada não confirma crédito na corretora. JCP é exibido pelo valor bruto, antes da retenção de imposto. {report.summary.uncalculated_events > 0 && `${report.summary.uncalculated_events} evento(s) não entram no total por falta de posição histórica na data-com.`}</p>
        <h3>Por ação</h3>
        <div className="table-wrap"><table><thead><tr><th>Ação</th><th>Dividendos</th><th>JCP bruto</th><th>Rendimentos</th><th>Pagamento até hoje</th><th>Futuro</th><th>Sem data</th><th>Total bruto</th><th>Eventos</th><th>Sem cálculo</th></tr></thead><tbody>
          {byAsset.map(item => <tr key={item.asset_id}><td><strong>{item.ticker}</strong></td><td>{money(item.by_type.DIVIDENDO || 0)}</td><td>{money(item.by_type.JCP || 0)}</td><td>{money(item.by_type.RENDIMENTO || 0)}</td><td>{money(item.past_payment_dates)}</td><td>{money(item.future_payments)}</td><td>{money(item.without_payment_date)}</td><td><strong>{money(item.estimated_gross)}</strong></td><td>{item.events}</td><td>{item.uncalculated_events}</td></tr>)}
        </tbody></table></div>
        <DividendMonthlyChart key={year} monthly={report.monthly} />
        <p className="dividend-note">O gráfico usa o mês de pagamento anunciado. {report.monthly.reduce((total, month) => total + Number(month.estimated_gross), 0) + 0.001 < Number(report.summary.estimated_gross) && 'Eventos sem data de pagamento não entram nas barras. '}{!demo && <>Fonte: <a href="https://dadosb3.com/api" target="_blank" rel="noopener noreferrer">Dados B3</a>. </>}{report.last_refreshed && `Última consulta: ${date(report.last_refreshed)}.`}</p>
      </>}
    </section>
    <section className="panel"><div className="panel-head"><div><h2>Todos os proventos de {year}</h2><p>Eventos sem data de pagamento aparecem no ano da data-com.</p></div><select aria-label="Filtrar proventos por ação" className="year-select" value={selectedTicker} onChange={event => setSelectedTicker(event.target.value)}><option value="all">Todas as ações</option>{stocks.map(asset => <option key={asset.id} value={asset.ticker}>{asset.ticker}</option>)}</select></div><div className="table-wrap"><table><thead><tr><th>Ação</th><th>Tipo</th><th>Data-com</th><th>Pagamento</th><th>R$ por ação</th><th>Quantidade com direito</th><th>Bruto calculado</th><th>Situação</th><th>Origem</th></tr></thead><tbody>{visibleEvents.map(event => <tr key={event.id}><td><strong>{event.ticker}</strong></td><td>{event.label}</td><td>{calendarDate(event.record_date)}</td><td>{calendarDate(event.payment_date)}</td><td>{number(event.rate, 8)}</td><td>{event.eligible_quantity == null ? '—' : number(event.eligible_quantity, 8)}</td><td><strong>{money(event.estimated_gross)}</strong></td><td>{status[event.status]}</td><td>{event.source_url ? <a href={event.source_url} target="_blank" rel="noopener noreferrer">RI da empresa</a> : event.source === 'manual' ? 'Manual' : event.source === 'dados_b3' ? 'Dados B3' : 'brapi'}</td></tr>)}{!visibleEvents.length && <tr><td colSpan={9} className="empty">Nenhum provento encontrado para esta ação e ano.</td></tr>}</tbody></table></div></section>
  </>
}

const dividendColors = ['#167b58', '#e49536', '#5275c9', '#ad5aa6', '#bc5b50', '#2c9ca4', '#8a75bf', '#829738', '#c27f50', '#477b9a', '#b65e81', '#6d8c6a']
const monthLabels = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']

function DividendMonthlyChart({ monthly }) {
  const [selectedMonth, setSelectedMonth] = useState(() => monthly.find(item => Number(item.estimated_gross) > 0)?.month || 1)
  const tickers = [...new Set(monthly.flatMap(item => item.by_asset.map(asset => asset.ticker)))].sort()
  const colors = Object.fromEntries(tickers.map((ticker, index) => [ticker, dividendColors[index % dividendColors.length]]))
  const maxMonth = Math.max(0, ...monthly.map(item => Number(item.estimated_gross)))
  const selected = monthly.find(item => item.month === selectedMonth)

  return <div className="dividend-chart">
    <div className="dividend-chart-head"><h3>Por mês</h3><span>Selecione uma barra para ver os valores por ação</span></div>
    <div className="dividend-chart-scroll"><div className="dividend-chart-grid">
      {monthly.map(item => <button type="button" key={item.month} className={`dividend-month${selectedMonth === item.month ? ' selected' : ''}`} onClick={() => setSelectedMonth(item.month)} aria-label={`${monthLabels[item.month - 1]}: ${money(item.estimated_gross)}`} aria-pressed={selectedMonth === item.month}>
        <span className="dividend-month-total">{money(item.estimated_gross)}</span>
        <span className="dividend-bar-stack">{item.by_asset.flatMap(asset => {
          const future = Number(asset.future_gross || 0)
          const past = Math.max(0, Number(asset.estimated_gross) - future)
          return [
            past > 0 && <span key={`${asset.asset_id}-past`} className="dividend-bar-segment" style={{ height: `${100 * past / maxMonth}%`, backgroundColor: colors[asset.ticker] }} title={`${asset.ticker}, data de pagamento até hoje: ${money(past)}`} />,
            future > 0 && <span key={`${asset.asset_id}-future`} className="dividend-bar-segment future" style={{ height: `${100 * future / maxMonth}%`, backgroundColor: colors[asset.ticker] }} title={`${asset.ticker}, pagamento futuro: ${money(future)}`} />,
          ].filter(Boolean)
        })}</span>
        <span className="dividend-month-label">{monthLabels[item.month - 1]}</span>
      </button>)}
    </div></div>
    {tickers.length > 0 && <div className="dividend-legend" aria-label="Legenda das ações">{tickers.map(ticker => <span key={ticker}><i style={{ backgroundColor: colors[ticker] }} />{ticker}</span>)}<span><i className="future-pattern" />Hachurado: pagamento futuro</span></div>}
    <div className="dividend-month-detail"><strong>{monthLabels[selectedMonth - 1]}: {money(selected?.estimated_gross || 0)}</strong>{selected?.by_asset.length ? <div>{selected.by_asset.map(asset => <span key={asset.asset_id}><i style={{ backgroundColor: colors[asset.ticker] }} />{asset.ticker} {money(asset.estimated_gross)}{Number(asset.future_gross || 0) > 0 && `, futuro ${money(asset.future_gross)}`}</span>)}</div> : <small>Sem pagamentos anunciados neste mês.</small>}</div>
  </div>
}

function History({ data }) {
  const byId = Object.fromEntries(data.categories.map(item => [item.id, item.name]))
  return <section className="panel"><div className="panel-head"><div><h2>Operações registradas</h2><p>Compras e vendas adicionadas na tela de edição de cada ativo.</p></div></div><div className="table-wrap"><table><thead><tr><th>Data</th><th>Ativo</th><th>Operação</th><th>Quantidade</th><th>Preço por unidade</th><th>Moeda</th></tr></thead><tbody>{data.transactions.map(tx => <tr key={tx.id}><td>{date(tx.traded_at)}</td><td><strong>{tx.ticker}</strong></td><td>{tx.kind}</td><td>{number(tx.quantity, 8)}</td><td>{number(tx.price, 4)}</td><td>{tx.currency}</td></tr>)}{!data.transactions.length && <tr><td colSpan={6} className="empty">Nenhuma operação registrada. As quantidades importadas são o ponto de partida.</td></tr>}</tbody></table></div></section>
}
