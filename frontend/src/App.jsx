import { useState } from 'react'
import S3Tab from './S3Tab.jsx'

export default function App() {
  const [tab, setTab] = useState('s3')
  return (
    <div className="app">
      <header>
        <h1>S3 事件研究</h1>
        <nav>
          <button className={tab === 's3' ? 'active' : ''} onClick={() => setTab('s3')}>S3</button>
          <button className={tab === 'patterns' ? 'active' : ''} onClick={() => setTab('patterns')}>patterns</button>
        </nav>
      </header>
      <main>
        {tab === 's3' ? (
          <S3Tab />
        ) : (
          <section className="card"><p>patterns 分頁未實作(尚未有 patterns API)</p></section>
        )}
      </main>
    </div>
  )
}
