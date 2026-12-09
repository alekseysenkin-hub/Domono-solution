import Recordings from './screens/Recordings'

function App(): React.JSX.Element {
  return (
    <div className="app">
      <header className="app__header">
        <h1>DOMONO Incident Reports</h1>
      </header>
      <main className="app__main">
        <Recordings />
      </main>
    </div>
  )
}

export default App
