// Routes: "/" is the picker, "/chat" the conversation. Nothing that needs the API shows until
// the server answers GET /api/health (the wake screen, D13).
import { useEffect } from 'react'
import { Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import { SESSION_LOST, session, whenSessionLost } from './api/client'
import { useWake } from './components/useWake'
import { Chat } from './pages/Chat'
import { Picker } from './pages/Picker'

export default function App() {
  const navigate = useNavigate()
  const wake = useWake()

  // Any 401 means the session is gone (a reseed or a restart): back to the picker, saying so.
  useEffect(() => whenSessionLost(() => navigate('/', { replace: true, state: { notice: SESSION_LOST } })), [navigate])

  // While the server wakes, /chat shows the landing screen too, then the chat once it answers.
  const landing = <Picker wake={wake} />
  const chat = wake.status !== 'awake' ? landing : session.token() ? <Chat /> : <Navigate to="/" replace />

  return (
    <Routes>
      <Route path="/" element={landing} />
      <Route path="/chat" element={chat} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
