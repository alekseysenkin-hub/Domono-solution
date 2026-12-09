import { useEffect, useState } from 'react'
import { apiFetch } from './api'

function App(): React.JSX.Element {
  const [status, setStatus] = useState('connecting…')

  useEffect(() => {
    apiFetch<{ status: string }>('/health')
      .then((r) => setStatus(r.status))
      .catch((e) => setStatus(`error: ${e}`))
  }, [])

  return (
    <main className="app">
      <h1>DOMONO Incident Reports</h1>
      <p>Backend: {status}</p>
    </main>
  )
}

export default App
