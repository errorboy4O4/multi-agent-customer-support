import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
// Self-hosted fonts (SIL OFL 1.1). Fraunces needs full.css for the opsz and SOFT axes the wordmark uses.
import '@fontsource-variable/fraunces/full.css'
import '@fontsource-variable/public-sans'
import './index.css'
import App from './App.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </StrictMode>,
)
